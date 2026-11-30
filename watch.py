"""Bonus B: run the pipeline automatically when a new delivery folder appears in data/.

    python watch.py                 # keep running, check data/ every 30 seconds (stop with Ctrl+C)
    python watch.py --once          # check once and exit (for cron / a scheduled task)

A folder is processed when it is new, when its files changed since the last run, or (at most once
per hour) when the last run did not finish, e.g. because the daily LLM quota ran out. It waits until
the files have not changed for a few seconds, so a folder that is still being copied is not read.
What was processed is stored in the `deliveries` table, so restarting the watcher is safe.
"""
import argparse
import logging
import time

import main
from pipeline import deliveries


def check(data_dir, db_path, settle_seconds, retry_seconds):
    """Process every delivery that is due. Returns how many were run."""
    todo = deliveries.due(db_path, data_dir, settle_seconds, retry_seconds)
    for folder, reason in todo:
        logging.info("watcher: processing %s (%s)", folder, reason)
        try:
            main.run_delivery(str(folder), db_path)
        except Exception:
            # Recorded as 'failed' by run_delivery; retried after retry_seconds or when files change.
            logging.exception("watcher: delivery %s failed", folder)
    return len(todo)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run the pipeline for new or changed delivery folders.")
    parser.add_argument("--data", default="data", help="folder that contains the delivery folders")
    parser.add_argument("--db", default="campaigns.db", help="SQLite database file")
    parser.add_argument("--interval", type=int, default=30, help="seconds between checks")
    parser.add_argument("--settle", type=int, default=10,
                        help="only read a folder whose files have not changed for this many seconds")
    parser.add_argument("--retry", type=int, default=3600,
                        help="seconds before an incomplete or failed delivery is tried again")
    parser.add_argument("--once", action="store_true", help="check once and exit")
    args = parser.parse_args()
    main.setup_logging()

    if args.once:
        check(args.data, args.db, args.settle, args.retry)
    else:
        logging.info("watcher: watching %s every %ds (Ctrl+C to stop)", args.data, args.interval)
        try:
            while True:
                check(args.data, args.db, args.settle, args.retry)
                time.sleep(args.interval)
        except KeyboardInterrupt:
            logging.info("watcher: stopped")
