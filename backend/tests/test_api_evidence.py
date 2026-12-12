import itertools
from datetime import datetime

import pytest
from conftest import PROFILE, agrees_with_code, code_constant

import evidence
import evidence_store
import guidelines
from calculator import calculate_targets
from models import GuidelineChange
from routers.evidence import CREDIT, MAX_PAGE_SIZE, SCREENING_NOTE

FIRST, SECOND = list(evidence.TOPICS)[:2]
ABSTRACT = "BACKGROUND: an abstract that must never be stored or returned."


def record(pmid, **overrides) -> dict:
    base = {
        "pmid": str(pmid), "title": f"Meta-analysis {pmid}.", "journal": "Sports medicine", "year": 2026,
        "published": f"2026-11-{int(pmid):02d}", "publication_types": ["Journal Article", "Meta-Analysis"],
        "doi": None, "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/", "retracted": False,
        "expression_of_concern": False, "abstract": ABSTRACT,
    }
    return {**base, **overrides}


def fill_library(session_factory, by_topic) -> datetime:
    """Run one refresh over fake search results (an exception fails that topic); returns when it finished."""
    def search(topic, *, days):
        found = by_topic.get(topic, [])
        if isinstance(found, Exception):
            raise found
        return found

    with session_factory() as db:
        return evidence_store.refresh_library(db, search=search, fetch=lambda pmids: []).finished_at


# --- sign-in is required -----------------------------------------------------------------------------
@pytest.mark.parametrize("path", [
    "/api/evidence/guidelines", "/api/evidence/guidelines/water_ml_per_kg", "/api/evidence/papers",
    "/api/evidence/status",
])
def test_the_evidence_api_needs_a_signed_in_user(anon_client, path):
    assert anon_client.get(path).status_code == 401


# --- guidelines --------------------------------------------------------------------------------------
def test_every_guideline_is_listed_with_its_range_summary_and_sources(client):
    listed = client.get("/api/evidence/guidelines").json()
    assert [g["key"] for g in listed] == [g["key"] for g in guidelines.load_guidelines()]
    protein = next(g for g in listed if g["key"] == "protein_g_per_kg_cut")
    assert set(protein) == {
        "key", "topic", "value", "unit", "safe_min", "safe_max", "summary", "applies_to", "evidence", "sources",
    }
    assert (protein["value"], protein["safe_min"], protein["safe_max"]) == (2.2, 1.6, 3.1)
    assert (protein["unit"], protein["applies_to"], protein["evidence"]) == ("g/kg/day", "adults", "cited")
    assert protein["sources"][0] == {
        "pmid": "24092765",
        "title": "A systematic review of dietary protein during caloric restriction in resistance trained "
        "lean athletes: a case for higher intakes.",
        "journal": "International journal of sport nutrition and exercise metabolism",
        "year": 2014,
        "tier": "systematic_review",
        "url": "https://pubmed.ncbi.nlm.nih.gov/24092765/",
    }


def test_a_rule_of_thumb_says_so_and_has_no_sources(client):
    water = client.get("/api/evidence/guidelines/water_ml_per_kg").json()
    assert (water["evidence"], water["sources"]) == ("convention", [])


def test_one_guideline_can_be_read_by_key(client):
    listed = client.get("/api/evidence/guidelines").json()
    assert client.get("/api/evidence/guidelines/cut_pace_slow").json() == next(
        g for g in listed if g["key"] == "cut_pace_slow"
    )
    assert client.get("/api/evidence/guidelines/does_not_exist").status_code == 404
    assert client.get("/api/evidence/guidelines/Not-A-Key").status_code == 422


def test_the_served_value_is_the_one_in_force_after_an_audited_change(client, session_factory):
    with session_factory() as db:
        db.add(GuidelineChange(
            key="training_frequency_per_muscle_per_week", old_value=2, new_value=3, why="test", source_pmids=["1"]
        ))
        db.commit()
    assert client.get("/api/evidence/guidelines/training_frequency_per_muscle_per_week").json()["value"] == 3


