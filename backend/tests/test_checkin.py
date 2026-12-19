from datetime import date, timedelta

import pytest

import checkin
from calculator import calculate_targets
from checkin import maintenance_estimate, weekly_checkin, weight_trend_change

TODAY = date(2026, 12, 11)
TARGETS = {
    "calories": {"value": 2000, "guidelines": ["cut_pace_moderate", "kcal_per_kg_fat", "min_calories_male"]},
    "protein": {"value": 150, "guidelines": ["protein_g_per_kg_cut"]},
    "tdee": {"value": 2500},
}
ON_TARGET = {"calories": 2000, "protein": 150}


def ago(days: int) -> date:
    return TODAY - timedelta(days=days)


def logged(count: int, day: dict = ON_TARGET, first: int = 0) -> dict:
    """`count` logged days ending `first` days ago, all with the same totals."""
    return {ago(first + i): dict(day) for i in range(count)}


def weigh_ins(this_week: list[float], week_before: list[float]) -> dict:
    return {
        **{ago(i): kg for i, kg in enumerate(this_week)},
        **{ago(7 + i): kg for i, kg in enumerate(week_before)},
    }


def run(**overrides) -> dict:
    values = {
        "today": TODAY, "days": logged(7), "weights": {}, "workout_dates": [], "targets": TARGETS,
        "goal": "cut", "sex": "male", "planned_days": None, "is_minor": False,
    }
    return weekly_checkin(**{**values, **overrides})


def kind(**overrides) -> str:
    return run(**overrides)["suggestion"]["kind"]


# --- the summary ---

def test_summary_covers_the_last_seven_days_only():
    days = {**logged(3, {"calories": 1800, "protein": 120}), **logged(4, {"calories": 5000, "protein": 10}, first=7)}
    result = run(days=days, workout_dates=[ago(0), ago(0), ago(6), ago(7)], planned_days=3,
                 weights=weigh_ins([79.5, 79.5, 79.5], [80, 80, 80]))

    assert (result["start"], result["end"]) == ("2026-12-05", "2026-12-11")
    assert result["summary"] == {
        "days": 7, "days_logged": 3,
        "calories": {"average": 1800, "target": 2000},
        "protein": {"average": 120, "target": 150},
        "weight_change_kg": -0.5,
        # Two sessions on one day count once; the one 7 days ago is last week's.
        "workouts": {"done": 2, "planned": 3},
    }


def test_a_new_account_gets_an_empty_summary_and_a_kind_nudge_to_log():
    result = run(days={})
    assert result["summary"]["days_logged"] == 0
    assert result["summary"]["calories"] == {"average": None, "target": 2000}
    assert result["summary"]["weight_change_kg"] is None
    assert result["summary"]["workouts"] is None
    assert result["estimate"] is None
    assert result["suggestion"]["kind"] == "log_more"
    assert result["suggestion"]["reason"].startswith("Nothing is logged so far.")


def test_inputs_are_not_changed():
    days, weights = logged(7), weigh_ins([80, 80, 80], [80, 80, 80])
    before = ({day: dict(totals) for day, totals in days.items()}, dict(weights))
    run(days=days, weights=weights)
    assert (days, weights) == before


# --- the weight trend ---

@pytest.mark.parametrize("this_week, week_before, expected", [
    ([79, 79, 79], [80, 80, 80], -1.0),
    ([79, 79], [80, 80, 80], None),  # two weigh-ins are mostly water
    ([79, 79, 79], [80, 80], None),
    ([], [], None),
])
def test_trend_change_needs_three_weigh_ins_in_both_weeks(this_week, week_before, expected):
    trend = weight_trend_change(weigh_ins(this_week, week_before), TODAY)
    assert (trend and trend["change_kg"]) == expected


def test_trend_ignores_weigh_ins_older_than_two_weeks_or_after_today():
    weights = {**weigh_ins([79, 79, 79], [80, 80, 80]), ago(14): 200, ago(-1): 200}
    assert weight_trend_change(weights, TODAY) == {"change_kg": -1.0, "from_kg": 80.0}


# --- the one suggestion, in priority order ---

def test_everything_on_track_is_a_plain_keep_going():
    suggestion = run(planned_days=3, workout_dates=[ago(0), ago(2), ago(4)])["suggestion"]
    assert suggestion == {**checkin.KEEP_GOING, "guidelines": []}


@pytest.mark.parametrize("days_logged, expected", [(0, "log_more"), (2, "log_more"), (3, "keep_going")])
def test_logging_comes_first_and_needs_three_days(days_logged, expected):
    # Protein and calories are both far off, but with two days there is nothing to say about them yet.
    days = logged(days_logged, {"calories": 4000, "protein": 10} if days_logged < 3 else ON_TARGET)
    assert kind(days=days) == expected


