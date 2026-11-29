"""Normalize delivery data before loading it into the database."""
import html
import logging
import re
from datetime import datetime, timezone

import pandas as pd

logger = logging.getLogger(__name__)

# constants

# Text that means "no value".
PLACEHOLDERS = {"", "null", "n/a"}

PLATFORMS = {
    "facebook": "Facebook", "fb": "Facebook",
    "instagram": "Instagram", "insta": "Instagram", "ig": "Instagram",
    "tiktok": "TikTok",
    "youtube": "YouTube", "yt": "YouTube",
}

# Keep this list narrow; some salt names are valid ingredients.
SALT_WORDS = {"hcl", "hydrochloride"}
# number + unit, e.g. "50 mg", "680mg", "1%"
DOSAGE = re.compile(r"\d+(?:[.,]\d+)?\s*(?:mg|mcg|µg|g|ml|iu|%)(?![a-z])")

DATE_FORMATS = ("%Y-%m-%d", "%d.%m.%Y")

# Source timestamps use both MM/DD and DD.MM date formats.
TIMESTAMP_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%dT%H:%M:%SZ",
    "%d.%m.%Y %H:%M",
    "%d.%m.%Y %H:%M:%S",
    "%m/%d/%Y %I:%M %p",
)
TIMESTAMP_OUT = "%Y-%m-%d %H:%M:%S"

MOJIBAKE_MARKERS = re.compile("[ÃÂâð]")


# helper functions

def _is_missing(value):
    return value is None or str(value).strip().lower() in PLACEHOLDERS


def _strip_or_none(value):
    """Trim; empty or placeholder text becomes None."""
    return None if _is_missing(value) else str(value).strip()


def _number(x):
    return int(x) if float(x).is_integer() else float(x)


# Thousands grouping: 1-3 digits, then groups of exactly three digits, always with the SAME
# separator (dot, comma, space, apostrophe or non-breaking space): 86.073 / 86,073 / 86 073.
THOUSANDS = re.compile(r"\d{1,3}(?P<sep>[.,  ' ])\d{3}(?:(?P=sep)\d{3})*")


def parse_count(value):
    """Counts (impressions, likes) are whole, non-negative numbers, so a separator can only
    be a thousands separator. '86.073' / '86,073' / '86 073' -> 86073, '9196' -> 9196,
    '' -> None. Anything else (decimals, '1.2K', negatives, mixed separators) is not
    guessed: warning + None. Stripping every separator blindly would turn '1.2K' into 12
    and '2010.5' into 20105 without anyone noticing."""
    if _is_missing(value):
        return None
    s = str(value).strip()
    if re.fullmatch(r"\d+", s):
        return int(s)
    if THOUSANDS.fullmatch(s):
        return int(re.sub(r"\D", "", s))
    logger.warning("Could not parse count %r, stored as NULL", value)
    return None


def parse_money(value):
    """Money in euros (budget_eur), German or plain notation. The dot groups thousands
    (exactly three digits after it), the comma is the decimal separator (one or two digits):
    '25000' / '25.000' -> 25000, '12.500,50' / '12500,50' / '12500.50' -> 12500.5.
    Ambiguous or unknown formats (e.g. '12,500', '€ 25.000') are not guessed: warning + None."""
    if _is_missing(value):
        return None
    s = str(value).strip()
    if re.fullmatch(r"\d+", s):
        return int(s)
    if re.fullmatch(r"\d{1,3}(\.\d{3})+", s):                 # 25.000 / 1.250.000
        return int(s.replace(".", ""))
    if re.fullmatch(r"(\d{1,3}(\.\d{3})*|\d+),\d{1,2}", s):   # 12.500,50 / 12500,50
        return _number(s.replace(".", "").replace(",", "."))
    if re.fullmatch(r"\d+\.\d{1,2}", s):                      # 12500.50
        return _number(s)
    logger.warning("Could not parse money amount %r, stored as NULL", value)
    return None


def parse_date(value):
    """'2025-12-01' or '01.12.2025' -> '2025-12-01'."""
    if _is_missing(value):
        return None
    s = str(value).strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d")
        except ValueError:
            pass
    logger.warning("Could not parse date %r, stored as NULL", value)
    return None


