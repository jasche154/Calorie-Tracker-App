"""Who may use the AI features: the operator's switch, adults only, and each person's own consent."""

import hashlib
from datetime import date as Date
from datetime import timezone

from fastapi import Depends, HTTPException
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

import auth
import settings
from calculator import ADULT_AGE
from database import get_db
from models import AiSettings, User, utcnow

# Shown word for word before anyone opts in. Change it only together with what ai_coach.py sends.
DISCLOSURE = (
    "Some of what you enter will be sent to Anthropic's Claude to answer your question: your question; "
    "your goal and pace; your daily targets and calorie minimum; this week's summary (days you logged, "
    "average calories and protein, weight trend, workouts done, the app's suggestion and its rough "
    "maintenance estimate); and your training choices. Your targets are worked out from your height, "
    "weight, age, sex and activity level, so they could be used to estimate those. "
    "A photo of a meal or a nutrition label is sent too, when you choose to have one read. "
    "Not your email or date of birth."
)
# Stored with each opt-in: an agreement only counts for the wording the person actually saw.
DISCLOSURE_HASH = hashlib.sha256(DISCLOSURE.encode()).hexdigest()
NOT_AVAILABLE = "Not available"
NOT_OPTED_IN = "Turn on the AI coach on the Account tab first."
# Bounds what one account can cost the operator in a day; a person asking more than this wants a human.
MAX_QUESTIONS_PER_DAY = 20
# A photo is several times the tokens of a typed question, so reading one takes two of the day's questions.
PHOTO_COST = 2


def is_switched_on() -> bool:
    return settings.AI_FEATURES and bool(settings.ANTHROPIC_API_KEY)


def is_available_to(user: User) -> bool:
    # Under 18, nothing a person enters may go to a third party, so for them the features do not exist.
    return is_switched_on() and auth.age_of(user) >= ADULT_AGE


def settings_of(db: Session, user: User) -> AiSettings | None:
    return db.query(AiSettings).filter_by(user_id=user.id).first()


def has_opted_in(db: Session, user: User) -> bool:
    row = settings_of(db, user)
    return row is not None and row.consented_at is not None and row.disclosure_hash == DISCLOSURE_HASH


def still_opted_in(db: Session, user: User) -> bool:
    """Asked again right before something is sent after a wait (a photo arriving): the person may have
    opted out, or the operator switched AI off, in the meantime. Reads the columns, not the row the
    session already holds, so it sees what is in the database now."""
    agreed_to = (
        db.query(AiSettings.disclosure_hash)
        .filter(AiSettings.user_id == user.id, AiSettings.consented_at.is_not(None))
        .scalar()
    )
    return is_available_to(user) and agreed_to == DISCLOSURE_HASH


def status_of(db: Session, user: User) -> dict:
    available = is_available_to(user)
    return {
        "available": available,
        "opted_in": available and has_opted_in(db, user),
        "disclosure": DISCLOSURE if available else None,
    }


def require_available(user: User = Depends(auth.current_user)) -> User:
    """The signed-in person, when the AI features exist for them; otherwise a plain 404."""
    if not is_available_to(user):
        raise HTTPException(status_code=404, detail=NOT_AVAILABLE)
    return user


def require_opted_in(user: User = Depends(require_available), db: Session = Depends(get_db)) -> User:
    if not has_opted_in(db, user):
        raise HTTPException(status_code=403, detail=NOT_OPTED_IN)
    return user


def opt_in(db: Session, user: User) -> None:
    row = settings_of(db, user)
    if row is None:
        # user_id is unique, so a racing second insert is a conflict, not a second row.
        db.add(AiSettings(user_id=user.id, consented_at=utcnow(), disclosure_hash=DISCLOSURE_HASH))
    elif row.consented_at is None or row.disclosure_hash != DISCLOSURE_HASH:
        row.consented_at, row.disclosure_hash = utcnow(), DISCLOSURE_HASH


def opt_out(db: Session, user: User) -> None:
    row = settings_of(db, user)
    if row is not None:
        row.consented_at = None


def day_is_full(db: Session, today: Date, cost: int = 1) -> bool:
    """Whether everyone together has fewer than `cost` questions left of the operator's allowance for today.

    shortcut: read, then counted separately, so questions sent at the same moment can overshoot by a few;
    count in one statement if the cap ever has to be exact.
    """
    asked = db.query(func.coalesce(func.sum(AiSettings.usage_count), 0)).filter(AiSettings.usage_date == today).scalar()
    return asked + cost > settings.AI_MAX_QUESTIONS_PER_DAY


def has_room(db: Session, user: User, today: Date, cost: int = 1) -> bool:
    """Whether `cost` more questions would fit for this person today. Counts nothing: an early answer
    for refusing work that could not be charged anyway; take_question is what decides."""
    used = (
        db.query(AiSettings.usage_count)
        .filter(AiSettings.user_id == user.id, AiSettings.usage_date == today)
        .scalar()
    )
    return (used or 0) + cost <= MAX_QUESTIONS_PER_DAY


def take_question(db: Session, user: User, today: Date, cost: int = 1) -> bool:
    """Count `cost` questions against today's allowance; False, with nothing counted, when fewer are left.

    Each step is a single UPDATE, so questions sent at the same moment cannot all slip in under the limit.
    """
    mine = db.query(AiSettings).filter(AiSettings.user_id == user.id)
    mine.filter(or_(AiSettings.usage_date.is_(None), AiSettings.usage_date != today)).update(
        {AiSettings.usage_date: today, AiSettings.usage_count: 0}, synchronize_session=False
    )
    counted = mine.filter(AiSettings.usage_count <= MAX_QUESTIONS_PER_DAY - cost).update(
        {AiSettings.usage_count: AiSettings.usage_count + cost}, synchronize_session=False
    )
    db.commit()
    return bool(counted)


def export_of(db: Session, user: User) -> dict:
    row = settings_of(db, user)
    consented_at = row.consented_at if row else None
    return {
        # Stored as naive UTC; say so, or a reader takes it for local time.
        "consented_at": consented_at.replace(tzinfo=timezone.utc).isoformat() if consented_at else None,
        "questions_counted": {"date": row.usage_date.isoformat(), "count": row.usage_count}
        if row and row.usage_date else None,
    }