def test_log_more_says_how_many_days_and_carries_no_sources():
    suggestion = run(days=logged(2))["suggestion"]
    assert "2 of the last 7 days are logged" in suggestion["reason"]
    assert suggestion["guidelines"] == []


@pytest.mark.parametrize("protein, expected", [(119, "protein"), (120, "keep_going"), (150, "keep_going")])
def test_protein_under_four_fifths_of_target(protein, expected):
    assert kind(days=logged(7, {"calories": 2000, "protein": protein})) == expected


def test_protein_suggestion_names_the_numbers_and_links_the_guideline():
    suggestion = run(days=logged(5, {"calories": 2000, "protein": 100}))["suggestion"]
    assert "averaged 100 g against a target of 150 g" in suggestion["reason"]
    assert suggestion["guidelines"] == ["protein_g_per_kg_cut"]


def test_protein_outranks_calories_and_training():
    days = logged(7, {"calories": 3000, "protein": 50})
    assert kind(days=days, planned_days=4) == "protein"


@pytest.mark.parametrize("goal, calories, expected", [
    ("cut", 2301, "calories_over"),
    ("cut", 2300, "keep_going"),  # exactly 15% over is not "far"
    ("cut", 1300, "keep_going"),  # under target does not work against a cut
    ("bulk", 1699, "calories_under"),
    ("bulk", 1700, "keep_going"),
    ("bulk", 3000, "keep_going"),
    ("maintain", 2301, "calories_over"),
    ("maintain", 1699, "calories_under"),
    ("maintain", 2000, "keep_going"),
])
def test_calories_far_from_target_against_the_goal(goal, calories, expected):
    assert kind(goal=goal, days=logged(7, {"calories": calories, "protein": 150})) == expected


@pytest.mark.parametrize("far_days, expected", [(3, "keep_going"), (4, "calories_over")])
def test_calories_must_be_far_on_more_than_half_of_the_logged_days(far_days, expected):
    days = {**logged(6), **logged(far_days, {"calories": 2600, "protein": 150})}
    assert len(days) == 6
    assert kind(days=days) == expected


def test_calorie_suggestion_wording_and_sources():
    over = run(days=logged(4, {"calories": 2600, "protein": 150}))["suggestion"]
    assert "4 of your 4 logged days were more than 15% over your 2000 kcal target" in over["reason"]
    assert over["guidelines"] == TARGETS["calories"]["guidelines"]
    under = run(goal="bulk", days=logged(4, {"calories": 1400, "protein": 150}))["suggestion"]
    assert "under your 2000 kcal target" in under["reason"]
    assert under["reason"].endswith("only partly logged, ignore this.")


# --- eating well under the minimum ---

def low(calories: int, count: int = 7) -> dict:
    return logged(count, {"calories": calories, "protein": 150})


@pytest.mark.parametrize("sex, tdee, calories, expected", [
    ("male", 2500, 1274, "under_minimum"),
    ("male", 2500, 1275, "keep_going"),  # exactly 15% under the 1500 kcal minimum is not "well under"
    ("female", 2500, 1019, "under_minimum"),
    ("female", 2500, 1020, "keep_going"),
    # Maintenance under the minimum: the minimum is maintenance, as it is for the target.
    ("female", 1000, 849, "under_minimum"),
    ("female", 1000, 850, "keep_going"),
])
def test_most_days_well_under_the_calorie_minimum(sex, tdee, calories, expected):
    assert kind(sex=sex, targets={**TARGETS, "tdee": {"value": tdee}}, days=low(calories)) == expected


@pytest.mark.parametrize("goal", ["cut", "maintain", "bulk"])
def test_under_the_minimum_is_said_whatever_the_goal(goal):
    assert kind(goal=goal, days=low(900)) == "under_minimum"


@pytest.mark.parametrize("low_days, expected", [(3, "keep_going"), (4, "under_minimum")])
def test_under_the_minimum_needs_more_than_half_of_the_logged_days(low_days, expected):
    days = {**logged(6), **low(900, low_days)}
    assert len(days) == 6
    assert kind(days=days) == expected


def test_under_the_minimum_outranks_protein_but_not_logging_or_easing_off():
    barely_anything = {"calories": 900, "protein": 20}
    assert kind(days=logged(7, barely_anything), planned_days=3) == "under_minimum"
    assert kind(days=logged(2, barely_anything)) == "log_more"
    assert kind(days=logged(7, barely_anything), weights=weigh_ins([78, 78, 78], [80, 80, 80])) == "ease_off"


