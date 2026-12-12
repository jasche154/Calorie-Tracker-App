"""The AI section: off unless the operator switched it on, and then only for adults who opted in.

See ai_access.py for who may use it, ai_coach.py for what is sent and ai_provider.py for the call.
Questions and answers are not stored: every question stands alone.
"""

import logging
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date as Date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, StringConstraints
from sqlalchemy.orm import Session

import ai_access
import ai_coach
import auth
import guideline_audit
import settings
import training_plans
from ai_provider import AIProviderError, get_ai_provider
from database import get_db
from models import User
from routers.checkin import checkin_for
from routers.profile import get_profile, targets_for
from schemas import LogDate

router = APIRouter(prefix="/api/ai", tags=["ai"])
logger = logging.getLogger(__name__)

MIN_QUESTION_CHARS = 3
MAX_QUESTION_CHARS = 500
# About twice the 120 words the coach is asked for; anything longer did not follow its rules.
MAX_ANSWER_CHARS = 1500
NOTICE = "AI-generated, general information, not medical advice"
# Says that it counted: a failed call is charged against the day like any other (see ask_coach).
COACH_UNAVAILABLE = (
    "The coach could not answer just now. It still counted as one of today's questions, "
    "so wait a little while before you try again."
)
LIMIT_REACHED = (
    f"You have asked {ai_access.MAX_QUESTIONS_PER_DAY} questions today, which is the daily limit. "
    "You can ask again tomorrow."
)
DAY_FULL = "The coach has answered as many questions as it can today. You can ask again tomorrow."
BUSY = "Your last question is still being answered. Wait for it, then ask again."
ALL_BUSY = "The coach is busy just now. Try again in a minute."
# Every call holds one of the server's request threads; this keeps the rest of the app answering.
MAX_CALLS_IN_FLIGHT = 8
# People with a question at the provider right now. Each call holds a request thread for up to
# ai_provider.TIMEOUT_SECONDS, so one person gets one at a time.
# shortcut: in memory, so per process; move it to the database if the app ever runs several workers.
_asking: set[int] = set()
_asking_lock = threading.Lock()


@contextmanager
def one_at_a_time(user_id: int, among: set[int] | None = None) -> Iterator[None]:
    """One slot per person and MAX_CALLS_IN_FLIGHT in all, among the questions at the provider
    or, given another set, among whatever else has to be bounded the same way."""
    busy = _asking if among is None else among
    with _asking_lock:
        if user_id in busy:
            raise HTTPException(status_code=429, detail=BUSY)
        if len(busy) >= MAX_CALLS_IN_FLIGHT:
            raise HTTPException(status_code=503, detail=ALL_BUSY)
        busy.add(user_id)
    try:
        yield
    finally:
        with _asking_lock:
            busy.discard(user_id)


def warn_if_half_switched_on() -> None:
    if settings.AI_FEATURES and not settings.ANTHROPIC_API_KEY:
        logger.warning("AI_FEATURES is on but ANTHROPIC_API_KEY is not set, so the AI features stay off.")
    if settings.AI_FEATURES_SETTING not in ("", "on", "off"):
        logger.warning("AI_FEATURES is set to something other than \"on\", so the AI features stay off.")


warn_if_half_switched_on()


# Far above any real disclosure; only there so the field is bounded like every other.
MAX_DISCLOSURE_CHARS = 5000
WORDING_CHANGED = "This text has changed since the page was loaded. Read the new text, then turn the coach on."


class ConsentIn(BaseModel):
    # Opting in is an explicit yes to the disclosure, never a default or an empty request.
    accept: Literal[True]
    # The text the person was shown, sent back so that a yes is only ever recorded for wording they saw.
    disclosure: Annotated[str, StringConstraints(max_length=MAX_DISCLOSURE_CHARS)]


class QuestionIn(BaseModel):
    question: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=MIN_QUESTION_CHARS, max_length=MAX_QUESTION_CHARS)
    ]
    today: LogDate | None = None


@router.get("/status")
def read_status(user: User = Depends(auth.current_user), db: Session = Depends(get_db)) -> dict:
    """Whether the AI features exist for this person and whether they opted in. Always answers,
    so the app can tell without an error; every other AI route is a 404 when they do not exist."""
    return ai_access.status_of(db, user)


@router.put("/consent")
def opt_in(
    body: ConsentIn, user: User = Depends(ai_access.require_available), db: Session = Depends(get_db)
) -> dict:
    if body.disclosure != ai_access.DISCLOSURE:
        raise HTTPException(status_code=409, detail=WORDING_CHANGED)
    ai_access.opt_in(db, user)
    db.commit()
    return ai_access.status_of(db, user)


@router.delete("/consent")
def opt_out(user: User = Depends(auth.current_user), db: Session = Depends(get_db)) -> dict:
    """Always possible, also after the operator switched the features off."""
    ai_access.opt_out(db, user)
    db.commit()
    return ai_access.status_of(db, user)


@router.post("/coach")
def ask_coach(
    body: QuestionIn,
    user: User = Depends(ai_access.require_opted_in),
    db: Session = Depends(get_db),
    provider=Depends(get_ai_provider),
) -> dict:
    profile = get_profile(db, user)
    if profile is None:
        raise HTTPException(status_code=404, detail="No profile yet")
    system = ai_coach.system_prompt(
        profile={"sex": profile.sex, "goal": profile.goal, "pace": profile.pace},
        targets=targets_for(profile, user),
        checkin=checkin_for(db, user, profile, body.today or Date.today()),
        prefs=training_plans.prefs_of(db, user),
        guidelines=guideline_audit.current_guidelines(db),
    )
    if ai_access.day_is_full(db, Date.today()):
        raise HTTPException(status_code=429, detail=DAY_FULL)
    with one_at_a_time(user.id):
        # Counted before the call, and whether or not it succeeds: every call costs the operator money.
        if not ai_access.take_question(db, user, Date.today()):
            raise HTTPException(status_code=429, detail=LIMIT_REACHED)
        try:
            answer = provider(system, body.question).strip()
        except AIProviderError:
            raise HTTPException(status_code=502, detail=COACH_UNAVAILABLE) from None
    if not answer or len(answer) > MAX_ANSWER_CHARS:
        logger.warning("Coach answer discarded: %s", "empty" if not answer else "too long")
        raise HTTPException(status_code=502, detail=COACH_UNAVAILABLE)
    return {"answer": answer, "notice": NOTICE}
