"""Report page tests on a small in-file database (no pipeline run, no API calls)."""
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from report.app import app  # noqa: E402


def _make_db(path):
    conn = sqlite3.connect(path)
    conn.executescript((ROOT / "schema.sql").read_text())
    conn.executescript("""
        INSERT INTO products VALUES ('P01','Calmeryn Night','Sleep aid','Tablets','Diphenhydramine HCl 50 mg','diphenhydramine','2025-09-01');
        INSERT INTO campaigns VALUES ('C01','P01','Sleep Better',NULL,NULL,1000,NULL);
        INSERT INTO posts VALUES ('PO1','C01','Instagram','2025-10-01',100,5);
        INSERT INTO comments VALUES ('CM1','PO1','PO1','a','2025-10-02',NULL,'sleep great',1);
        INSERT INTO comments VALUES ('CM2','PO1','PO1','b','2025-10-02',NULL,'felt dizzy next day',1);
        INSERT INTO comments VALUES ('CM3',NULL,'PO999','c','2025-10-03',NULL,'mir war übel',1);
        INSERT INTO comments VALUES ('CM4','PO1','PO1','d','2025-10-04',NULL,'not analysed yet',1);
        INSERT INTO openfda_reactions VALUES ('diphenhydramine','SOMNOLENCE',500,'2026-01-01');
    """)
    rows = [("CM1", "effect", "positive", 0, "Sleeps well.", "llm"),
            ("CM2", "side_effect", "negative", 1, "Dizziness the next day.", "llm"),
            ("CM3", "side_effect", "negative", 1, "Nausea.", "keyword_override")]
    conn.executemany("INSERT INTO comment_analysis (comment_id, topic, sentiment, side_effect_flag, reason, "
                     "decided_by, analysed_hash, analysed_at) VALUES (?,?,?,?,?,?,'h','2026-01-01T00:00:00')", rows)
    conn.commit()
    conn.close()


def test_report_shows_required_sections(tmp_path):
    db = tmp_path / "t.db"
    _make_db(db)
    app.config["DB_PATH"] = str(db)
    html = app.test_client().get("/").get_data(as_text=True)
    assert "Sentiment per campaign" in html and "Sleep Better" in html
    assert "SOMNOLENCE".lower().capitalize() in html          # openFDA next to the product
    assert "Needs human review" in html
    assert "felt dizzy next day" in html                       # flagged comment listed
    assert "mir war übel" in html and "post missing" in html   # orphan kept and marked
    assert "sleep great" not in html.split("Needs human review")[1]   # not flagged -> not in list
    assert "1 comments are not analysed yet" in html           # pending is visible, not hidden
