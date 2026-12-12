from datetime import date as Date
from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy.orm import Session

import auth
from database import get_db
from mailer import MailError, get_mailer
from models import Food, FoodLog, LoginCode, Profile, User, UserSession, WeightEntry, utcnow
from routers.logs import entry_to_dict
from schemas import FoodOut, ProfileOut, WeightOut

router = APIRouter(prefix="/api", tags=["auth"])

EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"


# Trimmed and lower-cased on the way in, so "  Me@Example.com " is the same account as "me@example.com".
Email = Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, max_length=254, pattern=EMAIL_PATTERN)]


class EmailIn(BaseModel):
    email: Email


class VerifyIn(EmailIn):
    code: str = Field(pattern=rf"^\d{{{auth.CODE_DIGITS}}}$")
    # Only when creating an account:
    birth_date: Date | None = None
    consent: bool = False


def me(user: User) -> dict:
    age = auth.age_of(user)
    return {"id": user.id, "email": user.email, "age": age, "is_minor": age < 18}


@router.post("/auth/request-code", status_code=202)
def request_code(body: EmailIn, request: Request, db: Session = Depends(get_db), mailer=Depends(get_mailer)) -> dict:
    email = body.email
    ip = request.client.host if request.client else None
    now = utcnow()
    db.query(LoginCode).filter(LoginCode.created_at < now - auth.RATE_WINDOW).delete()
    recent = db.query(LoginCode).filter(LoginCode.created_at >= now - auth.RATE_WINDOW)
    if (
        recent.filter(LoginCode.email == email).count() >= auth.MAX_CODES_PER_EMAIL
        or (ip and recent.filter(LoginCode.ip == ip).count() >= auth.MAX_CODES_PER_IP)
    ):
        db.commit()
        raise HTTPException(status_code=429, detail="Too many codes requested. Try again in an hour.")

    code = auth.new_code()
    db.add(LoginCode(email=email, code_hash=auth.hash_code(email, code), ip=ip, expires_at=now + auth.CODE_TTL))
    db.commit()
    try:
        mailer(email, code)
    except MailError:
        raise HTTPException(status_code=502, detail="We could not send the email. Try again shortly.") from None
    # Same answer whether or not the address has an account.
    return {"detail": "If that address can receive email, a code is on its way."}


def create_user(db: Session, email: str, body: VerifyIn) -> User:
    if body.birth_date is None:
        # The code stays valid, so they can go back, choose "Create account" and reuse it.
        raise HTTPException(status_code=409, detail="There is no account for this email yet. Choose Create account.")
    if auth.age_on(body.birth_date, Date.today()) < auth.MIN_AGE:
        # Keep nothing about someone under the minimum age, not even the pending code.
        db.query(LoginCode).filter_by(email=email).delete()
        db.commit()
        raise HTTPException(status_code=403, detail="Sorry, you can't use this app.")
    if not body.consent:
        raise HTTPException(status_code=422, detail="Please agree to how your health data is used to create an account.")
    user = User(email=email, birth_date=body.birth_date, consented_at=utcnow())
    db.add(user)
    db.flush()
    auth.adopt_rows_from_before_accounts(db, user)
    return user


@router.post("/auth/verify")
def verify(body: VerifyIn, response: Response, db: Session = Depends(get_db)) -> dict:
    email = body.email
    login = (
        db.query(LoginCode)
        .filter(LoginCode.email == email, LoginCode.expires_at > utcnow())
        .order_by(LoginCode.id.desc())
        .first()
    )
    if login is None or login.attempts >= auth.MAX_CODE_ATTEMPTS:
        raise HTTPException(status_code=400, detail="That code has expired. Request a new one.")
    if not auth.codes_match(login, email, body.code):
        login.attempts += 1
        db.commit()
        raise HTTPException(status_code=400, detail="That code is not right. Check the newest email and try again.")

    user = db.query(User).filter_by(email=email).first() or create_user(db, email, body)
    db.delete(login)  # one use only
    token = auth.start_session(db, user)
    db.commit()
    response.set_cookie(
        auth.SESSION_COOKIE, token, max_age=int(auth.SESSION_TTL.total_seconds()),
        httponly=True, samesite="lax", secure=auth.COOKIE_SECURE,
    )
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
    response.delete_cookie(auth.SESSION_COOKIE)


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
        "profile": ProfileOut.model_validate(profile).model_dump() if profile else None,
        "weights": [WeightOut.model_validate(w).model_dump(mode="json") for w in weights],
        "food_log": [entry_to_dict(e) for e in logs],
        "custom_foods": [FoodOut.model_validate(f).model_dump() for f in foods],
    }


@router.delete("/account", status_code=204)
def delete_account(response: Response, user: User = Depends(auth.current_user), db: Session = Depends(get_db)) -> None:
    auth.delete_everything_of(db, user)
    db.commit()
    response.delete_cookie(auth.SESSION_COOKIE)
