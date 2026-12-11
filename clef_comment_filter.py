"""
clef_comment_filter.py — Comment moderation via Cloudflare Workers AI's Clef-flash
decision model: a probability classifier, not a text generator. You send it a
piece of content ("state") plus a schema of typed questions, and it returns a
probability for each question instead of free-form text.

Confirmed from Cloudflare's own docs (developers.cloudflare.com/workers-ai/models/clef-flash/):
  - Model id:  @cf/cloudflare/clef-flash
  - Endpoint:  POST https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/{model}
  - Auth:      Authorization: Bearer <api_token>
  - Request:   {"state": "<content>", "questions": {<id>: {"type": "noul"|"choice"|"score", "instructions": "..."}}}
  - Pricing:   ~$0.038 / million input tokens
  - Context:   24,576 tokens shared between state + questions

Response shape (confirmed via a live call, 2026-10-26):
  {"result": {"model": "clef-flash",
              "answers": {<id>: {"type": "noul", "noul": 0.894}, ...},
              "usage": {"input_tokens": N, "output_tokens": 0}},
   "success": true, "errors": [], "messages": []}
The probability lives under a key matching the question's own `type` value
(e.g. a "noul" question's answer has its score under the "noul" key) —
_extract_probability() checks that first, with a few generic names as
fallback, and logs loudly if a future response shape doesn't match either.

Same public interface as ai_comment_filter.CommentFilter.filter_comments_batch()
so it's a drop-in swap behind the `comments_filter_engine` config key — see
ai_comment_filter.build_comment_filter().

One difference from the OpenAI engine: Clef's schema scores one "state" per
call (the questions are about that one piece of content), so this makes one
API call per comment rather than batching many comments into one call.
"""
from typing import Dict, List, Optional

import requests
import logging

log = logging.getLogger(__name__)

# Shared context prepended to every question — Clef scores each question with
# no memory of the others, so each one needs this independently. The actual
# `state` sent per-call is "the post" + "the comment" (see filter_comments_batch);
# this tells the model to judge only the comment, using the post as context.
PAGE_CONTEXT = (
    "Context: this is an anonymous Hebrew-language IDF (Israel Defense Forces) "
    "confessions Facebook page, where soldiers and veterans share personal "
    "experiences. Normal military/service venting, dark humor, and raw "
    "emotional language are expected here and are NOT, on their own, violations.\n\n"
    "You will be given the ORIGINAL POST, then a COMMENT replying to it. "
    "Answer only about the COMMENT — the post is there purely so you can tell "
    "whether the comment is on-topic for the discussion it's part of.\n\n"
)

# Keep 'political' / 'hate' / 'spam' in sync with the rest of the app — they're
# used as filter_reason values throughout database.py/routes_comments.py.
#
# 'spam' used to be one compound question ("commercial ad OR bot junk OR
# unsolicited promotion"). That bundled definition scored ordinary logistics
# advice and personal non-commercial recommendations ("ask your רס״פ", "I got
# mine cheap from so-and-so") at 0.70-0.91 — indistinguishable by threshold
# from real spam in that range (32% of all comments in one real week auto-
# hidden, nearly all false positives). A decision model answers one crisp
# question much better than an OR of three, so 'spam' is now two separate
# questions — PROMO_QUESTIONS below — combined by taking the max of the two.
CATEGORY_QUESTIONS = {
    'political': "Is the COMMENT focused on partisan politics, politicians, political "
                  "parties, or government policy debates (rather than general military/"
                  "army experience, which is the normal topic of this page)?",
    'hate':      "Does the COMMENT contain slurs, hate speech, personal attacks, or "
                  "discriminatory language?",
}