# --- the numbers the calculator uses are the numbers the library shows -------------------------------
def test_every_served_guideline_value_agrees_with_the_constant_in_code_it_describes(client):
    linked = [g for g in guidelines.load_guidelines() if g["constant"]]
    served = {g["key"]: g["value"] for g in client.get("/api/evidence/guidelines").json()}
    assert len(linked) == 23  # 16 in calculator.py, 7 in workouts.py
    for guideline in linked:
        assert agrees_with_code(served[guideline["key"]], code_constant(guideline["constant"])), guideline["key"]


@pytest.mark.parametrize("module, name, value, key", [
    ("calculator", "WATER_ML_PER_KG", 40, "water_ml_per_kg"),
    ("workouts", "REST_SECONDS_COMPOUND", 120, "rest_seconds_compound"),
])
def test_the_served_value_disagreeing_with_the_code_is_caught(client, monkeypatch, module, name, value, key):
    # The check above is only worth having if it fails when the two drift apart.
    import importlib

    monkeypatch.setattr(importlib.import_module(module), name, value)
    served = client.get(f"/api/evidence/guidelines/{key}").json()["value"]
    constant = next(g["constant"] for g in guidelines.load_guidelines() if g["key"] == key)
    assert not agrees_with_code(served, code_constant(constant))


EVERYONE = [
    {"sex": sex, "age": age, "goal": goal, "pace": pace}
    for sex, age, goal, pace in itertools.product(
        ("male", "female"), (16, 30), ("cut", "maintain", "bulk"), ("slow", "moderate", "aggressive")
    )
]


def targets_for(person) -> dict:
    return calculate_targets(height_cm=175, weight_kg=75, activity="moderate", **person)


def test_every_metric_names_guidelines_that_exist():
    known = {g["key"] for g in guidelines.load_guidelines()}
    for person in EVERYONE:
        for name, metric in targets_for(person).items():
            assert set(metric["guidelines"]) <= known, (person, name)


def test_every_number_the_calculator_takes_from_a_guideline_is_reachable_from_a_metric():
    in_calculator = {
        g["key"] for g in guidelines.load_guidelines() if g["constant"] and not g["constant"].split(".")[0].islower()
    }
    shown = {key for person in EVERYONE for metric in targets_for(person).values() for key in metric["guidelines"]}
    assert shown == in_calculator and "min_age_for_calorie_deficit_years" in shown


def test_the_guidelines_named_are_the_ones_that_set_the_number():
    cut = targets_for({"sex": "female", "age": 30, "goal": "cut", "pace": "aggressive"})
    assert cut["calories"]["guidelines"] == ["cut_pace_aggressive", "kcal_per_kg_fat", "min_calories_female"]
    assert cut["protein"]["guidelines"] == ["protein_g_per_kg_cut"]
    assert cut["weekly_change_kg"]["guidelines"] == ["cut_pace_aggressive", "kcal_per_kg_fat"]
    assert (cut["fat"]["guidelines"], cut["fiber"]["guidelines"]) == (["fat_pct_of_calories"], ["fiber_g_per_1000_kcal"])
    assert cut["water"]["guidelines"] == ["water_ml_per_kg"]
    assert all(cut[name]["guidelines"] == [] for name in ("carbs", "bmr", "tdee", "bmi"))

    maintain = targets_for({"sex": "male", "age": 30, "goal": "maintain", "pace": "moderate"})
    assert (maintain["calories"]["guidelines"], maintain["weekly_change_kg"]["guidelines"]) == ([], [])
    assert maintain["protein"]["guidelines"] == ["protein_g_per_kg_maintain"]


def test_under_18_the_sources_follow_the_goal_and_pace_actually_used():
    cut = targets_for({"sex": "male", "age": 16, "goal": "cut", "pace": "aggressive"})
    assert cut["calories"]["guidelines"] == ["min_age_for_calorie_deficit_years"]
    assert cut["protein"]["guidelines"] == ["protein_g_per_kg_maintain"]
    bulk = targets_for({"sex": "male", "age": 16, "goal": "bulk", "pace": "aggressive"})
    assert bulk["calories"]["guidelines"] == ["bulk_pace_slow", "kcal_per_kg_fat", "min_age_for_calorie_deficit_years"]


