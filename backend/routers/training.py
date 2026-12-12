from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

import auth
import training_plans
from database import get_db
from exercise_library import EQUIPMENT_CLASSES, load_exercises
from models import ExercisePref, TrainingPrefs, User
from workout_templates import SPLITS
from workouts import EXPERIENCE_LEVELS

router = APIRouter(prefix="/api/training", tags=["training"])

Focus = Literal["nutrition", "workouts", "everything"]
Experience = Literal[*EXPERIENCE_LEVELS]
Equipment = Literal[*EQUIPMENT_CLASSES]
NOTHING_ELSE_FITS = (
    "You have seen every exercise that fits here with your equipment. Keep this one, rebuild the plan "
    "to start over, or add equipment in your training settings."
)
PLAN_CHANGED = "Your plan has changed since this page loaded, so nothing was swapped. Here is the current plan."
DISLIKED_BUT_KEPT = "Noted. Nothing else fits that spot with your equipment, so it stays in the plan for now."


class PrefsIn(BaseModel):
    focus: Focus = training_plans.DEFAULT_PREFS["focus"]
    experience: Experience = training_plans.DEFAULT_PREFS["experience"]
    days_per_week: int = Field(default=training_plans.DEFAULT_PREFS["days_per_week"], ge=min(SPLITS), le=max(SPLITS))
    equipment: list[Equipment] = Field(
        default=training_plans.DEFAULT_PREFS["equipment"], max_length=len(EQUIPMENT_CLASSES)
    )


class RatingIn(BaseModel):
    # "up", "down", or null to clear it.
    rating: Literal["up", "down"] | None


class SwapIn(BaseModel):
    # The exercise the person was looking at: slot ids are positions, and a plan rebuilt since
    # the page loaded can have a different exercise in the same position.
    exercise_id: str = Field(min_length=1, max_length=100)


@router.get("/preferences")
def read_preferences(user: User = Depends(auth.current_user), db: Session = Depends(get_db)) -> dict:
    return training_plans.prefs_of(db, user)


@router.put("/preferences")
def save_preferences(body: PrefsIn, user: User = Depends(auth.current_user), db: Session = Depends(get_db)) -> dict:
    # Bodyweight needs nothing, so everyone has it; the rest in the library's order, without repeats.
    equipment = [name for name in EQUIPMENT_CLASSES if name in {*body.equipment, "bodyweight"}]
    values = {**body.model_dump(), "equipment": equipment}
    row = db.query(TrainingPrefs).filter_by(user_id=user.id).first()
    if row is None:
        db.add(TrainingPrefs(user_id=user.id, **values))
    else:
        for key, value in values.items():
            setattr(row, key, value)
    db.commit()
    # The stored plan is not touched here: it is rebuilt when next read, if these changes affect it.
    return training_plans.prefs_of(db, user)


def _swap_out(db: Session, user: User, exercise_id: str) -> str | None:
    """Take a thumbed-down exercise out of the stored plan wherever something else fits.
    Returns what to tell the person when it had to stay somewhere."""
    if training_plans.stored_plan(db, user) is None:
        return None
    # Brought up to date first: swapping inside a plan that is about to be rebuilt would be lost.
    row = training_plans.current_plan(db, user)
    is_stuck = False
    for slot_id in training_plans.slot_ids_with(row.plan, exercise_id):
        try:
            training_plans.swap_slot(db, user, row, slot_id)
        except ValueError:
            is_stuck = True
    return DISLIKED_BUT_KEPT if is_stuck else None


@router.put("/exercises/{exercise_id}/rating")
def rate_exercise(
    exercise_id: str, body: RatingIn, user: User = Depends(auth.current_user), db: Session = Depends(get_db)
) -> dict:
    # A thumb on an exercise the library has since dropped can still be cleared.
    if body.rating is not None and exercise_id not in load_exercises():
        raise HTTPException(status_code=404, detail="Exercise not found")
    row = db.query(ExercisePref).filter_by(user_id=user.id, exercise_id=exercise_id).first()
    if body.rating is None:
        if row:
            db.delete(row)
    elif row is None:
        db.add(ExercisePref(user_id=user.id, exercise_id=exercise_id, liked=body.rating == "up"))
    else:
        row.liked = body.rating == "up"
    db.flush()  # the swap below reads the ratings back, and this session does not autoflush
    message = _swap_out(db, user, exercise_id) if body.rating == "down" else None
    db.commit()
    return {"exercise_id": exercise_id, "rating": body.rating, "message": message}


@router.get("/ratings")
def list_ratings(user: User = Depends(auth.current_user), db: Session = Depends(get_db)) -> list[dict]:
    """Every thumb the person has given, so they can be undone without the exercise being in the plan."""
    return training_plans.ratings_view(db, user)


@router.get("/plan")
def read_plan(user: User = Depends(auth.current_user), db: Session = Depends(get_db)) -> dict:
    return training_plans.plan_view(db, user, training_plans.current_plan(db, user))


@router.post("/plan/rebuild")
def rebuild_plan(user: User = Depends(auth.current_user), db: Session = Depends(get_db)) -> dict:
    """Start over from the current preferences and thumbs, dropping any swaps."""
    return training_plans.plan_view(db, user, training_plans.current_plan(db, user, rebuild=True))


@router.post("/plan/slots/{slot_id}/swap")
def swap_slot(
    slot_id: str, body: SwapIn, user: User = Depends(auth.current_user), db: Session = Depends(get_db)
) -> dict:
    row = training_plans.current_plan(db, user)
    if training_plans.exercise_in(row.plan, slot_id) != body.exercise_id:
        raise HTTPException(status_code=409, detail=PLAN_CHANGED)
    try:
        training_plans.swap_slot(db, user, row, slot_id)
    except ValueError:
        raise HTTPException(status_code=409, detail=NOTHING_ELSE_FITS) from None
    db.commit()
    return training_plans.plan_view(db, user, row)
