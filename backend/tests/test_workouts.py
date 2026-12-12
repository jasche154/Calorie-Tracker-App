import copy
import json

import pytest

import workouts as w
from exercise_library import DATA_PATH, EQUIPMENT_CLASSES, LEVEL_RANK
from scripts.build_exercises import COMPOUND_PATTERNS, SELECTION, demo_query, derive_cues

LIBRARY = w.load_exercises()
ALL_EQUIPMENT = frozenset(EQUIPMENT_CLASSES)
EQUIPMENT_SETS = {
    "everything": ALL_EQUIPMENT,
    "bodyweight": frozenset(),
    "bar": frozenset({"pullup_bar"}),
    "dumbbells": frozenset({"dumbbell"}),
    "home": frozenset({"band", "kettlebell"}),
}
PATTERNS = set(w.PATTERN_CREDIT)
REQUIRED_FIELDS = {
    "id", "name", "pattern", "is_compound", "equipment", "level", "primary_muscles", "secondary_muscles",
    "instructions", "cues", "images", "demo_query",
}
# No version of these exists with no equipment at all: pulls need something to hang from, and upstream
# has no unloaded hinge, curl, raise, fly, calf raise, leg extension or carry.
NO_BODYWEIGHT_OPTION = {
    "pull_horizontal", "pull_vertical", "carry", "biceps", "shoulders_isolation", "quads_isolation",
    "chest_isolation", "calves", "hinge",
}
BAR_PULLS = ["Pullups", "Chin-Up", "V-Bar_Pullup", "Wide-Grip_Rear_Pull-Up", "Inverted_Row"]


def plan_for(**overrides):
    settings = {"experience": "intermediate", "days_per_week": 4, "equipment": ALL_EQUIPMENT, "goal": "bulk"}
    return w.generate_plan(**{**settings, **overrides})


def slots_of(plan):
    return [slot for day in plan["days"] for slot in day["slots"]]


def exercise_ids(plan):
    return [slot["exercise_id"] for slot in slots_of(plan)]


def notes_of(plan):
    return " ".join(plan["notes"])


# ---------- exercise library ----------

def test_library_has_a_recognisable_number_of_unique_exercises():
    assert 150 <= len(LIBRARY) <= 220
    raw = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    assert len(raw["exercises"]) == len(LIBRARY)  # no duplicate ids
    assert "Unlicense" in raw["_source"]["license"]


def test_library_is_exactly_what_the_build_script_selects():
    assert list(LIBRARY) == [exercise_id for ids in SELECTION.values() for exercise_id in ids]


@pytest.mark.parametrize("exercise", LIBRARY.values(), ids=lambda e: e["id"])
def test_every_exercise_has_valid_fields(exercise):
    assert set(exercise) == REQUIRED_FIELDS
    assert exercise["pattern"] in PATTERNS
    assert exercise["equipment"] in EQUIPMENT_CLASSES
    assert exercise["level"] in LEVEL_RANK
    assert exercise["is_compound"] is (exercise["pattern"] in COMPOUND_PATTERNS)
    assert exercise["name"] and exercise["instructions"] and exercise["primary_muscles"]
    assert isinstance(exercise["secondary_muscles"], list) and isinstance(exercise["images"], list)
    assert 2 <= len(exercise["cues"]) <= 3
    assert all(0 < len(cue.split()) < 12 for cue in exercise["cues"])
    assert exercise["demo_query"].endswith("proper form")
    assert "http" not in exercise["demo_query"] and "youtu" not in exercise["demo_query"]


def test_every_pattern_and_equipment_class_is_covered():
    assert {exercise["pattern"] for exercise in LIBRARY.values()} == PATTERNS
    assert {exercise["equipment"] for exercise in LIBRARY.values()} == set(EQUIPMENT_CLASSES)


@pytest.mark.parametrize("pattern", sorted(PATTERNS - NO_BODYWEIGHT_OPTION))
def test_pattern_has_a_bodyweight_option(pattern):
    assert any(e["pattern"] == pattern and e["equipment"] == "bodyweight" for e in LIBRARY.values())


