import copy
import json
from datetime import date, timedelta

import pytest

import workouts as w
from scripts.build_exercises import SELECTION, demo_query, derive_cues

LIBRARY = w.load_exercises()
ALL_EQUIPMENT = frozenset(w.EQUIPMENT_CLASSES)
EQUIPMENT_SETS = {
    "everything": ALL_EQUIPMENT,
    "bodyweight": frozenset(),
    "dumbbells": frozenset({"dumbbell"}),
    "home": frozenset({"band", "kettlebell"}),
}
PATTERNS = set(w.PATTERN_CREDIT)
REQUIRED_FIELDS = {
    "id", "name", "pattern", "is_compound", "equipment", "level", "primary_muscles", "secondary_muscles",
    "instructions", "cues", "images", "demo_query",
}
# Upstream has no unloaded version of these, or none exists (you cannot curl or carry nothing).
NO_BODYWEIGHT_OPTION = {
    "carry", "biceps", "shoulders_isolation", "quads_isolation", "chest_isolation", "calves", "hinge",
}
MONDAY = date(2026, 12, 7)


def plan_for(**overrides):
    settings = {"experience": "intermediate", "days_per_week": 4, "equipment": ALL_EQUIPMENT, "goal": "bulk"}
    return w.generate_plan(**{**settings, **overrides})


def slots_of(plan):
    return [slot for day in plan["days"] for slot in day["slots"]]


def exercise_ids(plan):
    return [slot["exercise_id"] for slot in slots_of(plan)]


# ---------- exercise library ----------

def test_library_has_a_recognisable_number_of_unique_exercises():
    assert 150 <= len(LIBRARY) <= 220
    raw = json.loads(w.DATA_PATH.read_text(encoding="utf-8"))
    assert len(raw["exercises"]) == len(LIBRARY)  # no duplicate ids
    assert "Unlicense" in raw["_source"]["license"]


def test_library_is_exactly_what_the_build_script_selects():
    assert list(LIBRARY) == [exercise_id for ids in SELECTION.values() for exercise_id in ids]


@pytest.mark.parametrize("exercise", LIBRARY.values(), ids=lambda e: e["id"])
def test_every_exercise_has_valid_fields(exercise):
    assert set(exercise) == REQUIRED_FIELDS
    assert exercise["pattern"] in PATTERNS
    assert exercise["equipment"] in w.EQUIPMENT_CLASSES
    assert exercise["level"] in w.LEVEL_RANK
    assert isinstance(exercise["is_compound"], bool)
    assert exercise["name"] and exercise["instructions"] and exercise["primary_muscles"]
    assert isinstance(exercise["secondary_muscles"], list) and isinstance(exercise["images"], list)
    assert 2 <= len(exercise["cues"]) <= 3
    assert all(0 < len(cue.split()) < 12 for cue in exercise["cues"])
    assert exercise["demo_query"].endswith("proper form")
    assert "http" not in exercise["demo_query"] and "youtu" not in exercise["demo_query"]


def test_every_pattern_and_equipment_class_is_covered():
    assert {exercise["pattern"] for exercise in LIBRARY.values()} == PATTERNS
    assert {exercise["equipment"] for exercise in LIBRARY.values()} == set(w.EQUIPMENT_CLASSES)


@pytest.mark.parametrize("pattern", sorted(PATTERNS - NO_BODYWEIGHT_OPTION))
def test_pattern_has_a_bodyweight_option(pattern):
    assert any(e["pattern"] == pattern and e["equipment"] == "bodyweight" for e in LIBRARY.values())


def test_derived_cues_skip_setup_and_breathing_and_top_up_from_the_pattern():
    instructions = [
        "Adjust the seat. This will be your starting position.",
        "Keep your elbows close to your torso. Breathe out as you lift.",
        "Repeat for the recommended amount of repetitions.",
    ]

    cues = derive_cues(instructions, "biceps")

    assert cues == ["Keep your elbows close to your torso", "Keep your elbows still"]


