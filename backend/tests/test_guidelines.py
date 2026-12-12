import copy
import json
import re

import pytest
from conftest import agrees_with_code, code_constant

import calculator
import evidence
import guidelines
from guidelines import get, load_guidelines, propose_update, source_tier_matches
from scripts.verify_guideline_sources import VERIFIED_PATH, find_problems

GUIDELINES = load_guidelines()
VERIFIED = json.loads(VERIFIED_PATH.read_text(encoding="utf-8"))["papers"]
RECORD_KEYS = {
    "key", "topic", "value", "unit", "safe_min", "safe_max", "summary", "applies_to", "evidence", "constant", "sources",
}
# Every calculator constant that is a number the app gives people. A new pace or goal added to
# calculator.py fails test_every_calculator_constant_has_a_guideline until it gets a guideline.
CALCULATOR_CONSTANTS = (
    "PROTEIN_G_PER_KG", "FAT_PCT_OF_CALORIES", "FIBER_G_PER_1000_KCAL", "WATER_ML_PER_KG",
    "GOAL_PACE_PCT_PER_WEEK", "MIN_CALORIES", "KCAL_PER_KG_FAT", "ADULT_AGE",
)
# Planner numbers that are guidelines. One added to workouts.py without a guideline is not caught
# here; one of these losing its link, or drifting from the file, is.
WORKOUT_CONSTANTS = {
    "weekly_hard_sets_per_muscle_beginner": "workouts.WEEKLY_SETS_RANGE.beginner",
    "weekly_hard_sets_per_muscle_intermediate": "workouts.WEEKLY_SETS_RANGE.intermediate",
    "weekly_hard_sets_per_muscle_advanced": "workouts.WEEKLY_SETS_RANGE.advanced",
    "hypertrophy_reps_min": "workouts.COMPOUND_REPS.intermediate.0",
    "hypertrophy_reps_max": "workouts.COMPOUND_REPS.beginner.1",
    "rest_seconds_compound": "workouts.REST_SECONDS_COMPOUND",
    "rest_seconds_isolation": "workouts.REST_SECONDS_ISOLATION",
}
PLANNER_KEYS = {
    "weekly_hard_sets_per_muscle_beginner", "weekly_hard_sets_per_muscle_intermediate",
    "weekly_hard_sets_per_muscle_advanced", "hypertrophy_reps_min", "hypertrophy_reps_max",
    "training_frequency_per_muscle_per_week", "double_progression_load_increase_fraction",
    "rest_seconds_compound", "rest_seconds_isolation", "youth_training_sessions_per_week",
    "youth_supervision_required_under_age_years", "min_age_for_calorie_deficit_years",
}
by_key = pytest.mark.parametrize("guideline", GUIDELINES, ids=[g["key"] for g in GUIDELINES])


def is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def leaves(path: str, value) -> dict:
    """{"A.b.c": number} for every number inside a (possibly nested) calculator constant."""
    if not isinstance(value, dict):
        return {path: value}
    return {k: v for key, child in value.items() for k, v in leaves(f"{path}.{key}", child).items()}


def calculator_values() -> dict:
    return {k: v for name in CALCULATOR_CONSTANTS for k, v in leaves(name, getattr(calculator, name)).items()}


# --- the data file -----------------------------------------------------------------------------------
@by_key
def test_record_has_the_agreed_shape(guideline):
    assert set(guideline) == RECORD_KEYS
    assert re.fullmatch(r"[a-z0-9_]+", guideline["key"])
    assert guideline["topic"] in evidence.TOPICS
    assert all(is_number(guideline[field]) for field in ("value", "safe_min", "safe_max"))
    assert isinstance(guideline["unit"], str) and guideline["unit"]
    assert guideline["applies_to"] in guidelines.APPLIES_TO
    assert guideline["evidence"] in guidelines.EVIDENCE_KINDS
    assert guideline["constant"] is None or isinstance(guideline["constant"], str)
    for source in guideline["sources"]:
        assert set(source) == {"pmid", "title", "year", "tier"}
        assert source["pmid"].isdigit() and source["title"] and isinstance(source["year"], int)
        assert source["tier"] in guidelines.SOURCE_TIERS


