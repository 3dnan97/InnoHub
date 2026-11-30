"""Bonus B: run the pipeline automatically when a new delivery folder appears in data/.

    python watch.py                 # keep running, check data/ every 30 seconds (stop with Ctrl+C)
    python watch.py --once          # check once and exit (for cron / a scheduled task)

A folder is processed when it is new, when its files changed since the last run, or (at most once
per hour) when the last run did not finish, e.g. because the daily LLM quota ran out. A folder whose
files are identical to a delivery that was already processed is skipped, even under another name.
It waits until the files have not changed for a few seconds, so a folder that is still being copied
is not read. What was processed is stored in the `deliveries` table, so restarting is safe.

The terminal only shows a message when something changes for a folder, plus a short
"still alive" line every few minutes.
"""
import argparse
import logging
import time

import main
from pipeline import deliveries

log = logging.getLogger("watcher")
JUST_RAN = ("ran", "")


class Watcher:
    def __init__(self, data_dir, db_path, settle_seconds, retry_seconds):
        self.data_dir, self.db_path = data_dir, db_path
        self.settle, self.retry = settle_seconds, retry_seconds
        self.folders = []
        self.last_state = {}     # folder name -> (action, reason) last shown, so nothing repeats

    def check(self):
        """Look at data/ once, process what is due. Returns how many deliveries were run."""
        decisions = deliveries.plan(self.db_path, self.data_dir, self.settle, self.retry)
        seen, ran = set(), 0
        for folder, action, reason in decisions:
            name = folder.name
            seen.add(name)
            if action == "run":
                log.info("watcher: %s: %s -> processing", name, reason)
                ok = self._run(folder)
                ran += 1
                # After a successful run its "finished" line is enough; after a failure, show the
                # retry time on the next check.
                self.last_state[name] = JUST_RAN if ok else None
            elif self.last_state.get(name) == JUST_RAN and action == "skip":
                self.last_state[name] = (action, reason)          # already said "finished"
            elif self.last_state.get(name) != (action, reason):
                log.info("watcher: %s: %s%s", name, reason, " -> skipped" if "same files" in reason else
                         " -> waiting" if action == "wait" else "")
                self.last_state[name] = (action, reason)
        for name in set(self.last_state) - seen:
            log.info("watcher: %s: removed from %s (its data stays in the database)", name, self.data_dir)
            del self.last_state[name]
        self.folders = decisions
        return ran

    def _run(self, folder):
        try:
            stats = main.run_delivery(str(folder), self.db_path)
        except Exception as exc:
            # run_delivery recorded it as 'failed'; the full traceback follows this line.
            log.error("watcher: %s: FAILED: %s: %s -> will retry after %d min or when its files change",
                      folder.name, type(exc).__name__, exc, self.retry // 60, exc_info=True)
            return False
        comments = stats.get("comments") or {}
        classification = stats.get("classification") or {}
        log.info("watcher: %s: finished, %s (comments inserted %d, updated %d; LLM requests %d)",
                 folder.name, deliveries.status_from(stats), comments.get("inserted", 0),
                 comments.get("updated", 0), classification.get("api_requests", 0))
        return True

    def alive_message(self, interval):
        waiting = sum(1 for _, action, _ in self.folders if action != "skip")
        log.info("watcher: still alive, %d delivery folder(s), %s. Next check in %ds",
                 len(self.folders), f"{waiting} not finished" if waiting else "all processed", interval)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run the pipeline for new or changed delivery folders.")
    parser.add_argument("--data", default="data", help="folder that contains the delivery folders")
    parser.add_argument("--db", default="campaigns.db", help="SQLite database file")
    parser.add_argument("--interval", type=int, default=30, help="seconds between checks")
    parser.add_argument("--alive", type=int, default=300, help="seconds between 'still alive' messages")
    parser.add_argument("--settle", type=int, default=10,
                        help="only read a folder whose files have not changed for this many seconds")
    parser.add_argument("--retry", type=int, default=3600,
                        help="seconds before an incomplete or failed delivery is tried again")
    parser.add_argument("--once", action="store_true", help="check once and exit")
    args = parser.parse_args()
    main.setup_logging()
    watcher = Watcher(args.data, args.db, args.settle, args.retry)

    if args.once:
        watcher.check()
    else:
        log.info("watcher: started. Watching %s/ every %ds (alive message every %d min, Ctrl+C to stop)",
                 args.data, args.interval, args.alive // 60)
        last_alive = time.monotonic()
        try:
            while True:
                try:
                    watcher.check()
                except Exception:
                    # e.g. the database is locked by a manual run: keep watching, try again next time.
                    log.error("watcher: check failed -> trying again in %ds", args.interval, exc_info=True)
                if time.monotonic() - last_alive >= args.alive:
                    watcher.alive_message(args.interval)
                    last_alive = time.monotonic()
                time.sleep(args.interval)
        except KeyboardInterrupt:
            log.info("watcher: stopped")
