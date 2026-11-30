"""Which delivery folders were processed, and when (used by main.py and the watcher, Bonus B).

Every pipeline run records its folder in the `deliveries` table with a fingerprint of the files.
The watcher uses it to decide what still needs to run:
  - a folder that was never processed            -> run
  - a folder whose files changed since the run   -> run again (e.g. a corrected export)
  - a run that did not finish (quota, error)     -> retry, but at most once per retry interval
  - everything else                              -> skip
"""
import hashlib
import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from pipeline import load

DELIVERY_FILES = ("products.csv", "campaigns.csv", "posts.csv", "comments.csv")


def key(folder):
    """One stable name per folder, however it was typed ("data/delivery_1", "./data/delivery_1/")."""
    return Path(folder).resolve().as_posix()


def find_folders(data_dir):
    """Sub-folders that contain at least one delivery CSV, in natural order (delivery_2 before delivery_10)."""
    def natural(p):
        return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", p.name)]
    return sorted((p for p in Path(data_dir).iterdir()
                   if p.is_dir() and any((p / f).exists() for f in DELIVERY_FILES)), key=natural)


def _files(folder):
    return [Path(folder) / f for f in DELIVERY_FILES if (Path(folder) / f).exists()]


def fingerprint(folder):
    """Hash of the delivery files' names and contents. Changes when any file changes."""
    h = hashlib.sha256()
    for path in _files(folder):
        h.update(path.name.encode())
        h.update(hashlib.sha256(path.read_bytes()).digest())
    return h.hexdigest()


def seconds_since_last_change(folder, now=None):
    """How long ago a delivery file was last written. Used to wait until copying has finished."""
    now = now or datetime.now(timezone.utc).timestamp()
    mtimes = [p.stat().st_mtime for p in _files(folder)]
    return now - max(mtimes) if mtimes else 0


def status_from(stats):
    """'done' if every comment was classified, 'incomplete' if some were deferred or failed."""
    c = stats.get("classification") or {}
    return "incomplete" if c.get("deferred") or c.get("failed") else "done"


def record(db_path, folder, fp, status, summary):
    conn = load.connect(db_path)
    try:
        load.init_db(conn)
        conn.execute(
            "INSERT INTO deliveries (folder, fingerprint, status, processed_at, summary) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(folder) DO UPDATE SET fingerprint=excluded.fingerprint, status=excluded.status, "
            "processed_at=excluded.processed_at, summary=excluded.summary",
            (key(folder), fp, status, datetime.now(timezone.utc).isoformat(timespec="seconds"),
             summary if isinstance(summary, str) else json.dumps(summary, default=str)))
        conn.commit()
    finally:
        conn.close()


def due(db_path, data_dir, settle_seconds=10, retry_seconds=3600, now=None):
    """Return [(folder, reason)] for every delivery folder that should be processed now."""
    now = now or datetime.now(timezone.utc).timestamp()
    stored = {}
    if Path(db_path).exists():
        conn = sqlite3.connect(db_path)
        try:
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'deliveries'").fetchone():
                stored = {r[0]: r[1:] for r in conn.execute(
                    "SELECT folder, fingerprint, status, processed_at FROM deliveries")}
        finally:
            conn.close()

    result = []
    for folder in find_folders(data_dir):
        if seconds_since_last_change(folder, now) < settle_seconds:
            continue                                  # still being copied; check again next time
        previous = stored.get(key(folder))
        if previous is None:
            result.append((folder, "new delivery"))
            continue
        fp, status, processed_at = previous
        if fp != fingerprint(folder):
            result.append((folder, "files changed since last run"))
        elif status != "done":
            age = now - datetime.fromisoformat(processed_at).timestamp()
            if age >= retry_seconds:
                result.append((folder, f"retry: last run was {status}"))
    return result