def test_demo_query_is_a_search_phrase():
    assert demo_query("Calf Raises - With Bands") == "calf raises with bands proper form"
    assert demo_query("Hyperextensions (Back Extensions)") == "hyperextensions back extensions proper form"


# ---------- generate_plan ----------

def assert_valid_plan(plan, *, equipment, disliked=()):
    settings = plan["settings"]
    allowed = {*equipment, "bodyweight"}
    assert len(plan["days"]) == settings["days_per_week"]
    assert len({day["name"] for day in plan["days"]}) == len(plan["days"])
    slot_ids = [slot["slot_id"] for slot in slots_of(plan)]
    assert len(set(slot_ids)) == len(slot_ids)
    for day in plan["days"]:
        ids = [slot["exercise_id"] for slot in day["slots"]]
        assert len(set(ids)) == len(ids), "an exercise is repeated within a day"
        for slot in day["slots"]:
            exercise = LIBRARY[slot["exercise_id"]]
            assert exercise["equipment"] in allowed
            assert exercise["id"] not in disliked
            assert exercise["id"] not in w.TIMED_EXERCISE_IDS and exercise["pattern"] != "carry"
            assert slot["pattern"] == exercise["pattern"]
            assert w.LEVEL_RANK[exercise["level"]] <= w.LEVEL_RANK[w.MAX_LEVEL[settings["experience"]]]
            assert 1 <= slot["sets"] <= 4
            assert 6 <= slot["rep_min"] < slot["rep_max"] <= 15
            assert slot["rest_seconds"] > 0
    cap = plan["weekly_set_target"]["max"]
    assert cap <= w.HARD_WEEKLY_SET_CAP
    assert plan["weekly_set_target"]["min"] <= cap
    assert set(plan["weekly_sets_by_muscle"]) == set(w.MAJOR_MUSCLES)
    assert all(0 <= sets <= cap for sets in plan["weekly_sets_by_muscle"].values())
    assert plan["weekly_sets_by_muscle"] == w._weekly_sets(plan["days"])
    json.dumps(plan)  # the plan must be storable as JSON


@pytest.mark.parametrize("equipment", EQUIPMENT_SETS.values(), ids=EQUIPMENT_SETS.keys())
@pytest.mark.parametrize("days_per_week", range(2, 7))
@pytest.mark.parametrize("experience", w.EXPERIENCE_LEVELS)
def test_every_experience_and_frequency_gives_a_valid_plan(experience, days_per_week, equipment):
    for goal in w.GOALS:
        plan = plan_for(experience=experience, days_per_week=days_per_week, equipment=equipment, goal=goal)

        assert_valid_plan(plan, equipment=equipment)


def test_same_inputs_give_the_same_plan_whatever_the_collection_order():
    first = plan_for(equipment=["dumbbell", "cable", "barbell"], liked=["Chin-Up", "Leg_Press"],
                     disliked=["Barbell_Squat", "Crunches"])
    second = plan_for(equipment={"barbell", "cable", "dumbbell"}, liked=("Leg_Press", "Chin-Up"),
                      disliked={"Crunches", "Barbell_Squat"})

    assert first == second


@pytest.mark.parametrize("experience", w.EXPERIENCE_LEVELS)
@pytest.mark.parametrize("days_per_week", range(2, 7))
def test_disliked_exercises_are_never_chosen(experience, days_per_week):
    disliked = set(exercise_ids(plan_for(experience=experience, days_per_week=days_per_week)))

    plan = plan_for(experience=experience, days_per_week=days_per_week, disliked=disliked)

    assert_valid_plan(plan, equipment=ALL_EQUIPMENT, disliked=disliked)
    assert slots_of(plan)


