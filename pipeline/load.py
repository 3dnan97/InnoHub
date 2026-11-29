"""Load cleaned delivery tables into the database."""
import logging
import sqlite3
from collections import Counter
from pathlib import Path

import pandas as pd

logger = logging.getLogger(__name__)

SCHEMA_FILE = Path(__file__).resolve().parent.parent / "schema.sql"

COLUMNS = {
    "products": ["product_id", "product_name", "category", "form",
                 "active_ingredient", "ingredient_name", "launch_date"],
    "campaigns": ["campaign_id", "product_id", "campaign_name", "start_date",
                  "end_date", "budget_eur", "target_age"],
    "posts": ["post_id", "campaign_id", "platform", "published_at", "impressions", "likes"],
    "comments": ["comment_id", "post_id", "post_id_raw", "author_handle", "created_at",
                 "edited_at", "comment_text", "likes"],
}
KEYS = {"products": "product_id", "campaigns": "campaign_id",
        "posts": "post_id", "comments": "comment_id"}


def connect(db_path="campaigns.db"):
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON")    # SQLite needs this on every connection
    return conn


def init_db(conn):
    """Create the tables if they do not exist yet."""
    conn.executescript(SCHEMA_FILE.read_text(encoding="utf-8"))
    columns = {row[1] for row in conn.execute("PRAGMA table_info(openfda_reactions)")}
    if "product_id" not in columns:
        return

    conn.execute("BEGIN")
    try:
        conn.execute(
            "ALTER TABLE openfda_reactions RENAME TO openfda_reactions_product_level"
        )
        conn.execute(
            "CREATE TABLE openfda_reactions ("
            "ingredient_name TEXT NOT NULL, "
            "reaction_term TEXT NOT NULL, "
            "report_count INTEGER NOT NULL CHECK (report_count >= 0), "
            "fetched_at TEXT NOT NULL, "
            "PRIMARY KEY (ingredient_name, reaction_term))"
        )
        conn.execute(
            "INSERT INTO openfda_reactions "
            "(ingredient_name, reaction_term, report_count, fetched_at) "
            "SELECT old.ingredient_name, old.reaction_term, old.report_count, old.fetched_at "
            "FROM openfda_reactions_product_level AS old "
            "WHERE old.rowid = ("
            "SELECT candidate.rowid FROM openfda_reactions_product_level AS candidate "
            "WHERE candidate.ingredient_name = old.ingredient_name "
            "AND candidate.reaction_term = old.reaction_term "
            "ORDER BY candidate.fetched_at DESC, candidate.product_id LIMIT 1)"
        )
        conn.execute("DROP TABLE openfda_reactions_product_level")
        conn.commit()
    except Exception:
        conn.rollback()
        raise


# helper functions

def _py(value):
    """Convert pandas/numpy values to SQLite-compatible Python values."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    if hasattr(value, "item"):
        value = value.item()
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def _records(df, columns):
    rows = df.reindex(columns=columns).itertuples(index=False, name=None)
    return [{c: _py(v) for c, v in zip(columns, row)} for row in rows]


def _ids(conn, table):
    key = KEYS[table]
    return {r[0] for r in conn.execute(f"SELECT {key} FROM {table}")}


def upsert(conn, table, df, parent=None, version_col=None):
    """Upsert by key, optionally validating parent IDs and rejecting older versions."""
    cols, key = COLUMNS[table], KEYS[table]
    stats = Counter(inserted=0, updated=0, unchanged=0, rejected=0, stale=0)

    for row in _records(df, cols):
        if row[key] is None:
            logger.warning("%s: row without ID rejected: %s", table, row)
            stats["rejected"] += 1
            continue
        if parent:
            parent_col, valid = parent
            if row[parent_col] not in valid:
                logger.warning("%s %s rejected: %s %r does not exist",
                               table, row[key], parent_col, row[parent_col])
                stats["rejected"] += 1
                continue

        existing = conn.execute(
            f"SELECT {', '.join(cols)} FROM {table} WHERE {key} = ?", (row[key],)
        ).fetchone()

        if existing is None:
            conn.execute(
                f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                [row[c] for c in cols],
            )
            stats["inserted"] += 1
            continue

        old = dict(zip(cols, existing))
        if version_col:
            old_version, new_version = old[version_col], row[version_col]
            if old_version is not None and (new_version is None or new_version < old_version):
                logger.info("%s %s skipped: stored version (%s) is newer than the delivered one",
                            table, row[key], old_version)
                stats["stale"] += 1
                continue

        changed = [c for c in cols if old[c] != row[c]]
        if changed:
            conn.execute(
                f"UPDATE {table} SET {', '.join(c + ' = ?' for c in changed)} WHERE {key} = ?",
                [row[c] for c in changed] + [row[key]],
            )
            stats["updated"] += 1
            logger.info("%s %s updated (%s)", table, row[key], ", ".join(changed))
        else:
            stats["unchanged"] += 1
    return stats


def _load_comments(conn, df):
    """Null missing post foreign keys while preserving original post IDs."""
    known_posts = _ids(conn, "posts")
    df = df.copy()
    raw = list(df["post_id"])
    df["post_id_raw"] = raw
    df["post_id"] = pd.Series([p if p in known_posts else None for p in raw],
                              index=df.index, dtype=object)
    orphans = sum(1 for p in raw if p is not None and p not in known_posts)
    if orphans:
        logger.warning("comments: %d comments reference posts that do not exist; "
                       "kept with post_id NULL (original in post_id_raw)", orphans)
    return upsert(conn, "comments", df, version_col="edited_at")


def relink_orphans(conn):
    """Link comments whose posts arrived in a later delivery."""
    cur = conn.execute(
        "UPDATE comments SET post_id = post_id_raw "
        "WHERE post_id IS NULL AND post_id_raw IN (SELECT post_id FROM posts)"
    )
    if cur.rowcount:
        logger.info("comments: %d orphan comments linked to posts that arrived later", cur.rowcount)
    return cur.rowcount


def load_all(conn, tables):
    """Load provided tables in dependency order in one transaction."""
    stats = {}
    try:
        if "products" in tables:
            stats["products"] = upsert(conn, "products", tables["products"])
        if "campaigns" in tables:
            parent = ("product_id", _ids(conn, "products"))
            stats["campaigns"] = upsert(conn, "campaigns", tables["campaigns"], parent)
        if "posts" in tables:
            parent = ("campaign_id", _ids(conn, "campaigns"))
            stats["posts"] = upsert(conn, "posts", tables["posts"], parent)
        if "comments" in tables:
            stats["comments"] = _load_comments(conn, tables["comments"])
        stats["orphans_relinked"] = relink_orphans(conn)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return stats