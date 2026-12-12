"""Workout planner core: plan generation, exercise swaps, double progression and consistency.

Pure functions. The only I/O is the cached read of data/exercises.json (built by scripts/build_exercises.py).

A plan is a plain JSON-safe dict:
    {"days": [{"name", "slots": [{"slot_id", "pattern", "exercise_id", "sets", "rep_min", "rep_max",
                                  "rest_seconds"}]}],
     "weekly_sets_by_muscle": {muscle: sets},       # every key of MAJOR_MUSCLES, counted with PATTERN_CREDIT
     "weekly_set_target": {"min", "max"},           # "max" is enforced, "min" is what to aim for
     "settings": {"experience", "days_per_week", "goal", "is_minor"},
     "notes": [str]}
A slot's "pattern" is the pattern of the exercise in it, which differs from the template's when the
equipment had nothing for the template's pattern and a related one was used instead.
"""

import copy
import itertools
import json
import math
from collections import Counter
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path
from types import MappingProxyType

from workout_templates import FALLBACK_PATTERNS, SPLITS

DATA_PATH = Path(__file__).parent / "data" / "exercises.json"

EXPERIENCE_LEVELS = ("none", "beginner", "intermediate", "advanced")
GOALS = ("cut", "maintain", "bulk", "general")
EQUIPMENT_CLASSES = ("bodyweight", "dumbbell", "barbell", "machine", "cable", "kettlebell", "band", "other")
LEVEL_RANK = {"beginner": 0, "intermediate": 1, "expert": 2}

# Multi-joint patterns: programmed first, heavier and with longer rests than single-joint work.
COMPOUND_PATTERNS = frozenset(
    {"squat", "hinge", "lunge", "push_horizontal", "push_vertical", "pull_horizontal", "pull_vertical"}
)
LOWER_BODY_PATTERNS = frozenset({"squat", "hinge", "lunge"})
# Held for time, not counted in reps, so it cannot fill a slot with a rep range (carries are left out of
# the templates for the same reason). Both stay in the library for a later timed-slot feature.
TIMED_EXERCISE_IDS = frozenset({"Plank"})

# Weekly hard sets per major muscle: (target minimum, enforced maximum). Useful volume grows with training
# age; low-frequency or limited-equipment plans may land under the minimum.
WEEKLY_SETS_RANGE = {"none": (4, 8), "beginner": (6, 10), "intermediate": (10, 16), "advanced": (12, 20)}
# Past roughly 20 weekly sets per muscle the extra growth is small and the recovery cost is not.
HARD_WEEKLY_SET_CAP = 20
# Recovery is reduced in a calorie deficit, and general fitness does not need maximal volume.
GOAL_VOLUME_FACTOR = {"cut": 0.8, "maintain": 1.0, "bulk": 1.0, "general": 0.8}
# A lift trains its assisting muscles less directly than its prime mover, so it counts as half a set there.
ASSIST_SET_CREDIT = 0.5
# Sets per exercise: 2-3 is enough stimulus for new lifters; experienced lifters need more to progress.
COMPOUND_SETS = {"none": 2, "beginner": 3, "intermediate": 3, "advanced": 4}
ISOLATION_SETS = {"none": 2, "beginner": 2, "intermediate": 3, "advanced": 3}
# Fewer exercises per session for newer lifters: practice of the main lifts matters more than variety.
EXERCISES_PER_DAY = {"none": 4, "beginner": 5, "intermediate": 6, "advanced": 7}
# Hypertrophy rep ranges. Newer lifters stay a little higher on compounds so technique sets the limit.
COMPOUND_REPS = {"none": (8, 12), "beginner": (8, 12), "intermediate": (6, 10), "advanced": (6, 10)}
# Single-joint lifts load joints awkwardly when heavy, so they are trained lighter for more reps.
ISOLATION_REPS = (10, 15)
# Longer rests keep performance up on heavy multi-joint sets; small muscles recover faster.
REST_SECONDS_COMPOUND = 150
REST_SECONDS_ISOLATION = 75
# The hardest library level each experience may be given; people new to training get beginner lifts first.
MAX_LEVEL = {"none": "intermediate", "beginner": "intermediate", "intermediate": "expert", "advanced": "expert"}
EASIEST_FIRST_EXPERIENCE = frozenset({"none"})
# Newer lifters repeat the same lift across the week to learn it; experienced lifters rotate for variety.
ROTATING_EXPERIENCE = frozenset({"intermediate", "advanced"})
# When volume has to come down, direct work is trimmed to this many sets before anything goes lower.
COMFORTABLE_MIN_SETS = 2