@pytest.mark.parametrize("experience", w.EXPERIENCE_LEVELS)
@pytest.mark.parametrize("days_per_week", range(2, 7))
def test_bodyweight_only_users_always_get_a_complete_plan(experience, days_per_week):
    plan = plan_for(experience=experience, days_per_week=days_per_week, equipment=set(), goal="general")

    assert all(len(day["slots"]) >= 3 for day in plan["days"])
    assert all(LIBRARY[i]["equipment"] == "bodyweight" for i in exercise_ids(plan))
    assert all(plan["weekly_sets_by_muscle"][muscle] > 0 for muscle in ("chest", "back", "quads", "glutes"))


def test_a_slot_with_no_fitting_exercise_uses_a_related_pattern_or_is_left_out():
    plan = plan_for(experience="advanced", equipment=set())
    upper_a = plan["days"][0]["slots"]

    # No bodyweight curl exists, so the biceps slot becomes a pull; nothing stands in for lateral raises.
    assert [slot["pattern"] for slot in upper_a].count("biceps") == 0
    assert sum(slot["pattern"].startswith("pull") for slot in upper_a) == 3
    assert len(upper_a) == w.EXERCISES_PER_DAY["advanced"] - 1


def test_liked_exercise_wins_over_the_default_choice():
    default = plan_for()["days"][0]["slots"][0]
    liked = plan_for(liked={"Dumbbell_Bench_Press"})["days"][0]["slots"][0]

    assert default["exercise_id"] == "Barbell_Bench_Press_-_Medium_Grip"
    assert liked["exercise_id"] == "Dumbbell_Bench_Press"


def test_liked_exercise_is_ignored_when_the_equipment_is_missing():
    plan = plan_for(equipment={"dumbbell"}, liked={"Barbell_Bench_Press_-_Medium_Grip", "Not_A_Real_Exercise"})

    assert_valid_plan(plan, equipment={"dumbbell"})


def test_beginners_get_fewer_compound_first_exercises_with_two_to_three_sets():
    beginner = plan_for(experience="beginner", days_per_week=3)
    advanced = plan_for(experience="advanced", days_per_week=3)

    for day in beginner["days"]:
        assert len(day["slots"]) <= w.EXERCISES_PER_DAY["beginner"] < len(advanced["days"][0]["slots"])
        assert all(slot["pattern"] in w.COMPOUND_PATTERNS for slot in day["slots"][:3])
        assert all(2 <= slot["sets"] <= 3 for slot in day["slots"])


def test_rep_ranges_follow_compound_and_isolation_rules():
    for slot in slots_of(plan_for(experience="advanced", days_per_week=6)):
        if slot["pattern"] in w.COMPOUND_PATTERNS:
            assert (slot["rep_min"], slot["rep_max"], slot["rest_seconds"]) == (6, 10, w.REST_SECONDS_COMPOUND)
        else:
            assert (slot["rep_min"], slot["rep_max"], slot["rest_seconds"]) == (10, 15, w.REST_SECONDS_ISOLATION)


def test_new_lifters_get_beginner_level_lifts_and_repeat_them():
    plan = plan_for(experience="none", days_per_week=3)
    ids = exercise_ids(plan)

    assert all(LIBRARY[i]["level"] == "beginner" for i in ids)
    assert len(set(ids)) < len(ids)


def test_experienced_lifters_rotate_exercises_across_the_week():
    plan = plan_for(experience="advanced", days_per_week=6)
    push_a, push_b = plan["days"][0], plan["days"][3]

    assert push_a["slots"][0]["exercise_id"] != push_b["slots"][0]["exercise_id"]


@pytest.mark.parametrize(("experience", "goal", "cap"), [
    ("none", "bulk", 8), ("beginner", "bulk", 10), ("intermediate", "maintain", 16), ("advanced", "bulk", 20),
    ("advanced", "cut", 16), ("beginner", "general", 8), ("none", "cut", 6),
])
def test_weekly_set_cap_scales_with_experience_and_goal(experience, goal, cap):
    plan = plan_for(experience=experience, goal=goal, days_per_week=6)

    assert plan["weekly_set_target"]["max"] == cap
    assert max(plan["weekly_sets_by_muscle"].values()) <= cap


