"""Workout planner core: plan generation and exercise swaps.

Pure functions. The exercise library is read (and cached) by exercise_library.py and progression lives in
workout_progress.py; everything public is importable from this module (see __all__).

A plan is a plain JSON-safe dict:
    {"days": [{"name", "slots": [{"slot_id", "pattern", "exercise_id", "sets", "rep_min", "rep_max",
                                  "rest_seconds"}]}],
     "weekly_sets_by_muscle": {muscle: sets},       # every key of MAJOR_MUSCLES, counted with PATTERN_CREDIT
     "weekly_set_target": {"min", "max"},           # "max" is enforced, "min" is what to aim for
     "settings": {"experience", "days_per_week", "goal", "is_minor"},   # days_per_week = days actually planned
     "notes": [str]}                                # plain-language caveats, see generate_plan
A slot's "pattern" is the pattern of the exercise in it, which differs from the template's when the
equipment had nothing for the template's pattern and a related one was used instead.
"""

import copy
import math
from collections import Counter
from collections.abc import Collection, Mapping
from dataclasses import dataclass

from exercise_library import LEVEL_RANK, check_equipment, get_exercise, load_exercises
from workout_progress import consistency, next_targets
from workout_templates import FALLBACK_PATTERNS, SPLITS

__all__ = ["alternatives", "consistency", "generate_plan", "load_exercises", "next_targets", "swap_exercise"]

EXPERIENCE_LEVELS = ("none", "beginner", "intermediate", "advanced")
GOALS = ("cut", "maintain", "bulk", "general")

# Held for time, not counted in reps, so it cannot fill a slot with a rep range (carries are left out of
# the templates for the same reason). Both stay in the library for a later timed-slot feature.
TIMED_EXERCISE_IDS = frozenset({"Plank"})

# Weekly hard sets per major muscle: (target minimum, enforced maximum). Useful volume grows with training
# age; low-frequency or limited-equipment plans may land under the minimum, and say so in their notes.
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

# Major muscles, with the plain name plan notes use for the work that trains each one.
MUSCLE_WORK = {
    "chest": "chest", "back": "pulling", "shoulders": "shoulder", "biceps": "biceps", "triceps": "triceps",
    "quads": "quad", "hamstrings": "hamstring", "glutes": "glute", "calves": "calf", "core": "core",
}
MAJOR_MUSCLES = tuple(MUSCLE_WORK)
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
# Equipment a plan note may suggest when work is missing, cheapest and smallest first.
EQUIPMENT_LABEL = {
    "band": "a resistance band", "pullup_bar": "a pull-up bar", "dumbbell": "dumbbells",
    "kettlebell": "a kettlebell", "barbell": "a barbell", "cable": "a cable machine", "machine": "gym machines",
}
MAX_EQUIPMENT_SUGGESTIONS = 2


@dataclass(frozen=True)
class _Chooser:
    """Everything that decides which exercise fills a slot."""

    equipment: frozenset[str]
    liked: frozenset[str]
    disliked: frozenset[str]
    max_level: str
    easiest_first: bool
    rotate: bool


def _candidates(pattern: str, equipment: Collection[str], *, blocked: Collection[str], max_level: str) -> list[dict]:
    """Rep-based exercises of a pattern that fit the equipment, in preference order."""
    allowed = {*equipment, "bodyweight"}
    return [
        exercise for exercise in load_exercises().values()
        if exercise["pattern"] == pattern and exercise["equipment"] in allowed
        and exercise["id"] not in blocked and exercise["id"] not in TIMED_EXERCISE_IDS
        and LEVEL_RANK[exercise["level"]] <= LEVEL_RANK[max_level]
    ]


def _swap_options(pattern: str, equipment: Collection[str], *, liked: Collection[str], blocked: Collection[str],
                  max_level: str) -> list[dict]:
    """What a swap may offer, best first: liked exercises, then library order (the sort is stable)."""
    pool = _candidates(pattern, equipment, blocked=blocked, max_level=max_level)
    return sorted(pool, key=lambda exercise: exercise["id"] not in liked)


