"""The weekly check-in: what the last 7 days looked like, and at most one thing to change.

Pure functions, no I/O. The suggestion is picked by a fixed priority order (see weekly_checkin);
every threshold is a named constant below. Where a suggestion rests on a number from
data/guidelines.json it carries that guideline's key, so the app can show the sources.

Rules for the wording: second person, calm, specific, no guilt, never more than one thing to change.
Under 18 nothing here is about losing weight: no weight trend, no calorie or ease-off suggestion,
no maintenance estimate. Eating well under the minimum is the one food-amount suggestion they get,
worded without numbers.
"""

from collections.abc import Iterable, Mapping
from datetime import date, timedelta

from calculator import DAYS_PER_WEEK, GOAL_PACE_PCT_PER_WEEK, KCAL_PER_KG_FAT, MIN_CALORIES, calorie_floor
from workout_progress import STREAK_GRACE_SESSIONS

WINDOW_DAYS = 2 * DAYS_PER_WEEK
# Fewer logged days than this say more about which days were logged than about the week.
MIN_LOGGED_DAYS = 3
# One or two weigh-ins in a week are mostly water; from three the average starts to mean something.
MIN_WEIGH_INS_PER_WEEK = 3
# Under four fifths of the protein target is a gap one food can close; closer than that is portion-size noise.
PROTEIN_LOW_FRACTION = 0.8
# Labels and portion estimates are easily 10% out, so a day only counts as far from target beyond 15%.
CALORIES_FAR_FRACTION = 0.15
# "Consistently" means more than half of the logged days, so one big dinner never triggers it.
CALORIES_FAR_DAY_SHARE = 0.5
# The fastest loss the app ever plans; a trend dropping faster than this gets the ease-off suggestion.
FAST_LOSS_FRACTION_PER_WEEK = GOAL_PACE_PCT_PER_WEEK["cut"]["aggressive"]
FAST_LOSS_GUIDELINE = "cut_pace_aggressive"
# The estimate treats unlogged days as if they looked like the logged ones, so most days must be logged.
ESTIMATE_MIN_LOGGED_DAYS = 10
# A week-to-week trend is easily a quarter of a kilo out from water alone, which is about this much a day.
ESTIMATE_MARGIN_KCAL = 250
# Rounded this coarsely on purpose: finer numbers would claim a precision the estimate does not have.
ESTIMATE_ROUND_TO_KCAL = 50
# Outside this the inputs are wrong (half-logged days, a mistyped weigh-in), so nothing is shown.
ESTIMATE_PLAUSIBLE_KCAL = (1000, 6000)
ESTIMATE_GUIDELINE = "kcal_per_kg_fat"
TRAINING_GUIDELINE = {True: "youth_training_sessions_per_week", False: "training_frequency_per_muscle_per_week"}

KEEP_GOING = {
    "kind": "keep_going",
    "text": "Keep going.",
    "reason": "What you are doing is working as planned. There is nothing to change this week.",
    "guidelines": [],
}
# For someone with no food, weight or training in the week: "working as planned" would be untrue.
NOTHING_YET = {
    "kind": "nothing_yet",
    "text": "Nothing to suggest yet.",
    "reason": "Once there are a few days to look at, a suggestion shows here.",
    "guidelines": [],
}
PARTLY_LOGGED = " If some of those days were only partly logged, ignore this."
ESTIMATE_NOTE = (
    "A rough estimate of your maintenance calories from your own last two weeks: what you logged and how "
    "your weight trend moved. Water weight and missed entries can shift it by a few hundred calories. "
    "It is information only and does not change your targets."
)


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def _between(by_day: Mapping[date, object], last: date, days: int = DAYS_PER_WEEK) -> list:
    """The values of the `days` calendar days ending on `last`, oldest first."""
    first = last - timedelta(days=days - 1)
    return [by_day[day] for day in sorted(by_day) if first <= day <= last]


def weight_trend_change(weights: Mapping[date, float], today: date) -> dict | None:
    """This week's average weigh-in against the week before, or None when either week has too few."""
    this_week = _between(weights, today)
    week_before = _between(weights, today - timedelta(days=DAYS_PER_WEEK))
    if min(len(this_week), len(week_before)) < MIN_WEIGH_INS_PER_WEEK:
        return None
    before = _mean(week_before)
    return {"change_kg": _mean(this_week) - before, "from_kg": before}


