"""Bonus A: compare the pipeline's LLM labels with the team's labelled sample.

    python evaluate.py                       # labels stored in campaigns.db (no API calls)
    python evaluate.py --live                # classify the sample now with the current prompt
    python evaluate.py --db other.db --sample path/to/labelled_sample.csv

Default: reads the labels already in the database, so it makes no API calls (run the pipeline first).
--live: sends only the sample comments to the LLM (2 requests at batch size 10) and writes nothing
to the database. Use it to test a prompt change before re-classifying everything.
"""
import argparse
import csv
import os
import sqlite3

from dotenv import load_dotenv

from pipeline import classify
from pipeline.classify import keyword_hits

FIELDS = ("topic", "sentiment", "side_effect_flag")


def load_sample(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return {r["comment_id"].strip(): {"text": (r.get("comment_text") or "").strip(),
                                          "topic": r["topic"].strip(), "sentiment": r["sentiment"].strip(),
                                          "side_effect_flag": r["side_effect_flag"].strip().lower() == "true"}
                for r in csv.DictReader(f)}


def evaluate(conn, sample):
    rows, missing = [], []
    for cid, truth in sample.items():
        got = conn.execute(
            "SELECT c.comment_text, a.topic, a.sentiment, a.side_effect_flag, a.decided_by, a.reason "
            "FROM comments c LEFT JOIN comment_analysis a USING (comment_id) WHERE c.comment_id = ?",
            (cid,)).fetchone()
        if got is None or got[1] is None:
            missing.append(cid)
            continue
        db_text, topic, sentiment, flag, decided_by, reason = got
        pred = {"topic": topic, "sentiment": sentiment, "side_effect_flag": bool(flag)}
        rows.append({"comment_id": cid, "text": truth["text"] or db_text, "db_text": db_text,
                     "truth": truth, "pred": pred, "decided_by": decided_by, "reason": reason})
    return rows, missing


def relabel_live(rows):
    """Replace the stored labels with fresh LLM labels from the current prompt (same rules as the pipeline)."""
    load_dotenv()
    batch_size = int(os.getenv("CLASSIFY_BATCH_SIZE", "10"))
    interval = float(os.getenv("CLASSIFY_REQUEST_INTERVAL_SECONDS", "5"))
    prompt = classify.PROMPT_PATH.read_text(encoding="utf-8")
    caller = classify._Caller(classify._client(), classify.MODEL, prompt, interval, budget=0)
    for start in range(0, len(rows), batch_size):
        batch = rows[start:start + batch_size]
        missing = [r["comment_id"] for r in batch]
        texts = {r["comment_id"]: r["db_text"] for r in batch}
        results = {}
        for _ in (1, 2):                   # first try + one retry, like the pipeline
            if not missing:
                break
            raw = caller.call([{"comment_id": cid, "text": texts[cid]} for cid in missing])
            got, missing = classify._parse_batch(raw, missing)
            results.update(got)
        for r in batch:
            res = results.get(r["comment_id"])
            if res is None:
                r["pred"], r["decided_by"], r["reason"] = (
                    {"topic": "side_effect", "sentiment": "neutral", "side_effect_flag": True},
                    "llm_failed", "Automatic classification failed.")
                continue
            r["decided_by"], r["reason"] = "llm", res["reason"]
            if not res["side_effect_flag"] and keyword_hits(r["db_text"] or ""):
                res = {**res, "topic": "side_effect", "side_effect_flag": 1}
                r["decided_by"] = "keyword_override"
            r["pred"] = {"topic": res["topic"], "sentiment": res["sentiment"],
                         "side_effect_flag": bool(res["side_effect_flag"])}
    print(f"Live run with the current prompt: {caller.requests} API request(s), nothing written to the database.\n")


def report(rows, missing):
    n = len(rows)
    print(f"Compared {n} labelled comments"
          + (f" ({len(missing)} not classified yet: {', '.join(missing)})" if missing else ""))
    if not n:
        return
    for field in FIELDS:
        agree = sum(r["truth"][field] == r["pred"][field] for r in rows)
        print(f"  {field:<17} {agree}/{n} agree ({100 * agree / n:.0f}%)")

    # The one error that matters: a side effect the team flagged and the pipeline did not.
    missed = [r for r in rows if r["truth"]["side_effect_flag"] and not r["pred"]["side_effect_flag"]]
    false_alarms = [r for r in rows if not r["truth"]["side_effect_flag"] and r["pred"]["side_effect_flag"]]
    positives = sum(r["truth"]["side_effect_flag"] for r in rows)
    print(f"\n  side effects found: {positives - len(missed)}/{positives}   missed: {len(missed)}   "
          f"false alarms: {len(false_alarms)}")

    print("\nDisagreements:")
    any_diff = False
    for r in rows:
        diffs = [f"{f}: team={r['truth'][f]} pipeline={r['pred'][f]}" for f in FIELDS if r["truth"][f] != r["pred"][f]]
        if diffs:
            any_diff = True
            print(f"  {r['comment_id']} [{r['decided_by']}] {r['text']!r}")
            for d in diffs:
                print(f"      {d}")
            print(f"      pipeline reason: {r['reason']}")
    if not any_diff:
        print("  none")

    # The sample's text can differ from the delivery (the pipeline classified the cleaned delivery text).
    differ = [r for r in rows if r["truth"]["text"] and r["truth"]["text"] != r["db_text"]]
    if differ:
        print("\nSample text differs from the delivery text (pipeline classified the delivery text):")
        for r in differ:
            print(f"  {r['comment_id']}: sample={r['truth']['text']!r}  delivery={r['db_text']!r}")


def keyword_crosscheck(conn):
    """Whole dataset: how often did the keyword safety net disagree with the LLM?"""
    rows = conn.execute("SELECT c.comment_text, a.side_effect_flag, a.decided_by FROM comments c "
                        "JOIN comment_analysis a USING (comment_id) WHERE a.decided_by != 'no_text'").fetchall()
    hits = [r for r in rows if keyword_hits(r[0] or "")]
    llm_agreed = sum(1 for r in hits if r[2] == "llm" and r[1])
    overridden = sum(1 for r in hits if r[2] == "keyword_override")
    llm_only = sum(1 for r in rows if r[1] and r[2] == "llm" and not keyword_hits(r[0] or ""))
    print(f"\nKeyword cross-check on all {len(rows)} analysed comments:")
    print(f"  comments with a symptom keyword:              {len(hits)}")
    print(f"    LLM flagged them as well:                   {llm_agreed}")
    print(f"    LLM said no, keyword override flagged them: {overridden}")
    print(f"  flagged by the LLM without any keyword:       {llm_only}  (what keywords alone would miss)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", default="campaigns.db")
    parser.add_argument("--sample", default="data/labelled_sample.csv")
    parser.add_argument("--live", action="store_true",
                        help="classify the sample now with the current prompt (API calls, no DB writes)")
    args = parser.parse_args()
    conn = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    rows, missing = evaluate(conn, load_sample(args.sample))
    if args.live:
        relabel_live(rows)
    report(rows, missing)
    if not args.live:
        keyword_crosscheck(conn)
    conn.close()
