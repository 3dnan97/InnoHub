"""Run one delivery:  python main.py data/delivery_1   [--db campaigns.db]

Everything the pipeline reports (what it changed, warnings, the final summary) is shown on
screen AND appended to logs/pipeline.log, with a timestamp and the delivery name.
"""
import argparse
import logging
from pathlib import Path

import pandas as pd

from pipeline import clean, load, openfda, classify, export, deliveries

TABLES = ("products", "campaigns", "posts", "comments")
LOG_DIR = Path("logs")


def setup_logging():
    """Console shows the plain messages; the log file adds timestamps."""
    LOG_DIR.mkdir(exist_ok=True)
    console = logging.StreamHandler()
    console.setFormatter(logging.Formatter("%(levelname)-7s %(message)s"))
    logfile = logging.FileHandler(LOG_DIR / "pipeline.log", encoding="utf-8")
    logfile.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[console, logfile])
    # The Gemini library and its HTTP client log two lines per request; keep only their warnings/errors.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("google_genai").setLevel(logging.WARNING)


def read_delivery(folder):
    """Read whichever of the four CSVs exist (delivery_2 has no products.csv).
    Everything is read as text so that cleaning decides how to interpret it."""
    raw = {}
    for table in TABLES:
        path = Path(folder) / f"{table}.csv"
        if path.exists():
            raw[table] = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
            logging.info("read %s: %d rows", path.name, len(raw[table]))
        else:
            logging.info("%s not in this delivery, skipped", path.name)
    return raw


def run_delivery(folder, db_path="campaigns.db"):
    logging.info("===== run started: delivery %s -> database %s =====", folder, db_path)
    fp = deliveries.fingerprint(folder)      # of the files as they are read now
    try:
        raw = read_delivery(folder)
        cleaned = clean.clean_all(raw)
        conn = load.connect(db_path)
        try:
            load.init_db(conn)
            stats = load.load_all(conn, cleaned)
            stats["openfda_reactions"] = openfda.enrich_ingredients(conn)
            stats["classification"] = classify.classify_pending(conn)
            stats["export"] = str(export.export_classified_comments(conn))
        finally:
            conn.close()
    except Exception as exc:
        deliveries.record(db_path, folder, fp, "failed", f"{type(exc).__name__}: {exc}")
        raise
    status = deliveries.status_from(stats)
    deliveries.record(db_path, folder, fp, status, stats)
    if status != "done":
        logging.warning("delivery %s is incomplete (not every comment was classified); run it again later", folder)
    log_summary(stats)
    logging.info("===== run finished =====")
    return stats


def log_summary(stats):
    logging.info("Summary")
    for name, s in stats.items():
        if hasattr(s, "items") and {"inserted", "updated", "unchanged", "stale", "rejected"}.issubset(s):
            logging.info("  %-10s inserted %5d | updated %4d | unchanged %5d | stale %3d | "
                         "rejected %3d", name, s["inserted"], s["updated"], s["unchanged"],
                         s["stale"], s["rejected"])
        else:
            logging.info("  %-10s %s", name, s)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Clean, load, enrich, classify and export one delivery folder.")
    parser.add_argument("folder", help="folder with the delivery CSV files")
    parser.add_argument("--db", default="campaigns.db", help="SQLite database file")
    args = parser.parse_args()
    setup_logging()
    run_delivery(args.folder, args.db)
