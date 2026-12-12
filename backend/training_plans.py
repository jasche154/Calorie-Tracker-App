"""Each person's training state on top of the pure planner in workouts.py: their preferences,
their thumbs up and down, the plan stored for them, and how that plan is shown."""
from urllib.parse import urlencode

from fastapi import HTTPException
from sqlalchemy.orm import Session

import auth
import workouts
from exercise_library import load_exercises
from models import ExercisePref, Profile, TrainingPrefs, User, WorkoutPlan, WorkoutSession

# What someone who skipped the questions gets: a plan anyone can start at home.
DEFAULT_PREFS = {"focus": "everything", "experience": "beginner", "days_per_week": 3, "equipment": ["bodyweight"]}
RATING_NAMES = {True: "up", False: "down"}
# A search, never one video: a search keeps working when a video is taken down, and endorses nobody.
DEMO_SEARCH_URL = "https://www.youtube.com/results?"
HISTORY_SESSIONS = 100
NO_PLAN_FITS = (
    "No plan fits your equipment and thumbs-downs yet. Add equipment in your training settings, "
    "or clear a thumbs-down."
)


def prefs_of(db: Session, user: User) -> dict:
    row = db.query(TrainingPrefs).filter_by(user_id=user.id).first()
    if row is None:
        return {**DEFAULT_PREFS, "is_set": False}
    return {**{field: getattr(row, field) for field in DEFAULT_PREFS}, "is_set": True}


def ratings_of(db: Session, user: User) -> dict[str, bool]:
    """Exercise id -> liked, for every exercise the person has rated."""
    return {pref.exercise_id: pref.liked for pref in db.query(ExercisePref).filter_by(user_id=user.id)}


def _liked_and_disliked(db: Session, user: User) -> dict[str, list[str]]:
    ratings = ratings_of(db, user)
    return {
        "liked": [exercise_id for exercise_id, liked in ratings.items() if liked],
        "disliked": [exercise_id for exercise_id, liked in ratings.items() if not liked],
    }


def plan_inputs(db: Session, user: User) -> dict:
    """Everything a plan is built from apart from the thumbs, which only steer swaps and rebuilds."""
    prefs = prefs_of(db, user)
    profile = db.query(Profile).filter_by(user_id=user.id).first()
    return {
        "experience": prefs["experience"], "days_per_week": prefs["days_per_week"],
        "equipment": prefs["equipment"], "goal": profile.goal if profile else "general",
        # From the birth date, like the calorie rules, so it cannot be edited away.
        "is_minor": auth.age_of(user) < 18,
    }


def stored_plan(db: Session, user: User) -> WorkoutPlan | None:
    return db.query(WorkoutPlan).filter_by(user_id=user.id).first()


def _is_usable(row: WorkoutPlan, inputs: dict) -> bool:
    """False once the plan's inputs changed, or the library dropped an exercise it uses."""
    library = load_exercises()
    return row.inputs == inputs and all(
        slot["exercise_id"] in library for day in row.plan["days"] for slot in day["slots"]
    )


def current_plan(db: Session, user: User, *, rebuild: bool = False) -> WorkoutPlan:
    """The stored plan, so it is the same on every visit; built when missing, out of date or asked for."""
    inputs = plan_inputs(db, user)
    row = stored_plan(db, user)
    if row and not rebuild and _is_usable(row, inputs):
        return row
    try:
        plan = workouts.generate_plan(**inputs, **_liked_and_disliked(db, user))
    except ValueError:
        raise HTTPException(status_code=409, detail=NO_PLAN_FITS) from None
    if row is None:
        # user_id is unique, so a racing second insert is a conflict, not a second plan.
        row = WorkoutPlan(user_id=user.id)
        db.add(row)
    row.inputs, row.plan, row.offered = inputs, plan, {}
    db.commit()
    return row


def slot_ids_with(plan: dict, exercise_id: str) -> list[str]:
    return [slot["slot_id"] for day in plan["days"] for slot in day["slots"] if slot["exercise_id"] == exercise_id]


def exercise_in(plan: dict, slot_id: str) -> str | None:
    return next(
        (slot["exercise_id"] for day in plan["days"] for slot in day["slots"] if slot["slot_id"] == slot_id), None
    )


