"""Keeps the evidence library fresh without anyone having to do anything.

One daemon thread starts with the app. At startup and then once an hour it checks whether the last
successful refresh is more than a week old and, if so, runs one with its own database session.
Requests never wait for it, and nothing it does can take the app down: with no network the run is
recorded as failed and tried again some hours later.

Set EVIDENCE_REFRESH=off to switch it off (the tests do); `python scripts/refresh_evidence.py`
runs a refresh by hand or from a system scheduler.
"""

import logging
import os
import threading
from collections.abc import Callable
from datetime import datetime, timedelta

from sqlalchemy import func
from sqlalchemy.orm import Session

import database
import evidence_store
from models import RefreshRun, utcnow

logger = logging.getLogger(__name__)

SWITCH = "EVIDENCE_REFRESH"
OFF_VALUES = ("off", "0", "false", "no")
REFRESH_EVERY = timedelta(days=7)
# After any attempt, successful or not, and also when another process started one that has not finished.
RETRY_AFTER = timedelta(hours=6)
CHECK_EVERY_SECONDS = 60 * 60

OFF, ALREADY_RUNNING, NOT_DUE, REFRESHED, UNREACHABLE, ERROR = (
    "off", "already_running", "not_due", "refreshed", "unreachable", "error",
)

_one_at_a_time = threading.Lock()


def is_enabled() -> bool:
    return os.getenv(SWITCH, "on").strip().lower() not in OFF_VALUES


def is_due(db: Session, now: datetime) -> bool:
    succeeded = RefreshRun.status.in_(evidence_store.SUCCESSFUL_RUNS)
    last_success = db.query(func.max(RefreshRun.finished_at)).filter(succeeded).scalar()
    if last_success and now - last_success < REFRESH_EVERY:
        return False
    last_attempt = db.query(func.max(RefreshRun.started_at)).scalar()
    return not (last_attempt and now - last_attempt < RETRY_AFTER)


def run_if_due(
    *,
    session_factory: Callable[[], Session] | None = None,
    refresh: Callable[[Session], RefreshRun] = evidence_store.refresh_library,
    now: Callable[[], datetime] = utcnow,
) -> str:
    """Refresh the library if a week has passed. Safe to call from anywhere, any number of times:
    it never raises, and a second call while one is running returns at once."""
    if not is_enabled():
        return OFF
    if not _one_at_a_time.acquire(blocking=False):
        return ALREADY_RUNNING
    try:
        with (session_factory or database.SessionLocal)() as db:
            if not is_due(db, now()):
                return NOT_DUE
            run = refresh(db)
            status, topics, retracted = run.status, dict(run.topics), run.retracted
        if status == evidence_store.RUN_FAILED:
            logger.info("Evidence refresh could not reach PubMed; it will be tried again later")
            return UNREACHABLE
        added = sum(counts[evidence_store.ACCEPTED] for counts in topics.values())
        logger.info("Evidence library refreshed: %d papers added, %d marked retracted", added, retracted)
        return REFRESHED
    except Exception:
        # A background job has nobody to report to; the log is the only place this can go.
        logger.exception("Evidence refresh failed")
        return ERROR
    finally:
        _one_at_a_time.release()


def _loop(stop: threading.Event) -> None:
    while not stop.is_set():
        run_if_due()
        stop.wait(CHECK_EVERY_SECONDS)


def start() -> threading.Event:
    """Start the background check and return at once. Set the returned event to stop it."""
    stop = threading.Event()
    if not is_enabled():
        logger.info("Evidence refresh is switched off (%s)", SWITCH)
        stop.set()
        return stop
    threading.Thread(target=_loop, args=(stop,), name="evidence-refresh", daemon=True).start()
    return stop
