from datetime import date as Date
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session, joinedload

import auth
import checkin
import training_plans
from calculator import ADULT_AGE
from database import get_db
from models import FoodLog, Profile, User, WeightEntry, WorkoutSession
from routers.logs import entry_to_dict, sum_nutrients
from routers.profile import get_profile, targets_for
from schemas import LogDate

router = APIRouter(prefix="/api", tags=["check-in"])


def checkin_for(db: Session, user: User, profile: Profile, today: Date) -> dict:
    """The weekly check-in from the person's own last 14 days. Nothing is stored."""
    start = today - timedelta(days=checkin.WINDOW_DAYS - 1)
    entries_by_day: dict[Date, list[dict]] = {}
    entries = db.query(FoodLog).filter(FoodLog.user_id == user.id, FoodLog.date.between(start, today))
    # Loaded with their foods in one query; otherwise each distinct food costs one more.
    for entry in entries.options(joinedload(FoodLog.food)):
        entries_by_day.setdefault(entry.date, []).append(entry_to_dict(entry))
    weigh_ins = db.query(WeightEntry).filter(WeightEntry.user_id == user.id, WeightEntry.date.between(start, today))
    workouts = db.query(WorkoutSession.date).filter(
        WorkoutSession.user_id == user.id, WorkoutSession.date.between(start, today)
    )
    prefs = training_plans.prefs_of(db, user)
    # Only someone who set up training, or has a plan, is held to it: a default nobody chose is not a plan.
    trains = prefs["focus"] != "nutrition" and (prefs["is_set"] or training_plans.stored_plan(db, user) is not None)
    return checkin.weekly_checkin(
        today=today,
        days={day: sum_nutrients(entries) for day, entries in entries_by_day.items()},
        weights={weigh_in.date: weigh_in.weight_kg for weigh_in in weigh_ins},
        workout_dates=[day for (day,) in workouts],
        targets=targets_for(profile, user),
        goal=profile.goal,
        sex=profile.sex,
        planned_days=training_plans.planned_days_per_week(db, user) if trains else None,
        is_minor=auth.age_of(user) < ADULT_AGE,
        tracks_food=prefs["focus"] != "workouts",
    )


@router.get("/checkin")
def read_checkin(
    today: LogDate | None = None, user: User = Depends(auth.current_user), db: Session = Depends(get_db)
) -> dict:
    """`today` is the browser's date, which can differ from the server's around midnight."""
    profile = get_profile(db, user)
    if profile is None:
        raise HTTPException(status_code=404, detail="No profile yet")
    return checkin_for(db, user, profile, today or Date.today())