def _max_level(experience: str, is_minor: bool) -> str:
    if experience not in EXPERIENCE_LEVELS:
        raise ValueError(f"experience must be one of {EXPERIENCE_LEVELS}, got {experience!r}")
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
    is_compound = exercise["is_compound"]
    sets = (COMPOUND_SETS if is_compound else ISOLATION_SETS)[experience]
    rep_min, rep_max = COMPOUND_REPS[experience] if is_compound else ISOLATION_REPS
    if is_minor:
        sets = min(sets, MINOR_MAX_SETS)
        rep_min, rep_max = MINOR_COMPOUND_REPS if is_compound else ISOLATION_REPS
    return {
        "pattern": exercise["pattern"], "exercise_id": exercise["id"], "sets": sets, "rep_min": rep_min,
        "rep_max": rep_max, "rest_seconds": REST_SECONDS_COMPOUND if is_compound else REST_SECONDS_ISOLATION,
    }


def _build_days(templates: list[tuple], chooser: _Chooser, experience: str, is_minor: bool) -> tuple[list, list]:
    """Fill each day's template. Returns the days worth training and every pattern nothing could fill."""
    week_counts: Counter[str] = Counter()
    days, left_out = [], []
    for name, patterns in templates:
        chosen: list[dict] = []
        for pattern in patterns:
            exercise = _pick(pattern, chooser, [e["id"] for e in chosen], week_counts)
            if exercise:
                chosen.append(exercise)
            else:
                left_out.append(pattern)
        if any(exercise["is_compound"] for exercise in chosen):  # accessories alone do not make a training day
            week_counts.update(exercise["id"] for exercise in chosen)
            days.append({"name": name, "slots": [_slot(exercise, experience, is_minor) for exercise in chosen]})
    return days, left_out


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

    # Ties go to the slot furthest down its day (accessories give way before main lifts), then the later day.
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


def _join(words: list[str]) -> str:
    return " and ".join(filter(None, [", ".join(words[:-1]), words[-1]]))


def _equipment_hint(patterns: Collection[str], chooser: _Chooser) -> str:
    """Names equipment the user lacks that has an exercise for these patterns, or says nothing."""
    options = {option for pattern in patterns for option in (pattern, *FALLBACK_PATTERNS.get(pattern, ()))}

    def helps(equipment: str) -> bool:
        return any(
            exercise["equipment"] == equipment for option in options
            for exercise in _candidates(option, [equipment], blocked=chooser.disliked, max_level=chooser.max_level)
        )

    fixes = [label for equipment, label in EQUIPMENT_LABEL.items()
             if equipment not in chooser.equipment and helps(equipment)][:MAX_EQUIPMENT_SUGGESTIONS]
    return f" {' or '.join(fixes).capitalize()} would fix that." if fixes else ""


def _gap_notes(left_out: Collection[str], totals: Mapping[str, float], target_min: int, chooser: _Chooser) -> list:
    """One note per kind of work nothing could fill, then one naming every other muscle under the target."""
    notes, explained = [], set()
    for muscle, work in MUSCLE_WORK.items():
        patterns = {pattern for pattern in left_out if PATTERN_CREDIT[pattern].get(muscle) == 1}
        if not patterns:
            continue
        explained.add(muscle)
        if totals[muscle]:
            gap = f"Some {work} work was left out because nothing else fits your equipment and dislikes."
        else:
            gap = f"No {work} exercise fits your equipment and dislikes, so {work} work is missing from this plan."
        notes.append(gap + _equipment_hint(patterns, chooser))
    low = [muscle for muscle in MAJOR_MUSCLES if totals[muscle] < target_min and muscle not in explained]
    if low:
        notes.append(f"{_join(low).capitalize()}: fewer weekly sets than the {target_min} this plan aims for. "
                     "That still builds strength; more training days or equipment would close the gap.")
    return notes


