"""Accounts: sign in with a one-time code sent by email, no passwords.

Security notes:
- Codes and session tokens are stored only as hashes.
- The session travels in an HttpOnly, SameSite=Lax cookie; set COOKIE_SECURE=1 when served over HTTPS.
- Asking for a code answers the same whether or not the address has an account.
"""
import hashlib
import hmac
import os
import secrets
from datetime import date as Date
from datetime import timedelta

from fastapi import Cookie, Depends, HTTPException
from sqlalchemy.orm import Session

from database import get_db
from models import Food, FoodLog, LoginCode, Profile, User, UserSession, WeightEntry, utcnow

SESSION_COOKIE = "session"
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "0") == "1"
SESSION_TTL = timedelta(days=30)
CODE_TTL = timedelta(minutes=10)
CODE_DIGITS = 6
MAX_CODE_ATTEMPTS = 5
RATE_WINDOW = timedelta(hours=1)
MAX_CODES_PER_EMAIL = 5
MAX_CODES_PER_IP = 20
# Below this age the app may not collect anything (US COPPA). Under ADULT_AGE the calculator
# applies its stricter rules.
MIN_AGE = 13


def hash_code(email: str, code: str) -> str:
    # A 6-digit code is guessable offline whatever the hash; what protects it is the
    # 10-minute life and the attempt limit. The hash only keeps it out of plain sight.
    return hashlib.sha256(f"{email}:{code}".encode()).hexdigest()


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_code() -> str:
    return f"{secrets.randbelow(10 ** CODE_DIGITS):0{CODE_DIGITS}d}"


def age_on(birth_date: Date, today: Date) -> int:
    had_birthday = (today.month, today.day) >= (birth_date.month, birth_date.day)
    return today.year - birth_date.year - (0 if had_birthday else 1)


def age_of(user: User) -> int:
    return age_on(user.birth_date, Date.today())


def codes_match(login: LoginCode, email: str, code: str) -> bool:
    return hmac.compare_digest(login.code_hash, hash_code(email, code))


def start_session(db: Session, user: User) -> str:
    """Create a session row and return the token to put in the cookie."""
    token = secrets.token_urlsafe(32)
    db.add(UserSession(token_hash=hash_token(token), user_id=user.id, expires_at=utcnow() + SESSION_TTL))
    return token


def current_user(
    session: str | None = Cookie(default=None, alias=SESSION_COOKIE),
    db: Session = Depends(get_db),
) -> User:
    row = None
    if session:
        row = (
            db.query(UserSession)
            .filter(UserSession.token_hash == hash_token(session), UserSession.expires_at > utcnow())
            .first()
        )
    if row is None:
        raise HTTPException(status_code=401, detail="Sign in to continue")
    return row.user


def adopt_rows_from_before_accounts(db: Session, user: User) -> None:
    """Data logged while the app was single-user belongs to whoever creates the first account."""
    if db.query(User).count() != 1:
        return
    for model in (Profile, FoodLog, WeightEntry):
        db.query(model).filter(model.user_id.is_(None)).update({"user_id": user.id})
    db.query(Food).filter(Food.source == "custom", Food.owner_id.is_(None)).update({"owner_id": user.id})


def delete_everything_of(db: Session, user: User) -> None:
    db.query(FoodLog).filter_by(user_id=user.id).delete()
    db.query(WeightEntry).filter_by(user_id=user.id).delete()
    db.query(Profile).filter_by(user_id=user.id).delete()
    db.query(Food).filter_by(owner_id=user.id).delete()
    db.query(UserSession).filter_by(user_id=user.id).delete()
    db.query(LoginCode).filter_by(email=user.email).delete()
    db.delete(user)
