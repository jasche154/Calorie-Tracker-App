"""Session-to-session guidance: double progression for a slot, and a consistency summary. Pure functions."""

import itertools
from collections import Counter
from collections.abc import Iterable
from datetime import date, timedelta

from exercise_library import get_exercise

LOWER_BODY_PATTERNS = frozenset({"squat", "hinge", "lunge"})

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

SHOWING_UP = "Showing up matters most."


def _weight_step(exercise: dict) -> float:
    if exercise["equipment"] == "dumbbell" and not exercise["is_compound"]:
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
    {"weight_kg": float | None, "reps": [int, ...]}; None means it was done without added weight.
    Returns {"weight_kg", "target_reps", "message", "reason", "step_kg"}. `target_reps` always has
    slot["sets"] entries: sets that were not logged are aimed at rep_min, and weight only goes up once
    every planned set reached rep_max. An exercise logged without weight keeps weight_kg None and
    progresses by reps. `reason` names the case ("start", "add_weight", "deload", "hold", "add_rep") and
    `step_kg` is how far weight_kg moved from the last session (0 when it did not), so a screen that
    shows pounds can word the advice in loadable pounds instead of converting the kg message.
    """
    exercise = get_exercise(slot["exercise_id"])
    sets, rep_min, rep_max = slot["sets"], slot["rep_min"], slot["rep_max"]
    if sets < 1:
        raise ValueError(f"a slot needs at least one set, got {sets!r}")
    opening = [rep_min] * sets
    sessions = [session for session in history if session.get("reps")]
    if not sessions:
        message = (f"Pick a weight you could lift about {STARTING_REPS_IN_RESERVE} reps more than the target. "
                   f"Starting light is fine. {SHOWING_UP}")
        return {"weight_kg": None, "target_reps": opening, "message": message, "reason": "start", "step_kg": 0}

    weight = sessions[-1]["weight_kg"]
    logged = sessions[-1]["reps"][:sets]
    reps = [*logged, *opening][:sets]
    topped_out = len(logged) == sets and min(reps) >= rep_max
    if topped_out and weight:
        step = _weight_step(exercise)
        message = (f"Every set reached {rep_max} reps, so add {step:g} kg and aim for {rep_min}. "
                   "Small jumps you can repeat beat big ones.")
        return {"weight_kg": weight + step, "target_reps": opening, "message": message, "reason": "add_weight",
                "step_kg": step}

    stalling = _is_stalling(sessions)
    reset = round((weight or 0) * (1 - RESET_FRACTION) / WEIGHT_ROUNDING_KG) * WEIGHT_ROUNDING_KG
    if stalling and reset < (weight or 0):
        message = (f"Reps have dipped {STALL_SESSIONS} sessions running, which usually means fatigue, not failure. "
                   f"Drop to about {reset:g} kg and build back up, or hold at {weight:g} kg. {SHOWING_UP}")
        return {"weight_kg": reset, "target_reps": opening, "message": message, "reason": "deload",
                "step_kg": reset - weight}
    if stalling:  # no added weight, or too little for a lighter step to exist: hold
        message = f"Reps have dipped lately, which usually means fatigue. Just match your last session. {SHOWING_UP}"
        return {"weight_kg": weight, "target_reps": reps, "message": message, "reason": "hold", "step_kg": 0}

    lowest = reps.index(min(reps))
    target_reps = [count + (index == lowest) for index, count in enumerate(reps)]
    if topped_out:
        message = (f"Every set reached {rep_max} reps. Keep adding a rep, or move to a harder variation "
                   f"when you are ready. {SHOWING_UP}")
    else:
        message = f"Stay at the same load and aim for one more rep on your lowest set. Small steps add up. {SHOWING_UP}"
    return {"weight_kg": weight, "target_reps": target_reps, "message": message, "reason": "add_rep", "step_kg": 0}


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