# Ages 13-17: technique and supervision first, so no advanced lifts, no sets under 8 reps, moderate volume.
MINOR_MAX_LEVEL = "intermediate"
MINOR_COMPOUND_REPS = (8, 12)
MINOR_WEEKLY_SET_CAP = 10
MINOR_MAX_SETS = 3
MINOR_MAX_EXERCISES_PER_DAY = 5
MINOR_NOTES = (
    "Technique comes first: learn each movement with a light weight before adding load.",
    "Train with a coach, parent or other qualified adult supervising.",
    "This plan leaves out advanced lifts and heavy low-rep sets on purpose.",
)

# Double progression. Steps are the smallest jump most gyms allow, to keep progress slow and repeatable.
UPPER_BODY_STEP_KG = 2.5
LOWER_BODY_STEP_KG = 5.0
DUMBBELL_ISOLATION_STEP_KG = 1.0
# A first session should stop this many reps short of failure: enough to learn the lift, easy to repeat.
STARTING_REPS_IN_RESERVE = 2
# Fewer total reps this many sessions running, at the same weight, is treated as accumulated fatigue.
STALL_SESSIONS = 2
# A reset of about 10% is light enough to recover on and heavy enough to keep the habit.
RESET_FRACTION = 0.10
WEIGHT_ROUNDING_KG = 0.5
# A week still counts towards the streak with one planned session missed: life happens.
STREAK_GRACE_SESSIONS = 1

MAJOR_MUSCLES = ("chest", "back", "shoulders", "biceps", "triceps", "quads", "hamstrings", "glutes", "calves", "core")
# Weekly volume one set of each pattern gives each major muscle: a full set for the prime mover and
# ASSIST_SET_CREDIT for the muscles that help. Counted per pattern, not per exercise, so a swap never
# changes the week's volume.
PATTERN_CREDIT = {
    "squat": {"quads": 1, "glutes": ASSIST_SET_CREDIT},
    "lunge": {"quads": 1, "glutes": ASSIST_SET_CREDIT},
    "hinge": {"hamstrings": 1, "glutes": ASSIST_SET_CREDIT},
    "push_horizontal": {"chest": 1, "shoulders": ASSIST_SET_CREDIT, "triceps": ASSIST_SET_CREDIT},
    "push_vertical": {"shoulders": 1, "triceps": ASSIST_SET_CREDIT},
    "pull_horizontal": {"back": 1, "biceps": ASSIST_SET_CREDIT},
    "pull_vertical": {"back": 1, "biceps": ASSIST_SET_CREDIT},
    "core": {"core": 1}, "calves": {"calves": 1}, "biceps": {"biceps": 1}, "triceps": {"triceps": 1},
    "shoulders_isolation": {"shoulders": 1}, "chest_isolation": {"chest": 1}, "glutes_isolation": {"glutes": 1},
    "hamstrings_isolation": {"hamstrings": 1}, "quads_isolation": {"quads": 1}, "carry": {},
}

SHOWING_UP = "Showing up matters most."


@dataclass(frozen=True)
class _Chooser:
    """Everything that decides which exercise fills a slot."""

    equipment: frozenset[str]
    liked: frozenset[str]
    disliked: frozenset[str]
    max_level: str
    easiest_first: bool
    rotate: bool


@lru_cache(maxsize=1)
def load_exercises() -> Mapping[str, dict]:
    """The exercise library keyed by id, in preference order. Treat the entries as read-only."""
    with DATA_PATH.open(encoding="utf-8") as file:
        return MappingProxyType({exercise["id"]: exercise for exercise in json.load(file)["exercises"]})


def _exercise(exercise_id: str) -> dict:
    try:
        return load_exercises()[exercise_id]
    except KeyError:
        raise ValueError(f"unknown exercise id: {exercise_id!r}") from None


def _candidates(pattern: str, equipment: Iterable[str], *, blocked: Collection[str], max_level: str) -> list[dict]:
    """Rep-based exercises of a pattern that fit the equipment, in preference order."""
    allowed = {*equipment, "bodyweight"}
    return [
        exercise for exercise in load_exercises().values()
        if exercise["pattern"] == pattern and exercise["equipment"] in allowed
        and exercise["id"] not in blocked and exercise["id"] not in TIMED_EXERCISE_IDS
        and LEVEL_RANK[exercise["level"]] <= LEVEL_RANK[max_level]
    ]


