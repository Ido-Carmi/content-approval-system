"""AI headlines for pending confessions — shown and editable on the review page ("כותרת"),
then printed on the Facebook image card (fb_card.py). Stored in entries.summary (the column
kept its first name). Light confessions may get wordplay/jokes; serious ones never do.

Generated in the background (after a sync, and when the review page sees pending entries
without one), in batches. An API failure leaves summary NULL so the next
trigger retries; the admin can always type or fix one by hand.
"""
import json
import logging
import threading

log = logging.getLogger(__name__)

DEFAULT_MODEL = 'gpt-5.5'   # overridable with config 'headline_model'
BATCH = 10
MAX_PER_RUN = 60
MAX_CHARS = 1500
MAX_SUMMARY_LEN = 40

PROMPT = """You write the HEADLINE for confessions on an anonymous Israeli soldiers' confessions page
on Facebook. The headline is printed big on an image card (with the confession number); the full
confession is the post text underneath. Its job: make people stop scrolling and read.

For each confession:
1. Decide its tone.
   serious = grief, loss, fallen soldiers, trauma/PTSD, mental health, loneliness, injury,
             harassment/abuse, suicide, family crisis, heavy combat, bitter frustration.
   light   = everyday army life, funny situations, food, commanders' quirks, crushes and romance,
             bureaucracy, small rants.
   If in doubt, it is serious.
2. Write ONE headline in natural, current Hebrew, 2-6 words.
   - Specific: build it on a concrete detail from THIS confession (an object, a moment, a phrase the
     writer used) so it could not fit any other post. Never a generic label like
     "חוויות ממילואים", "המציאות המורכבת", "סיפור מהצבא", "זיכרון והקרבה".
   - light: wordplay, a pun on army slang or a Hebrew idiom, a small joke or playful twist are welcome.
   - serious: no jokes, no puns, no irony at all. Respectful, plain, human, still specific.
   - Spark curiosity without giving away the twist or the ending.
   - No profanity, crude or bodily words — even if the writer used them. The card is the page's face.
   - Political or "the country forgot us" confessions count as serious: describe the soldier's
     feeling or situation, never the government, a party or a side.
   - No names, units, bases, places or anything identifying. No emojis, hashtags, quotation marks
     or the confession number. Never offensive.

Return JSON only: {"headlines": [{"id": <id>, "tone": "serious" | "light", "headline": "<headline>"}, ...]}
with one item per confession, using the ids given."""

_lock = threading.Lock()


def _clean(s: str) -> str:
    s = (s or '').strip().strip('"\'״׳“”').strip()
    return s[:MAX_SUMMARY_LEN].strip()


def _ask(client, batch, model=DEFAULT_MODEL):
    body = '\n\n'.join(f'[id={e["id"]}]\n{e["text"][:MAX_CHARS]}' for e in batch)
    kwargs = {}
    if model.startswith(('gpt-5', 'o')):
        kwargs['reasoning_effort'] = 'low'      # reasoning models take no temperature
    else:
        kwargs['temperature'] = 0.8
    resp = client.chat.completions.create(
        model=model,
        messages=[{'role': 'system', 'content': PROMPT}, {'role': 'user', 'content': body}],
        response_format={'type': 'json_object'},
        timeout=120,
        **kwargs,
    )
    data = json.loads(resp.choices[0].message.content or '{}')
    items = data.get('headlines') or data.get('summaries') or []
    out = {}
    for i in items:
        if isinstance(i, dict) and str(i.get('id', '')).isdigit():
            out[int(i['id'])] = _clean(i.get('headline') or i.get('summary') or '')
            log.debug("headline %s [%s]: %s", i['id'], i.get('tone'), out[int(i['id'])])
    return out


def generate_missing(db, config) -> int:
    """Fill summary for pending entries that have none. Returns how many were written."""
    key = config.get('openai_api_key')
    if not key:
        return 0
    entries = db.get_entries_missing_summary(MAX_PER_RUN)
    if not entries:
        return 0
    import openai
    client = openai.OpenAI(api_key=key)
    written = 0
    for i in range(0, len(entries), BATCH):
        batch = entries[i:i + BATCH]
        try:
            result = _ask(client, batch, config.get('headline_model') or DEFAULT_MODEL)
        except Exception as e:
            log.warning("summary batch failed (%d entries): %s", len(batch), e)
            continue
        for e in batch:
            s = result.get(e['id'])
            if s:
                db.set_summary(e['id'], s, only_if_empty=True)
                written += 1
    log.info("summaries: %d of %d generated", written, len(entries))
    return written


def trigger_async(db, config):
    """Run generate_missing in a background thread; no-op if one is already running."""
    if not config.get('openai_api_key') or not _lock.acquire(blocking=False):
        return

    def run():
        try:
            generate_missing(db, config)
        except Exception:
            log.exception("summary generation failed")
        finally:
            _lock.release()

    threading.Thread(target=run, daemon=True, name='summaries').start()