def test_high_frequency_plans_are_trimmed_down_to_the_cap_not_left_above_it():
    plan = plan_for(experience="advanced", days_per_week=6, goal="bulk")

    assert max(plan["weekly_sets_by_muscle"].values()) == w.HARD_WEEKLY_SET_CAP


def test_trimming_takes_sets_from_direct_work_first_and_removes_empty_slots():
    def slot(pattern, sets):
        return {"pattern": pattern, "exercise_id": "x", "sets": sets}

    days = [{"name": "A", "slots": [slot("push_horizontal", 4), slot("chest_isolation", 3), slot("triceps", 3)]}]

    assert [s["sets"] for s in w._trim_to_cap(days, 6)[0]["slots"]] == [3, 3, 3]
    assert [s["sets"] for s in w._trim_to_cap(days, 2)[0]["slots"]] == [1, 1, 1]
    assert [s["pattern"] for s in w._trim_to_cap(days, 0)[0]["slots"]] == []
    assert [s["sets"] for s in days[0]["slots"]] == [4, 3, 3]  # input untouched


@pytest.mark.parametrize("experience", w.EXPERIENCE_LEVELS)
@pytest.mark.parametrize("days_per_week", range(2, 7))
@pytest.mark.parametrize("equipment", EQUIPMENT_SETS.values(), ids=EQUIPMENT_SETS.keys())
def test_minors_get_a_conservative_plan(experience, days_per_week, equipment):
    plan = plan_for(experience=experience, days_per_week=days_per_week, equipment=equipment, is_minor=True)

    assert_valid_plan(plan, equipment=equipment)
    assert plan["settings"]["is_minor"] is True
    assert plan["weekly_set_target"]["max"] <= w.MINOR_WEEKLY_SET_CAP
    assert all(len(day["slots"]) <= w.MINOR_MAX_EXERCISES_PER_DAY for day in plan["days"])
    for slot in slots_of(plan):
        assert LIBRARY[slot["exercise_id"]]["level"] != "expert"
        assert slot["rep_min"] >= 8
        assert slot["sets"] <= w.MINOR_MAX_SETS
    notes = " ".join(plan["notes"]).lower()
    assert "technique comes first" in notes and "supervising" in notes


def test_adults_get_no_notes_and_may_get_expert_lifts():
    plan = plan_for(experience="advanced", days_per_week=6)

    assert plan["notes"] == []
    assert any(LIBRARY[i]["level"] == "expert" for i in exercise_ids(plan))


@pytest.mark.parametrize("overrides", [
    {"experience": "expert"}, {"goal": "shred"}, {"days_per_week": 1}, {"days_per_week": 7},
    {"equipment": {"dumbbell", "trampoline"}},
])
def test_invalid_inputs_raise_a_clear_error(overrides):
    with pytest.raises(ValueError, match=r"must be|unknown equipment"):
        plan_for(**overrides)


# ---------- swap_exercise / alternatives ----------

def test_swap_replaces_only_that_slot_and_leaves_the_input_alone():
    plan = plan_for()
    before = copy.deepcopy(plan)
    day = plan["days"][0]
    slot = day["slots"][0]

    swapped = w.swap_exercise(plan, slot["slot_id"], equipment=ALL_EQUIPMENT)

    assert plan == before
    new_slot = swapped["days"][0]["slots"][0]
    assert new_slot["exercise_id"] not in {s["exercise_id"] for s in day["slots"]}
    assert LIBRARY[new_slot["exercise_id"]]["pattern"] == slot["pattern"]
    assert {**new_slot, "exercise_id": slot["exercise_id"]} == slot
    assert swapped["days"][0]["slots"][1:] == day["slots"][1:] and swapped["days"][1:] == plan["days"][1:]
    assert swapped["weekly_sets_by_muscle"] == plan["weekly_sets_by_muscle"]
    swapped["days"][1]["slots"][0]["sets"] = 99
    swapped["notes"].append("changed")
    assert plan == before  # the new plan shares nothing with the old one