def generate_plan(
    *, experience: str, days_per_week: int, equipment: Collection[str], goal: str,
    liked: Collection[str] = (), disliked: Collection[str] = (), is_minor: bool = False,
) -> dict:
    """Build a weekly plan (shape in the module docstring). Same inputs always give the same plan.

    `equipment` is the set of EQUIPMENT_CLASSES the user has; bodyweight is always allowed. `disliked`
    exercise ids are never used and `liked` ones are chosen first wherever they fit a slot.

    A day with no main (compound) lift left is dropped, so the plan can have fewer days than asked for;
    settings["days_per_week"] is the number actually planned. `notes` says, in plain language, which days
    were dropped, which work nothing could fill and which muscles sit under the weekly target. Raises
    ValueError for invalid inputs and when no day at all can be built.
    """
    if goal not in GOALS:
        raise ValueError(f"goal must be one of {GOALS}, got {goal!r}")
    if days_per_week not in SPLITS:
        raise ValueError(f"days_per_week must be {min(SPLITS)}-{max(SPLITS)}, got {days_per_week!r}")
    check_equipment(equipment)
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
    target_min = min(target_min, cap)

    templates = [(name, patterns[:slots_per_day]) for name, patterns in SPLITS[days_per_week]]
    built, left_out = _build_days(templates, chooser, experience, is_minor)
    if not built:
        raise ValueError("no main lift fits this equipment and these dislikes, so there is no plan to build")
    days = [
        {"name": day["name"], "slots": [{"slot_id": f"d{d}s{s}", **slot} for s, slot in enumerate(day["slots"], 1)]}
        for d, day in enumerate((day for day in _trim_to_cap(built, cap) if day["slots"]), 1)
    ]
    totals = _weekly_sets(days)
    dropped = [name for name, _ in templates if name not in {day["name"] for day in days}]
    notes = list(MINOR_NOTES) if is_minor else []
    if dropped:
        notes.append(f"No main lift fits your equipment and dislikes on {_join(dropped)}, so this plan has "
                     f"{len(days)} training days instead of {days_per_week}.")
    return {
        "days": days,
        "weekly_sets_by_muscle": totals,
        "weekly_set_target": {"min": target_min, "max": cap},
        "settings": {"experience": experience, "days_per_week": len(days), "goal": goal, "is_minor": is_minor},
        "notes": [*notes, *_gap_notes(left_out, totals, target_min, chooser)],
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
    check_equipment(equipment)
    day = next((d for d in plan["days"] if any(s["slot_id"] == slot_id for s in d["slots"])), None)
    if day is None:
        raise ValueError(f"no slot {slot_id!r} in this plan")
    slot = next(s for s in day["slots"] if s["slot_id"] == slot_id)
    settings = plan["settings"]
    options = _swap_options(
        slot["pattern"], equipment, liked=liked, max_level=_max_level(settings["experience"], settings["is_minor"]),
        blocked={*disliked, *exclude, *(s["exercise_id"] for s in day["slots"])},
    )
    if not options:
        raise ValueError(f"no other {slot['pattern']} exercise fits this equipment for slot {slot_id!r}")

    new_plan = copy.deepcopy(plan)
    days = [
        {**d, "slots": [{**s, "exercise_id": options[0]["id"]} if s["slot_id"] == slot_id else s for s in d["slots"]]}
        for d in new_plan["days"]
    ]
    return {**new_plan, "days": days}


def alternatives(
    exercise_id: str, *, equipment: Collection[str], experience: str = "none", is_minor: bool = True,
    liked: Collection[str] = (), disliked: Collection[str] = (), limit: int = 5,
) -> list[dict]:
    """Up to `limit` library entries (copies) a swap could put in place of this exercise, in swap order.

    The level cap is the one swap_exercise applies. The defaults are the strictest cap, so pass the plan's
    settings to list everything that user may be given. A swap also skips exercises already in the same
    day, which this function cannot know.
    """
    check_equipment(equipment)
    options = _swap_options(
        get_exercise(exercise_id)["pattern"], equipment, liked=liked, blocked={*disliked, exercise_id},
        max_level=_max_level(experience, is_minor),
    )
    return copy.deepcopy(options[:limit])
