import copy
from datetime import date, timedelta

import pytest

import workout_progress as progress
from exercise_library import load_exercises
from workouts import consistency, next_targets  # the public import path

LIBRARY = load_exercises()
MONDAY = date(2026, 12, 7)


def slot_for(exercise_id, sets=3, rep_min=8, rep_max=12):
    return {"slot_id": "d1s1", "pattern": LIBRARY[exercise_id]["pattern"], "exercise_id": exercise_id, "sets": sets,
            "rep_min": rep_min, "rep_max": rep_max, "rest_seconds": 120}


def session(weight_kg, *reps):
    return {"weight_kg": weight_kg, "reps": list(reps)}


# ---------- next_targets ----------

def test_first_session_asks_for_a_weight_with_reps_in_reserve():
    result = next_targets(slot_for("Barbell_Squat"), [])

    assert result["weight_kg"] is None
    assert result["target_reps"] == [8, 8, 8]
    assert "about 2 reps more than the target" in result["message"]
    assert progress.SHOWING_UP in result["message"]


def test_sessions_without_reps_are_ignored():
    result = next_targets(slot_for("Barbell_Squat"), [session(60)])

    assert result["weight_kg"] is None


@pytest.mark.parametrize(("exercise_id", "step"), [
    ("Barbell_Squat", 5.0), ("Romanian_Deadlift", 5.0), ("Barbell_Bench_Press_-_Medium_Grip", 2.5),
    ("Wide-Grip_Lat_Pulldown", 2.5), ("Dumbbell_Bench_Press", 2.5), ("Dumbbell_Bicep_Curl", 1.0),
    ("Leg_Extensions", 2.5),
])
def test_topping_out_every_set_adds_the_smallest_sensible_weight(exercise_id, step):
    history = [session(40, 10, 9, 8), session(40, 12, 12, 13)]

    result = next_targets(slot_for(exercise_id), history)

    assert result["weight_kg"] == 40 + step
    assert result["target_reps"] == [8, 8, 8]
    assert f"add {step:g} kg" in result["message"]


@pytest.mark.parametrize(("reps", "target"), [
    ((12,), [12, 9, 8]),  # one set logged out of three: finish the missing sets first
    ((12, 12), [12, 12, 9]),
    ((10, 9), [10, 9, 9]),
])
def test_weight_only_goes_up_once_every_planned_set_is_logged(reps, target):
    result = next_targets(slot_for("Barbell_Squat"), [session(60, *reps)])

    assert result["weight_kg"] == 60
    assert result["target_reps"] == target


def test_extra_logged_sets_are_ignored():
    result = next_targets(slot_for("Barbell_Squat"), [session(60, 12, 12, 12, 5)])

    assert result["weight_kg"] == 65
    assert result["target_reps"] == [8, 8, 8]


def test_otherwise_keep_the_weight_and_add_a_rep_to_the_first_lowest_set():
    history = [session(60, 12, 9, 9)]
    before = copy.deepcopy(history)

    result = next_targets(slot_for("Barbell_Squat"), history)

    assert result["weight_kg"] == 60
    assert result["target_reps"] == [12, 10, 9]
    assert "one more rep on your lowest set" in result["message"]
    assert history == before


@pytest.mark.parametrize("exercise_id", ["Bodyweight_Squat", "Pullups", "Crunches"])
def test_exercise_logged_without_weight_progresses_by_reps_and_never_gets_a_load(exercise_id):
    building = next_targets(slot_for(exercise_id), [session(None, 10, 9, 9)])
    topped_out = next_targets(slot_for(exercise_id), [session(None, 12, 12, 12)])

    assert building["weight_kg"] is None and building["target_reps"] == [10, 10, 9]
    assert topped_out["weight_kg"] is None and topped_out["target_reps"] == [13, 12, 12]
    assert "harder variation" in topped_out["message"] and "kg" not in topped_out["message"]


def test_two_sessions_of_falling_reps_at_the_same_weight_suggest_a_reset():
    history = [session(65, 10, 9, 8), session(65, 9, 8, 8), session(65, 8, 8, 7)]

    result = next_targets(slot_for("Barbell_Squat"), history)

    assert result["weight_kg"] == 58.5  # 10% lighter
    assert result["target_reps"] == [8, 8, 8]
    assert "hold at 65 kg" in result["message"] and progress.SHOWING_UP in result["message"]


@pytest.mark.parametrize("history", [
    [session(60, 10, 9, 8), session(60, 9, 8, 8)],  # only one dip
    [session(55, 10, 9, 8), session(60, 9, 8, 8), session(60, 8, 8, 7)],  # weight went up in between
    [session(60, 9, 8, 8), session(60, 9, 8, 8), session(60, 8, 8, 7)],  # held, then one dip
])
def test_no_reset_without_two_consecutive_dips_at_one_weight(history):
    result = next_targets(slot_for("Barbell_Squat"), history)

    assert result["weight_kg"] == 60
    assert sum(result["target_reps"]) == sum(history[-1]["reps"]) + 1


