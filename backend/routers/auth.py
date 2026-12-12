import logging
import secrets
from datetime import date as Date
from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response
from pydantic import AfterValidator, BaseModel, Field, StringConstraints
from sqlalchemy.orm import Session

import ai_access
import auth
import settings
import training_plans
from database import get_db
from mailer import MailError, get_mailer
from models import Food, FoodLog, LoginCode, Profile, User, UserSession, WeightEntry, utcnow
from routers.logs import entry_to_dict
from routers.profile import profile_response
from routers.recipes import preferences_of
from schemas import FoodOut, WeightOut

router = APIRouter(prefix="/api", tags=["auth"])
logger = logging.getLogger(__name__)

# An allow-list, not a full RFC parser: nothing that means something in a mail header or to an
# old relay (, ; < > ( ) " % ! | /) can appear, at the cost of refusing a few exotic addresses.
EMAIL_PATTERN = r"^[A-Za-z0-9._+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$"
# Trimmed and lower-cased on the way in, so "  Me@Example.com " is the same account as "me@example.com".
Email = Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, max_length=254, pattern=EMAIL_PATTERN)]


def _check_birth_date(value: Date) -> Date:
    if not auth.EARLIEST_BIRTH_DATE <= value <= Date.today():
        raise ValueError("Enter your real date of birth")
    return value


BirthDate = Annotated[Date, AfterValidator(_check_birth_date)]


class EmailIn(BaseModel):
    email: Email


class VerifyIn(EmailIn):
    code: str = Field(pattern=rf"^\d{{{auth.CODE_DIGITS}}}$")
    # Only when creating an account:
    birth_date: BirthDate | None = None
    consent: bool = False


def me(user: User) -> dict:
    age = auth.age_of(user)
    return {"id": user.id, "email": user.email, "age": age, "is_minor": age < 18}


def too_many_codes(db: Session, email: str, ip: str | None, since) -> bool:
    recent = db.query(LoginCode).filter(LoginCode.created_at >= since)
    for_email = recent.filter(LoginCode.email == email)
    if for_email.count() >= auth.MAX_CODES_PER_EMAIL:
        return True
    from_ip = recent.filter(LoginCode.ip == ip)
    if auth.is_shared_address(ip):
        if not settings.DEV_MODE:
            logger.warning(
                "Sign-in request from a local address: the reverse proxy is not passing on the client "
                "address, so per-caller rate limits cannot work (see backend/README.md)."
            )
        return from_ip.count() >= auth.MAX_CODES_FROM_SHARED_ADDRESS
    return (
        for_email.filter(LoginCode.ip == ip).count() >= auth.MAX_CODES_PER_EMAIL_FROM_ONE_IP
        or from_ip.count() >= auth.MAX_CODES_PER_IP
    )


@router.post("/auth/request-code", status_code=202)
def request_code(
    body: EmailIn, request: Request, response: Response,
    db: Session = Depends(get_db), mailer=Depends(get_mailer),
) -> dict:
    email = body.email
    ip = auth.rate_limit_key(request.client.host if request.client else None)
    now = utcnow()
    db.query(LoginCode).filter(LoginCode.created_at < now - auth.RATE_WINDOW).delete()
    if too_many_codes(db, email, ip, now - auth.RATE_WINDOW):
        db.commit()
        raise HTTPException(status_code=429, detail="Too many codes requested. Try again in an hour.")

    code = auth.new_code()
    browser_token = secrets.token_urlsafe(32)
    db.add(LoginCode(
        email=email, code_hash=auth.hash_code(email, code), request_hash=auth.hash_token(browser_token),
        ip=ip, expires_at=now + auth.CODE_TTL,
    ))
    db.commit()
    try:
        mailer(email, code)
    except MailError:
        # The attempt still counts toward the limits: each one costs a connection to the mail
        # server, and an address the server refuses must not be retried without bound.
        raise HTTPException(status_code=502, detail="We could not send the email. Try again shortly.") from None
    auth.set_cookie(response, auth.LOGIN_COOKIE, browser_token, auth.CODE_TTL)
    # Same answer whether or not the address has an account.
    return {"detail": "If that address can receive email, a code is on its way."}


def create_user(db: Session, email: str, body: VerifyIn, login_id: int) -> User:
    if body.birth_date is None:
        # The code stays valid, so they can go back, choose "Create account" and reuse it.
        raise HTTPException(status_code=409, detail="There is no account for this email yet. Choose Create account.")
    if auth.age_on(body.birth_date, Date.today()) < auth.MIN_AGE:
        # Keep nothing about someone under the minimum age, not even the code they used. Other
        # rows for the address stay: they are what the rate limits count.
        db.query(LoginCode).filter_by(id=login_id).delete()
        db.commit()
        raise HTTPException(status_code=403, detail="Sorry, you can't use this app.")
    if not body.consent:
        raise HTTPException(status_code=422, detail="Please agree to how your health data is used to create an account.")
    user = User(email=email, birth_date=body.birth_date, consented_at=utcnow())
    db.add(user)
    db.flush()
    return user