def parse_timestamp(value):
    """All known formats -> 'YYYY-MM-DD HH:MM:SS'. No timezone is stored: every source is
    treated as UTC (Z-suffixed values and Unix epochs are UTC, the rest do not say)."""
    if _is_missing(value):
        return None
    s = str(value).strip()
    if re.fullmatch(r"\d{9,11}", s):                     # Unix epoch seconds
        return datetime.fromtimestamp(int(s), tz=timezone.utc).strftime(TIMESTAMP_OUT)
    for fmt in TIMESTAMP_FORMATS:
        try:
            return datetime.strptime(s, fmt).strftime(TIMESTAMP_OUT)
        except ValueError:
            pass
    logger.warning("Could not parse timestamp %r, stored as NULL", value)
    return None


def normalize_platform(value):
    if _is_missing(value):
        return None
    s = str(value).strip()
    if s.lower() in PLATFORMS:
        return PLATFORMS[s.lower()]
    logger.warning("Unknown platform %r, kept as delivered", value)
    return s


def normalize_id(value, prefix, width):
    """Uppercase, trim and zero-pad: 'p1' -> 'P01', 'PO12' -> 'PO0012'."""
    if _is_missing(value):
        return None
    s = str(value).strip().upper()
    m = re.fullmatch(rf"{prefix}\s*0*(\d+)", s)
    if not m:
        logger.warning("ID %r does not match pattern %s<digits>, kept as delivered", value, prefix)
        return s
    return f"{prefix}{int(m.group(1)):0{width}d}"


def clean_ingredient(raw):
    """'Diphenhydramine HCl 50 mg' -> 'diphenhydramine'. For openFDA searches.
    Known limit: combination products ('A 500 mg + B 65 mg') are not split."""
    if _is_missing(raw):
        return None
    s = DOSAGE.sub(" ", str(raw).lower())
    s = re.sub(r"[^\w\s-]", " ", s)
    result = " ".join(w for w in s.split() if w not in SALT_WORDS)
    if not result or re.search(r"\d", result):
        logger.warning("Could not cleanly parse ingredient %r, got %r", raw, result)
        return result or str(raw).strip().lower()
    return result


def fix_mojibake(text):
    """'fÃ¼r' -> 'für'. Only touches text that looks like UTF-8 decoded as latin-1; if the
    repair does not work cleanly the text is left as delivered."""
    if text is None or not MOJIBAKE_MARKERS.search(text):
        return text
    for encoding in ("latin-1", "cp1252"):
        try:
            return text.encode(encoding).decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            continue
    logger.warning("Possible broken encoding that could not be repaired: %r", text)
    return text


def clean_text(value):
    """Full text cleaning used for comments (steps are also applied one by one in
    clean_comments so each step can be counted)."""
    if value is None:
        return None
    return _strip_or_none(html.unescape(fix_mojibake(str(value))))


# table helpers

def _apply(df, col, func, what, table, count_blank=False):
    """Apply func to a column and log how many values changed. A blank value turning
    into NULL is not counted as a change unless count_blank=True (used for the step that
    is about exactly that), otherwise empty edited_at cells would inflate the numbers."""
    before = df[col]
    after = pd.Series([func(v) for v in before], index=df.index, dtype=object)
    changed = sum(
        1 for b, a in zip(before, after)
        if str(b) != str(a) and (count_blank or not (str(b).strip() == "" and a is None))
    )
    if changed:
        logger.info("%s.%s: %s in %d rows", table, col, what, changed)
    df[col] = after


def _drop_exact_duplicates(df, table):
    n = len(df)
    df = df.drop_duplicates()
    if len(df) < n:
        logger.info("%s: dropped %d exact duplicate rows", table, n - len(df))
    return df.copy()


def _resolve_key_duplicates(df, key, table, order_by=None):
    """After cleaning: drop rows that became identical, then make sure each ID occurs
    once. If an ID still occurs with different content, keep the last row (after sorting
    by order_by, e.g. the latest edit) and warn."""
    n = len(df)
    df = df.drop_duplicates()
    if len(df) < n:
        logger.info("%s: dropped %d rows that were identical after cleaning", table, n - len(df))
    dup_ids = df.loc[df[key].duplicated(keep=False), key].nunique()
    if dup_ids:
        if order_by:
            df = df.sort_values(order_by, na_position="first", kind="stable")
        df = df.drop_duplicates(subset=key, keep="last")
        logger.warning("%s: %d IDs occurred with different content; kept the last version%s",
                       table, dup_ids, f" (by {order_by})" if order_by else "")
    return df.reset_index(drop=True)