@by_key
def test_summary_is_two_or_three_plain_sentences(guideline):
    sentences = re.split(r"(?<=[.!?])\s+", guideline["summary"].strip())
    assert 2 <= len(sentences) <= 3
    assert guideline["summary"].endswith(".")


@by_key
def test_value_is_inside_its_safe_bounds(guideline):
    assert guideline["safe_min"] <= guideline["value"] <= guideline["safe_max"]


@by_key
def test_uncited_numbers_say_so(guideline):
    assert (guideline["evidence"] == "convention") == (guideline["sources"] == [])


def test_keys_are_unique():
    keys = [g["key"] for g in GUIDELINES]
    assert len(keys) == len(set(keys))


def in_calculator(guideline) -> bool:
    return bool(guideline["constant"]) and not guideline["constant"].split(".")[0].islower()


def test_values_equal_the_calculator_constants():
    expected = calculator_values()
    linked = {g["constant"]: g["value"] for g in GUIDELINES if in_calculator(g)}
    assert linked == expected


def test_every_calculator_constant_has_a_guideline():
    linked = [g["constant"] for g in GUIDELINES if in_calculator(g)]
    assert sorted(linked) == sorted(calculator_values())


def test_every_planner_number_that_is_a_guideline_names_its_constant():
    linked = {g["key"]: g["constant"] for g in GUIDELINES if g["constant"] and not in_calculator(g)}
    assert linked == WORKOUT_CONSTANTS


@pytest.mark.parametrize("guideline", [g for g in GUIDELINES if g["constant"]], ids=lambda g: g["key"])
def test_every_value_agrees_with_the_constant_in_code_wherever_it_lives(guideline):
    assert agrees_with_code(guideline["value"], code_constant(guideline["constant"]))


def test_the_planner_holds_the_numbers_the_file_says_it_does():
    import workouts

    assert get("rest_seconds_compound")["value"] == workouts.REST_SECONDS_COMPOUND == 150
    assert get("rest_seconds_isolation")["value"] == workouts.REST_SECONDS_ISOLATION == 90
    assert get("hypertrophy_reps_min")["value"] == min(low for low, _ in workouts.COMPOUND_REPS.values())
    assert get("hypertrophy_reps_max")["value"] == max(high for _, high in workouts.COMPOUND_REPS.values())
    low, high = workouts.WEEKLY_SETS_RANGE["intermediate"]
    assert low <= get("weekly_hard_sets_per_muscle_intermediate")["value"] <= high


def test_a_planner_constant_drifting_from_the_file_is_caught(monkeypatch):
    import workouts

    monkeypatch.setattr(workouts, "REST_SECONDS_ISOLATION", 75)
    assert not agrees_with_code(get("rest_seconds_isolation")["value"], code_constant("workouts.REST_SECONDS_ISOLATION"))
    monkeypatch.setattr(workouts, "WEEKLY_SETS_RANGE", {**workouts.WEEKLY_SETS_RANGE, "beginner": (9, 12)})
    assert not agrees_with_code(8, code_constant("workouts.WEEKLY_SETS_RANGE.beginner"))


def test_the_training_and_youth_numbers_a_planner_needs_are_present():
    assert {g["key"] for g in GUIDELINES} >= PLANNER_KEYS


def test_youth_rules_apply_to_minors_and_cannot_be_relaxed():
    for key in ("min_age_for_calorie_deficit_years", "youth_supervision_required_under_age_years"):
        rule = get(key)
        assert rule["applies_to"] == "minors"
        assert rule["safe_min"] == rule["value"] == rule["safe_max"] == 18