def swap_slot(db: Session, user: User, row: WorkoutPlan, slot_id: str) -> None:
    """Put the next exercise this slot has not shown yet into it. ValueError when none is left."""
    seen = list(dict.fromkeys([*row.offered.get(slot_id, []), exercise_in(row.plan, slot_id)]))
    # New objects, not edits in place: SQLAlchemy only saves a JSON column that was reassigned.
    row.plan = workouts.swap_exercise(
        row.plan, slot_id, equipment=row.inputs["equipment"], exclude=seen, **_liked_and_disliked(db, user)
    )
    row.offered = {**row.offered, slot_id: seen}


def _as_history(sets: list[dict]) -> dict:
    """One logged exercise as next_targets reads it: the heaviest weight used and the reps done
    at it. Lighter warm-up or back-off sets must not count towards moving the weight up."""
    top = max((s["weight_kg"] for s in sets if s["weight_kg"]), default=None)
    return {"weight_kg": top, "reps": [s["reps"] for s in sets if (s["weight_kg"] or None) == top]}


def history_by_exercise(db: Session, user: User) -> dict[str, list[dict]]:
    """Past sessions of each exercise, oldest first."""
    # shortcut: reads only the newest HISTORY_SESSIONS workouts, move sets to their own table if an
    # exercise must keep its history through more workouts than that without being logged.
    newest = (
        db.query(WorkoutSession).filter_by(user_id=user.id)
        .order_by(WorkoutSession.date.desc(), WorkoutSession.id.desc()).limit(HISTORY_SESSIONS).all()
    )
    history: dict[str, list[dict]] = {}
    for session in reversed(newest):
        for entry in session.exercises:
            history.setdefault(entry["exercise_id"], []).append(_as_history(entry["sets"]))
    return history


def _next_day(db: Session, user: User, plan: dict) -> str:
    """The day after the one logged last, so the plan is followed in order whatever the weekday."""
    names = [day["name"] for day in plan["days"]]
    last = (
        db.query(WorkoutSession.day_name)
        .filter(WorkoutSession.user_id == user.id, WorkoutSession.day_name.in_(names))
        .order_by(WorkoutSession.date.desc(), WorkoutSession.id.desc()).first()
    )
    return names[(names.index(last[0]) + 1) % len(names)] if last else names[0]


def _exercise_view(exercise: dict) -> dict:
    shown = ("id", "name", "cues", "instructions", "primary_muscles", "equipment", "images")
    demo_url = DEMO_SEARCH_URL + urlencode({"search_query": exercise["demo_query"]})
    return {**{key: exercise[key] for key in shown}, "demo_url": demo_url}


def plan_view(db: Session, user: User, row: WorkoutPlan) -> dict:
    """The plan with what the screen needs for each slot: the exercise, the person's thumb on it,
    and what to aim for next from their own log."""
    library, ratings, history = load_exercises(), ratings_of(db, user), history_by_exercise(db, user)

    def slot_view(slot: dict) -> dict:
        exercise_id = slot["exercise_id"]
        return {
            **slot,
            "exercise": _exercise_view(library[exercise_id]),
            "rating": RATING_NAMES.get(ratings.get(exercise_id)),
            "targets": workouts.next_targets(slot, history.get(exercise_id, [])),
        }

    days = [{**day, "slots": [slot_view(slot) for slot in day["slots"]]} for day in row.plan["days"]]
    return {**row.plan, "days": days, "next_day": _next_day(db, user, row.plan)}


def session_view(session: WorkoutSession) -> dict:
    library = load_exercises()
    exercises = [
        {**entry, "name": library.get(entry["exercise_id"], {}).get("name", entry["exercise_id"])}
        for entry in session.exercises
    ]
    return {"id": session.id, "date": session.date.isoformat(), "day_name": session.day_name, "exercises": exercises}


def planned_days_per_week(db: Session, user: User) -> int:
    """Days in the plan as built, which can be fewer than asked for; the asked number before there is one."""
    row = stored_plan(db, user)
    return row.plan["settings"]["days_per_week"] if row else prefs_of(db, user)["days_per_week"]


def export_of(db: Session, user: User) -> dict:
    row = stored_plan(db, user)
    sessions = db.query(WorkoutSession).filter_by(user_id=user.id).order_by(WorkoutSession.date, WorkoutSession.id)
    return {
        "preferences": prefs_of(db, user),
        "exercise_ratings": [
            {"exercise_id": exercise_id, "rating": RATING_NAMES[liked]}
            for exercise_id, liked in ratings_of(db, user).items()
        ],
        "plan": row.plan if row else None,
        "workouts": [session_view(session) for session in sessions],
    }
