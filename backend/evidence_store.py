"""The evidence library in the database: screened papers and the record of every refresh.

"Screened" means evidence.screen(): a rule check of a paper's type and status. Nothing here reads
or judges findings, and nothing here changes a number the app gives people (that gate is in
guideline_audit.py). Only metadata and links are stored, never abstract text.
"""

import sqlite3
import threading
from collections.abc import Callable, Iterable, Iterator
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from sqlalchemy import func, true, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import evidence
import migrate
from models import Paper, PaperTopic, RefreshRun, utcnow

# NLM can add the publication type days after a record appears, so a weekly run looks back 30 days.
# After a longer gap the window grows to reach the last complete run, or those papers are lost for good.
MIN_SEARCH_DAYS = 30
SEARCH_MARGIN_DAYS = MIN_SEARCH_DAYS - 7
MAX_SEARCH_DAYS = 365
RECHECK_BATCH_SIZE = 200
# Oldest-checked first, so a large library is re-checked over several runs instead of one endless one.
RECHECK_LIMIT_PER_RUN = 1000
MISSING_RUNS_BEFORE_GONE = 3
# SQLite does not enforce column lengths, and these strings come from outside.
MAX_TITLE_LENGTH = 1000
MAX_JOURNAL_LENGTH = 300
MAX_DOI_LENGTH = 200
MAX_PUBLICATION_TYPES = 20
MAX_PUBLICATION_TYPE_LENGTH = 100
MAX_ERROR_LENGTH = 300

ACCEPTED, REJECTED, RETRACTED, GONE = "accepted", "rejected", "retracted", "gone"
REASON_GONE = "no_longer_in_pubmed"
RUN_RUNNING, RUN_OK, RUN_PARTIAL, RUN_FAILED = "running", "ok", "partial", "failed"
IN_PROGRESS, NOT_DUE = "already_running", "not_due"
DIED = "refresh: the process stopped before the run finished"
_WITHDRAWN_REASONS = frozenset({evidence.REASON_RETRACTED, evidence.REASON_CONCERN})

Search = Callable[..., list[dict]]
Fetch = Callable[[Iterable[str]], list[dict]]
IsDue = Callable[[Session, datetime], bool]


class RefreshSkipped(Exception):
    """No run was started: `reason` is IN_PROGRESS (another one is live) or NOT_DUE."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass
class _Tally:
    """What a run has done so far. It goes into the run's row however the run ends."""

    topics: dict[str, dict] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    capped: list[str] = field(default_factory=list)
    rechecked: int = 0
    retracted: int = 0
    not_found: int = 0


def _describe(exc: Exception) -> str:
    text = str(exc) if isinstance(exc, evidence.EvidenceSourceError) else f"{type(exc).__name__}: {exc}"
    return text[:MAX_ERROR_LENGTH]


def _clip(value: object, length: int) -> str | None:
    return str(value)[:length] if value else None


def _published(record: dict) -> date | None:
    try:
        return date.fromisoformat(record.get("published") or "")
    except ValueError:
        return None


def _status(screening: dict, previous: str | None) -> str:
    if screening["accepted"]:
        return ACCEPTED
    was_in_library = previous in (ACCEPTED, RETRACTED, GONE)
    return RETRACTED if was_in_library and _WITHDRAWN_REASONS & set(screening["reasons"]) else REJECTED


def _update(paper: Paper, record: dict, now: datetime) -> bool:
    """Bring a stored paper in line with what NCBI says about it now, and screen it again.
    True when that took an accepted paper out as retracted or flagged."""
    previous = paper.status
    screening = evidence.screen(record)
    types = [str(t)[:MAX_PUBLICATION_TYPE_LENGTH] for t in record.get("publication_types") or []]
    paper.title = _clip(record.get("title"), MAX_TITLE_LENGTH) or ""
    paper.journal = _clip(record.get("journal"), MAX_JOURNAL_LENGTH)
    paper.year = record.get("year")
    paper.published = _published(record)
    paper.publication_types = types[:MAX_PUBLICATION_TYPES]
    paper.doi = _clip(record.get("doi"), MAX_DOI_LENGTH)
    # Built from the checked PMID, not taken from the record: this is a link people will click.
    paper.url = evidence.PUBMED_URL.format(pmid=paper.pmid)
    paper.status = _status(screening, previous)
    paper.tier = screening["tier"]
    paper.reasons = list(screening["reasons"])
    paper.last_checked_at = now
    paper.missing_runs = 0
    return previous == ACCEPTED and paper.status == RETRACTED


