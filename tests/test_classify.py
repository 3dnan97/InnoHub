"""Offline tests for the classifier safety logic (no API calls)."""
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pipeline import classify  # noqa: E402
from pipeline.classify import _parse_batch, keyword_hits  # noqa: E402


def test_keywords_catch_german_and_english_symptoms():
    assert keyword_hits("Mir war danach etwas übel, war aber wohl die Pizza")
    assert keyword_hits("It gave me really dry mouth and I felt dizzy")
    assert keyword_hits("haven't been to the toilet properly in 3 days lol")


def test_keywords_cover_phrasings_found_in_bonus_a():
    # The LLM caught these, the first keyword list did not (found by evaluate.py).
    for text in ["Weird metallic taste for hours after Gastrelle",
                 "Stundenlang komischer Metallgeschmack nach Gastrelle",
                 "mein Mund ist jetzt jeden Morgen wie eine Wüste",
                 "meine Tochter hat so kleine rote Pünktchen um den Mund bekommen",
                 "Felt a bit sick afterwards but probably the pizza",
                 "dermolyx burned like crazy on my skin",
                 "die Haut wo ich sie 6 Wochen benutzt habe sieht jetzt dünner aus"]:
        assert keyword_hits(text), text
    assert keyword_hits("Guter Geschmack, wirkt schnell") == []


def test_keywords_ignore_negations_and_returning_symptom():
    assert keyword_hits("Null Nebenwirkungen, morgens auch nicht müde") == []
    assert keyword_hits("no side effects at all") == []
    assert keyword_hits("Hilft 20 Minuten, dann brennt es wieder") == []
    assert keyword_hits("interesting video, fast delivery") == []


def test_parse_keeps_good_items_and_reports_missing():
    raw = json.dumps({"results": [
        {"comment_id": "A", "topic": "effect", "sentiment": "positive", "side_effect_flag": False, "reason": "ok"},
        {"comment_id": "B", "topic": "bogus", "sentiment": "positive", "side_effect_flag": False, "reason": "x"},
    ]})
    results, missing = _parse_batch(raw, ["A", "B", "C"])
    assert set(results) == {"A"} and missing == ["B", "C"]


def test_inconsistent_flag_is_resolved_towards_flagging():
    raw = json.dumps({"results": [
        {"comment_id": "A", "topic": "effect", "sentiment": "positive", "side_effect_flag": True, "reason": "r"},
        {"comment_id": "B", "topic": "side_effect", "sentiment": "neutral", "side_effect_flag": False, "reason": "r"},
    ]})
    results, _ = _parse_batch(raw, ["A", "B"])
    assert all(r["topic"] == "side_effect" and r["side_effect_flag"] == 1 for r in results.values())


def test_invalid_json_marks_everything_missing():
    assert _parse_batch("not json", ["A"]) == ({}, ["A"])


class FakeClient:
    """Answers 'effect / no flag' for every comment; can drop some IDs to test the retry."""

    def __init__(self, drop_first=()):
        self.calls, self.drop_first = 0, set(drop_first)
        self.models = self

    def generate_content(self, model, contents, config):
        self.calls += 1
        comments = json.loads(contents.split("COMMENTS JSON:\n", 1)[1])
        out = [{"comment_id": c["comment_id"], "topic": "effect", "sentiment": "positive",
                "side_effect_flag": False, "reason": "Says it works."}
               for c in comments if not (self.calls == 1 and c["comment_id"] in self.drop_first)]
        return type("R", (), {"text": json.dumps({"results": out})})()


def _db(texts):
    conn = sqlite3.connect(":memory:")
    conn.executescript((Path(__file__).resolve().parent.parent / "schema.sql").read_text())
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.executemany("INSERT INTO comments (comment_id, comment_text) VALUES (?, ?)", texts.items())
    return conn


def _run(conn, client, monkeypatch, tmp_path):
    monkeypatch.setenv("CLASSIFY_REQUEST_INTERVAL_SECONDS", "0")
    prompt = tmp_path / "p.md"
    prompt.write_text("test prompt")
    return classify.classify_pending(conn, prompt_path=prompt, client=client, batch_size=10)


def test_pipeline_override_retry_and_rerun(monkeypatch, tmp_path):
    conn = _db({"C1": "works great", "C2": "works, but I felt dizzy after", "C3": "love it", "C4": "  "})
    client = FakeClient(drop_first={"C3"})
    stats = _run(conn, client, monkeypatch, tmp_path)
    rows = dict(conn.execute("SELECT comment_id, decided_by FROM comment_analysis").fetchall())
    assert rows == {"C1": "llm", "C2": "keyword_override", "C3": "llm", "C4": "no_text"}
    assert client.calls == 2                     # one batch + one retry for the dropped ID
    assert stats["keyword_override"] == 1
    flag = conn.execute("SELECT side_effect_flag FROM comment_analysis WHERE comment_id='C2'").fetchone()[0]
    assert flag == 1
    # Second run: nothing changed -> no API calls.
    again = _run(conn, FakeClient(), monkeypatch, tmp_path)
    assert again["api_requests"] == 0 and again["unchanged"] == 4
