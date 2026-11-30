"""Classify new or changed comments with Gemini and persist results in SQLite.

Safety layers for the side-effect rule ("never miss one, false alarms are fine"):
  1. The prompt tells the model to flag whenever in doubt.
  2. Structured output (JSON schema) so answers are always parseable.
  3. Consistency: topic side_effect <-> flag true. If the model says either, both become true.
  4. Keyword override: German/English symptom words force the flag on, even if the LLM said no.
  5. Failures: the missing comments are retried once; still failing -> flagged for human review.
"""
import hashlib
import json
import logging
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

logger = logging.getLogger(__name__)
PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "classify.md"
MODEL = "gemini-3.5-flash-lite"
TOPICS = ["effect", "side_effect", "price_availability", "usage_question", "other", "spam"]
SENTIMENTS = ["positive", "neutral", "negative"]

# Forces Gemini to return exactly this shape, so "invalid JSON" / "missing results array"
# can no longer happen. Enums keep labels inside the allowed sets.
RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "results": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "comment_id": {"type": "string"},
                    "topic": {"type": "string", "enum": TOPICS},
                    "sentiment": {"type": "string", "enum": SENTIMENTS},
                    "side_effect_flag": {"type": "boolean"},
                    "reason": {"type": "string"},
                },
                "required": ["comment_id", "topic", "sentiment", "side_effect_flag", "reason"],
            },
        }
    },
    "required": ["results"],
}

# Symptom words (German + English). A hit forces side_effect_flag = true. Deliberately broad:
# a false alarm costs a minute of review, a miss is the one error we cannot accept.
# Patterns are matched case-insensitively against the raw comment text.
SYMPTOM_PATTERNS = [
    # German
    r"übel", r"schwindel", r"kopfschmerz", r"kopfweh", r"migräne", r"erbrech", r"kotz",
    r"ausschlag", r"pickel", r"rötung", r"gerötet", r"rote (flecken|punkte|stellen)",
    r"geschwollen", r"schwellung", r"bläschen", r"blasen\b", r"brennt(?!\s+(es\s+)?wieder)", r"gebrannt", r"stich(t|e)",
    r"kribbel", r"trockene[nr]? mund", r"mundtrocken", r"herzrasen", r"herzklopfen",
    r"verstopf", r"durchfall", r"bauchschmerz", r"bauchweh", r"magenschmerz", r"krämpf", r"blähung",
    r"benommen", r"verwirrt", r"nebel", r"kater\b", r"wie erschlagen", r"allergi",
    r"dünne(re)? haut", r"haut .{0,20}dünn", r"nieren?werte", r"leberwerte", r"\bklo\b",
    r"pinkel", r"wasserlassen",
    # Added after Bonus A: phrasings the LLM caught but the keywords missed (see README).
    r"(komisch|seltsam|merkwürdig)\w* (nach)?geschmack", r"metall", r"wüste", r"pünktchen",
    r"rote .{0,15}(flecken|punkte|pünktchen)", r"dünner", r"haut .{0,60}dünn",
    # English
    r"nause", r"queasy", r"dizz", r"vomit", r"threw up", r"throw up", r"headache", r"migraine",
    r"\brash", r"hives", r"redness", r"red (spots|patches|skin)", r"swell", r"swollen", r"blister",
    r"burn(ed|t|s|ing)? (on|my) skin", r"\bsting", r"tingl", r"dry mouth", r"racing heart",
    r"heart (was )?racing", r"palpitation", r"constipat", r"diarrh", r"stomach (ache|pain|cramp)",
    r"cramp", r"bloat", r"groggy", r"foggy", r"\bfog\b", r"hangover", r"confus", r"allerg",
    r"thin(ner)? skin", r"kidney", r"\bliver", r"\btoilet", r"\bpee", r"urinat",
    r"metallic", r"weird taste", r"strange taste", r"desert", r"\bsick\b", r"burn.{0,30}skin",
    r"skin .{0,40}thin",
    # Generic mention of a side effect
    r"nebenwirkung", r"side[- ]?effect", r"reaction", r"reaktion",
]
# A generic mention like "no side effects" / "keine Nebenwirkungen" is a negation, not a report.
NEGATION_BEFORE = re.compile(r"\b(no|not|zero|without|never|keine?n?|null|ohne|nie)\b\W+(\w+\W+){0,2}$", re.I)
GENERIC = {r"nebenwirkung", r"side[- ]?effect", r"reaction", r"reaktion"}
_COMPILED = [(p, re.compile(p, re.I)) for p in SYMPTOM_PATTERNS]