def test_under_the_minimum_wording_and_sources():
    suggestion = run(days=low(990, 4))["suggestion"]
    assert suggestion["text"] == "Eat more on most days: at least 1500 kcal."
    assert "4 of your 4 logged days were well under 1500 kcal" in suggestion["reason"]
    assert "talk to a doctor" in suggestion["reason"]
    assert suggestion["reason"].endswith("only partly logged, ignore this.")
    assert suggestion["guidelines"] == ["min_calories_male"]


def test_a_minimum_that_is_really_maintenance_links_no_source_with_another_number():
    suggestion = run(sex="female", targets={**TARGETS, "tdee": {"value": 1100}}, days=low(800))["suggestion"]
    assert suggestion["text"] == "Eat more on most days: at least 1100 kcal."
    assert suggestion["guidelines"] == []


def test_under_18_is_told_without_numbers_and_pointed_to_a_parent_or_doctor():
    suggestion = run(is_minor=True, days=low(500))["suggestion"]
    assert suggestion["kind"] == "under_minimum"
    assert suggestion["text"] == "Eat a bit more on most days."
    assert "talk to a parent or a doctor" in suggestion["reason"]
    assert not any(char.isdigit() for char in suggestion["reason"].split("logged days")[1])
    assert suggestion["guidelines"] == []


@pytest.mark.parametrize("planned, done, expected", [
    (3, 1, "training"), (3, 2, "keep_going"), (3, 3, "keep_going"),
    (1, 0, "training"), (1, 1, "keep_going"), (None, 0, "keep_going"),
])
def test_training_short_of_the_plan_by_more_than_one_session(planned, done, expected):
    assert kind(planned_days=planned, workout_dates=[ago(i) for i in range(done)]) == expected


def test_training_suggestion_wording_and_sources():
    suggestion = run(planned_days=4, workout_dates=[ago(1)])["suggestion"]
    assert suggestion["reason"] == "You trained on 1 of the 4 days you planned. A short session counts."
    assert suggestion["guidelines"] == ["training_frequency_per_muscle_per_week"]


def test_someone_here_only_for_training_is_not_asked_to_log_food():
    assert kind(days={}, tracks_food=False, planned_days=3) == "training"
    assert kind(days={}, tracks_food=False, planned_days=3, workout_dates=[ago(0), ago(1)]) == "keep_going"
    # Nothing logged and no plan: there is nothing that could be "working as planned".
    assert kind(days={}, tracks_food=False, planned_days=None) == "nothing_yet"
    # If they log anyway, what they logged still counts.
    assert kind(days=logged(4, {"calories": 2000, "protein": 50}), tracks_food=False) == "protein"


# --- losing too fast ---

@pytest.mark.parametrize("this_week, expected", [(79.2, "keep_going"), (79.1, "ease_off")])
def test_adult_losing_faster_than_one_percent_a_week_is_told_to_ease_off(this_week, expected):
    weights = weigh_ins([this_week] * 3, [80, 80, 80])  # 80 -> 79.2 is exactly 1%
    assert kind(weights=weights) == expected


def test_ease_off_outranks_everything_and_mentions_a_doctor():
    suggestion = run(days={}, planned_days=3, weights=weigh_ins([78, 78, 78], [80, 80, 80]))["suggestion"]
    assert suggestion["kind"] == "ease_off"
    assert "dropped about 2.5% of your body weight in a week" in suggestion["reason"]
    assert suggestion["reason"].endswith("If you did not mean to lose weight this fast, talk to a doctor.")
    assert suggestion["guidelines"] == ["cut_pace_aggressive"]


def test_gaining_weight_is_never_an_ease_off():
    assert kind(weights=weigh_ins([85, 85, 85], [80, 80, 80])) == "keep_going"


# --- under 18 ---

MINOR_CASES = [
    {"days": {}},
    {"days": logged(7, {"calories": 2000, "protein": 50})},
    {"days": logged(7, {"calories": 4000, "protein": 150})},
    {"days": logged(7, {"calories": 500, "protein": 150}), "goal": "maintain"},
    {"planned_days": 3},
    {"weights": weigh_ins([70, 70, 70], [80, 80, 80])},
    {},
]


@pytest.mark.parametrize("case", MINOR_CASES)
def test_under_18_only_ever_gets_logging_eating_enough_protein_or_consistency(case):
    result = run(is_minor=True, **case)
    assert result["suggestion"]["kind"] in {"log_more", "under_minimum", "protein", "training", "keep_going"}
    assert result["summary"]["weight_change_kg"] is None
    assert result["estimate"] is None
    words = f"{result['suggestion']['text']} {result['suggestion']['reason']}".lower()
    assert not any(word in words for word in ("weight", "lose", "loss", "calorie", "kcal", "deficit", "cut"))


