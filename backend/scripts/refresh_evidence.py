"""Refresh the evidence library: search every topic, screen and store new papers, and re-check
stored ones for retractions. The app does this by itself about once a week; this is for running it
by hand or from a system scheduler (cron, Task Scheduler).

Run from backend/:  venv/Scripts/python scripts/refresh_evidence.py [--force]
Without --force it runs only when a refresh is due (the same rule the app uses). With --force it
runs now. Either way it never runs alongside a refresh that is already going.
Needs network access. Exits 1 when no topic could be searched.
"""

import argparse
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy.exc import OperationalError

import database
import evidence_scheduler
import evidence_store
import migrate

SKIPPED = {
    evidence_store.IN_PROGRESS: "A refresh is already running; nothing was started.",
    evidence_store.NOT_DUE: "No refresh is due yet; use --force to run one now.",
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Refresh the evidence library from PubMed.")
    parser.add_argument("--force", action="store_true", help="run now even if no refresh is due")
    args = parser.parse_args(argv)
    migrate.upgrade(database.engine)
    with database.SessionLocal() as db:
        try:
            run = evidence_store.refresh_library(db, is_due=None if args.force else evidence_scheduler.is_due)
        except evidence_store.RefreshSkipped as skipped:
            print(SKIPPED[skipped.reason])
            return 0
        except (OperationalError, sqlite3.Error) as exc:
            # Typically "database is locked": the app was writing at that moment. sqlite3.Error is
            # what the refresh lock's own file raises (for example a folder that cannot be written to).
            reason = str(getattr(exc, "orig", exc))
            # Only a lock passes by itself; a folder that cannot be written to does not.
            retry = " Try again in a moment." if "locked" in reason else ""
            print(f"The database could not be written to, so nothing was refreshed ({reason}).{retry}")
            return 1
        for topic, counts in run.topics.items():
            capped = " (stopped at the result cap)" if topic in run.capped else ""
            print(f"{topic}: {counts['found']} found, {counts['accepted']} accepted, {counts['rejected']} turned away{capped}")
        for error in run.errors:
            print(f"FAILED {error}")
        print(
            f"{run.status}: {run.rechecked} stored papers re-checked, {run.retracted} marked retracted, "
            f"{run.not_found} not found"
        )
        return 1 if run.status == evidence_store.RUN_FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
