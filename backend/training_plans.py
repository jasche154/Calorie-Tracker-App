"""Each person's training state on top of the pure planner in workouts.py: their preferences,
their thumbs up and down, the plan stored for them, and how that plan is shown."""
from urllib.parse import urlencode

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import auth
import workouts
from exercise_library import load_exercises
from models import ExercisePref, Profile, TrainingPrefs, User, WorkoutPlan, WorkoutSession, utcnow

# What someone who skipped the questions gets: a plan anyone can start at home.
DEFAULT_PREFS = {"focus": "everything", "experience": "beginner", "days_per_week": 3, "equipment": ["bodyweight"]}
RATING_NAMES = {True: "up", False: "down"}
# A search, never one video: a search keeps working when a video is taken down, and endorses nobody.
DEMO_SEARCH_URL = "https://www.youtube.com/results?"
HISTORY_SESSIONS = 100
THUMBS_SET_ASIDE = (
    "Nothing fits your equipment with every thumbs-down applied, so a few of those exercises are back. "
    "Thumbs can be changed below."
)
# What changed, in the words of "Your plan was rebuilt because ...".
INPUT_CHANGES = {
    "experience": "your experience level changed", "days_per_week": "your training days changed",
    "equipment": "your equipment changed", "goal": "your goal changed", "is_minor": "you turned 18",
}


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


def _build(inputs: dict, thumbs: dict) -> dict:
    try:
        return workouts.generate_plan(**inputs, **thumbs)
    except ValueError:
        # Every main lift that fits was thumbed down. Some of them back, said plainly, beats a
        # dead end: thumbs are changed on the plan, so there has to be one.
        # With no thumbs-down every combination of choices builds a plan
        # (tests/test_api_training.py::test_a_plan_can_always_be_built_when_nothing_is_thumbed_down).
        plan = workouts.generate_plan(**inputs, liked=thumbs["liked"])
        return {**plan, "notes": [*plan["notes"], THUMBS_SET_ASIDE]}


def _swaps_in(row: WorkoutPlan) -> dict[tuple[str, str], list[tuple[str, list[str]]]]:
    """The swaps a person made, by day name and pattern: the exercise they ended on, and what
    that slot had shown before it. One the library has since dropped is still a choice they lose."""
    swaps = {}
    for day in row.plan["days"]:
        for slot in day["slots"]:
            seen = row.offered.get(slot["slot_id"])
            if seen:
                swaps.setdefault((day["name"], slot["pattern"]), []).append((slot["exercise_id"], seen))
    return swaps


def _keep_swaps(old: WorkoutPlan, plan: dict, inputs: dict, thumbs: dict) -> tuple[dict, dict, bool]:
    """Put the person's swaps back into a rebuilt plan wherever it has the same day and pattern
    and the exercise still fits the equipment and level. Returns the plan, what each slot has
    shown, and whether every swap found its place."""
    waiting = _swaps_in(old)
    every_exercise = len(load_exercises())
    offered, days = {}, []
    for day in plan["days"]:
        in_day = {slot["exercise_id"] for slot in day["slots"]}
        slots = []
        for slot in day["slots"]:
            original = slot["exercise_id"]
            fitting = {exercise["id"] for exercise in workouts.alternatives(
                original, equipment=inputs["equipment"], experience=inputs["experience"],
                is_minor=inputs["is_minor"], limit=every_exercise, **thumbs,
            )}
            wanted = waiting.get((day["name"], slot["pattern"]), [])
            swap = next((s for s in wanted if s[0] == original or (s[0] in fitting and s[0] not in in_day)), None)
            if swap:
                exercise_id, seen = swap
                wanted.remove(swap)
                in_day = in_day - {original} | {exercise_id}
                offered[slot["slot_id"]] = [e for e in dict.fromkeys([*seen, original]) if e != exercise_id]
                slot = {**slot, "exercise_id": exercise_id}
            slots.append(slot)
        days.append({**day, "slots": slots})
    return {**plan, "days": days}, offered, not any(waiting.values())


def _rebuild_reason(old: WorkoutPlan, plan: dict, inputs: dict, is_every_swap_kept: bool) -> str | None:
    """One line for the person when a rebuild changed what they see; None when it did not."""
    names = [[day["name"] for day in each["days"]] for each in (old.plan, plan)]
    if is_every_swap_kept and names[0] == names[1]:
        return None
    changes = [words for key, words in INPUT_CHANGES.items() if old.inputs.get(key) != inputs[key]]
    return f"Your plan was rebuilt because {' and '.join(changes) or 'an exercise in it is no longer available'}."


def current_plan(db: Session, user: User, *, rebuild: bool = False) -> WorkoutPlan:
    """The stored plan, so it is the same on every visit; built when missing, out of date or
    asked for. Being asked starts over; going out of date keeps the person's swaps where it can."""
    inputs = plan_inputs(db, user)
    row = stored_plan(db, user)
    if row and not rebuild and _is_usable(row, inputs):
        return row
    thumbs = _liked_and_disliked(db, user)
    plan, offered, reason = _build(inputs, thumbs), {}, None
    if row and not rebuild:
        plan, offered, is_every_swap_kept = _keep_swaps(row, plan, inputs, thumbs)
        reason = _rebuild_reason(row, plan, inputs, is_every_swap_kept)
    if row is None:
        row = WorkoutPlan(user_id=user.id)
        db.add(row)
    # "rebuilt_because" travels with the plan so every screen that loads it can say so once.
    row.inputs, row.plan, row.offered, row.created_at = inputs, {**plan, "rebuilt_because": reason}, offered, utcnow()
    try:
        db.commit()
    except IntegrityError:
        # Two first visits at once (two tabs, a double render): user_id is unique, so the other
        # request's plan is the plan.
        db.rollback()
        row = stored_plan(db, user)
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
    # built_at tells one build of the plan from the next, so "rebuilt because" is shown once per build.
    built_at = row.created_at.isoformat()
    return {**row.plan, "days": days, "next_day": _next_day(db, user, row.plan), "built_at": built_at}


def ratings_view(db: Session, user: User) -> list[dict]:
    """Every exercise the person rated, by name; an exercise the library dropped keeps its id as its name."""
    library = load_exercises()
    rated = [
        {"exercise_id": exercise_id, "name": library.get(exercise_id, {}).get("name", exercise_id),
         "rating": RATING_NAMES[liked]}
        for exercise_id, liked in ratings_of(db, user).items()
    ]
    return sorted(rated, key=lambda rating: rating["name"])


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
    # A plan built from older choices says nothing about this week: until the Train tab has
    # rebuilt it, count against what the person asks for now.
    if row and _is_usable(row, plan_inputs(db, user)):
        return row.plan["settings"]["days_per_week"]
    return prefs_of(db, user)["days_per_week"]


def export_of(db: Session, user: User) -> dict:
    row = stored_plan(db, user)
    sessions = db.query(WorkoutSession).filter_by(user_id=user.id).order_by(WorkoutSession.date, WorkoutSession.id)
    return {
        "preferences": prefs_of(db, user),
        "exercise_ratings": ratings_view(db, user),
        "plan": row.plan if row else None,
        "workouts": [session_view(session) for session in sessions],
    }
