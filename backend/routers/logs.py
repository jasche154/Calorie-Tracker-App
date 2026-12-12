from datetime import date as Date
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

import auth
from calculator import scale_nutrients
from database import get_db
from models import Food, FoodLog, User, WeightEntry
from routers.profile import get_profile, targets_for
from schemas import LogDate, LogEdit, LogIn, WeightIn, WeightOut

router = APIRouter(prefix="/api", tags=["logs"])

NUTRIENTS = ("calories", "protein", "carbs", "fat", "fiber")
TREND_WINDOW_DAYS = 7
MAX_WEIGHTS_LIMIT = 366


def entry_to_dict(entry: FoodLog) -> dict:
    per_100g = {k: getattr(entry.food, k) for k in NUTRIENTS}
    return {
        "id": entry.id,
        "date": entry.date.isoformat(),
        "grams": entry.grams,
        "food": {"id": entry.food.id, "name": entry.food.name, "brand": entry.food.brand},
        **scale_nutrients(per_100g, entry.grams),
    }


def sum_nutrients(entries: list[dict]) -> dict:
    return {k: round(sum(e[k] for e in entries), 1) for k in NUTRIENTS}


@router.get("/log")
def read_log(date: LogDate, user: User = Depends(auth.current_user), db: Session = Depends(get_db)) -> dict:
    rows = db.query(FoodLog).filter_by(user_id=user.id, date=date).order_by(FoodLog.id)
    entries = [entry_to_dict(e) for e in rows]
    return {"date": date.isoformat(), "entries": entries, "totals": sum_nutrients(entries)}


@router.post("/log", status_code=201)
def add_log_entry(body: LogIn, user: User = Depends(auth.current_user), db: Session = Depends(get_db)) -> dict:
    food = db.get(Food, body.food_id)
    # Someone else's custom food is as good as missing.
    if food is None or not auth.food_is_usable_by(food, user):
        raise HTTPException(status_code=404, detail="Food not found")
    entry = FoodLog(user_id=user.id, **body.model_dump())
    db.add(entry)
    db.commit()
    db.refresh(entry)
    return entry_to_dict(entry)


def own_log_entry(db: Session, user: User, entry_id: int) -> FoodLog:
    entry = db.query(FoodLog).filter_by(id=entry_id, user_id=user.id).first()
    if entry is None:
        raise HTTPException(status_code=404, detail="Log entry not found")
    return entry


@router.patch("/log/{entry_id}")
def edit_log_entry(
    entry_id: int, body: LogEdit, user: User = Depends(auth.current_user), db: Session = Depends(get_db)
) -> dict:
    entry = own_log_entry(db, user, entry_id)
    changes = body.model_dump(exclude_none=True)
    if not changes:
        raise HTTPException(status_code=422, detail="Give a new amount or date to change")
    for field, value in changes.items():
        setattr(entry, field, value)
    db.commit()
    db.refresh(entry)
    return entry_to_dict(entry)


@router.delete("/log/{entry_id}", status_code=204)
def delete_log_entry(entry_id: int, user: User = Depends(auth.current_user), db: Session = Depends(get_db)) -> None:
    db.delete(own_log_entry(db, user, entry_id))
    db.commit()


@router.get("/weights", response_model=list[WeightOut])
def list_weights(
    limit: int | None = Query(default=None, ge=1, le=MAX_WEIGHTS_LIMIT),
    user: User = Depends(auth.current_user),
    db: Session = Depends(get_db),
):
    """Every weigh-in, oldest first; with a limit, only the newest ones, newest first."""
    weights = db.query(WeightEntry).filter_by(user_id=user.id)
    if limit is None:
        return weights.order_by(WeightEntry.date).all()
    return weights.order_by(WeightEntry.date.desc()).limit(limit).all()


def newest_weigh_in(db: Session, user: User) -> WeightEntry | None:
    return db.query(WeightEntry).filter_by(user_id=user.id).order_by(WeightEntry.date.desc()).first()


@router.post("/weights", response_model=WeightOut, status_code=201)
def log_weight(body: WeightIn, user: User = Depends(auth.current_user), db: Session = Depends(get_db)):
    """One weigh-in per day (re-posting a date overwrites it). The latest weigh-in
    also updates the profile so calorie targets follow your current weight."""
    entry = db.query(WeightEntry).filter_by(user_id=user.id, date=body.date).first()
    if entry is None:
        entry = WeightEntry(user_id=user.id, **body.model_dump())
        db.add(entry)
    else:
        entry.weight_kg = body.weight_kg

    latest = newest_weigh_in(db, user)
    profile = get_profile(db, user)
    if profile and (latest is None or body.date >= latest.date):
        profile.weight_kg = body.weight_kg
    db.commit()
    db.refresh(entry)
    return entry


@router.delete("/weights/{weight_id}", status_code=204)
def delete_weight(weight_id: int, user: User = Depends(auth.current_user), db: Session = Depends(get_db)) -> None:
    entry = db.query(WeightEntry).filter_by(id=weight_id, user_id=user.id).first()
    if entry is None:
        raise HTTPException(status_code=404, detail="Weight entry not found")
    deleted_date = entry.date
    db.delete(entry)
    db.flush()
    # The profile follows the newest weigh-in, so removing that one falls back to the one before it.
    latest = newest_weigh_in(db, user)
    profile = get_profile(db, user)
    if profile and latest and latest.date < deleted_date:
        profile.weight_kg = latest.weight_kg
    db.commit()


def moving_average(values: list[float | None], window: int) -> list[float | None]:
    """Trailing average of the values present in the last `window` calendar days."""
    result = []
    for i in range(len(values)):
        recent = [v for v in values[max(0, i - window + 1): i + 1] if v is not None]
        result.append(round(sum(recent) / len(recent), 2) if recent else None)
    return result


@router.get("/progress")
def progress(
    days: int = Query(default=30, ge=7, le=365),
    end: LogDate | None = None,
    user: User = Depends(auth.current_user),
    db: Session = Depends(get_db),
) -> dict:
    end = end or Date.today()
    start = end - timedelta(days=days - 1)

    by_day: dict[Date, list[dict]] = {}
    for e in db.query(FoodLog).filter(FoodLog.user_id == user.id, FoodLog.date.between(start, end)):
        by_day.setdefault(e.date, []).append(entry_to_dict(e))
    # Load the days just before the window too, so a date's trend is the same in every range.
    trend_start = start - timedelta(days=TREND_WINDOW_DAYS - 1)
    weights = {
        w.date: w.weight_kg
        for w in db.query(WeightEntry).filter(
            WeightEntry.user_id == user.id, WeightEntry.date.between(trend_start, end)
        )
    }

    dates = [start + timedelta(days=i) for i in range(days)]
    weight_series = [weights.get(d) for d in dates]
    lead_in = [weights.get(trend_start + timedelta(days=i)) for i in range(TREND_WINDOW_DAYS - 1)]
    trend = moving_average(lead_in + weight_series, TREND_WINDOW_DAYS)[len(lead_in):]
    series = [
        {
            "date": d.isoformat(),
            **(sum_nutrients(by_day[d]) if d in by_day else dict.fromkeys(NUTRIENTS)),
            "weight": weight_series[i],
            "weight_trend": trend[i],
        }
        for i, d in enumerate(dates)
    ]

    profile = get_profile(db, user)
    targets = targets_for(profile, user) if profile else None
    return {"start": start.isoformat(), "end": end.isoformat(), "days": series, "targets": targets}