def test_swap_respects_equipment_disliked_and_exclude():
    plan = plan_for(equipment={"dumbbell"})
    slot = plan["days"][0]["slots"][0]
    assert slot["exercise_id"] == "Dumbbell_Bench_Press"

    swapped = w.swap_exercise(plan, slot["slot_id"], equipment={"dumbbell"}, disliked={"Incline_Dumbbell_Press"},
                              exclude={"Pushups"})

    chosen = LIBRARY[swapped["days"][0]["slots"][0]["exercise_id"]]
    assert chosen["id"] not in {"Dumbbell_Bench_Press", "Incline_Dumbbell_Press", "Pushups"}
    assert chosen["equipment"] in {"dumbbell", "bodyweight"} and chosen["pattern"] == "push_horizontal"


def test_excluding_offered_exercises_walks_the_whole_list_then_raises():
    plan = plan_for(equipment={"dumbbell"})
    slot = plan["days"][0]["slots"][0]
    offered = [slot["exercise_id"]]

    with pytest.raises(ValueError, match="no other push_horizontal exercise"):
        for _ in range(len(LIBRARY)):
            plan = w.swap_exercise(plan, slot["slot_id"], equipment={"dumbbell"}, exclude=offered)
            offered.append(plan["days"][0]["slots"][0]["exercise_id"])

    assert len(set(offered)) == len(offered) > 3
    assert offered[:2] == ["Dumbbell_Bench_Press", "Incline_Dumbbell_Press"]  # best remaining first


def test_swap_offers_liked_exercises_first():
    plan = plan_for()
    slot_id = plan["days"][0]["slots"][0]["slot_id"]

    swapped = w.swap_exercise(plan, slot_id, equipment=ALL_EQUIPMENT, liked={"Machine_Bench_Press"})

    assert swapped["days"][0]["slots"][0]["exercise_id"] == "Machine_Bench_Press"


def test_swap_keeps_the_minor_rules():
    plan = plan_for(experience="advanced", days_per_week=3, is_minor=True)
    core = next(slot for slot in slots_of(plan) if slot["pattern"] == "core")
    expert_core = {e["id"] for e in LIBRARY.values() if e["pattern"] == "core" and e["level"] == "expert"}
    assert expert_core

    offered = [core["exercise_id"]]
    with pytest.raises(ValueError, match="no other core exercise"):
        for _ in range(len(LIBRARY)):
            plan = w.swap_exercise(plan, core["slot_id"], equipment=ALL_EQUIPMENT, exclude=offered)
            offered.append(next(s for s in slots_of(plan) if s["slot_id"] == core["slot_id"])["exercise_id"])
    assert len(offered) > 5 and not expert_core & set(offered)


def test_swap_raises_when_the_slot_is_unknown_or_nothing_else_fits():
    plan = plan_for(equipment=set())
    row = next(slot for slot in slots_of(plan) if slot["exercise_id"] == "Inverted_Row")

    with pytest.raises(ValueError, match="no slot 'nope'"):
        w.swap_exercise(plan, "nope", equipment=set())
    with pytest.raises(ValueError, match="no other pull_horizontal exercise"):
        w.swap_exercise(plan, row["slot_id"], equipment=set())


def test_alternatives_share_the_pattern_and_fit_the_equipment():
    options = w.alternatives("Barbell_Squat", equipment={"dumbbell"}, disliked={"Dumbbell_Squat"}, limit=3)

    assert [option["id"] for option in options] == ["Bodyweight_Squat", "Plie_Dumbbell_Squat", "Freehand_Jump_Squat"]
    assert all(option["pattern"] == "squat" for option in options)
    options[0]["name"] = "changed"
    assert LIBRARY["Bodyweight_Squat"]["name"] == "Bodyweight Squat"  # copies, not the cached library


