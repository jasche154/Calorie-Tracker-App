from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

import auth
from calculator import calculate_targets
from database import get_db
from models import Profile, User
from schemas import ProfileIn, ProfileOut

router = APIRouter(prefix="/api", tags=["profile"])


def get_profile(db: Session, user: User) -> Profile | None:
    return db.query(Profile).filter_by(user_id=user.id).first()


def targets_for(profile: Profile, user: User) -> dict:
    """Targets from a stored profile. Age always comes from the account's birth date,
    so it stays current and the under-18 rules cannot be sidestepped by editing it."""
    data = ProfileIn.model_validate(profile, from_attributes=True).model_dump()
    return calculate_targets(**{**data, "age": auth.age_of(user)})


def profile_response(profile: Profile, user: User) -> dict:
    shown = {**ProfileOut.model_validate(profile).model_dump(), "age": auth.age_of(user)}
    return {"profile": shown, "targets": targets_for(profile, user)}


@router.post("/targets/calculate")
def calculate(body: ProfileIn, user: User = Depends(auth.current_user)) -> dict:
    """Estimate without saving, used by onboarding before a profile exists."""
    return calculate_targets(**{**body.model_dump(), "age": auth.age_of(user)})


@router.get("/profile")
def read_profile(user: User = Depends(auth.current_user), db: Session = Depends(get_db)) -> dict:
    profile = get_profile(db, user)
    if profile is None:
        raise HTTPException(status_code=404, detail="No profile yet")
    return profile_response(profile, user)


@router.put("/profile")
def save_profile(body: ProfileIn, user: User = Depends(auth.current_user), db: Session = Depends(get_db)) -> dict:
    values = {**body.model_dump(), "age": auth.age_of(user)}
    profile = get_profile(db, user)
    if profile is None:
        # user_id is unique, so a racing second insert is a conflict, not a second profile.
        profile = Profile(user_id=user.id, **values)
        db.add(profile)
    else:
        for key, value in values.items():
            setattr(profile, key, value)
    db.commit()
    db.refresh(profile)
    return profile_response(profile, user)