def test_under_18_training_suggestion_links_the_youth_guideline():
    suggestion = run(is_minor=True, planned_days=2)["suggestion"]
    assert suggestion["guidelines"] == ["youth_training_sessions_per_week"]


# --- wording ---

ALL_KINDS = [
    {"days": {}}, {"days": logged(2)}, {"days": logged(7, {"calories": 2000, "protein": 50})},
    {"days": logged(7, {"calories": 3000, "protein": 150})},
    {"days": logged(7, {"calories": 3000, "protein": 150}), "goal": "maintain"},
    {"days": logged(7, {"calories": 1400, "protein": 150}), "goal": "bulk"},
    {"days": logged(7, {"calories": 1400, "protein": 150}), "goal": "maintain"},
    {"days": logged(7, {"calories": 900, "protein": 150})},
    {"days": logged(7, {"calories": 900, "protein": 150}), "is_minor": True},
    {"planned_days": 3}, {"weights": weigh_ins([70, 70, 70], [80, 80, 80])}, {},
]


def test_the_cases_above_cover_every_kind_of_suggestion():
    assert {kind(**case) for case in ALL_KINDS} == {
        "log_more", "under_minimum", "protein", "calories_over", "calories_under", "training", "ease_off",
        "keep_going",
    }


@pytest.mark.parametrize("case", ALL_KINDS)
def test_wording_is_calm_and_names_one_thing(case):
    suggestion = run(**case)["suggestion"]
    words = f"{suggestion['text']} {suggestion['reason']}"
    assert "!" not in words
    assert not any(word in words.lower() for word in ("should", "must", "fail", "bad", "only logged", "behind"))
    assert suggestion["text"].count(".") == 1  # one sentence: one thing to do


def test_every_guideline_key_exists(monkeypatch):
    import guidelines

    known = {g["key"] for g in guidelines.load_guidelines()}
    real = calculate_targets(sex="male", age=30, height_cm=180, weight_kg=80, activity="moderate", goal="cut")
    keys = {checkin.FAST_LOSS_GUIDELINE, checkin.ESTIMATE_GUIDELINE, *checkin.TRAINING_GUIDELINE.values()}
    for case in ALL_KINDS:
        keys.update(run(targets=real, **case)["suggestion"]["guidelines"])
    assert keys <= known
    assert guidelines.get(checkin.FAST_LOSS_GUIDELINE)["value"] == checkin.FAST_LOSS_FRACTION_PER_WEEK


# --- what your own data suggests ---

STEADY = weigh_ins([80, 80, 80], [80, 80, 80])


def test_estimate_is_average_intake_when_weight_is_steady():
    estimate = run(days=logged(14, {"calories": 2400, "protein": 150}), weights=STEADY)["estimate"]
    assert (estimate["low_kcal"], estimate["high_kcal"]) == (2150, 2650)
    assert estimate["note"] == checkin.ESTIMATE_NOTE
    assert "does not change your targets" in estimate["note"]
    assert estimate["guidelines"] == ["kcal_per_kg_fat"]


def test_estimate_adds_back_what_a_falling_trend_shows_was_missing():
    # Half a kilo down in a week is 0.5 * 7700 / 7 = 550 kcal a day under maintenance.
    weights = weigh_ins([79.5, 79.5, 79.5], [80, 80, 80])
    estimate = maintenance_estimate(logged(14, {"calories": 2000, "protein": 150}), weights, TODAY)
    assert (estimate["low_kcal"], estimate["high_kcal"]) == (2300, 2800)


@pytest.mark.parametrize("days_logged, shown", [(9, False), (10, True), (14, True)])
def test_estimate_needs_most_of_the_fourteen_days_logged(days_logged, shown):
    assert (maintenance_estimate(logged(days_logged), STEADY, TODAY) is not None) == shown


def test_estimate_needs_the_weight_trend():
    assert maintenance_estimate(logged(14), weigh_ins([80, 80], [80, 80, 80]), TODAY) is None
    assert maintenance_estimate(logged(14), {}, TODAY) is None


@pytest.mark.parametrize("calories", [300, 1100, 5900, 9000])
def test_an_estimate_whose_range_is_partly_unbelievable_is_not_shown(calories):
    assert maintenance_estimate(logged(14, {"calories": calories, "protein": 150}), STEADY, TODAY) is None


def test_estimate_is_shown_alongside_any_suggestion_and_never_changes_the_targets():
    result = run(days=logged(14, {"calories": 2400, "protein": 50}), weights=STEADY)
    assert result["suggestion"]["kind"] == "protein"
    assert result["estimate"] is not None
    assert result["summary"]["calories"]["target"] == 2000