def test_exercises_that_need_a_bar_are_not_classed_as_bodyweight():
    assert {LIBRARY[i]["equipment"] for i in [*BAR_PULLS, "Hanging_Leg_Raise"]} == {"pullup_bar"}
    assert {LIBRARY[i]["equipment"] for i in ("Dips_-_Chest_Version", "Dips_-_Triceps_Version")} == {"machine"}
    hanging = [e["id"] for e in LIBRARY.values() if e["equipment"] == "bodyweight" and "pull" in e["pattern"]]
    assert hanging == []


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

def assert_valid_plan(plan, *, equipment, disliked=(), requested_days=None):
    settings = plan["settings"]
    allowed = {*equipment, "bodyweight"}
    assert 1 <= len(plan["days"]) == settings["days_per_week"] <= (requested_days or 6)
    assert len({day["name"] for day in plan["days"]}) == len(plan["days"])
    slot_ids = [slot["slot_id"] for slot in slots_of(plan)]
    assert len(set(slot_ids)) == len(slot_ids)
    for day in plan["days"]:
        ids = [slot["exercise_id"] for slot in day["slots"]]
        assert len(set(ids)) == len(ids), "an exercise is repeated within a day"
        assert any(LIBRARY[i]["is_compound"] for i in ids), "a day needs at least one main lift"
        for slot in day["slots"]:
            exercise = LIBRARY[slot["exercise_id"]]
            assert exercise["equipment"] in allowed
            assert exercise["id"] not in disliked
            assert exercise["id"] not in w.TIMED_EXERCISE_IDS and exercise["pattern"] != "carry"
            assert slot["pattern"] == exercise["pattern"]
            assert LEVEL_RANK[exercise["level"]] <= LEVEL_RANK[w.MAX_LEVEL[settings["experience"]]]
            assert 1 <= slot["sets"] <= 4
            # The planner and the published is_compound flag must tell the same story.
            if exercise["is_compound"]:
                assert (slot["rep_min"], slot["rep_max"]) in {(6, 10), (8, 12)}
                assert slot["rest_seconds"] == w.REST_SECONDS_COMPOUND
            else:
                assert (slot["rep_min"], slot["rep_max"]) == w.ISOLATION_REPS
                assert slot["rest_seconds"] == w.REST_SECONDS_ISOLATION
    target = plan["weekly_set_target"]
    assert target["min"] <= target["max"] <= w.HARD_WEEKLY_SET_CAP
    assert set(plan["weekly_sets_by_muscle"]) == set(w.MAJOR_MUSCLES)
    assert all(0 <= sets <= target["max"] for sets in plan["weekly_sets_by_muscle"].values())
    assert plan["weekly_sets_by_muscle"] == w._weekly_sets(plan["days"])
    json.dumps(plan)  # the plan must be storable as JSON


@pytest.mark.parametrize("equipment", EQUIPMENT_SETS.values(), ids=EQUIPMENT_SETS.keys())
@pytest.mark.parametrize("days_per_week", range(2, 7))
@pytest.mark.parametrize("experience", w.EXPERIENCE_LEVELS)
def test_every_experience_and_frequency_gives_a_valid_plan(experience, days_per_week, equipment):
    for goal in w.GOALS:
        plan = plan_for(experience=experience, days_per_week=days_per_week, equipment=equipment, goal=goal)

        assert_valid_plan(plan, equipment=equipment, requested_days=days_per_week)


def test_same_inputs_give_the_same_plan_whatever_the_collection_order():
    first = plan_for(equipment=["dumbbell", "cable", "barbell"], liked=["Leg_Extensions", "Leg_Press"],
                     disliked=["Barbell_Squat", "Crunches"])
    second = plan_for(equipment={"barbell", "cable", "dumbbell"}, liked=("Leg_Press", "Leg_Extensions"),
                      disliked={"Crunches", "Barbell_Squat"})

    assert first == second