def _max_level(experience: str, is_minor: bool) -> str:
    return min(MAX_LEVEL[experience], MINOR_MAX_LEVEL, key=LEVEL_RANK.get) if is_minor else MAX_LEVEL[experience]


def _pick(pattern: str, chooser: _Chooser, used_today: Collection[str], week_counts: Mapping[str, int]) -> dict | None:
    """Best exercise for a slot, falling back to a related pattern when the equipment has nothing."""

    def rank(exercise: dict) -> tuple:
        repeats = week_counts[exercise["id"]] if chooser.rotate else 0
        level = LEVEL_RANK[exercise["level"]] if chooser.easiest_first else 0
        return (exercise["id"] not in chooser.liked, repeats, level)

    for option in (pattern, *FALLBACK_PATTERNS.get(pattern, ())):
        pool = _candidates(option, chooser.equipment, blocked={*chooser.disliked, *used_today},
                           max_level=chooser.max_level)
        if pool:
            return min(pool, key=rank)  # min keeps library order on ties
    return None


def _slot(exercise: dict, experience: str, is_minor: bool) -> dict:
    is_compound = exercise["pattern"] in COMPOUND_PATTERNS
    sets = (COMPOUND_SETS if is_compound else ISOLATION_SETS)[experience]
    rep_min, rep_max = COMPOUND_REPS[experience] if is_compound else ISOLATION_REPS
    if is_minor:
        sets = min(sets, MINOR_MAX_SETS)
        rep_min, rep_max = MINOR_COMPOUND_REPS if is_compound else ISOLATION_REPS
    return {
        "pattern": exercise["pattern"], "exercise_id": exercise["id"], "sets": sets, "rep_min": rep_min,
        "rep_max": rep_max, "rest_seconds": REST_SECONDS_COMPOUND if is_compound else REST_SECONDS_ISOLATION,
    }


def _weekly_sets(days: list[dict]) -> dict[str, float]:
    totals = dict.fromkeys(MAJOR_MUSCLES, 0.0)
    for day in days:
        for slot in day["slots"]:
            for muscle, credit in PATTERN_CREDIT[slot["pattern"]].items():
                totals[muscle] += credit * slot["sets"]
    return totals


def _drop_one_set(days: list[dict], muscle: str) -> list[dict]:
    """Take one set off the slot that can best spare it; a slot left with no sets is removed."""

    def priority(slot: dict) -> tuple:
        credit = PATTERN_CREDIT[slot["pattern"]].get(muscle, 0)
        if slot["sets"] > COMFORTABLE_MIN_SETS:  # direct work first, then the lifts that only assist
            return (credit > 0, 1, credit, slot["sets"])
        return (credit > 0, 0, slot["sets"], credit)

    # Ties go to the later slot of the later day: accessories give way before the main lifts.
    ranked = [(priority(slot), s, d) for d, day in enumerate(days) for s, slot in enumerate(day["slots"])]
    _, target_slot, target_day = max(ranked)
    trimmed = []
    for d, day in enumerate(days):
        slots = [{**slot, "sets": slot["sets"] - ((d, s) == (target_day, target_slot))}
                 for s, slot in enumerate(day["slots"])]
        trimmed.append({**day, "slots": [slot for slot in slots if slot["sets"] > 0]})
    return trimmed


def _trim_to_cap(days: list[dict], cap: float) -> list[dict]:
    """Remove sets, most over-trained muscle first, until no major muscle is above the weekly cap."""
    while True:
        totals = _weekly_sets(days)
        worst = max(MAJOR_MUSCLES, key=totals.get)
        if totals[worst] <= cap:
            return days
        days = _drop_one_set(days, worst)


def _validate(experience: str, days_per_week: int, equipment: Collection[str], goal: str) -> None:
    if experience not in EXPERIENCE_LEVELS:
        raise ValueError(f"experience must be one of {EXPERIENCE_LEVELS}, got {experience!r}")
    if goal not in GOALS:
        raise ValueError(f"goal must be one of {GOALS}, got {goal!r}")
    if days_per_week not in SPLITS:
        raise ValueError(f"days_per_week must be {min(SPLITS)}-{max(SPLITS)}, got {days_per_week!r}")
    unknown = sorted(set(equipment) - set(EQUIPMENT_CLASSES))
    if unknown:
        raise ValueError(f"unknown equipment {unknown}; use {EQUIPMENT_CLASSES}")


