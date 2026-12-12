"""Keeps the evidence library fresh without anyone having to do anything.

One daemon thread starts with the app. At startup and then once an hour it asks for a refresh,
which runs (with its own database session) only when one is due and no other is live: a run holds
a lock that every process sees (evidence_store._only_one_refresh), so a second worker or the script
cannot start one alongside it. Requests never wait for it, and nothing it does can take the app down.

A refresh is due a week after the last run in which everything worked. After any other attempt
(no network, one topic failing or cut short by the result cap) it is tried again some hours later.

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
from models import RefreshRun

logger = logging.getLogger(__name__)

SWITCH = "EVIDENCE_REFRESH"
OFF_VALUES = ("off", "0", "false", "no")
REFRESH_EVERY = timedelta(days=7)
# After any attempt that did not fully succeed.
RETRY_AFTER = timedelta(hours=6)
CHECK_EVERY_SECONDS = 60 * 60

OFF, REFRESHED, INCOMPLETE, FAILED, ERROR = "off", "refreshed", "incomplete", "failed", "error"
ALREADY_RUNNING, NOT_DUE = evidence_store.IN_PROGRESS, evidence_store.NOT_DUE
_OUTCOME = {
    evidence_store.RUN_OK: REFRESHED, evidence_store.RUN_PARTIAL: INCOMPLETE, evidence_store.RUN_FAILED: FAILED,
}


def is_enabled() -> bool:
    return os.getenv(SWITCH, "on").strip().lower() not in OFF_VALUES


def _is_within(moment: datetime | None, period: timedelta, now: datetime) -> bool:
    # A moment in the future means the clock was set back; waiting for it to catch up could take
    # for ever, so it counts as "not recent".
    return moment is not None and timedelta(0) <= now - moment < period


def is_due(db: Session, now: datetime) -> bool:
    last_complete = (
        db.query(func.max(RefreshRun.finished_at)).filter(RefreshRun.status == evidence_store.RUN_OK).scalar()
    )
    last_attempt = db.query(func.max(RefreshRun.started_at)).scalar()
    return not _is_within(last_complete, REFRESH_EVERY, now) and not _is_within(last_attempt, RETRY_AFTER, now)


def run_if_due(
    *,
    session_factory: Callable[[], Session] | None = None,
    refresh: Callable[..., RefreshRun] = evidence_store.refresh_library,
) -> str:
    """Refresh the library if one is due. Safe to call from anywhere, any number of times:
    it never raises, and a call while a refresh is live anywhere returns at once."""
    if not is_enabled():
        return OFF
    try:
        with (session_factory or database.SessionLocal)() as db:
            run = refresh(db, is_due=is_due)
            status, errors, capped = run.status, list(run.errors), list(run.capped)
            added = sum(counts[evidence_store.ACCEPTED] for counts in run.topics.values())
            retracted = run.retracted
    except evidence_store.RefreshSkipped as skipped:
        return skipped.reason
    except Exception:
        # A background job has nobody to report to; the log is the only place this can go.
        logger.exception("Evidence refresh failed")
        return ERROR
    if capped:
        logger.warning("Evidence searches stopped at the result cap, some papers were left out: %s", capped)
    if status == evidence_store.RUN_OK:
        logger.info("Evidence library refreshed: %d papers added, %d marked retracted", added, retracted)
    else:
        # A topic that keeps failing has to be visible to whoever runs the app.
        logger.warning("Evidence refresh %s; it will be tried again later. Errors: %s", status, errors)
    return _OUTCOME[status]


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