def test_both_targets_endpoints_say_which_guidelines_are_behind_each_metric(client):
    calculated = client.post("/api/targets/calculate", json=PROFILE).json()
    saved = client.put("/api/profile", json=PROFILE).json()["targets"]
    read = client.get("/api/profile").json()["targets"]
    for targets in (calculated, saved, read):
        assert targets["calories"]["guidelines"] == ["cut_pace_moderate", "kcal_per_kg_fat", "min_calories_male"]
        assert targets["protein"]["guidelines"] == ["protein_g_per_kg_cut"]
        assert set(targets["protein"]) == {"value", "unit", "why", "guidelines"}
    for key in calculated["calories"]["guidelines"]:
        assert client.get(f"/api/evidence/guidelines/{key}").status_code == 200


# --- papers ------------------------------------------------------------------------------------------
def test_an_empty_library_lists_no_papers(client):
    assert client.get("/api/evidence/papers").json() == {"total": 0, "limit": 20, "offset": 0, "papers": []}


def test_accepted_papers_are_listed_newest_first_with_metadata_and_links_only(client, session_factory):
    fill_library(session_factory, {
        FIRST: [record(1), record(3), record(2, publication_types=["Review"])],
        SECOND: [record(3), record(4, retracted=True)],
    })
    body = client.get("/api/evidence/papers").json()
    assert (body["total"], [p["pmid"] for p in body["papers"]]) == (2, ["3", "1"])
    assert body["papers"][0] == {
        "pmid": "3", "title": "Meta-analysis 3.", "journal": "Sports medicine", "year": 2026,
        "published": "2026-11-03", "publication_types": ["Journal Article", "Meta-Analysis"], "doi": None,
        "url": "https://pubmed.ncbi.nlm.nih.gov/3/", "tier": "meta_analysis", "topics": sorted([FIRST, SECOND]),
    }
    assert ABSTRACT not in client.get("/api/evidence/papers").text


def test_papers_can_be_filtered_by_topic_and_paged(client, session_factory):
    fill_library(session_factory, {FIRST: [record(n) for n in range(1, 6)], SECOND: [record(9)]})
    by_topic = client.get(f"/api/evidence/papers?topic={SECOND}").json()
    assert (by_topic["total"], [p["pmid"] for p in by_topic["papers"]]) == (1, ["9"])
    page = client.get(f"/api/evidence/papers?topic={FIRST}&limit=2&offset=2").json()
    assert (page["total"], page["limit"], page["offset"]) == (5, 2, 2)
    assert [p["pmid"] for p in page["papers"]] == ["3", "2"]
    # An empty topic, as a form sends it, means every topic.
    assert client.get("/api/evidence/papers?topic=&limit=1").json()["total"] == 6


@pytest.mark.parametrize("query", [
    "limit=0", f"limit={MAX_PAGE_SIZE + 1}", "limit=many", "offset=-1", "offset=100001", "topic=astrology",
    f"topic={'x' * 41}",
])
def test_page_size_offset_and_topic_are_bounded(client, query):
    assert client.get(f"/api/evidence/papers?{query}").status_code == 422


def test_the_largest_page_is_allowed(client):
    assert client.get(f"/api/evidence/papers?limit={MAX_PAGE_SIZE}").json()["limit"] == MAX_PAGE_SIZE


# --- status ------------------------------------------------------------------------------------------
def test_status_of_a_library_that_has_never_been_refreshed(client):
    status = client.get("/api/evidence/status").json()
    assert status["last_refreshed_at"] is None
    assert (status["last_attempt_at"], status["last_attempt_status"], status["failing_topics"]) == (None, None, [])
    assert status["capped_topics"] == []
    assert (status["papers"], status["turned_away"]) == (0, {"total": 0, "reasons": []})
    assert status["topics"] == [{"topic": topic, "papers": 0} for topic in evidence.TOPICS]
    assert (status["screening"], status["credit"]) == (SCREENING_NOTE, CREDIT)