# --- citations ---------------------------------------------------------------------------------------
@by_key
def test_every_source_matches_what_ncbi_returned(guideline):
    for source in guideline["sources"]:
        verified = VERIFIED[source["pmid"]]
        assert (verified["title"], verified["year"]) == (source["title"], source["year"])
        assert source_tier_matches(source["tier"], verified["title"], verified["publication_types"])
        assert not verified["retracted"] and not verified["expression_of_concern"]


def test_verified_file_holds_metadata_only_and_nothing_unused():
    cited = {s["pmid"] for g in GUIDELINES for s in g["sources"]}
    assert set(VERIFIED) == cited
    allowed = {
        "pmid", "title", "journal", "year", "published", "publication_types", "doi", "url",
        "retracted", "expression_of_concern",
    }
    assert all(set(paper) == allowed for paper in VERIFIED.values())


def test_verification_script_finds_no_problems_in_the_committed_files():
    assert find_problems(GUIDELINES, VERIFIED) == []


def test_verification_script_reports_each_kind_of_problem():
    record = copy.deepcopy(get("min_calories_male"))
    pmid = record["sources"][0]["pmid"]
    good = VERIFIED[pmid]
    assert len(find_problems([record], {})) == 1
    assert len(find_problems([record], {pmid: {**good, "title": "Something else"}})) == 1
    assert len(find_problems([record], {pmid: {**good, "year": 1999}})) == 1
    assert len(find_problems([record], {pmid: {**good, "retracted": True}})) == 1
    assert len(find_problems([record], {pmid: {**good, "publication_types": ["Journal Article"]}})) == 1


@pytest.mark.parametrize("tier, title, publication_types, expected", [
    ("guideline", "Any", ["Journal Article", "Practice Guideline"], True),
    ("guideline", "Any", ["Journal Article", "Review"], False),
    ("meta_analysis", "Any", ["Network Meta-Analysis"], True),
    ("systematic_review", "Any", ["Meta-Analysis"], False),
    ("position_stand", "Any", ["Consensus Statement"], True),
    ("position_stand", "Society Position Stand: protein", ["Journal Article"], True),
    ("position_stand", "A narrative review", ["Journal Article", "Review"], False),
    ("review", "Any", ["Review"], True),
    ("blog_post", "Any", ["Review"], False),
])
def test_source_tier_must_be_supported_by_ncbi_metadata(tier, title, publication_types, expected):
    assert source_tier_matches(tier, title, publication_types) is expected


# --- loading -----------------------------------------------------------------------------------------
def test_load_returns_a_fresh_copy_each_time():
    first = load_guidelines()
    first[0]["value"] = -1
    assert load_guidelines()[0]["value"] != -1


def test_get_returns_one_guideline_or_raises():
    assert get("protein_g_per_kg_cut")["value"] == calculator.PROTEIN_G_PER_KG["cut"]
    with pytest.raises(KeyError):
        get("does_not_exist")


# --- the update gate ---------------------------------------------------------------------------------
def test_propose_update_returns_a_new_guideline_and_leaves_the_old_one_alone():
    original = get("protein_g_per_kg_cut")
    before = copy.deepcopy(original)
    updated = propose_update(original, 2.4)
    assert updated == {**before, "value": 2.4, "previous_value": 2.2}
    assert original == before
    updated["sources"][0]["title"] = "changed"
    assert original == before


@pytest.mark.parametrize("bound", ["safe_min", "safe_max"])
def test_propose_update_allows_the_bounds_themselves(bound):
    guideline = get("fat_pct_of_calories")
    assert propose_update(guideline, guideline[bound])["value"] == guideline[bound]