def generate_plan(
    *, experience: str, days_per_week: int, equipment: Collection[str], goal: str,
    liked: Collection[str] = (), disliked: Collection[str] = (), is_minor: bool = False,
) -> dict:
    """Build a weekly plan (shape in the module docstring). Same inputs always give the same plan.

    `equipment` is the set of EQUIPMENT_CLASSES the user has; bodyweight is always allowed. `disliked`
    exercise ids are never used and `liked` ones are chosen first wherever they fit a slot.
    """
    _validate(experience, days_per_week, equipment, goal)
    chooser = _Chooser(
        equipment=frozenset(equipment), liked=frozenset(liked), disliked=frozenset(disliked),
        max_level=_max_level(experience, is_minor), easiest_first=experience in EASIEST_FIRST_EXPERIENCE,
        rotate=experience in ROTATING_EXPERIENCE,
    )
    slots_per_day = EXERCISES_PER_DAY[experience]
    target_min, cap = WEEKLY_SETS_RANGE[experience]
    cap = math.floor(min(cap, HARD_WEEKLY_SET_CAP) * GOAL_VOLUME_FACTOR[goal])
    if is_minor:
        slots_per_day, cap = min(slots_per_day, MINOR_MAX_EXERCISES_PER_DAY), min(cap, MINOR_WEEKLY_SET_CAP)

    week_counts: Counter[str] = Counter()
    days = []
    for name, patterns in SPLITS[days_per_week]:
        chosen: list[dict] = []
        for pattern in patterns[:slots_per_day]:
            exercise = _pick(pattern, chooser, [e["id"] for e in chosen], week_counts)
            if exercise:
                chosen.append(exercise)
        week_counts.update(exercise["id"] for exercise in chosen)
        days.append({"name": name, "slots": [_slot(exercise, experience, is_minor) for exercise in chosen]})

    days = [
        {"name": day["name"], "slots": [{"slot_id": f"d{d}s{s}", **slot} for s, slot in enumerate(day["slots"], 1)]}
        for d, day in enumerate(_trim_to_cap(days, cap), 1)
    ]
    return {
        "days": days,
        "weekly_sets_by_muscle": _weekly_sets(days),
        "weekly_set_target": {"min": min(target_min, cap), "max": cap},
        "settings": {"experience": experience, "days_per_week": days_per_week, "goal": goal, "is_minor": is_minor},
        "notes": list(MINOR_NOTES) if is_minor else [],
    }


def swap_exercise(
    plan: dict, slot_id: str, *, equipment: Collection[str],
    liked: Collection[str] = (), disliked: Collection[str] = (), exclude: Collection[str] = (),
) -> dict:
    """Return a new plan with the slot's exercise replaced by the next-best one of the same pattern.

    Next-best means liked exercises first, then library order. Pass the ids already offered for this slot
    in `exclude` to walk down the list without going back; ValueError is raised once nothing is left (or
    the slot does not exist). The plan's level rules (minor, experience) still apply, and sets, reps and
    weekly volume are unchanged.
    """
    day = next((d for d in plan["days"] if any(s["slot_id"] == slot_id for s in d["slots"])), None)
    if day is None:
        raise ValueError(f"no slot {slot_id!r} in this plan")
    slot = next(s for s in day["slots"] if s["slot_id"] == slot_id)
    settings = plan["settings"]
    pool = _candidates(
        slot["pattern"], equipment, max_level=_max_level(settings["experience"], settings["is_minor"]),
        blocked={*disliked, *exclude, *(s["exercise_id"] for s in day["slots"])},
    )
    if not pool:
        raise ValueError(f"no other {slot['pattern']} exercise fits this equipment for slot {slot_id!r}")

    replacement = min(pool, key=lambda exercise: exercise["id"] not in liked)["id"]  # min keeps library order

    new_plan = copy.deepcopy(plan)
    days = [
        {**d, "slots": [{**s, "exercise_id": replacement} if s["slot_id"] == slot_id else s for s in d["slots"]]}
        for d in new_plan["days"]
    ]
    return {**new_plan, "days": days}


def alternatives(
    exercise_id: str, *, equipment: Collection[str], disliked: Collection[str] = (), limit: int = 5
) -> list[dict]:
    """Up to `limit` library entries (copies) of the same pattern that fit the equipment, best first."""
    pattern = _exercise(exercise_id)["pattern"]
    pool = _candidates(pattern, equipment, blocked={*disliked, exercise_id}, max_level="expert")
    return copy.deepcopy(pool[:limit])