EXPIRED = "That code has expired. Request a new one."


@router.post("/auth/verify")
def verify(
    body: VerifyIn, response: Response,
    login_request: str | None = Cookie(default=None, alias=auth.LOGIN_COOKIE),
    db: Session = Depends(get_db),
) -> dict:
    email = body.email
    now = utcnow()
    # Only the browser that asked for the code holds the cookie that finds it.
    login = login_request and (
        db.query(LoginCode)
        .filter(
            LoginCode.email == email,
            LoginCode.request_hash == auth.hash_token(login_request),
            LoginCode.expires_at > now,
        )
        .order_by(LoginCode.id.desc())
        .first()
    )
    if not login:
        raise HTTPException(status_code=400, detail=EXPIRED)
    # Read what is needed now: after the commit below the row may already be gone (a parallel
    # request with the same code), and touching the object again would fail.
    login_id, code_hash = login.id, login.code_hash
    # Count the attempt before checking it, in one statement, so parallel guesses cannot
    # all slip in under the limit.
    counted = (
        db.query(LoginCode)
        .filter(LoginCode.id == login_id, LoginCode.attempts < auth.MAX_CODE_ATTEMPTS)
        .update({LoginCode.attempts: LoginCode.attempts + 1}, synchronize_session=False)
    )
    db.commit()
    if not counted:
        raise HTTPException(status_code=400, detail=EXPIRED)
    if not auth.codes_match(code_hash, email, body.code):
        raise HTTPException(status_code=400, detail="That code is not right. Check the newest email and try again.")

    user = db.query(User).filter_by(email=email).first() or create_user(db, email, body, login_id)
    # On every sign-in, not only the first: the operator may name the owner after the account exists.
    auth.adopt_rows_from_before_accounts(db, user)
    # One use only, enforced by the database: of two requests arriving together with the same
    # code, only one deletes the row, and the other is turned away before anything is committed.
    if not db.query(LoginCode).filter_by(id=login_id).delete():
        db.rollback()
        raise HTTPException(status_code=400, detail=EXPIRED)
    db.query(UserSession).filter(UserSession.expires_at <= now).delete()
    token = auth.start_session(db, user)
    db.commit()
    auth.set_cookie(response, auth.SESSION_COOKIE, token, auth.SESSION_TTL)
    auth.clear_cookie(response, auth.LOGIN_COOKIE)
    return me(user)


@router.get("/auth/me")
def read_me(user: User = Depends(auth.current_user)) -> dict:
    return me(user)


@router.post("/auth/logout", status_code=204)
def logout(
    response: Response,
    session: str | None = Cookie(default=None, alias=auth.SESSION_COOKIE),
    db: Session = Depends(get_db),
) -> None:
    if session:
        db.query(UserSession).filter_by(token_hash=auth.hash_token(session)).delete()
        db.commit()
    auth.clear_cookie(response, auth.SESSION_COOKIE)


@router.get("/account/export")
def export_account(user: User = Depends(auth.current_user), db: Session = Depends(get_db)) -> dict:
    """Everything the app holds about the signed-in person."""
    profile = db.query(Profile).filter_by(user_id=user.id).first()
    weights = db.query(WeightEntry).filter_by(user_id=user.id).order_by(WeightEntry.date)
    logs = db.query(FoodLog).filter_by(user_id=user.id).order_by(FoodLog.date, FoodLog.id)
    foods = db.query(Food).filter_by(owner_id=user.id).order_by(Food.id)
    return {
        "account": {
            "email": user.email,
            "birth_date": user.birth_date.isoformat(),
            "created_at": user.created_at.isoformat(),
            "consented_at": user.consented_at.isoformat(),
        },
        "profile": profile_response(profile, user)["profile"] if profile else None,
        "weights": [WeightOut.model_validate(w).model_dump(mode="json") for w in weights],
        "food_log": [entry_to_dict(e) for e in logs],
        "custom_foods": [FoodOut.model_validate(f).model_dump() for f in foods],
        "training": training_plans.export_of(db, user),
        "recipes": preferences_of(db, user),
        "ai": ai_access.export_of(db, user),
    }


@router.delete("/account", status_code=204)
def delete_account(response: Response, user: User = Depends(auth.current_user), db: Session = Depends(get_db)) -> None:
    auth.delete_everything_of(db, user)
    db.commit()
    auth.clear_cookie(response, auth.SESSION_COOKIE)