def _ease_off(trend: dict | None) -> dict | None:
    if trend is None:
        return None
    # Rounded so that a loss of exactly the limit is not pushed over it by float arithmetic.
    lost_fraction = round(-trend["change_kg"] / trend["from_kg"], 4)
    if lost_fraction <= FAST_LOSS_FRACTION_PER_WEEK:
        return None
    return {
        "kind": "ease_off",
        "text": "Ease off a little: eat closer to your calorie target this week.",
        "reason": (
            f"Your weight trend dropped about {lost_fraction:.1%} of your body weight in a week. Faster than "
            f"about {FAST_LOSS_FRACTION_PER_WEEK:.0%} a week is hard to keep up and costs muscle. "
            "If you did not mean to lose weight this fast, talk to a doctor."
        ),
        "guidelines": [FAST_LOSS_GUIDELINE],
    }


def _log_more(days_logged: int) -> dict | None:
    if days_logged >= MIN_LOGGED_DAYS:
        return None
    logged = "Nothing is logged" if days_logged == 0 else f"{days_logged} of the last {DAYS_PER_WEEK} days are logged"
    return {
        "kind": "log_more",
        "text": "Log your food on a few more days.",
        "reason": (
            f"{logged} so far. From {MIN_LOGGED_DAYS} days there is enough to say something useful about "
            "your week. Rough entries are fine."
        ),
        "guidelines": [],
    }


def _under_minimum(logged: list[dict], minimum: float, sex: str, is_minor: bool) -> dict | None:
    """Most logged days well under the calorie minimum, whatever the goal."""
    # The same margin as for the target: a day a little under the minimum is label and portion noise.
    low_days = sum(day["calories"] < minimum * (1 - CALORIES_FAR_FRACTION) for day in logged)
    if low_days <= len(logged) * CALORIES_FAR_DAY_SHARE:
        return None
    if is_minor:
        return {
            "kind": "under_minimum",
            "text": "Eat a bit more on most days.",
            "reason": (
                f"{low_days} of your {len(logged)} logged days were well short of what a growing body needs. "
                "If eating enough feels hard, talk to a parent or a doctor." + PARTLY_LOGGED
            ),
            # The minimum is an adult number, so its sources are not shown under 18.
            "guidelines": [],
        }
    return {
        "kind": "under_minimum",
        "text": f"Eat more on most days: at least {round(minimum)} kcal.",
        "reason": (
            f"{low_days} of your {len(logged)} logged days were well under {round(minimum)} kcal, the daily "
            "minimum the app uses for you. Eating that little for long costs muscle and energy and is hard "
            "to keep up. If eating more feels hard, talk to a doctor." + PARTLY_LOGGED
        ),
        # When maintenance is the lower number, the sources would show a different one from the text.
        "guidelines": [f"min_calories_{sex}"] if minimum == MIN_CALORIES[sex] else [],
    }


def _protein(average: int, targets: dict) -> dict | None:
    target = targets["protein"]["value"]
    if average >= target * PROTEIN_LOW_FRACTION:
        return None
    return {
        "kind": "protein",
        "text": "Add one protein-rich food to a meal you already eat.",
        "reason": (
            f"On the days you logged, protein averaged {average} g against a target of {round(target)} g. "
            "After showing up, protein is the number that matters most."
        ),
        "guidelines": list(targets["protein"].get("guidelines", [])),
    }


CALORIE_WORDING = {
    ("over", "cut"): ("Bring one meal or snack a day a little closer to your target.", "That slows the pace you picked."),
    ("over", "maintain"): ("Bring one meal or snack a day a little closer to your target.", "Over a few weeks that adds up."),
    ("under", "bulk"): ("Add a snack or a slightly bigger portion on most days.", "That makes gaining hard."),
    ("under", "maintain"): ("Add a snack or a slightly bigger portion on most days.", "That is hard to keep up."),
}


def _calories(logged: list[dict], targets: dict, goal: str) -> dict | None:
    """Calories far from target on most logged days, in a direction that works against the goal."""
    target = targets["calories"]["value"]
    far = {
        "over": sum(day["calories"] > target * (1 + CALORIES_FAR_FRACTION) for day in logged),
        "under": sum(day["calories"] < target * (1 - CALORIES_FAR_FRACTION) for day in logged),
    }
    # Under target on a cut, or over it on a bulk, is not what this suggestion is for.
    against_goal = [direction for direction in far if (direction, goal) in CALORIE_WORDING]
    direction = max(against_goal, key=far.get)
    if far[direction] <= len(logged) * CALORIES_FAR_DAY_SHARE:
        return None
    text, consequence = CALORIE_WORDING[direction, goal]
    reason = (
        f"{far[direction]} of your {len(logged)} logged days were more than {CALORIES_FAR_FRACTION:.0%} "
        f"{direction} your {round(target)} kcal target. {consequence}"
    )
    return {
        "kind": f"calories_{direction}",
        "text": text,
        "reason": reason + (PARTLY_LOGGED if direction == "under" else ""),
        "guidelines": list(targets["calories"].get("guidelines", [])),
    }


