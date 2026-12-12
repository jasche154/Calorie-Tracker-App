"""Accounts: sign in with a one-time code sent by email, no passwords.

Security notes:
- Codes and session tokens are stored only as hashes.
- A code only works in the browser that asked for it (a second cookie ties them together), so
  nobody else can guess at it or use up its attempts.
- Cookies are HttpOnly, SameSite=Lax, and Secure unless DEV_MODE=1 (see settings.py).
- Asking for a code answers the same whether or not the address has an account.
- Rate limits use the client address. Behind a reverse proxy, start uvicorn with
  --proxy-headers --forwarded-allow-ips=<proxy address> and have the proxy overwrite
  X-Forwarded-For, or every visitor looks like the proxy (the per-address limit is skipped
  for loopback addresses for that reason).
"""
import hashlib
import hmac
import ipaddress
import secrets
from datetime import date as Date
from datetime import timedelta

from fastapi import Cookie, Depends, HTTPException, Response
from sqlalchemy.orm import Session

import settings
from database import get_db
from models import (
    AiSettings,
    ExercisePref,
    Food,
    FoodLog,
    LoginCode,
    Profile,
    RecipePreference,
    RecipeSettings,
    TrainingPrefs,
    User,
    UserSession,
    WeightEntry,
    WorkoutPlan,
    WorkoutSession,
    utcnow,
)

COOKIE_SECURE = not settings.DEV_MODE
# The __Host- prefix makes browsers refuse a cookie of this name set by a sibling subdomain.
# It requires Secure, so plain-http development uses the bare names.
COOKIE_PREFIX = "__Host-" if COOKIE_SECURE else ""
SESSION_COOKIE = f"{COOKIE_PREFIX}session"
LOGIN_COOKIE = f"{COOKIE_PREFIX}login_request"
SESSION_TTL = timedelta(days=30)
CODE_TTL = timedelta(minutes=10)
CODE_DIGITS = 6
MAX_CODE_ATTEMPTS = 5
RATE_WINDOW = timedelta(hours=1)
# Per hour. These limit how much mail the app can be made to send; they are a trade-off, not
# a guarantee. A single caller gets 5 codes per address. The cap per email stops a mailbox
# being flooded from many addresses, at the price that a determined stranger with several
# addresses can use it up and keep the owner from getting a code for up to an hour.
MAX_CODES_PER_EMAIL_FROM_ONE_IP = 5
MAX_CODES_PER_EMAIL = 20
MAX_CODES_PER_IP = 30
# All callers whose address cannot be told apart (a proxy on this machine that does not
# forward the client address) share this one allowance, so a misconfigured deployment
# cannot be used to send unlimited mail.
MAX_CODES_FROM_SHARED_ADDRESS = 100
CUSTOM_SOURCE = "custom"
# Below this age the app may not collect anything (US COPPA). Under ADULT_AGE the calculator
# applies its stricter rules.
MIN_AGE = 13
EARLIEST_BIRTH_DATE = Date(1900, 1, 1)
# The calculator's formulas are not meant for ages beyond this; older people get this age's numbers.
MAX_CALCULATOR_AGE = 100
IPV6_SITE_PREFIX = 64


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
    return min(age_on(user.birth_date, Date.today()), MAX_CALCULATOR_AGE)


def rate_limit_key(ip: str | None) -> str | None:
    """The address as counted by the rate limits: one IPv6 site (/64) is one caller,
    since a single connection can use any address inside it."""
    try:
        parsed = ipaddress.ip_address(ip or "")
    except ValueError:
        return ip
    # An IPv4 client seen through a dual-stack listener (::ffff:203.0.113.5) is that IPv4 client.
    parsed = getattr(parsed, "ipv4_mapped", None) or parsed
    if parsed.version == 6 and not parsed.is_loopback:
        return str(ipaddress.ip_network((parsed, IPV6_SITE_PREFIX), strict=False).network_address)
    return str(parsed)


def food_is_usable_by(food: Food, user: User) -> bool:
    """Shared foods (from Open Food Facts) and the person's own. A custom food with no
    owner is left over from before accounts and belongs to nobody until it is adopted."""
    return food.owner_id == user.id or (food.owner_id is None and food.source != CUSTOM_SOURCE)


def codes_match(code_hash: str, email: str, code: str) -> bool:
    return hmac.compare_digest(code_hash, hash_code(email, code))


def is_shared_address(ip: str | None) -> bool:
    """True when the address says nothing about who is calling (a local proxy, or unknown)."""
    if ip is None:
        return True
    try:
        return ipaddress.ip_address(ip).is_loopback
    except ValueError:
        return False


def set_cookie(response: Response, name: str, value: str, max_age: timedelta) -> None:
    response.set_cookie(
        name, value, max_age=int(max_age.total_seconds()), httponly=True, samesite="lax", secure=COOKIE_SECURE,
    )


def clear_cookie(response: Response, name: str) -> None:
    response.delete_cookie(name, httponly=True, samesite="lax", secure=COOKIE_SECURE)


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


def may_adopt_rows_from_before_accounts(db: Session, user: User) -> bool:
    if settings.DEV_MODE:
        # On your own machine the data is yours: the first account takes it.
        return db.query(User).count() == 1
    # On a server anyone can be first, so the operator names the owner.
    return bool(settings.ADOPT_EXISTING_DATA_FOR) and user.email == settings.ADOPT_EXISTING_DATA_FOR


def adopt_rows_from_before_accounts(db: Session, user: User) -> None:
    """Hand data logged while the app was single-user to its owner."""
    if not may_adopt_rows_from_before_accounts(db, user):
        return
    # This runs at every sign-in, so it must never collide with what the person already has:
    # one profile each, and one weigh-in per day. What cannot be adopted stays ownerless.
    if db.query(Profile).filter_by(user_id=user.id).first() is None:
        old_profile = db.query(Profile).filter(Profile.user_id.is_(None)).first()
        if old_profile:
            old_profile.user_id = user.id
    days_logged = {day for (day,) in db.query(WeightEntry.date).filter_by(user_id=user.id)}
    for weigh_in in db.query(WeightEntry).filter(WeightEntry.user_id.is_(None)):
        if weigh_in.date not in days_logged:
            weigh_in.user_id = user.id
            days_logged.add(weigh_in.date)
    db.query(FoodLog).filter(FoodLog.user_id.is_(None)).update({"user_id": user.id})
    db.query(Food).filter(Food.source == CUSTOM_SOURCE, Food.owner_id.is_(None)).update({"owner_id": user.id})


def delete_everything_of(db: Session, user: User) -> None:
    for model in (AiSettings, WorkoutSession, WorkoutPlan, ExercisePref, TrainingPrefs):
        db.query(model).filter_by(user_id=user.id).delete()
    db.query(FoodLog).filter_by(user_id=user.id).delete()
    db.query(WeightEntry).filter_by(user_id=user.id).delete()
    db.query(Profile).filter_by(user_id=user.id).delete()
    db.query(RecipePreference).filter_by(user_id=user.id).delete()
    db.query(RecipeSettings).filter_by(user_id=user.id).delete()
    db.query(Food).filter_by(owner_id=user.id).delete()
    db.query(UserSession).filter_by(user_id=user.id).delete()
    db.query(LoginCode).filter_by(email=user.email).delete()
    db.delete(user)