def keyword_hits(text):
    """Return the symptom keywords found in the text (generic ones only when not negated)."""
    hits = []
    for pattern, regex in _COMPILED:
        for m in regex.finditer(text or ""):
            if pattern in GENERIC and NEGATION_BEFORE.search(text[:m.start()]):
                continue
            hits.append(m.group(0).lower())
            break
    return hits


class QuotaExhausted(Exception):
    """Daily quota is used up: stop this run, leave the rest pending for the next run."""


def _hash(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _normalize(item):
    """Validate one model result. Enforces topic <-> flag consistency towards flagging."""
    topic, sentiment = item.get("topic"), item.get("sentiment")
    flag, reason = item.get("side_effect_flag"), item.get("reason")
    if topic not in TOPICS or sentiment not in SENTIMENTS or not isinstance(flag, bool):
        raise ValueError("invalid labels")
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError("empty reason")
    if flag or topic == "side_effect":   # either signal is enough: never downgrade a flag
        topic, flag = "side_effect", True
    return {"topic": topic, "sentiment": sentiment, "side_effect_flag": int(flag),
            "reason": reason.strip()}


def _parse_batch(raw, expected_ids):
    """Return (valid results by id, ids that are missing or invalid). Never raises on bad items,
    so one bad answer does not throw away the other good answers in the batch."""
    try:
        data = json.loads(re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.I))
    except (json.JSONDecodeError, AttributeError):
        return {}, list(expected_ids)
    items = data.get("results") if isinstance(data, dict) else data
    if isinstance(data, dict) and items is None and len(expected_ids) == 1:
        items = [{**data, "comment_id": expected_ids[0]}]   # single object for a single comment
    results = {}
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        cid = item.get("comment_id")
        if cid in expected_ids and cid not in results:
            try:
                results[cid] = _normalize(item)
            except ValueError:
                pass
    return results, [cid for cid in expected_ids if cid not in results]


def _client():
    from google import genai
    load_dotenv()
    key = os.getenv("GEMINI_API_KEY")
    if not key:
        raise RuntimeError("GEMINI_API_KEY is missing; add it to .env to classify comments")
    return genai.Client(api_key=key)


class _Caller:
    """Sends requests with a minimum gap (requests-per-minute limit) and a request budget
    (requests-per-day limit). Waits once on a per-minute 429, stops on a per-day 429."""

    def __init__(self, client, model, prompt, interval, budget):
        self.client, self.model, self.prompt = client, model, prompt
        self.interval, self.budget = interval, budget
        self.requests, self._last = 0, None

    def can_call(self):
        return self.budget == 0 or self.requests < self.budget

    def call(self, comments, _retry_429=True):
        if self._last is not None:
            wait = self.interval - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
        self._last = time.monotonic()
        self.requests += 1
        contents = f"{self.prompt}\n\nCOMMENTS JSON:\n{json.dumps(comments, ensure_ascii=False)}"
        try:
            response = self.client.models.generate_content(
                model=self.model, contents=contents,
                config={"response_mime_type": "application/json",
                        "response_json_schema": RESPONSE_SCHEMA, "temperature": 0},
            )
        except Exception as exc:
            if getattr(exc, "code", None) == 429:
                if "PerDay" in str(exc):
                    raise QuotaExhausted(str(exc)) from exc
                if _retry_429 and self.can_call():
                    logger.warning("rate limit hit (per minute); waiting 60s and retrying once")
                    time.sleep(60)
                    return self.call(comments, _retry_429=False)
            raise
        return response.text or ""