def _store_found(db: Session, topic: str, records: list[dict], now: datetime) -> tuple[dict, int]:
    """Store what one topic search found. Returns the topic's counts (`accepted` and `rejected`
    count papers new to the library) and how many accepted papers turned out to be retracted."""
    pmids = [str(record.get("pmid")) for record in records]
    malformed = [pmid for pmid in pmids if not evidence.is_pmid(pmid)]
    if malformed:
        raise evidence.EvidenceSourceError(f"records with malformed PMIDs: {malformed[:3]}")
    counts = {"found": len(records), ACCEPTED: 0, REJECTED: 0}
    retracted = 0
    known = {p.pmid: p for p in db.query(Paper).filter(Paper.pmid.in_(pmids))}
    for pmid, record in zip(pmids, records, strict=True):
        paper = known.get(pmid)
        is_new = paper is None
        if is_new:
            paper = Paper(pmid=pmid, first_seen_at=now)
            known[pmid] = paper
        if _update(paper, record, now):
            retracted += 1
        if topic not in paper.topics:
            paper.topic_links.append(PaperTopic(topic=topic))
        if is_new:
            db.add(paper)
            counts[paper.status] += 1
    return counts, retracted


def _store_topic(db: Session, topic: str, records: list[dict], now: datetime) -> tuple[dict, int]:
    try:
        stored = _store_found(db, topic, records, now)
        db.commit()
    except IntegrityError:
        # Another writer stored one of these papers between our lookup and our insert.
        # Looking again finds its row, and the paper is updated instead of inserted.
        db.rollback()
        stored = _store_found(db, topic, records, now)
        db.commit()
    return stored


# How many finished runs to look through for the last one that searched every topic.
RUNS_LOOKED_BACK = 50


def _search_days(db: Session, now: datetime) -> int:
    # A run whose only shortfall was the result cap still searched up to its start. Counting it
    # here keeps a capped topic from widening the window, and so being capped again, run after run.
    searched = (
        db.query(RefreshRun.started_at, RefreshRun.errors)
        .filter(RefreshRun.status.in_((RUN_OK, RUN_PARTIAL)))
        .order_by(RefreshRun.started_at.desc())
        .limit(RUNS_LOOKED_BACK)
    )
    last_complete = next((started_at for started_at, errors in searched if not errors), None)
    if last_complete is None or last_complete > now:
        return MIN_SEARCH_DAYS
    return min(max((now - last_complete).days + SEARCH_MARGIN_DAYS, MIN_SEARCH_DAYS), MAX_SEARCH_DAYS)


def _search_topics(db: Session, search: Search, now: datetime, tally: _Tally) -> None:
    days = _search_days(db, now)
    for topic in evidence.TOPICS:
        try:
            records = search(topic, days=days)
            counts, retracted = _store_topic(db, topic, records, now)
        except Exception as exc:
            # Whatever went wrong (the network, an odd record, the database) is this topic's
            # failure: it is recorded and the other topics carry on.
            db.rollback()
            tally.errors.append(f"{topic}: {_describe(exc)}")
            continue
        tally.topics[topic] = counts
        tally.retracted += retracted
        if getattr(records, "truncated", False):
            tally.capped.append(topic)


def _mark_missing(paper: Paper, now: datetime) -> None:
    paper.missing_runs += 1
    paper.last_checked_at = now
    if paper.missing_runs >= MISSING_RUNS_BEFORE_GONE:
        paper.status, paper.tier, paper.reasons = GONE, None, [REASON_GONE]