# The two sub-questions that together make up 'spam'. Each is judged
# independently by Clef; filter_comments_batch() takes the max as the
# combined spam score.
SPAM_SUBQUESTIONS = {
    'spam_promo': "Is the COMMENT commercial promotion — meaning it advertises a "
                  "specific product, business, or service AND gives a concrete way "
                  "to act on it (a link, phone number, named business, or price to "
                  "pay)? General advice, telling someone which office/commander to "
                  "ask, or a personal non-commercial recommendation (e.g. mentioning "
                  "you personally bought something from someone, without directing "
                  "others to buy or giving contact details) is NOT promotion, even "
                  "if it names a product, place, or person. Telling someone to "
                  "search for, contact, or go through an official program, "
                  "government office, military chain of command, or organization "
                  "is advice, NOT promotion, even when it names that program/office "
                  "specifically — this only becomes promotion if a private commercial "
                  "business is being advertised with a way to buy.",
    'spam_junk':  "Is the COMMENT bot-like junk — meaning it is gibberish, a "
                  "meaningless string, or text that is mechanically repeated/"
                  "copy-pasted (e.g. the same word or phrase looped many times) — "
                  "as opposed to ANY genuine human reply? A comment that expresses "
                  "a real opinion, reaction, question, or piece of advice is a "
                  "genuine human reply and is NOT junk, no matter how short, blunt, "
                  "terse, sarcastic, rhetorical, one-sided, or low-effort it reads. "
                  "Being terse, unclear, or argumentative is never, by itself, a "
                  "reason to answer yes — only actual gibberish or mechanical "
                  "repetition is.",
}

# ai_examples categories (see database.get_ai_examples_for_learning) that map
# onto each question here — same curated training data the OpenAI engine uses.
# Both spam sub-questions draw on the same underlying 'spam' example pool —
# the db only tracks one 'spam' category, not a promo/junk split.
_EXAMPLE_KEYS = {
    'political':  ('false_positive_political', 'correct_political', 'missed_political'),
    'hate':       ('false_positive_hate', 'correct_hate', 'missed_hate'),
    'spam_promo': ('false_positive_spam', 'correct_spam', 'missed_spam'),
    'spam_junk':  ('false_positive_spam', 'correct_spam', 'missed_spam'),
}


