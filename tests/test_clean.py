"""Run with:  python -m pytest tests     or just:  python tests/test_clean.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pipeline.clean import (clean_ingredient, clean_text, fix_mojibake, normalize_id,
                            normalize_platform, parse_count, parse_date, parse_money,
                            parse_timestamp)


def test_ingredient():
    assert clean_ingredient("Diphenhydramine HCl 50 mg") == "diphenhydramine"
    assert clean_ingredient("Calcium Carbonate 680mg") == "calcium carbonate"
    assert clean_ingredient("hydrocortisone 1%") == "hydrocortisone"


def test_counts():
    assert parse_count("9196") == 9196
    assert parse_count("86.073") == 86073            # German thousands separator
    assert parse_count("86,073") == 86073            # English thousands separator
    assert parse_count("1.234.567") == 1234567
    assert parse_count("1,234,567") == 1234567
    assert parse_count("86 073") == 86073
    assert parse_count("86'073") == 86073
    assert parse_count("") is None and parse_count("n/a") is None
    # never guessed: decimals, abbreviations, negatives, mixed separators
    assert parse_count("1.2K") is None
    assert parse_count("2010.5") is None
    assert parse_count("12,5") is None
    assert parse_count("-5") is None
    assert parse_count("1.234,567") is None


def test_money():
    assert parse_money("25000") == 25000
    assert parse_money("25.000") == 25000            # dot = thousands separator
    assert parse_money("1.250.000") == 1250000
    assert parse_money("12.500,50") == 12500.5       # German decimal comma
    assert parse_money("12500,50") == 12500.5
    assert parse_money("12500.50") == 12500.5
    assert parse_money("") is None
    assert parse_money("12,500") is None             # ambiguous: not guessed
    assert parse_money("€ 25.000") is None
    assert parse_money("abc") is None


def test_timestamps():
    assert parse_timestamp("2026-05-25 20:33:00") == "2026-05-25 20:33:00"
    assert parse_timestamp("2025-10-20 17:03") == "2025-10-20 17:03:00"
    assert parse_timestamp("2026-01-04T18:49:00Z") == "2026-01-04 18:49:00"
    assert parse_timestamp("11.08.2026 17:52") == "2026-08-11 17:52:00"     # DD.MM
    assert parse_timestamp("12/31/2025 02:16 PM") == "2025-12-31 14:16:00"  # MM/DD
    assert parse_timestamp("01/08/2026 06:44 PM") == "2026-01-08 18:44:00"
    assert parse_timestamp("1772068860") == "2026-02-26 01:21:00"           # Unix epoch, UTC
    assert parse_timestamp("not a date") is None


def test_dates():
    assert parse_date("01.12.2025") == "2025-12-01"
    assert parse_date("2025-12-01") == "2025-12-01"


def test_platform_and_ids():
    assert [normalize_platform(x) for x in ("FB", "Insta", "IG", "YT", "tiktok", "youtube")] == \
           ["Facebook", "Instagram", "Instagram", "YouTube", "TikTok", "YouTube"]
    assert normalize_id("P1", "P", 2) == "P01"
    assert normalize_id(" po12 ", "PO", 4) == "PO0012"
    assert normalize_id("PO9682", "PO", 4) == "PO9682"


def test_text():
    assert fix_mojibake("fÃ¼r Babys") == "für Babys"
    assert clean_text("  Super &lt;3 &amp; gut  ") == "Super <3 & gut"
    assert clean_text("NULL") is None
    assert clean_text("n/a") is None
    assert clean_text("   ") is None
    assert clean_text("Sodbrennen weg 🙏") == "Sodbrennen weg 🙏"       # real text untouched


if __name__ == "__main__":
    for name, func in list(globals().items()):
        if name.startswith("test_"):
            func()
            print("ok", name)