from datetime import date as Date
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

import auth
import training_plans
import workouts
from database import get_db
from exercise_library import load_exercises
from models import User, WorkoutSession
from schemas import LogDate

router = APIRouter(prefix="/api/training", tags=["workout log"])

MAX_WEIGHT_KG = 500
MAX_REPS = 100
MAX_SETS_PER_EXERCISE = 20
MAX_EXERCISES_PER_SESSION = 30
MAX_SESSIONS_LIMIT = 100
DAY_NAME_LENGTH = 60
# A session can be tens of kilobytes, so one person's log is bounded: nobody trains ten times a
# day, and the overall cap is over a decade of daily workouts.
MAX_SESSIONS_PER_DAY = 10
MAX_SESSIONS = 5000
# shortcut: a streak is counted over the last two years of dates at most, raise it if anyone gets there.
STREAK_WINDOW = timedelta(weeks=104)


class SetIn(BaseModel):
    # None (or 0) means no added weight: bodyweight work progresses by reps.
    weight_kg: float | None = Field(default=None, ge=0, le=MAX_WEIGHT_KG)
    reps: int = Field(ge=1, le=MAX_REPS)


class ExerciseIn(BaseModel):
    exercise_id: str = Field(min_length=1, max_length=100)
    sets: list[SetIn] = Field(min_length=1, max_length=MAX_SETS_PER_EXERCISE)


class SessionIn(BaseModel):
    date: LogDate
    day_name: str | None = Field(default=None, min_length=1, max_length=DAY_NAME_LENGTH)
    exercises: list[ExerciseIn] = Field(min_length=1, max_length=MAX_EXERCISES_PER_SESSION)


@router.post("/sessions", status_code=201)
def log_session(body: SessionIn, user: User = Depends(auth.current_user), db: Session = Depends(get_db)) -> dict:
    library = load_exercises()
    if any(entry.exercise_id not in library for entry in body.exercises):
        raise HTTPException(status_code=422, detail="One of those exercises is not in the library")
    # Soft caps: counted, then inserted, so requests arriving together can pass them by a few.
    # They are there to stop a runaway loop, not to be exact.
    logged = db.query(WorkoutSession).filter_by(user_id=user.id)
    if logged.filter_by(date=body.date).count() >= MAX_SESSIONS_PER_DAY:
        detail = f"That day already has {MAX_SESSIONS_PER_DAY} workouts. Remove one to log another."
        raise HTTPException(status_code=409, detail=detail)
    if logged.count() >= MAX_SESSIONS:
        raise HTTPException(status_code=409, detail="Your workout log is full. Remove old workouts to log new ones.")
    exercises = [
        {
            "exercise_id": entry.exercise_id,
            "sets": [{"weight_kg": one_set.weight_kg or None, "reps": one_set.reps} for one_set in entry.sets],
        }
        for entry in body.exercises
    ]
    session = WorkoutSession(user_id=user.id, date=body.date, day_name=body.day_name, exercises=exercises)
    db.add(session)
    db.commit()
    db.refresh(session)
    return training_plans.session_view(session)


@router.get("/sessions")
def list_sessions(
    limit: int = Query(default=10, ge=1, le=MAX_SESSIONS_LIMIT),
    user: User = Depends(auth.current_user),
    db: Session = Depends(get_db),
) -> list[dict]:
    """The newest workouts, newest first."""
    newest = (
        db.query(WorkoutSession).filter_by(user_id=user.id)
        .order_by(WorkoutSession.date.desc(), WorkoutSession.id.desc()).limit(limit)
    )
    return [training_plans.session_view(session) for session in newest]


@router.delete("/sessions/{session_id}", status_code=204)
def delete_session(session_id: int, user: User = Depends(auth.current_user), db: Session = Depends(get_db)) -> None:
    session = db.query(WorkoutSession).filter_by(id=session_id, user_id=user.id).first()
    if session is None:
        raise HTTPException(status_code=404, detail="Workout not found")
    db.delete(session)
    db.commit()


@router.get("/consistency")
def read_consistency(
    today: LogDate | None = None, user: User = Depends(auth.current_user), db: Session = Depends(get_db)
) -> dict:
    """`today` is the browser's date, which can differ from the server's around midnight."""
    today = today or Date.today()
    dates = [
        day for (day,) in db.query(WorkoutSession.date).distinct()
        .filter(WorkoutSession.user_id == user.id, WorkoutSession.date.between(today - STREAK_WINDOW, today))
    ]
    return workouts.consistency(dates, training_plans.planned_days_per_week(db, user), today)