def test_status_after_a_refresh(client, session_factory):
    finished_at = fill_library(session_factory, {
        FIRST: [record(1), record(2, publication_types=["Review"]), record(3, publication_types=["Preprint"])],
        SECOND: [record(1), record(4)],
    })
    status = client.get("/api/evidence/status").json()
    assert status["last_refreshed_at"] == finished_at.isoformat() + "Z"
    assert (status["last_attempt_status"], status["failing_topics"]) == ("ok", [])
    assert status["last_attempt_at"].endswith("Z") and status["last_attempt_at"] <= status["last_refreshed_at"]
    assert status["papers"] == 2
    assert status["topics"][:2] == [{"topic": FIRST, "papers": 1}, {"topic": SECOND, "papers": 2}]
    assert status["turned_away"] == {"total": 2, "reasons": [
        {"reason": "not_accepted_publication_type", "papers": 2}, {"reason": "preprint", "papers": 1},
    ]}


def test_a_refresh_that_could_not_check_every_topic_does_not_count_as_the_last_update(client, session_factory):
    complete = fill_library(session_factory, {FIRST: [record(1)]})
    fill_library(session_factory, {FIRST: [record(1)], SECOND: evidence.EvidenceSourceError("timeout")})
    status = client.get("/api/evidence/status").json()
    assert status["last_refreshed_at"] == complete.isoformat() + "Z"
    assert status["last_attempt_at"] >= status["last_refreshed_at"]  # equal when the clock is coarse
    assert (status["last_attempt_status"], status["failing_topics"]) == ("partial", [SECOND])
    assert "timeout" not in client.get("/api/evidence/status").text  # error text stays in the log and the run row

    fill_library(session_factory, dict.fromkeys(evidence.TOPICS, evidence.EvidenceSourceError("down")))
    status = client.get("/api/evidence/status").json()
    assert (status["last_attempt_status"], status["failing_topics"]) == ("failed", list(evidence.TOPICS))
    assert status["last_refreshed_at"] == complete.isoformat() + "Z"


def test_status_names_topics_whose_search_was_cut_short(client, session_factory):
    cut_short = evidence.SearchResults([record(1)])
    cut_short.truncated = True
    fill_library(session_factory, {SECOND: cut_short})
    status = client.get("/api/evidence/status").json()
    assert (status["capped_topics"], status["failing_topics"]) == ([SECOND], [])
    assert (status["last_attempt_status"], status["papers"]) == ("ok", 1)
    assert status["last_refreshed_at"] is not None  # a finished update: it is not tried again early


def test_a_retry_that_is_still_running_does_not_hide_what_the_last_attempt_found(client, session_factory):
    from models import RefreshRun, utcnow

    fill_library(session_factory, {FIRST: [record(1)], SECOND: evidence.EvidenceSourceError("timeout")})
    with session_factory() as db:
        db.add(RefreshRun(started_at=utcnow(), status="running", topics={}, errors=[], capped=[]))
        db.commit()
    status = client.get("/api/evidence/status").json()
    assert (status["last_attempt_status"], status["failing_topics"]) == ("partial", [SECOND])


def test_only_the_five_commonest_reasons_are_listed(client, session_factory):
    turned_away = [
        record(1, journal=None, title="A study in rats.", publication_types=["Preprint"], retracted=True,
               expression_of_concern=True),
        record(2, journal=None, publication_types=["Retraction of Publication"]),
    ]
    fill_library(session_factory, {FIRST: turned_away})
    reasons = client.get("/api/evidence/status").json()["turned_away"]
    assert reasons["total"] == 2 and len(reasons["reasons"]) == 5
    assert reasons["reasons"][:2] == [
        {"reason": "no_journal", "papers": 2}, {"reason": "not_accepted_publication_type", "papers": 2},
    ]


def test_the_screening_statement_is_one_sentence_that_says_what_it_is_not():
    assert SCREENING_NOTE.count(".") == 1 and SCREENING_NOTE.endswith(".")
    assert "does not mean" in SCREENING_NOTE and "retracted" in SCREENING_NOTE
    assert CREDIT == "Citations from PubMed, U.S. National Library of Medicine"