def _recheck_accepted(db: Session, fetch: Fetch, now: datetime, tally: _Tally) -> None:
    """Look up accepted papers again: one may have been retracted or flagged since it was stored.

    Papers this run's searches already refreshed are skipped. A paper PubMed says it has no record
    of, several runs in a row, is no longer available and leaves the library. `fetch` leaves a paper
    out only for that reason or lists it as `unanswered` (see evidence.fetch_papers); a lookup that
    merely failed raises, and the batch is an error here, not a count towards "gone".
    """
    stale = (
        db.query(Paper.pmid)
        .filter(Paper.status == ACCEPTED, Paper.last_checked_at < now)
        .order_by(Paper.last_checked_at, Paper.id)
        .limit(RECHECK_LIMIT_PER_RUN)
    )
    pmids = [pmid for (pmid,) in stale]
    for start in range(0, len(pmids), RECHECK_BATCH_SIZE):
        batch = pmids[start : start + RECHECK_BATCH_SIZE]
        try:
            found = fetch(batch)
            unanswered = getattr(found, "unanswered", frozenset())
            records = {record["pmid"]: record for record in found}
            rechecked = retracted = not_found = 0
            for paper in db.query(Paper).filter(Paper.pmid.in_(batch)):
                if paper.pmid in unanswered:
                    # PubMed could not say either way. Stamped, so it goes to the back of the queue
                    # instead of heading every run; not a count towards "gone", and not an error.
                    paper.last_checked_at = now
                    continue
                if paper.pmid not in records:
                    _mark_missing(paper, now)
                    not_found += 1
                    continue
                rechecked += 1
                if _update(paper, records[paper.pmid], now):
                    retracted += 1
            db.commit()
        except Exception as exc:
            db.rollback()
            tally.errors.append(f"recheck: {_describe(exc)}")
            continue
        tally.rechecked += rechecked
        tally.retracted += retracted
        tally.not_found += not_found


_in_this_process = threading.Lock()


def lock_file(db_file: Path) -> Path:
    return db_file.with_name(f"{db_file.stem}.refresh-lock{db_file.suffix}")


@contextmanager
def _only_one_refresh(db: Session) -> Iterator[None]:
    """Held for the whole run, so "is a refresh running?" is a fact, not a guess from timestamps.

    Next to a SQLite database file the lock is an exclusive transaction on a small database of its
    own: every process sees it, and the operating system drops it the moment its holder dies,
    however it dies. A database with no file (the tests' in-memory one) cannot be shared between
    processes, so a lock inside this one is enough.
    shortcut: a server database gets only the in-process lock; give it an advisory lock before running several workers.
    """
    db_file = migrate.database_file(db.get_bind().engine)
    with ExitStack() as held:
        if db_file is None:
            if not _in_this_process.acquire(blocking=False):
                raise RefreshSkipped(IN_PROGRESS)
            held.callback(_in_this_process.release)
        else:
            lock = held.enter_context(closing(sqlite3.connect(lock_file(db_file), timeout=0, isolation_level=None)))
            try:
                lock.execute("BEGIN EXCLUSIVE")
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc):
                    raise
                raise RefreshSkipped(IN_PROGRESS) from None
        yield


def _start_run(db: Session, now: datetime, is_due: IsDue | None) -> int:
    """Record the start of a run and return its id, unless `is_due` is given and says no."""
    # We hold the refresh lock, so a row still "running" was left by a process that died.
    db.execute(
        update(RefreshRun)
        .where(RefreshRun.status == RUN_RUNNING)
        .values(status=RUN_FAILED, finished_at=now, errors=[DIED])
    )
    if is_due is not None and not is_due(db, now):
        db.commit()  # keeps any dead run closed above
        raise RefreshSkipped(NOT_DUE)
    run = RefreshRun(started_at=now, status=RUN_RUNNING, topics={}, errors=[], capped=[])
    db.add(run)
    db.commit()
    return run.id


def _finish(db: Session, run_id: int, tally: _Tally, status: str) -> RefreshRun:
    db.rollback()  # whatever was half done when the run ended is not part of it
    run = db.get(RefreshRun, run_id)
    run.topics, run.errors, run.capped = tally.topics, tally.errors, tally.capped
    run.rechecked, run.retracted, run.not_found = tally.rechecked, tally.retracted, tally.not_found
    run.status, run.finished_at = status, utcnow()
    db.commit()
    return run