def classify_pending(conn, prompt_path=PROMPT_PATH, model=MODEL, client=None, batch_size=None):
    """Classify comments whose text or prompt differs from the stored analysis."""
    load_dotenv()
    prompt = Path(prompt_path).read_text(encoding="utf-8")
    prompt_hash = _hash(prompt)
    batch_size = batch_size or int(os.getenv("CLASSIFY_BATCH_SIZE", "10"))
    budget = int(os.getenv("CLASSIFY_MAX_REQUESTS", "450"))
    interval = float(os.getenv("CLASSIFY_REQUEST_INTERVAL_SECONDS", "5"))
    if batch_size < 1 or budget < 0 or interval < 0:
        raise ValueError("check CLASSIFY_BATCH_SIZE (>=1), CLASSIFY_MAX_REQUESTS (>=0), "
                         "CLASSIFY_REQUEST_INTERVAL_SECONDS (>=0)")
    logger.info("classification settings: %d comments/request; max %s requests/run; %.1fs between requests",
                batch_size, budget or "unlimited", interval)

    stored = {cid: (h, ph, by) for cid, h, ph, by in conn.execute(
        "SELECT comment_id, analysed_hash, prompt_hash, decided_by FROM comment_analysis")}
    pending, total = [], 0
    for comment_id, comment_text in conn.execute("SELECT comment_id, comment_text FROM comments ORDER BY comment_id"):
        total += 1
        text = comment_text or ""
        text_hash = _hash(text)
        s = stored.get(comment_id)
        if s is None or s[:2] != (text_hash, prompt_hash) or s[2] == "llm_failed":
            pending.append((comment_id, text, text_hash))
    stats = {"classified": 0, "keyword_override": 0, "failed": 0, "no_text": 0,
             "unchanged": total - len(pending), "deferred": 0, "api_requests": 0}
    if not pending:
        logger.info("classification: all comments unchanged; no LLM calls")
        return stats

    to_send = []
    for comment_id, text, text_hash in pending:
        if text.strip():
            to_send.append((comment_id, text, text_hash))
        else:
            _save_analysis(conn, comment_id, text, text_hash, prompt_hash, model,
                           {"topic": "other", "sentiment": "neutral", "side_effect_flag": 0,
                            "reason": "No comment text was provided."}, "no_text", None)
            stats["no_text"] += 1

    caller = _Caller(client or _client(), model, prompt, interval, budget)
    done = 0
    try:
        for start in range(0, len(to_send), batch_size):
            if not caller.can_call():
                break
            batch = to_send[start:start + batch_size]
            by_id = {cid: (text, h) for cid, text, h in batch}
            results, raws, missing = {}, [], list(by_id)
            for attempt in (1, 2):            # first try + one retry for what is missing
                if not missing or not caller.can_call():
                    break
                try:
                    raw = caller.call([{"comment_id": cid, "text": by_id[cid][0]} for cid in missing])
                except QuotaExhausted:
                    raise
                except Exception as exc:
                    logger.warning("request failed (attempt %d): %s", attempt, exc)
                    raw = f"ERROR: {exc}"
                raws.append(raw)
                got, missing = _parse_batch(raw, missing)
                results.update(got)
            raw_log = "\n---\n".join(raws)
            for cid, (text, text_hash) in by_id.items():
                if cid in results:
                    result, status = results[cid], "llm"
                    hits = keyword_hits(text)
                    if hits and not result["side_effect_flag"]:
                        result = {**result, "topic": "side_effect", "side_effect_flag": 1,
                                  "reason": f"Keyword override ({', '.join(hits[:3])}); LLM said: {result['reason']}"}
                        status = "keyword_override"
                        stats["keyword_override"] += 1
                    else:
                        stats["classified"] += 1
                else:
                    result, status = {"topic": "side_effect", "sentiment": "neutral", "side_effect_flag": 1,
                                      "reason": "Automatic classification failed; human review is required."}, "llm_failed"
                    stats["failed"] += 1
                _save_analysis(conn, cid, text, text_hash, prompt_hash, model, result, status, raw_log)
            done = start + len(batch)
            logger.info("classified %d/%d comments; %d API requests so far", done, len(to_send), caller.requests)
    except QuotaExhausted:
        logger.error("daily Gemini quota exhausted; stopping. Remaining comments stay pending for the next run.")

    stats["deferred"] = len(to_send) - done
    stats["api_requests"] = caller.requests
    if stats["deferred"]:
        logger.warning("%d comments not yet classified (request budget or quota); re-run to continue",
                       stats["deferred"])
    return stats


def _save_analysis(conn, comment_id, text, text_hash, prompt_hash, model, result, status, raw):
    conn.execute(
        "INSERT INTO comment_analysis (comment_id, topic, sentiment, side_effect_flag, reason, "
        "analysed_text, decided_by, analysed_hash, prompt_hash, model, raw_response, analysed_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(comment_id) DO UPDATE SET topic=excluded.topic, sentiment=excluded.sentiment, "
        "side_effect_flag=excluded.side_effect_flag, reason=excluded.reason, "
        "analysed_text=excluded.analysed_text, decided_by=excluded.decided_by, "
        "analysed_hash=excluded.analysed_hash, prompt_hash=excluded.prompt_hash, model=excluded.model, "
        "raw_response=excluded.raw_response, analysed_at=excluded.analysed_at",
        (comment_id, result["topic"], result["sentiment"], result["side_effect_flag"], result["reason"],
         text, status, text_hash, prompt_hash, model, raw,
         datetime.now(timezone.utc).isoformat()),
    )
    conn.commit()