# per table

def clean_products(df):
    df = _drop_exact_duplicates(df, "products")
    _apply(df, "product_id", lambda v: normalize_id(v, "P", 2), "IDs normalised", "products")
    for col in ("product_name", "category", "form", "active_ingredient"):
        _apply(df, col, _strip_or_none, "trimmed / emptied", "products")
    _apply(df, "launch_date", parse_date, "dates reformatted", "products")
    df["ingredient_name"] = df["active_ingredient"].map(clean_ingredient)
    return _resolve_key_duplicates(df, "product_id", "products")


def clean_campaigns(df):
    df = _drop_exact_duplicates(df, "campaigns")
    _apply(df, "campaign_id", lambda v: normalize_id(v, "C", 2), "IDs normalised", "campaigns")
    _apply(df, "product_id", lambda v: normalize_id(v, "P", 2), "IDs normalised", "campaigns")
    for col in ("campaign_name", "target_age"):
        _apply(df, col, _strip_or_none, "trimmed / emptied", "campaigns")
    for col in ("start_date", "end_date"):
        _apply(df, col, parse_date, "dates reformatted", "campaigns")
    _apply(df, "budget_eur", parse_money, "amounts reformatted", "campaigns")
    for cid, budget in zip(df["campaign_id"], df["budget_eur"]):
        if budget is not None and budget != int(budget):
            logger.warning("campaigns %s has a non-whole budget %s, please check", cid, budget)
    return _resolve_key_duplicates(df, "campaign_id", "campaigns")


def clean_posts(df):
    df = _drop_exact_duplicates(df, "posts")
    _apply(df, "post_id", lambda v: normalize_id(v, "PO", 4), "IDs normalised", "posts")
    _apply(df, "campaign_id", lambda v: normalize_id(v, "C", 2), "IDs normalised", "posts")
    _apply(df, "platform", normalize_platform, "platform names normalised", "posts")
    _apply(df, "published_at", parse_timestamp, "timestamps reformatted", "posts")
    for col in ("impressions", "likes"):
        _apply(df, col, parse_count, "numbers reformatted", "posts")
    missing = int(df["impressions"].isna().sum())
    if missing:
        logger.info("posts: %d posts without impressions (stored as NULL, not guessed)", missing)
    for pid, imp, likes in zip(df["post_id"], df["impressions"], df["likes"]):
        if imp is not None and likes is not None and likes > imp:
            logger.warning("posts %s has more likes (%s) than impressions (%s), please check",
                           pid, likes, imp)
    return _resolve_key_duplicates(df, "post_id", "posts")


def clean_comments(df):
    df = _drop_exact_duplicates(df, "comments")
    _apply(df, "comment_id", lambda v: normalize_id(v, "CM", 6), "IDs normalised", "comments")
    _apply(df, "post_id", lambda v: normalize_id(v, "PO", 4), "IDs normalised", "comments")
    _apply(df, "author_handle", _strip_or_none, "trimmed / emptied", "comments")
    _apply(df, "created_at", parse_timestamp, "timestamps reformatted", "comments")
    _apply(df, "edited_at", parse_timestamp, "timestamps reformatted", "comments")
    _apply(df, "likes", parse_count, "numbers reformatted", "comments")

    # Keep this order so each text-cleaning step is counted separately.
    _apply(df, "comment_text", fix_mojibake, "broken encoding repaired", "comments")
    _apply(df, "comment_text", html.unescape, "HTML entities unescaped (e.g. &lt;3)", "comments")
    _apply(df, "comment_text", lambda v: str(v).strip(), "whitespace trimmed", "comments")
    _apply(df, "comment_text", _strip_or_none, "empty / placeholder text set to NULL",
           "comments", count_blank=True)

    # The same ID can appear in several versions (original + edit): keep the latest edit.
    return _resolve_key_duplicates(df, "comment_id", "comments", order_by="edited_at")


CLEANERS = {
    "products": clean_products,
    "campaigns": clean_campaigns,
    "posts": clean_posts,
    "comments": clean_comments,
}


def clean_all(raw):
    """raw: {table name: DataFrame of strings}. Tables missing from a delivery are skipped."""
    return {name: CLEANERS[name](df.copy()) for name, df in raw.items() if name in CLEANERS}