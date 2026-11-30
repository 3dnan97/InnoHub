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


def _stored(db_path):
    """{folder: (fingerprint, status, processed_at)} from the deliveries table (empty if there is none yet)."""
    if not Path(db_path).exists():
        return {}
    conn = sqlite3.connect(db_path)
    try:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'deliveries'").fetchone():
            return {}
        return {r[0]: r[1:] for r in conn.execute(
            "SELECT folder, fingerprint, status, processed_at FROM deliveries")}
    finally:
        conn.close()


def _short_time(iso):
    return iso[:16].replace("T", " ") + " UTC"


def plan(db_path, data_dir, settle_seconds=10, retry_seconds=3600, now=None):
    """Decide for every delivery folder what to do now: [(folder, action, reason)].

    action is "run" (process it now), "skip" (nothing to do) or "wait" (look again later).
    A delivery is identified by its files, not only its name: a renamed or copied folder whose
    files are identical to a delivery that was already processed is skipped.
    """
    now = now or datetime.now(timezone.utc).timestamp()
    stored = _stored(db_path)
    done_by_fp = {}                                  # fingerprint -> folder name of a finished run
    for folder_key, (fp, status, _) in stored.items():
        if status == "done":
            done_by_fp.setdefault(fp, Path(folder_key).name)

    decisions = []
    for folder in find_folders(data_dir):
        if seconds_since_last_change(folder, now) < settle_seconds:
            decisions.append((folder, "wait", "files are still being written"))
            continue
        fp = fingerprint(folder)
        own = stored.get(key(folder))
        if own and own[0] == fp and own[1] == "done":
            decisions.append((folder, "skip", f"already processed (done, {_short_time(own[2])})"))
        elif fp in done_by_fp:
            decisions.append((folder, "skip", f"same files as {done_by_fp[fp]}, already processed"))
        elif own is None:
            decisions.append((folder, "run", "new delivery"))
        elif own[0] != fp:
            decisions.append((folder, "run", "files changed since last run"))
        else:                                        # same files, last run incomplete or failed
            retry_at = datetime.fromisoformat(own[2]).timestamp() + retry_seconds
            if now >= retry_at:
                decisions.append((folder, "run", f"retry, last run was {own[1]}"))
            else:
                at = datetime.fromtimestamp(retry_at, timezone.utc).isoformat()
                decisions.append((folder, "wait", f"last run was {own[1]}, next retry at {_short_time(at)}"))
    return decisions


def due(db_path, data_dir, settle_seconds=10, retry_seconds=3600, now=None):
    """Only the folders to process now: [(folder, reason)]."""
    return [(folder, reason) for folder, action, reason
            in plan(db_path, data_dir, settle_seconds, retry_seconds, now) if action == "run"]