def test_alternatives_default_limit_and_unknown_id():
    assert len(w.alternatives("Crunches", equipment=ALL_EQUIPMENT)) == 5
    assert "Plank" not in [e["id"] for e in w.alternatives("Crunches", equipment=set(), limit=50)]
    with pytest.raises(ValueError, match="unknown exercise id"):
        w.alternatives("Not_A_Real_Exercise", equipment=ALL_EQUIPMENT)


# ---------- next_targets ----------

def slot_for(exercise_id, sets=3, rep_min=8, rep_max=12):
    return {"slot_id": "d1s1", "pattern": LIBRARY[exercise_id]["pattern"], "exercise_id": exercise_id, "sets": sets,
            "rep_min": rep_min, "rep_max": rep_max, "rest_seconds": 120}


def test_first_session_asks_for_a_weight_with_reps_in_reserve():
    result = w.next_targets(slot_for("Barbell_Squat"), [])

    assert result["weight_kg"] is None
    assert result["target_reps"] == [8, 8, 8]
    assert "about 2 reps more than the target" in result["message"]
    assert w.SHOWING_UP in result["message"]


def test_sessions_without_reps_are_ignored():
    result = w.next_targets(slot_for("Barbell_Squat"), [{"weight_kg": 60, "reps": []}])

    assert result["weight_kg"] is None


@pytest.mark.parametrize(("exercise_id", "step"), [
    ("Barbell_Squat", 5.0), ("Romanian_Deadlift", 5.0), ("Barbell_Bench_Press_-_Medium_Grip", 2.5),
    ("Wide-Grip_Lat_Pulldown", 2.5), ("Dumbbell_Bench_Press", 2.5), ("Dumbbell_Bicep_Curl", 1.0),
    ("Leg_Extensions", 2.5),
])
def test_topping_out_every_set_adds_the_smallest_sensible_weight(exercise_id, step):
    history = [{"weight_kg": 40, "reps": [10, 9, 8]}, {"weight_kg": 40, "reps": [12, 12, 13]}]

    result = w.next_targets(slot_for(exercise_id), history)

    assert result["weight_kg"] == 40 + step
    assert result["target_reps"] == [8, 8, 8]
    assert f"add {step:g} kg" in result["message"]


def test_bodyweight_exercise_with_no_load_progresses_by_adding_weight():
    result = w.next_targets(slot_for("Pullups"), [{"weight_kg": None, "reps": [12, 12, 12]}])

    assert result["weight_kg"] == w.UPPER_BODY_STEP_KG


def test_otherwise_keep_the_weight_and_add_a_rep_to_the_first_lowest_set():
    history = [{"weight_kg": 60, "reps": [12, 9, 9]}]
    before = copy.deepcopy(history)

    result = w.next_targets(slot_for("Barbell_Squat"), history)

    assert result["weight_kg"] == 60
    assert result["target_reps"] == [12, 10, 9]
    assert "one more rep on your lowest set" in result["message"]
    assert history == before


def test_two_sessions_of_falling_reps_at_the_same_weight_suggest_a_reset():
    history = [
        {"weight_kg": 65, "reps": [10, 9, 8]}, {"weight_kg": 65, "reps": [9, 8, 8]},
        {"weight_kg": 65, "reps": [8, 8, 7]},
    ]

    result = w.next_targets(slot_for("Barbell_Squat"), history)

    assert result["weight_kg"] == 58.5  # 10% lighter
    assert result["target_reps"] == [8, 8, 8]
    assert "hold at 65 kg" in result["message"] and w.SHOWING_UP in result["message"]