@pytest.mark.parametrize("experience", w.EXPERIENCE_LEVELS)
@pytest.mark.parametrize("days_per_week", range(2, 7))
def test_disliked_exercises_are_never_chosen(experience, days_per_week):
    disliked = set(exercise_ids(plan_for(experience=experience, days_per_week=days_per_week)))

    plan = plan_for(experience=experience, days_per_week=days_per_week, disliked=disliked)

    assert_valid_plan(plan, equipment=ALL_EQUIPMENT, disliked=disliked)
    assert len(plan["days"]) == days_per_week


@pytest.mark.parametrize("experience", w.EXPERIENCE_LEVELS)
@pytest.mark.parametrize("days_per_week", range(2, 7))
def test_bodyweight_only_users_get_every_true_bodyweight_option_and_are_told_what_is_missing(
    experience, days_per_week,
):
    plan = plan_for(experience=experience, days_per_week=days_per_week, equipment=set(), goal="general")
    sets = plan["weekly_sets_by_muscle"]

    assert all(len(day["slots"]) >= 2 for day in plan["days"])
    assert all(LIBRARY[i]["equipment"] == "bodyweight" for i in exercise_ids(plan))
    assert all(sets[muscle] > 0 for muscle in ("chest", "quads", "glutes", "triceps"))
    assert sets["back"] == 0  # every pull needs something to hang from
    assert ("No pulling exercise fits your equipment and dislikes, so pulling work is missing from this plan. "
            "A pull-up bar or dumbbells would fix that.") in plan["notes"]


@pytest.mark.parametrize("experience", w.EXPERIENCE_LEVELS)
@pytest.mark.parametrize("days_per_week", range(2, 7))
def test_a_pull_up_bar_completes_the_bodyweight_plan(experience, days_per_week):
    plan = plan_for(experience=experience, days_per_week=days_per_week, equipment={"pullup_bar"})

    assert len(plan["days"]) == days_per_week
    assert plan["weekly_sets_by_muscle"]["back"] > 0
    assert "pulling" not in notes_of(plan)


@pytest.mark.parametrize("days_per_week", [5, 6])
def test_days_with_no_main_lift_are_dropped_and_explained(days_per_week):
    # A bar is all the user has, and they dislike everything done on it: nothing is left for a Pull day.
    plan = plan_for(experience="none", days_per_week=days_per_week, equipment={"pullup_bar"}, disliked=BAR_PULLS)

    assert_valid_plan(plan, equipment={"pullup_bar"}, disliked=BAR_PULLS, requested_days=days_per_week)
    assert all(day["slots"] for day in plan["days"])
    assert not any(day["name"].startswith("Pull") for day in plan["days"])
    assert plan["settings"]["days_per_week"] == len(plan["days"]) == 4
    assert f"so this plan has 4 training days instead of {days_per_week}." in notes_of(plan)
    assert ("No pulling exercise fits your equipment and dislikes, so pulling work is missing from this plan. "
            "Dumbbells or a kettlebell would fix that.") in plan["notes"]  # the bar they own is not suggested


def test_a_day_left_with_only_accessories_is_dropped_too():
    plan = plan_for(experience="advanced", days_per_week=6, equipment=set())

    assert [day["name"] for day in plan["days"]] == ["Push A", "Legs A", "Push B", "Legs B"]
    assert "No main lift fits your equipment and dislikes on Pull A and Pull B" in notes_of(plan)


def test_a_plan_with_no_main_lift_at_all_raises():
    main_lifts = {e["id"] for e in LIBRARY.values() if e["is_compound"] and e["equipment"] == "bodyweight"}

    with pytest.raises(ValueError, match="no main lift fits"):
        plan_for(equipment=set(), disliked=main_lifts)


def test_work_left_out_while_the_muscle_is_still_trained_gets_a_softer_note():
    plan = plan_for(experience="advanced", equipment=set())  # push-ups train shoulders; no raise fits

    assert plan["weekly_sets_by_muscle"]["shoulders"] > 0
    assert ("Some shoulder work was left out because nothing else fits your equipment and dislikes. "
            "A resistance band or dumbbells would fix that.") in plan["notes"]


