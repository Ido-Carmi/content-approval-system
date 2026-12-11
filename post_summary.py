"""Short AI teasers ("summary") for pending confessions — shown and editable on the review
page, then printed on the Facebook image card (fb_card.py).

Generated in the background (after a sync, and when the review page sees pending entries
without one) with gpt-4o-mini, in batches. An API failure leaves summary NULL so the next
trigger retries; the admin can always type or fix one by hand.
"""
import json
import logging
import threading

log = logging.getLogger(__name__)

MODEL = 'gpt-4o-mini'
BATCH = 10
MAX_PER_RUN = 60
MAX_CHARS = 1500
MAX_SUMMARY_LEN = 40

PROMPT = """You write teasers for an anonymous Israeli soldiers' confessions page on Facebook.
Each confession is shown as an image card with its number and a short Hebrew teaser, with the
full confession as the post text underneath.

For every confession write ONE teaser in natural, casual Hebrew, 2-4 words:
- It makes people curious to read it. It does NOT give away the punchline, twist or ending.
- No names, units, bases, places or anything that could identify the writer.
- No quotation marks, emojis, hashtags or the confession number.
- Never offensive, political or sensational; keep the confession's own tone (funny stays funny,
  painful stays respectful).

Return JSON only: {"summaries": [{"id": <id>, "summary": "<teaser>"}, ...]} with one item per
confession, using the ids given."""

_lock = threading.Lock()


def _clean(s: str) -> str:
    s = (s or '').strip().strip('"\'״׳“”').strip()
    return s[:MAX_SUMMARY_LEN].strip()


def _ask(client, batch):
    body = '\n\n'.join(f'[id={e["id"]}]\n{e["text"][:MAX_CHARS]}' for e in batch)
    resp = client.chat.completions.create(
        model=MODEL,
        messages=[{'role': 'system', 'content': PROMPT}, {'role': 'user', 'content': body}],
        response_format={'type': 'json_object'},
        temperature=0.7,
        timeout=60,
    )
    data = json.loads(resp.choices[0].message.content or '{}')
    items = data.get('summaries') or []
    return {int(i['id']): _clean(i.get('summary', '')) for i in items
            if isinstance(i, dict) and str(i.get('id', '')).isdigit()}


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
            result = _ask(client, batch)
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