def refresh_library(
    db: Session,
    *,
    search: Search = evidence.search_new_papers,
    fetch: Fetch = evidence.fetch_papers,
    is_due: IsDue | None = None,
) -> RefreshRun:
    """Search every topic, screen and store what is new, and re-check what was accepted before.

    Raises RefreshSkipped when another refresh is live, or when `is_due` is given and says no.
    Otherwise the run's row is closed on every way out: a topic that fails is recorded in it and the
    others carry on, a search cut short by the result cap makes the run partial, and anything
    unexpected ends it as failed with the error (Ctrl-C too, which is then raised again). Each topic
    is committed on its own, so the database is never locked while waiting for the network.
    Running it twice in a row adds nothing.
    """
    with _only_one_refresh(db):
        now = utcnow()  # read with the lock held: no run that started before this one is still going
        run_id = _start_run(db, now, is_due)
        tally = _Tally()
        try:
            _search_topics(db, search, now, tally)
            _recheck_accepted(db, fetch, now, tally)
            # A capped search left papers unread: not complete, so it is searched again soon.
            is_complete = not tally.errors and not tally.capped
            status = RUN_FAILED if not tally.topics else RUN_OK if is_complete else RUN_PARTIAL
            return _finish(db, run_id, tally, status)
        except BaseException as exc:
            tally.errors.append(f"refresh: {_describe(exc)}")
            run = _finish(db, run_id, tally, RUN_FAILED)
            if isinstance(exc, Exception):
                return run
            raise


# --- reading the library -------------------------------------------------------------------------


def list_papers(db: Session, *, topic: str | None, limit: int, offset: int) -> tuple[int, list[Paper]]:
    """Accepted papers, newest first, and how many there are in all."""
    query = db.query(Paper).filter(Paper.status == ACCEPTED)
    if topic:
        query = query.join(PaperTopic).filter(PaperTopic.topic == topic)
    newest_first = (Paper.published.desc().nulls_last(), Paper.id.desc())
    return query.count(), query.order_by(*newest_first).offset(offset).limit(limit).all()


def _common_reasons(db: Session, limit: int) -> list[tuple[str, int]]:
    """Why papers were turned away, commonest first, counted in SQL (each paper lists its reasons as JSON)."""
    reason = func.json_each(Paper.reasons).table_valued("value")
    rows = (
        db.query(reason.c.value, func.count())
        .select_from(Paper)
        .join(reason, true())
        .filter(Paper.status != ACCEPTED)
        .group_by(reason.c.value)
        .order_by(func.count().desc(), reason.c.value)
        .limit(limit)
    )
    return [(name, count) for name, count in rows]


def library_status(db: Session, *, max_reasons: int = 5) -> dict:
    """`last_refreshed_at` is the last run in which everything worked. The last attempt that has
    ended is reported next to it, with the topics it could not check or could not read to the end,
    so a topic that keeps failing is visible (and stays visible while a retry is running)."""
    finished = db.query(RefreshRun).filter(RefreshRun.status != RUN_RUNNING)
    last = finished.order_by(RefreshRun.started_at.desc(), RefreshRun.id.desc()).first()
    by_topic = dict(
        db.query(PaperTopic.topic, func.count())
        .join(Paper)
        .filter(Paper.status == ACCEPTED)
        .group_by(PaperTopic.topic)
        .all()
    )
    return {
        "last_refreshed_at": db.query(func.max(RefreshRun.finished_at)).filter(RefreshRun.status == RUN_OK).scalar(),
        "last_attempt_at": last.started_at if last else None,
        "last_attempt_status": last.status if last else None,
        "failing_topics": [t for t in evidence.TOPICS if t not in last.topics] if last else [],
        "capped_topics": list(last.capped) if last else [],
        "accepted": db.query(Paper).filter(Paper.status == ACCEPTED).count(),
        "by_topic": {topic: by_topic.get(topic, 0) for topic in evidence.TOPICS},
        "turned_away": db.query(Paper).filter(Paper.status != ACCEPTED).count(),
        "reasons": _common_reasons(db, max_reasons),
    }
