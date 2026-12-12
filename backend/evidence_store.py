"""The evidence library in the database: screened papers, refresh runs, and the guideline audit trail.

"Screened" means evidence.screen(): a rule check of a paper's type and status. Nothing here reads
or judges findings, and nothing here changes a number on its own. Only metadata and links are
stored, never abstract text.
"""

from collections import Counter
from collections.abc import Callable, Iterable
from datetime import date, datetime

from sqlalchemy import func
from sqlalchemy.orm import Session

import evidence
import guidelines
from models import GuidelineChange, Paper, PaperTopic, RefreshRun, utcnow

# NLM can add the publication type days after a record appears, so each weekly run looks back
# further than a week; papers already stored are recognised by PMID.
SEARCH_WINDOW_DAYS = 30
RECHECK_BATCH_SIZE = 200

ACCEPTED, REJECTED, RETRACTED = "accepted", "rejected", "retracted"
RUN_RUNNING, RUN_OK, RUN_PARTIAL, RUN_FAILED = "running", "ok", "partial", "failed"
SUCCESSFUL_RUNS = (RUN_OK, RUN_PARTIAL)
_WITHDRAWN_REASONS = frozenset({evidence.REASON_RETRACTED, evidence.REASON_CONCERN})

Search = Callable[..., list[dict]]
Fetch = Callable[[Iterable[str]], list[dict]]


def _published(record: dict) -> date | None:
    try:
        return date.fromisoformat(record.get("published") or "")
    except ValueError:
        return None


def _status(screening: dict, previous: str | None) -> str:
    if screening["accepted"]:
        return ACCEPTED
    was_in_library = previous in (ACCEPTED, RETRACTED)
    return RETRACTED if was_in_library and _WITHDRAWN_REASONS & set(screening["reasons"]) else REJECTED


def _update(paper: Paper, record: dict, now: datetime) -> None:
    """Bring a stored paper in line with what NCBI says about it now, and screen it again."""
    screening = evidence.screen(record)
    paper.title = record["title"]
    paper.journal = record.get("journal")
    paper.year = record.get("year")
    paper.published = _published(record)
    paper.publication_types = list(record.get("publication_types") or [])
    paper.doi = record.get("doi")
    paper.url = record["url"]
    paper.status = _status(screening, paper.status)
    paper.tier = screening["tier"]
    paper.reasons = list(screening["reasons"])
    paper.last_checked_at = now


def _store_found(db: Session, topic: str, records: list[dict], now: datetime) -> dict:
    """Store what one topic search found. `accepted` and `rejected` count papers new to the library."""
    counts = {"found": len(records), ACCEPTED: 0, REJECTED: 0}
    known = {p.pmid: p for p in db.query(Paper).filter(Paper.pmid.in_([r["pmid"] for r in records]))}
    for record in records:
        paper = known.get(record["pmid"])
        is_new = paper is None
        if is_new:
            paper = Paper(pmid=record["pmid"], first_seen_at=now)
            known[paper.pmid] = paper
        _update(paper, record, now)
        if topic not in paper.topics:
            paper.topic_links.append(PaperTopic(topic=topic))
        if is_new:
            db.add(paper)
            counts[paper.status] += 1
    return counts


def _recheck_accepted(db: Session, fetch: Fetch, now: datetime, errors: list[str]) -> tuple[int, int]:
    """Look up accepted papers again: one may have been retracted or flagged since it was stored.

    Papers this run's searches already refreshed are skipped. Returns (rechecked, newly retracted).
    """
    stale = db.query(Paper.pmid).filter(Paper.status == ACCEPTED, Paper.last_checked_at < now).order_by(Paper.id)
    pmids = [pmid for (pmid,) in stale]
    rechecked = retracted = 0
    for start in range(0, len(pmids), RECHECK_BATCH_SIZE):
        batch = pmids[start : start + RECHECK_BATCH_SIZE]
        try:
            records = fetch(batch)
        except evidence.EvidenceSourceError as exc:
            errors.append(f"recheck: {exc}")
            continue
        papers = {p.pmid: p for p in db.query(Paper).filter(Paper.pmid.in_(batch))}
        # shortcut: a PMID NCBI no longer returns keeps its old status, upgrade if deleted records turn up.
        for record in records:
            paper = papers.get(record["pmid"])
            if paper is None:
                continue
            _update(paper, record, now)
            rechecked += 1
            if paper.status == RETRACTED:
                retracted += 1
        db.commit()
    return rechecked, retracted


