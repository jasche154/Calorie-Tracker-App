"""Refresh the evidence library now: search every topic, screen and store new papers, and re-check
stored ones for retractions. The app does this by itself about once a week; this is for running it
by hand or from a system scheduler (cron, Task Scheduler).

Run from backend/:  venv/Scripts/python scripts/refresh_evidence.py
Needs network access. Exits 1 when no topic could be searched.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import database
import evidence_store
import migrate


def main() -> int:
    migrate.upgrade(database.engine)
    with database.SessionLocal() as db:
        run = evidence_store.refresh_library(db)
        for topic, counts in run.topics.items():
            print(f"{topic}: {counts['found']} found, {counts['accepted']} accepted, {counts['rejected']} turned away")
        for error in run.errors:
            print(f"FAILED {error}")
        print(f"{run.status}: {run.rechecked} stored papers re-checked, {run.retracted} marked retracted")
        return 1 if run.status == evidence_store.RUN_FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