def _weight_step(exercise: dict) -> float:
    if exercise["equipment"] == "dumbbell" and exercise["pattern"] not in COMPOUND_PATTERNS:
        return DUMBBELL_ISOLATION_STEP_KG
    return LOWER_BODY_STEP_KG if exercise["pattern"] in LOWER_BODY_PATTERNS else UPPER_BODY_STEP_KG


def _is_stalling(sessions: list[dict]) -> bool:
    """True when total reps fell STALL_SESSIONS sessions running without the weight changing."""
    recent = sessions[-(STALL_SESSIONS + 1):]
    totals = [sum(session["reps"]) for session in recent]
    return (
        len(recent) > STALL_SESSIONS
        and len({session["weight_kg"] for session in recent}) == 1
        and all(later < earlier for earlier, later in itertools.pairwise(totals))
    )


def next_targets(slot: dict, history: list[dict]) -> dict:
    """Double progression: what to load and aim for next session.

    `history` holds the past sessions of the slot's exercise, newest last, each
    {"weight_kg": float | None, "reps": [int, ...]}; None means no added weight. Returns
    {"weight_kg", "target_reps": [reps per set], "message"}; weight_kg is None before any session.
    """
    step = _weight_step(_exercise(slot["exercise_id"]))
    sessions = [session for session in history if session.get("reps")]
    opening_reps = [slot["rep_min"]] * slot["sets"]
    if not sessions:
        message = (f"Pick a weight you could lift about {STARTING_REPS_IN_RESERVE} reps more than the target. "
                   f"Starting light is fine. {SHOWING_UP}")
        return {"weight_kg": None, "target_reps": opening_reps, "message": message}

    last_reps = list(sessions[-1]["reps"])
    weight = sessions[-1]["weight_kg"] or 0
    if min(last_reps) >= slot["rep_max"]:
        message = (f"Every set reached {slot['rep_max']} reps, so add {step:g} kg and aim for {slot['rep_min']}. "
                   "Small jumps you can repeat beat big ones.")
        return {"weight_kg": weight + step, "target_reps": opening_reps, "message": message}
    stalling = _is_stalling(sessions)
    if stalling and weight:
        reset = round(weight * (1 - RESET_FRACTION) / WEIGHT_ROUNDING_KG) * WEIGHT_ROUNDING_KG
        message = (f"Reps have dipped {STALL_SESSIONS} sessions running, which usually means fatigue, not failure. "
                   f"Drop to about {reset:g} kg and build back up, or hold at {weight:g} kg. {SHOWING_UP}")
        return {"weight_kg": reset, "target_reps": opening_reps, "message": message}
    if stalling:  # nothing to take off the bar, so hold
        message = f"Reps have dipped lately, which usually means fatigue. Just match your last session. {SHOWING_UP}"
        return {"weight_kg": weight, "target_reps": last_reps, "message": message}

    lowest = last_reps.index(min(last_reps))
    target_reps = [reps + (index == lowest) for index, reps in enumerate(last_reps)]
    message = f"Same weight, and aim for one more rep on your lowest set. Small steps add up. {SHOWING_UP}"
    return {"weight_kg": weight, "target_reps": target_reps, "message": message}


def _week_start(day: date) -> date:
    return day - timedelta(days=day.weekday())


def consistency(sessions_dates: Iterable[date], planned_days_per_week: int, today: date) -> dict:
    """Sessions this week (Monday to Sunday) and the streak of weeks that met the target.

    The target is one session under the plan (at least one). The current week adds to the streak once it
    meets the target and never breaks it before it ends. Several sessions on one date count once.
    """
    target = max(1, planned_days_per_week - STREAK_GRACE_SESSIONS)
    past_dates = {day for day in sessions_dates if day <= today}
    per_week = Counter(_week_start(day) for day in past_dates)
    this_week = _week_start(today)
    done = per_week[this_week]
    streak = int(done >= target)
    week = this_week - timedelta(weeks=1)
    while per_week[week] >= target:
        streak += 1
        week -= timedelta(weeks=1)

    if done >= planned_days_per_week:
        message = "Every planned session done this week. Enjoy the rest."
    elif streak >= 2:
        message = f"{streak} weeks in a row. That consistency is what gets results."
    elif done:
        message = f"{done} of {planned_days_per_week} done this week. Every session counts."
    elif past_dates:
        message = "A new week is a fresh start. One session gets you rolling."
    else:
        message = "The first session is the hardest one to start. Any day works."
    return {"sessions_this_week": done, "target_sessions": target, "streak_weeks": streak, "message": message}