@pytest.mark.parametrize("weight", [None, 1])
def test_a_stall_with_nothing_to_take_off_asks_to_match_last_time(weight):
    # 10% off 1 kg rounds back to 1 kg, so there is no lighter step to suggest.
    history = [session(weight, 10, 9, 8), session(weight, 9, 8, 8), session(weight, 8, 8, 7)]

    result = next_targets(slot_for("Dumbbell_Bicep_Curl"), history)

    assert result["weight_kg"] == weight
    assert result["target_reps"] == [8, 8, 7]
    assert "match your last session" in result["message"] and "Drop" not in result["message"]


def test_a_stall_with_a_short_last_session_still_targets_every_planned_set():
    history = [session(60, 10, 9, 8), session(60, 9, 8, 8), session(60, 9, 9)]

    held = next_targets(slot_for("Dumbbell_Bicep_Curl"), [session(None, *s["reps"]) for s in history])
    reset = next_targets(slot_for("Barbell_Squat"), history)

    assert held["target_reps"] == [9, 9, 8]
    assert reset["weight_kg"] == 54 and len(reset["target_reps"]) == 3


@pytest.mark.parametrize(("history", "reason", "step_kg"), [
    ([], "start", 0),
    ([session(60, 12, 12, 12)], "add_weight", 5),
    ([session(60, 12, 11, 10)], "add_rep", 0),
    ([session(60, 10, 10, 10), session(60, 9, 9, 9), session(60, 8, 8, 8)], "deload", -6),
    ([session(None, 10, 10, 10), session(None, 9, 9, 9), session(None, 8, 8, 8)], "hold", 0),
])
def test_every_answer_names_its_case_and_how_far_the_weight_moved(history, reason, step_kg):
    result = next_targets(slot_for("Barbell_Squat"), history)

    assert (result["reason"], result["step_kg"]) == (reason, step_kg)
    if history and history[-1]["weight_kg"]:
        assert result["weight_kg"] == history[-1]["weight_kg"] + step_kg


def test_next_targets_rejects_an_unknown_exercise():
    with pytest.raises(ValueError, match="unknown exercise id"):
        next_targets({**slot_for("Barbell_Squat"), "exercise_id": "Not_A_Real_Exercise"}, [])


# ---------- consistency ----------

def week_of(weeks_ago, sessions):
    return [MONDAY - timedelta(weeks=weeks_ago) + timedelta(days=day) for day in range(sessions)]


def test_no_sessions_yet_is_a_gentle_start():
    result = consistency([], 4, MONDAY)

    assert result == {"sessions_this_week": 0, "target_sessions": 3, "streak_weeks": 0,
                      "message": "The first session is the hardest one to start. Any day works."}


def test_this_week_runs_monday_to_sunday_and_counts_each_date_once():
    sunday_before = MONDAY - timedelta(days=1)
    wednesday = MONDAY + timedelta(days=2)
    dates = [sunday_before, MONDAY, MONDAY, wednesday, wednesday + timedelta(days=3)]  # last one is in the future

    result = consistency(dates, 4, wednesday)

    assert result["sessions_this_week"] == 2
    assert result["message"] == "2 of 4 done this week. Every session counts."


def test_streak_counts_weeks_that_missed_at_most_one_planned_session():
    dates = week_of(1, 3) + week_of(2, 4) + week_of(3, 3) + week_of(4, 2) + week_of(5, 4)

    result = consistency(dates, 4, MONDAY)

    assert result["streak_weeks"] == 3  # the 2-session week breaks it; the unfinished week does not
    assert result["sessions_this_week"] == 0
    assert result["message"] == "3 weeks in a row. That consistency is what gets results."


def test_current_week_joins_the_streak_once_it_meets_the_target():
    dates = week_of(0, 3) + week_of(1, 3)

    result = consistency(dates, 4, MONDAY + timedelta(days=6))

    assert result["streak_weeks"] == 2
    assert result["sessions_this_week"] == 3


def test_a_missed_week_resets_the_streak_without_scolding():
    result = consistency(week_of(2, 4), 4, MONDAY)

    assert result["streak_weeks"] == 0
    assert result["message"] == "A new week is a fresh start. One session gets you rolling."


def test_finishing_every_planned_session_is_celebrated():
    result = consistency(week_of(0, 3), 3, MONDAY + timedelta(days=4))

    assert result["streak_weeks"] == 1
    assert result["message"] == "Every planned session done this week. Enjoy the rest."


def test_one_planned_day_still_needs_one_session():
    assert consistency([], 1, MONDAY)["target_sessions"] == 1
    assert consistency([MONDAY], 1, MONDAY)["streak_weeks"] == 1
