"""Bonus B: which delivery folders the watcher picks up (no pipeline run, no API calls)."""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pipeline import deliveries  # noqa: E402


def _delivery(data, name, text="comment_id\nCM1\n", age=60):
    folder = data / name
    folder.mkdir(parents=True, exist_ok=True)
    f = folder / "comments.csv"
    f.write_text(text)
    old = time.time() - age
    os.utime(f, (old, old))                       # pretend copying finished `age` seconds ago
    return folder


def _due(data, db, **kw):
    return [(f.name, reason) for f, reason in deliveries.due(db, data, **kw)]


def test_new_folders_in_natural_order_and_non_deliveries_ignored(tmp_path):
    data, db = tmp_path / "data", tmp_path / "t.db"
    _delivery(data, "delivery_10"); _delivery(data, "delivery_2")
    (data / "notes").mkdir()                      # no CSV -> not a delivery
    (data / "labelled_sample.csv").write_text("x")
    assert _due(data, db) == [("delivery_2", "new delivery"), ("delivery_10", "new delivery")]


def test_done_folder_is_skipped_until_its_files_change(tmp_path):
    data, db = tmp_path / "data", tmp_path / "t.db"
    folder = _delivery(data, "delivery_1")
    deliveries.record(db, folder, deliveries.fingerprint(folder), "done", {"x": 1})
    assert _due(data, db) == []
    _delivery(data, "delivery_1", text="comment_id\nCM1\nCM2\n")      # corrected export
    assert _due(data, db) == [("delivery_1", "files changed since last run")]


def test_incomplete_run_is_retried_only_after_the_retry_interval(tmp_path):
    data, db = tmp_path / "data", tmp_path / "t.db"
    folder = _delivery(data, "delivery_1")
    deliveries.record(db, folder, deliveries.fingerprint(folder), "incomplete", {})
    assert _due(data, db, retry_seconds=3600) == []
    later = time.time() + 3601
    assert [(f.name, r) for f, r in deliveries.due(db, data, retry_seconds=3600, now=later)] == \
        [("delivery_1", "retry, last run was incomplete")]


def test_folder_still_being_copied_is_not_read(tmp_path):
    data, db = tmp_path / "data", tmp_path / "t.db"
    _delivery(data, "delivery_3", age=0)
    assert _due(data, db, settle_seconds=10) == []


def test_status_from_classification_stats():
    assert deliveries.status_from({"classification": {"deferred": 0, "failed": 0}}) == "done"
    assert deliveries.status_from({"classification": {"deferred": 5, "failed": 0}}) == "incomplete"
    assert deliveries.status_from({"classification": {"deferred": 0, "failed": 2}}) == "incomplete"


def test_renamed_folder_with_same_files_is_skipped(tmp_path):
    data, db = tmp_path / "data", tmp_path / "t.db"
    folder = _delivery(data, "delivery_2")
    deliveries.record(db, folder, deliveries.fingerprint(folder), "done", {})
    folder.rename(data / "d")                                         # renamed: same files, new name
    plan = [(f.name, a, r) for f, a, r in deliveries.plan(db, data)]
    assert plan == [("d", "skip", "same files as delivery_2, already processed")]
    _delivery(data, "d", text="comment_id\nCM9\n")                    # now different files -> runs
    assert _due(data, db) == [("d", "new delivery")]


def test_plan_explains_skips_and_waits(tmp_path):
    data, db = tmp_path / "data", tmp_path / "t.db"
    done = _delivery(data, "delivery_1")
    deliveries.record(db, done, deliveries.fingerprint(done), "done", {})
    _delivery(data, "delivery_2", age=0)
    actions = {f.name: (a, r) for f, a, r in deliveries.plan(db, data, settle_seconds=10)}
    assert actions["delivery_1"][0] == "skip" and actions["delivery_1"][1].startswith("already processed")
    assert actions["delivery_2"] == ("wait", "files are still being written")