def test_left_out_work_gets_no_equipment_hint_when_no_equipment_would_help():
    owned = ALL_EQUIPMENT - {"other"}
    calves = {e["id"] for e in LIBRARY.values() if e["pattern"] == "calves" and e["equipment"] != "other"}

    plan = plan_for(experience="advanced", equipment=owned, disliked=calves)

    assert "No calf exercise fits your equipment and dislikes, so calf work is missing from this plan." in plan["notes"]


@pytest.mark.parametrize("experience", ["none", "beginner", "intermediate", "advanced"])
@pytest.mark.parametrize("days_per_week", [2, 3, 4, 5, 6])
def test_a_plan_with_nothing_missing_has_no_notes(experience, days_per_week):
    # Every equipment class, no dislikes: some muscles still sit under the weekly target on
    # short plans, and that alone is not worth a note the person can do nothing about.
    plan = plan_for(experience=experience, days_per_week=days_per_week, equipment=ALL_EQUIPMENT)

    assert plan["notes"] == []
    assert plan["weekly_set_target"]["min"] > 0 and set(plan["weekly_sets_by_muscle"]) == set(w.MAJOR_MUSCLES)


def test_next_targets_refuses_a_slot_without_sets():
    slot = {"exercise_id": next(iter(LIBRARY)), "sets": 0, "rep_min": 8, "rep_max": 12}
    with pytest.raises(ValueError, match="at least one set"):
        w.next_targets(slot, [{"weight_kg": 20, "reps": [8]}])


def test_a_slot_with_no_fitting_exercise_uses_a_related_pattern():
    upper_a = plan_for(experience="advanced", equipment={"dumbbell"})["days"][0]["slots"]

    # No dumbbell pull-down exists, so the vertical-pull slot becomes a second row.
    assert [slot["pattern"] for slot in upper_a].count("pull_horizontal") == 2
    assert len(upper_a) == w.EXERCISES_PER_DAY["advanced"]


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
        assert all(LIBRARY[slot["exercise_id"]]["is_compound"] for slot in day["slots"][:3])
        assert all(2 <= slot["sets"] <= 3 for slot in day["slots"])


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


def test_trimming_ties_go_to_the_accessory_slot_then_the_later_day():
    def day(name):
        return {"name": name, "slots": [{"pattern": "core", "exercise_id": "x", "sets": 3} for _ in range(2)]}

    trimmed = w._trim_to_cap([day("A"), day("B")], 11)

    assert [[s["sets"] for s in d["slots"]] for d in trimmed] == [[3, 3], [3, 2]]


@pytest.mark.parametrize("experience", w.EXPERIENCE_LEVELS)
@pytest.mark.parametrize("days_per_week", range(2, 7))
@pytest.mark.parametrize("equipment", EQUIPMENT_SETS.values(), ids=EQUIPMENT_SETS.keys())
def test_minors_get_a_conservative_plan(experience, days_per_week, equipment):
    plan = plan_for(experience=experience, days_per_week=days_per_week, equipment=equipment, is_minor=True)

    assert_valid_plan(plan, equipment=equipment, requested_days=days_per_week)
    assert plan["settings"]["is_minor"] is True
    assert plan["weekly_set_target"]["max"] <= w.MINOR_WEEKLY_SET_CAP
    assert all(len(day["slots"]) <= w.MINOR_MAX_EXERCISES_PER_DAY for day in plan["days"])
    for slot in slots_of(plan):
        assert LIBRARY[slot["exercise_id"]]["level"] != "expert"
        assert slot["rep_min"] >= 8
        assert slot["sets"] <= w.MINOR_MAX_SETS
    assert plan["notes"][:3] == list(w.MINOR_NOTES)
    assert "technique comes first" in notes_of(plan).lower() and "supervising" in notes_of(plan)


