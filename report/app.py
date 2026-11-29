"""Report web page: reads the pipeline database, never calls the LLM.

Run:  python -m report.app            (then open http://127.0.0.1:5000)
      REPORT_DB=other.db python -m report.app
"""
import os
import sqlite3
from pathlib import Path

from flask import Flask, render_template

DEFAULT_DB = Path(__file__).resolve().parent.parent / "campaigns.db"
SENTIMENTS = ("positive", "neutral", "negative")
DECIDED_BY_LABELS = {"llm": "LLM", "keyword_override": "Keyword override",
                     "llm_failed": "Analysis failed", "no_text": "No text"}

app = Flask(__name__)
app.config["DB_PATH"] = os.getenv("REPORT_DB", str(DEFAULT_DB))


def _connect():
    # Read-only: the report can never change pipeline data.
    path = Path(app.config["DB_PATH"]).resolve()
    conn = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _status(conn):
    row = conn.execute(
        "SELECT COUNT(*) AS total, COUNT(a.comment_id) AS analysed, "
        "COALESCE(SUM(a.side_effect_flag), 0) AS flagged, "
        "SUM(c.post_id IS NULL) AS orphans, MAX(a.analysed_at) AS last_analysed "
        "FROM comments c LEFT JOIN comment_analysis a USING (comment_id)").fetchone()
    status = dict(row)
    status["pending"] = status["total"] - status["analysed"]
    return status


def _sentiment_per_campaign(conn):
    """One row per campaign, plus one row for comments whose post is missing (orphans)."""
    rows = conn.execute(
        "SELECT ca.campaign_id, ca.campaign_name, p.product_name, a.sentiment, COUNT(*) AS n "
        "FROM comment_analysis a JOIN comments c USING (comment_id) "
        "LEFT JOIN posts po ON po.post_id = c.post_id "
        "LEFT JOIN campaigns ca ON ca.campaign_id = po.campaign_id "
        "LEFT JOIN products p ON p.product_id = ca.product_id "
        "WHERE a.decided_by != 'no_text' "      # empty comments have no attitude to measure
        "GROUP BY ca.campaign_id, a.sentiment ORDER BY ca.campaign_id IS NULL, ca.campaign_id").fetchall()
    campaigns = {}
    for r in rows:
        key = r["campaign_id"] or "__orphan__"
        c = campaigns.setdefault(key, {
            "campaign_id": r["campaign_id"],
            "campaign_name": r["campaign_name"] or "No campaign: the comment's post does not exist",
            "product_name": r["product_name"] or "unknown",
            "counts": dict.fromkeys(SENTIMENTS, 0), "total": 0})
        c["counts"][r["sentiment"]] += r["n"]
        c["total"] += r["n"]
    for c in campaigns.values():
        c["pct"] = {s: (100 * c["counts"][s] / c["total"]) if c["total"] else 0 for s in SENTIMENTS}
    return list(campaigns.values())


def _side_effects_per_product(conn):
    products = [dict(r) for r in conn.execute(
        "SELECT p.product_id, p.product_name, p.active_ingredient, p.ingredient_name, "
        "COUNT(a.comment_id) AS analysed, COALESCE(SUM(a.side_effect_flag), 0) AS flagged, "
        "COALESCE(SUM(a.decided_by = 'llm' AND a.side_effect_flag), 0) AS by_llm, "
        "COALESCE(SUM(a.decided_by = 'keyword_override'), 0) AS by_keyword, "
        "COALESCE(SUM(a.decided_by = 'llm_failed'), 0) AS by_failure "
        "FROM products p "
        "LEFT JOIN campaigns ca ON ca.product_id = p.product_id "
        "LEFT JOIN posts po ON po.campaign_id = ca.campaign_id "
        "LEFT JOIN comments c ON c.post_id = po.post_id "
        "LEFT JOIN comment_analysis a ON a.comment_id = c.comment_id "
        "GROUP BY p.product_id ORDER BY p.product_id")]
    for p in products:
        p["reactions"] = [dict(r) for r in conn.execute(
            "SELECT reaction_term, report_count, fetched_at FROM openfda_reactions "
            "WHERE ingredient_name = ? ORDER BY report_count DESC LIMIT 10", (p["ingredient_name"],))]
        top = p["reactions"][0]["report_count"] if p["reactions"] else 0
        for r in p["reactions"]:
            r["pct"] = 100 * r["report_count"] / top if top else 0
    orphans = conn.execute(
        "SELECT COUNT(a.comment_id) AS analysed, COALESCE(SUM(a.side_effect_flag), 0) AS flagged "
        "FROM comments c JOIN comment_analysis a USING (comment_id) WHERE c.post_id IS NULL").fetchone()
    return products, dict(orphans)


def _review_list(conn):
    """Every flagged comment with its post, campaign and product (NULL for orphans)."""
    return [dict(r) for r in conn.execute(
        "SELECT c.comment_id, c.comment_text, c.created_at, c.edited_at, c.post_id, c.post_id_raw, "
        "a.reason, a.decided_by, a.sentiment, po.platform, ca.campaign_id, ca.campaign_name, "
        "p.product_name "
        "FROM comment_analysis a JOIN comments c USING (comment_id) "
        "LEFT JOIN posts po ON po.post_id = c.post_id "
        "LEFT JOIN campaigns ca ON ca.campaign_id = po.campaign_id "
        "LEFT JOIN products p ON p.product_id = ca.product_id "
        "WHERE a.side_effect_flag = 1 "
        "ORDER BY a.decided_by = 'llm_failed' DESC, c.post_id IS NULL DESC, c.created_at DESC")]


@app.route("/")
def report():
    conn = _connect()
    try:
        products, orphan_side_effects = _side_effects_per_product(conn)
        return render_template(
            "report.html", status=_status(conn), campaigns=_sentiment_per_campaign(conn),
            products=products, orphan_side_effects=orphan_side_effects,
            review=_review_list(conn), decided_by_labels=DECIDED_BY_LABELS)
    finally:
        conn.close()


if __name__ == "__main__":
    app.run(debug=False)
