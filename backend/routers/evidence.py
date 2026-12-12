"""The evidence library, read-only: the app's numbers with their sources, and the screened papers.

Everything here is metadata and links. "Screened" is a rule check of a paper's type and status;
SCREENING_NOTE is the wording shown to people so nobody mistakes it for fact-checking.
"""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from sqlalchemy.orm import Session

import auth
import evidence
import evidence_store
import guideline_audit
import guidelines
from database import get_db
from models import User
from schemas import EvidenceStatus, GuidelineOut, PaperPage

router = APIRouter(prefix="/api/evidence", tags=["evidence"])

DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 100
MAX_OFFSET = 100_000
MAX_REASONS_SHOWN = 5
SCREENING_NOTE = (
    "Screened means each paper was checked by rule for what kind of paper it is (a guideline, a "
    "meta-analysis or a systematic review, published in a journal, about people) and that it has not "
    "been retracted; it does not mean the app has read the paper or judged whether its findings are right."
)
# NLM asks to be credited where its citations are shown, without implying that it endorses the app.
CREDIT = "Citations from PubMed, U.S. National Library of Medicine"


def _with_source_details(guideline: dict, verified: dict[str, dict]) -> dict:
    sources = [
        {
            **source,
            "journal": verified.get(source["pmid"], {}).get("journal"),
            "url": evidence.PUBMED_URL.format(pmid=source["pmid"]),
        }
        for source in guideline["sources"]
    ]
    return {**guideline, "sources": sources}


@router.get("/guidelines", response_model=list[GuidelineOut])
def list_guidelines(user: User = Depends(auth.current_user), db: Session = Depends(get_db)) -> list[dict]:
    verified = guidelines.load_verified_sources()
    return [_with_source_details(g, verified) for g in guideline_audit.current_guidelines(db)]


@router.get("/guidelines/{key}", response_model=GuidelineOut)
def read_guideline(
    key: str = Path(pattern=r"^[a-z0-9_]{1,80}$"),
    user: User = Depends(auth.current_user),
    db: Session = Depends(get_db),
) -> dict:
    guideline = next((g for g in guideline_audit.current_guidelines(db) if g["key"] == key), None)
    if guideline is None:
        raise HTTPException(status_code=404, detail="No such guideline")
    return _with_source_details(guideline, guidelines.load_verified_sources())


@router.get("/papers", response_model=PaperPage)
def list_papers(
    topic: str | None = Query(default=None, max_length=40),
    limit: int = Query(default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(default=0, ge=0, le=MAX_OFFSET),
    user: User = Depends(auth.current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Accepted papers, newest first. An empty `topic` means every topic."""
    if topic and topic not in evidence.TOPICS:
        raise HTTPException(status_code=422, detail="Unknown topic")
    total, papers = evidence_store.list_papers(db, topic=topic or None, limit=limit, offset=offset)
    return {"total": total, "limit": limit, "offset": offset, "papers": papers}


def _as_utc(moment: datetime | None) -> datetime | None:
    # Stored as naive UTC; say so, or a browser reads it as its own local time.
    return moment.replace(tzinfo=timezone.utc) if moment else None


@router.get("/status", response_model=EvidenceStatus)
def read_status(user: User = Depends(auth.current_user), db: Session = Depends(get_db)) -> dict:
    status = evidence_store.library_status(db, max_reasons=MAX_REASONS_SHOWN)
    return {
        "last_refreshed_at": _as_utc(status["last_refreshed_at"]),
        "last_attempt_at": _as_utc(status["last_attempt_at"]),
        "last_attempt_status": status["last_attempt_status"],
        "failing_topics": status["failing_topics"],
        "capped_topics": status["capped_topics"],
        "papers": status["accepted"],
        "topics": [{"topic": topic, "papers": count} for topic, count in status["by_topic"].items()],
        "turned_away": {
            "total": status["turned_away"],
            "reasons": [{"reason": reason, "papers": count} for reason, count in status["reasons"]],
        },
        "screening": SCREENING_NOTE,
        "credit": CREDIT,
    }