@pytest.mark.parametrize("history", [
    [{"weight_kg": 60, "reps": [10, 9, 8]}, {"weight_kg": 60, "reps": [9, 8, 8]}],  # only one dip
    [{"weight_kg": 55, "reps": [10, 9, 8]}, {"weight_kg": 60, "reps": [9, 8, 8]},
     {"weight_kg": 60, "reps": [8, 8, 7]}],  # weight went up in between
    [{"weight_kg": 60, "reps": [9, 8, 8]}, {"weight_kg": 60, "reps": [9, 8, 8]},
     {"weight_kg": 60, "reps": [8, 8, 7]}],  # held, then one dip
])
def test_no_reset_without_two_consecutive_dips_at_one_weight(history):
    result = w.next_targets(slot_for("Barbell_Squat"), history)

    assert result["weight_kg"] == 60
    assert sum(result["target_reps"]) == sum(history[-1]["reps"]) + 1


def test_stalling_without_added_weight_just_asks_to_match_last_time():
    history = [{"weight_kg": None, "reps": [10, 9, 8]}, {"weight_kg": None, "reps": [9, 8, 8]},
               {"weight_kg": None, "reps": [8, 8, 7]}]

    result = w.next_targets(slot_for("Pullups"), history)

    assert result["weight_kg"] == 0
    assert result["target_reps"] == [8, 8, 7]
    assert "match your last session" in result["message"]


def test_next_targets_rejects_an_unknown_exercise():
    with pytest.raises(ValueError, match="unknown exercise id"):
        w.next_targets({**slot_for("Barbell_Squat"), "exercise_id": "Not_A_Real_Exercise"}, [])


# ---------- consistency ----------

def week_of(weeks_ago, sessions):
    return [MONDAY - timedelta(weeks=weeks_ago) + timedelta(days=day) for day in range(sessions)]


def test_no_sessions_yet_is_a_gentle_start():
    result = w.consistency([], 4, MONDAY)

    assert result == {"sessions_this_week": 0, "target_sessions": 3, "streak_weeks": 0,
                      "message": "The first session is the hardest one to start. Any day works."}


def test_this_week_runs_monday_to_sunday_and_counts_each_date_once():
    sunday_before = MONDAY - timedelta(days=1)
    wednesday = MONDAY + timedelta(days=2)
    dates = [sunday_before, MONDAY, MONDAY, wednesday, wednesday + timedelta(days=3)]  # last one is in the future

    result = w.consistency(dates, 4, wednesday)

    assert result["sessions_this_week"] == 2
    assert result["message"] == "2 of 4 done this week. Every session counts."


def test_streak_counts_weeks_that_missed_at_most_one_planned_session():
    dates = week_of(1, 3) + week_of(2, 4) + week_of(3, 3) + week_of(4, 2) + week_of(5, 4)

    result = w.consistency(dates, 4, MONDAY)

    assert result["streak_weeks"] == 3  # the 2-session week breaks it; the unfinished week does not
    assert result["sessions_this_week"] == 0
    assert result["message"] == "3 weeks in a row. That consistency is what gets results."


def test_current_week_joins_the_streak_once_it_meets_the_target():
    dates = week_of(0, 3) + week_of(1, 3)

    result = w.consistency(dates, 4, MONDAY + timedelta(days=6))

    assert result["streak_weeks"] == 2
    assert result["sessions_this_week"] == 3


def test_a_missed_week_resets_the_streak_without_scolding():
    result = w.consistency(week_of(2, 4), 4, MONDAY)

    assert result["streak_weeks"] == 0
    assert result["message"] == "A new week is a fresh start. One session gets you rolling."


def test_finishing_every_planned_session_is_celebrated():
    result = w.consistency(week_of(0, 3), 3, MONDAY + timedelta(days=4))

    assert result["streak_weeks"] == 1
    assert result["message"] == "Every planned session done this week. Enjoy the rest."


def test_one_planned_day_still_needs_one_session():
    assert w.consistency([], 1, MONDAY)["target_sessions"] == 1
    assert w.consistency([MONDAY], 1, MONDAY)["streak_weeks"] == 1