def _training(done: int, planned: int | None, is_minor: bool) -> dict | None:
    # The same allowance the streak uses: one session short of the plan is still a good week.
    if planned is None or done >= max(1, planned - STREAK_GRACE_SESSIONS):
        return None
    return {
        "kind": "training",
        "text": "Fit in one more session this week.",
        "reason": f"You trained on {done} of the {planned} days you planned. A short session counts.",
        "guidelines": [TRAINING_GUIDELINE[is_minor]],
    }


def maintenance_estimate(days: Mapping[date, dict], weights: Mapping[date, float], today: date) -> dict | None:
    """What the person's own two weeks suggest their maintenance calories are, as a rough range.

    Average intake, corrected by what the weight trend did (7,700 kcal per kg, as in the calculator).
    None when too few days are logged, the trend is unknown, or the result is not believable.
    """
    logged = _between(days, today, WINDOW_DAYS)
    trend = weight_trend_change(weights, today)
    if len(logged) < ESTIMATE_MIN_LOGGED_DAYS or trend is None:
        return None
    daily_balance = trend["change_kg"] * KCAL_PER_KG_FAT / DAYS_PER_WEEK
    maintenance = _mean([day["calories"] for day in logged]) - daily_balance
    lowest, highest = ESTIMATE_PLAUSIBLE_KCAL
    # The whole range that is shown has to be believable, not only its middle.
    if maintenance - ESTIMATE_MARGIN_KCAL < lowest or maintenance + ESTIMATE_MARGIN_KCAL > highest:
        return None

    def rounded(kcal: float) -> int:
        return round(kcal / ESTIMATE_ROUND_TO_KCAL) * ESTIMATE_ROUND_TO_KCAL

    return {
        "low_kcal": rounded(maintenance - ESTIMATE_MARGIN_KCAL),
        "high_kcal": rounded(maintenance + ESTIMATE_MARGIN_KCAL),
        "note": ESTIMATE_NOTE,
        "guidelines": [ESTIMATE_GUIDELINE],
    }


def weekly_checkin(
    *,
    today: date,
    days: Mapping[date, dict],
    weights: Mapping[date, float],
    workout_dates: Iterable[date],
    targets: dict,
    goal: str,
    sex: str,
    planned_days: int | None,
    is_minor: bool,
    tracks_food: bool = True,
) -> dict:
    """The last 7 days in a few numbers, one suggestion, and the maintenance estimate when there is one.

    `days` maps each day with food logged to its totals ({"calories", "protein"}) and `weights` each
    weigh-in day to kg; both are read over the 14 days ending `today`. `targets` is what
    calculator.calculate_targets returned. `sex` picks the calorie minimum. `planned_days` is None for
    someone who is not training with the app, and `tracks_food` is False for someone who only uses it
    for training.

    The suggestion is the first that applies: ease off (adults losing faster than 1% a week), log more
    days, eating well under the calorie minimum, protein well under target, calories far from target
    against the goal (adults), training short of the plan, and otherwise "keep going" (or "nothing yet"
    when the week is empty).
    """
    logged = _between(days, today)
    trend = None if is_minor else weight_trend_change(weights, today)
    workouts_done = len({day for day in workout_dates if today - timedelta(days=DAYS_PER_WEEK) < day <= today})
    calories = round(_mean([day["calories"] for day in logged])) if logged else None
    protein = round(_mean([day["protein"] for day in logged])) if logged else None
    has_enough_logged = len(logged) >= MIN_LOGGED_DAYS
    has_anything = bool(logged) or trend is not None or workouts_done > 0
    minimum = calorie_floor(sex, targets["tdee"]["value"])
    # "maintain" for an under-18 who picked a cut is already what their targets were worked out for.
    candidates = (
        _ease_off(trend),
        _log_more(len(logged)) if tracks_food else None,
        _under_minimum(logged, minimum, sex, is_minor) if has_enough_logged else None,
        _protein(protein, targets) if has_enough_logged else None,
        _calories(logged, targets, goal) if has_enough_logged and not is_minor else None,
        _training(workouts_done, planned_days, is_minor),
    )
    return {
        "start": (today - timedelta(days=DAYS_PER_WEEK - 1)).isoformat(),
        "end": today.isoformat(),
        "summary": {
            "days": DAYS_PER_WEEK,
            "days_logged": len(logged),
            "calories": {"average": calories, "target": round(targets["calories"]["value"])},
            "protein": {"average": protein, "target": round(targets["protein"]["value"])},
            "weight_change_kg": round(trend["change_kg"], 2) if trend else None,
            "workouts": None if planned_days is None else {"done": workouts_done, "planned": planned_days},
        },
        "suggestion": next((found for found in candidates if found), KEEP_GOING if has_anything else NOTHING_YET),
        "estimate": None if is_minor else maintenance_estimate(days, weights, today),
    }