class ClefCommentFilter:
    API_BASE = "https://api.cloudflare.com/client/v4"
    MODEL = "@cf/cloudflare/clef-flash"

    def __init__(self, account_id: str, api_token: str, db=None, threshold: float = 0.7):
        self.account_id = account_id
        self.api_token = api_token
        self.threshold = threshold
        self.db = db  # kept for interface parity with CommentFilter; unused here

    def _build_questions(self) -> dict:
        """Build the typed-question schema sent with every call: shared page
        context + each question's base instructions + a handful of curated
        examples from ai_examples (false positives to NOT flag, confirmed/
        missed violations to flag), when a db is available. Computed once per
        filter_comments_batch() call, not per comment, so the examples query
        only runs once even though Clef scores one comment at a time."""
        examples_by_category = {}
        if self.db:
            try:
                examples_by_category = self.db.get_ai_examples_for_learning()
            except Exception as e:
                log.info(f"   [clef] couldn't load curated examples, using bare "
                      f"instructions: {e}")

        all_base = {**CATEGORY_QUESTIONS, **SPAM_SUBQUESTIONS}
        questions = {}
        for cat, base_instructions in all_base.items():
            text = PAGE_CONTEXT + base_instructions

            fp_key, correct_key, missed_key = _EXAMPLE_KEYS[cat]
            dont_flag = (examples_by_category.get(fp_key) or [])[:10]
            do_flag = ((examples_by_category.get(correct_key) or [])[:2]
                       + (examples_by_category.get(missed_key) or [])[:2])

            if dont_flag:
                text += "\n\nDo NOT answer yes for comments like these (acceptable on this page):\n"
                text += "\n".join(f'- "{e["comment_text"][:150]}"' for e in dont_flag)
            if do_flag:
                text += "\n\nDO answer yes for comments like these:\n"
                text += "\n".join(f'- "{e["comment_text"][:150]}"' for e in do_flag[:4])

            questions[cat] = {"type": "noul", "instructions": text}
        return questions

    def _run(self, state: str, questions: dict) -> dict:
        url = f"{self.API_BASE}/accounts/{self.account_id}/ai/run/{self.MODEL}"
        headers = {"Authorization": f"Bearer {self.api_token}"}
        body = {
            # Stay well under the 24,576-token shared context window.
            "state": state[:4000],
            "questions": questions,
        }
        resp = requests.post(url, headers=headers, json=body, timeout=15)
        resp.raise_for_status()
        return resp.json()

    def _extract_probability(self, answer) -> Optional[float]:
        """Best-effort extraction of a yes-probability from one answer value.
        Returns None (logged) if the shape isn't recognized, rather than
        silently defaulting to a value that could hide real content."""
        if isinstance(answer, (int, float)):
            return float(answer)
        if isinstance(answer, dict):
            # Confirmed live shape: {"type": "noul", "noul": 0.894} — the
            # probability lives under a key matching the question's own
            # 'type' value. Check that first, then fall back to generic names.
            type_key = answer.get('type')
            if type_key and isinstance(answer.get(type_key), (int, float)):
                return float(answer[type_key])
            for key in ('noul', 'probability', 'p', 'yes', 'value', 'score', 'confidence'):
                val = answer.get(key)
                if isinstance(val, (int, float)):
                    return float(val)
            if isinstance(answer.get('answer'), bool):
                return 1.0 if answer['answer'] else 0.0
        return None

    def filter_comments_batch(self, comments: List[Dict], batch_size: int = 50) -> List[Dict]:
        """Same contract as CommentFilter.filter_comments_batch(): one entry in,
        one result out, per comment. `batch_size` is accepted for interface
        parity but unused — Clef scores one comment ("state") per call."""
        results = []
        questions = self._build_questions()
        for comment in comments:
            comment_id = comment['comment_id']
            text = comment.get('comment_text', '')
            post_text = (comment.get('post_text') or '').strip()
            state = (f"ORIGINAL POST:\n{post_text}\n\nCOMMENT:\n{text}"
                     if post_text else f"COMMENT:\n{text}")
            try:
                raw = self._run(state, questions)
                # Workers AI wraps model output in a "result" envelope.
                answers = raw.get('result', raw).get('answers', {})

                raw_scores = {}
                for cat in questions:
                    prob = self._extract_probability(answers.get(cat))
                    if prob is None:
                        log.warning(f"   [clef] ⚠️ unrecognized '{cat}' answer shape for "
                              f"comment {comment_id}, treating as 0: {answers.get(cat)!r}")
                        prob = 0.0
                    raw_scores[cat] = prob

                # Combine the two spam sub-questions into one 'spam' score
                # (max — either sub-concern alone is enough to call it spam),
                # presented alongside political/hate exactly like before.
                scores = {
                    'political': raw_scores['political'],
                    'hate': raw_scores['hate'],
                    'spam': max(raw_scores['spam_promo'], raw_scores['spam_junk']),
                }

                worst_cat, worst_score = max(scores.items(), key=lambda kv: kv[1])
                should_hide = worst_score >= self.threshold
                # Confidence in whichever decision was made: how sure it's a
                # violation when hiding, how sure it's clean when not.
                confidence = worst_score if should_hide else (1.0 - worst_score)

                results.append({
                    'comment_id': comment_id,
                    'should_hide': should_hide,
                    'reason': worst_cat if should_hide else None,
                    'explanation': f"clef-flash scores: {scores} (spam_promo={raw_scores['spam_promo']:.3f}, spam_junk={raw_scores['spam_junk']:.3f})",
                    'confidence': confidence,
                })
            except Exception as e:
                log.error(f"   [clef] ❌ error scoring comment {comment_id}: {e}")
                results.append({
                    'comment_id': comment_id,
                    'should_hide': False,
                    'reason': None,
                    'explanation': f'Error: {e}',
                    'needs_retry': True,
                })
        return results

    def test_connection(self) -> bool:
        """Return True if Cloudflare accepts a minimal scoring call."""
        try:
            self._run("test", self._build_questions())
            return True
        except Exception as e:
            log.error(f"[clef] ❌ connection test failed: {e}")
            return False