@pytest.mark.parametrize("key, new_value", [
    ("fat_pct_of_calories", 0.19),
    ("fat_pct_of_calories", 0.36),
    ("min_calories_female", 1199),
    ("cut_pace_aggressive", 0.011),
    ("min_age_for_calorie_deficit_years", 17),
    ("protein_g_per_kg_cut", float("nan")),
    ("protein_g_per_kg_cut", float("inf")),
    ("protein_g_per_kg_cut", "2.4"),
    ("protein_g_per_kg_cut", None),
    ("protein_g_per_kg_cut", True),
    ("protein_g_per_kg_cut", 10**400),  # too large for a float: still a refusal, not an OverflowError
    ("protein_g_per_kg_cut", -(10**400)),
])
def test_propose_update_refuses_values_outside_the_safe_range(key, new_value):
    guideline = get(key)
    before = copy.deepcopy(guideline)
    with pytest.raises(ValueError):
        propose_update(guideline, new_value)
    assert guideline == before


def test_every_ordered_group_names_real_guidelines_that_are_in_order_today():
    values = {g["key"]: g["value"] for g in GUIDELINES}
    for group in guidelines.ORDERED_GROUPS:
        in_order = [values[key] for key in group]
        assert in_order == sorted(set(in_order))


@pytest.mark.parametrize("key, new_value", [
    ("cut_pace_slow", 0.005),  # inside its own safe range, but equal to the moderate pace
    ("cut_pace_moderate", 0.0025),  # equal to slow
    ("bulk_pace_moderate", 0.005),  # equal to aggressive
    ("bulk_pace_aggressive", 0.0025),  # equal to moderate
    ("weekly_hard_sets_per_muscle_beginner", 12),  # equal to intermediate
    ("weekly_hard_sets_per_muscle_advanced", 10),  # below intermediate
])
def test_propose_update_refuses_a_value_that_breaks_an_ordered_group(key, new_value):
    guideline = get(key)
    assert guideline["safe_min"] <= new_value <= guideline["safe_max"]
    with pytest.raises(ValueError, match="order"):
        propose_update(guideline, new_value)


def test_every_not_above_pair_names_real_guidelines_that_are_in_order_today():
    values = {g["key"]: g["value"] for g in GUIDELINES}
    for lower, higher in guidelines.NOT_ABOVE_GROUPS:
        assert values[lower] <= values[higher]


def test_isolation_rest_may_equal_compound_rest_but_never_exceed_it():
    assert get("rest_seconds_isolation")["value"] == 90 and get("rest_seconds_compound")["value"] == 150
    # 160 and 100 are inside their own safe ranges (60-180 and 90-300).
    with pytest.raises(ValueError, match="order"):
        propose_update(get("rest_seconds_isolation"), 160)
    assert propose_update(get("rest_seconds_isolation"), 150)["value"] == 150  # equal is allowed
    current = [{**g, "value": 120} if g["key"] == "rest_seconds_isolation" else g for g in GUIDELINES]
    with pytest.raises(ValueError, match="order"):
        propose_update(get("rest_seconds_compound"), 100, others=current)
    assert propose_update(get("rest_seconds_compound"), 120, others=current)["value"] == 120


def test_propose_update_allows_a_change_that_keeps_the_group_in_order():
    assert propose_update(get("cut_pace_slow"), 0.003)["value"] == 0.003
    assert propose_update(get("bulk_pace_moderate"), 0.003)["value"] == 0.003


def test_the_order_is_checked_against_the_current_values_passed_in():
    # Once moderate has moved up to 0.007, slow may go to 0.005, and aggressive may not drop to 0.006.
    current = [{**g, "value": 0.007} if g["key"] == "cut_pace_moderate" else g for g in GUIDELINES]
    assert propose_update(get("cut_pace_slow"), 0.005, others=current)["value"] == 0.005
    with pytest.raises(ValueError, match="order"):
        propose_update(get("cut_pace_aggressive"), 0.006, others=current)


def test_automatic_updates_can_never_lower_a_calorie_floor():
    for key in ("min_calories_male", "min_calories_female"):
        floor = get(key)
        assert floor["safe_min"] == floor["value"]