def test_adults_get_no_minor_notes_and_may_get_expert_lifts():
    plan = plan_for(experience="advanced", days_per_week=6)

    assert not set(w.MINOR_NOTES) & set(plan["notes"])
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
    plan = plan_for(equipment={"pullup_bar"})
    row = next(slot for slot in slots_of(plan) if slot["exercise_id"] == "Inverted_Row")

    with pytest.raises(ValueError, match="no slot 'nope'"):
        w.swap_exercise(plan, "nope", equipment={"pullup_bar"})
    with pytest.raises(ValueError, match="no other pull_horizontal exercise"):
        w.swap_exercise(plan, row["slot_id"], equipment={"pullup_bar"})


def test_a_misspelt_equipment_class_is_named_instead_of_looking_like_nothing_fits():
    plan = plan_for()

    with pytest.raises(ValueError, match=r"unknown equipment \['dumbell'\]"):
        w.swap_exercise(plan, plan["days"][0]["slots"][0]["slot_id"], equipment={"dumbell"})
    with pytest.raises(ValueError, match=r"unknown equipment \['dumbell'\]"):
        w.alternatives("Barbell_Squat", equipment={"dumbell"})


def test_alternatives_share_the_pattern_and_fit_the_equipment():
    options = w.alternatives("Barbell_Squat", equipment={"dumbbell"}, disliked={"Dumbbell_Squat"}, limit=3)

    assert [option["id"] for option in options] == ["Bodyweight_Squat", "Plie_Dumbbell_Squat", "Freehand_Jump_Squat"]
    assert all(option["pattern"] == "squat" for option in options)
    options[0]["name"] = "changed"
    assert LIBRARY["Bodyweight_Squat"]["name"] == "Bodyweight Squat"  # copies, not the cached library


def test_alternatives_default_limit_and_unknown_ids():
    assert len(w.alternatives("Crunches", equipment=ALL_EQUIPMENT)) == 5
    assert "Plank" not in [e["id"] for e in w.alternatives("Crunches", equipment=set(), limit=50)]
    with pytest.raises(ValueError, match="unknown exercise id"):
        w.alternatives("Not_A_Real_Exercise", equipment=ALL_EQUIPMENT)
    with pytest.raises(ValueError, match="experience must be one of"):
        w.alternatives("Crunches", equipment=ALL_EQUIPMENT, experience="expert")


def test_alternatives_hide_expert_lifts_unless_the_user_may_be_given_them():
    def squat_ids(**who):
        return [e["id"] for e in w.alternatives("Barbell_Squat", equipment=ALL_EQUIPMENT, limit=50, **who)]

    assert "Front_Barbell_Squat" not in squat_ids()  # strictest cap by default
    assert "Front_Barbell_Squat" not in squat_ids(experience="advanced")  # still a minor by default
    assert "Front_Barbell_Squat" not in squat_ids(experience="beginner", is_minor=False)
    assert "Front_Barbell_Squat" in squat_ids(experience="advanced", is_minor=False)


@pytest.mark.parametrize("liked", [(), ("Machine_Bench_Press",), ("Pushups", "Cable_Chest_Press")])
def test_alternatives_lead_with_the_exercise_a_swap_would_pick(liked):
    plan = plan_for()
    slot = plan["days"][0]["slots"][0]
    today = {s["exercise_id"] for s in plan["days"][0]["slots"]}

    options = w.alternatives(slot["exercise_id"], equipment=ALL_EQUIPMENT, liked=liked, limit=50,
                             **{key: plan["settings"][key] for key in ("experience", "is_minor")})
    swapped = w.swap_exercise(plan, slot["slot_id"], equipment=ALL_EQUIPMENT, liked=liked)

    first_free = next(option["id"] for option in options if option["id"] not in today)
    assert swapped["days"][0]["slots"][0]["exercise_id"] == first_free
    assert [option["id"] for option in options[:len(liked)]] == sorted(liked, key=list(LIBRARY).index)