def refresh_library(
    db: Session,
    *,
    search: Search = evidence.search_new_papers,
    fetch: Fetch = evidence.fetch_papers,
    days: int = SEARCH_WINDOW_DAYS,
) -> RefreshRun:
    """Search every topic, screen and store what is new, and re-check what was accepted before.

    A topic that cannot be searched is recorded in the run and the others carry on. Each topic is
    committed on its own, so the database is never locked while waiting for the network.
    Running it twice in a row adds nothing.
    """
    run = RefreshRun(started_at=utcnow(), status=RUN_RUNNING, topics={}, errors=[])
    db.add(run)
    db.commit()
    now = run.started_at
    counts: dict[str, dict] = {}
    errors: list[str] = []
    for topic in evidence.TOPICS:
        try:
            records = search(topic, days=days)
        except evidence.EvidenceSourceError as exc:
            errors.append(f"{topic}: {exc}")
            continue
        counts[topic] = _store_found(db, topic, records, now)
        db.commit()
    run.rechecked, run.retracted = _recheck_accepted(db, fetch, now, errors)
    run.topics, run.errors = counts, errors
    run.status = RUN_FAILED if not counts else RUN_PARTIAL if errors else RUN_OK
    run.finished_at = utcnow()
    db.commit()
    return run


# --- reading the library -------------------------------------------------------------------------


def list_papers(db: Session, *, topic: str | None, limit: int, offset: int) -> tuple[int, list[Paper]]:
    """Accepted papers, newest first, and how many there are in all."""
    query = db.query(Paper).filter(Paper.status == ACCEPTED)
    if topic:
        query = query.join(PaperTopic).filter(PaperTopic.topic == topic)
    newest_first = (Paper.published.desc().nulls_last(), Paper.id.desc())
    return query.count(), query.order_by(*newest_first).offset(offset).limit(limit).all()


def library_status(db: Session) -> dict:
    last_success = (
        db.query(func.max(RefreshRun.finished_at)).filter(RefreshRun.status.in_(SUCCESSFUL_RUNS)).scalar()
    )
    by_topic = dict(
        db.query(PaperTopic.topic, func.count())
        .join(Paper)
        .filter(Paper.status == ACCEPTED)
        .group_by(PaperTopic.topic)
        .all()
    )
    turned_away = db.query(Paper.reasons).filter(Paper.status != ACCEPTED).all()
    return {
        "last_refreshed_at": last_success,
        "accepted": db.query(Paper).filter(Paper.status == ACCEPTED).count(),
        "by_topic": {topic: by_topic.get(topic, 0) for topic in evidence.TOPICS},
        "turned_away": len(turned_away),
        "reasons": Counter(reason for (reasons,) in turned_away for reason in reasons).most_common(),
    }


# --- the numbers and their audit trail -----------------------------------------------------------


def current_guidelines(db: Session) -> list[dict]:
    """Every guideline with the value in force: the curated one, or the latest audited change."""
    latest = {change.key: change.new_value for change in db.query(GuidelineChange).order_by(GuidelineChange.id)}
    return [{**g, "value": latest.get(g["key"], g["value"])} for g in guidelines.load_guidelines()]


def apply_guideline_update(
    db: Session, key: str, new_value: float, *, why: str, source_pmids: Iterable[str]
) -> dict:
    """The one place a guideline value changes: through the propose_update gate, with an audit row.

    Nothing calls this yet. Raises KeyError for an unknown key and ValueError when the gate refuses
    the value, no reason is given, or a source is not an accepted paper in the library.
    """
    current = current_guidelines(db)
    guideline = next((g for g in current if g["key"] == key), None)
    if guideline is None:
        raise KeyError(key)
    if guideline["constant"]:
        # shortcut: calculator.py still computes with its own constant, so a change here would make the
        # app show one number and use another; lift this once the calculator reads current_guidelines().
        raise ValueError(f"{key}: still a constant in calculator.py ({guideline['constant']}); change it there")
    if not why.strip():
        raise ValueError(f"{key}: a change needs a reason")
    pmids = list(dict.fromkeys(str(pmid) for pmid in source_pmids))
    accepted = {p for (p,) in db.query(Paper.pmid).filter(Paper.pmid.in_(pmids), Paper.status == ACCEPTED)}
    if not pmids or set(pmids) - accepted:
        raise ValueError(f"{key}: sources must be accepted papers in the library, got {pmids}")
    updated = guidelines.propose_update(guideline, new_value, others=current)
    db.add(
        GuidelineChange(
            key=key, old_value=guideline["value"], new_value=new_value, why=why.strip(), source_pmids=pmids
        )
    )
    db.commit()
    return updated
