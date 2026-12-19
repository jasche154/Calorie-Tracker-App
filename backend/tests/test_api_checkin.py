from datetime import date, timedelta

import pytest
from conftest import PROFILE, sign_in

from exercise_library import load_exercises

TODAY = date.today()
CHICKEN = {"name": "Chicken breast", "calories": 165, "protein": 31, "carbs": 0, "fat": 3.6}
RICE = {"name": "Cooked rice", "calories": 130, "protein": 2.7, "carbs": 28, "fat": 0.3}
PREFS = {"focus": "everything", "experience": "beginner", "days_per_week": 3, "equipment": ["bodyweight"]}


def ago(days: int) -> str:
    return (TODAY - timedelta(days=days)).isoformat()


def log_food(client, days_ago: list[int], grams: float = 1000, food: dict = CHICKEN) -> None:
    """1 kg of chicken is 1650 kcal and 310 g protein."""
    food = client.post("/api/foods", json=food).json()
    for days in days_ago:
        assert client.post("/api/log", json={"date": ago(days), "food_id": food["id"], "grams": grams}).status_code == 201


def weigh(client, by_days_ago: dict[int, float]) -> None:
    for days, kg in by_days_ago.items():
        assert client.post("/api/weights", json={"date": ago(days), "weight_kg": kg}).status_code == 201


def train(client, days_ago: list[int]) -> None:
    exercise_id = next(iter(load_exercises()))
    for days in days_ago:
        body = {"date": ago(days), "exercises": [{"exercise_id": exercise_id, "sets": [{"reps": 8}]}]}
        assert client.post("/api/training/sessions", json=body).status_code == 201


def checkin(client, **params) -> dict:
    r = client.get("/api/checkin", params=params)
    assert r.status_code == 200
    return r.json()


def test_checkin_needs_a_session_and_a_profile(anon_client, mailer):
    assert anon_client.get("/api/checkin").status_code == 401
    sign_in(anon_client, mailer)
    r = anon_client.get("/api/checkin")
    assert (r.status_code, r.json()["detail"]) == (404, "No profile yet")


def test_new_account_gets_an_empty_week_and_is_asked_only_to_log(client):
    client.put("/api/profile", json=PROFILE)
    result = checkin(client)
    assert (result["start"], result["end"]) == (ago(6), ago(0))
    assert result["summary"]["days_logged"] == 0
    assert result["summary"]["calories"]["average"] is None
    assert result["summary"]["weight_change_kg"] is None
    # Nobody set up training, so nobody is held to a plan they never chose.
    assert result["summary"]["workouts"] is None
    assert result["suggestion"]["kind"] == "log_more"
    assert result["estimate"] is None


def test_checkin_sums_up_the_week_from_the_persons_own_logs(client):
    client.put("/api/profile", json=PROFILE)
    client.put("/api/training/preferences", json=PREFS)
    log_food(client, [0, 1, 2, 3, 8])
    weigh(client, {0: 79.6, 1: 79.6, 2: 79.6, 7: 80, 8: 80, 9: 80})
    train(client, [0, 3, 9])
    targets = client.get("/api/profile").json()["targets"]

    result = checkin(client)

    assert result["summary"] == {
        "days": 7, "days_logged": 4,
        "calories": {"average": 1650, "target": targets["calories"]["value"]},
        "protein": {"average": 310, "target": targets["protein"]["value"]},
        "weight_change_kg": -0.4,
        "workouts": {"done": 2, "planned": 3},
    }
    assert result["suggestion"]["kind"] == "keep_going"


def test_suggestion_carries_the_guideline_keys_the_app_can_show_sources_for(client):
    client.put("/api/profile", json=PROFILE)
    log_food(client, [0, 1, 2], grams=1500, food=RICE)  # 1950 kcal and about 40 g of protein a day
    suggestion = checkin(client)["suggestion"]
    assert suggestion["kind"] == "protein"
    assert suggestion["guidelines"] == ["protein_g_per_kg_cut"]
    for key in suggestion["guidelines"]:
        assert client.get(f"/api/evidence/guidelines/{key}").status_code == 200


@pytest.mark.parametrize("sex, minimum", [("male", 1500), ("female", 1200)])
def test_logging_well_under_the_calorie_minimum_is_not_a_keep_going(client, sex, minimum):
    client.put("/api/profile", json={**PROFILE, "sex": sex})
    log_food(client, [0, 1, 2, 3], grams=600)  # 990 kcal a day, with plenty of protein
    suggestion = checkin(client)["suggestion"]
    assert suggestion["kind"] == "under_minimum"
    assert f"well under {minimum} kcal" in suggestion["reason"]
    assert suggestion["guidelines"] == [f"min_calories_{sex}"]
    assert client.get(f"/api/evidence/guidelines/min_calories_{sex}").status_code == 200


def test_estimate_appears_with_two_weeks_of_logging_and_weigh_ins(client):
    client.put("/api/profile", json=PROFILE)
    log_food(client, list(range(14)))
    weigh(client, {0: 80, 1: 80, 2: 80, 7: 80, 8: 80, 9: 80})
    estimate = checkin(client)["estimate"]
    assert (estimate["low_kcal"], estimate["high_kcal"]) == (1400, 1900)
    assert estimate["guidelines"] == ["kcal_per_kg_fat"]
    # Information only: the targets are what they were.
    assert client.get("/api/profile").json()["targets"]["calories"]["value"] != 1650


def test_today_comes_from_the_browser_and_follows_the_date_rules(client):
    client.put("/api/profile", json=PROFILE)
    log_food(client, [7, 8, 9])
    assert checkin(client)["summary"]["days_logged"] == 0
    a_week_ago = checkin(client, today=ago(7))
    assert a_week_ago["end"] == ago(7)
    assert a_week_ago["summary"]["days_logged"] == 3
    assert client.get("/api/checkin", params={"today": ago(-2)}).status_code == 422
    assert client.get("/api/checkin", params={"today": "1999-12-31"}).status_code == 422


def test_each_person_sees_only_their_own_week(client, other_client):
    client.put("/api/profile", json=PROFILE)
    other_client.put("/api/profile", json=PROFILE)
    other_client.put("/api/training/preferences", json=PREFS)
    log_food(other_client, [0, 1, 2, 3])
    weigh(other_client, {0: 70, 1: 70, 2: 70, 7: 80, 8: 80, 9: 80})
    train(other_client, [0, 1, 2])

    mine = checkin(client)
    assert mine["summary"]["days_logged"] == 0
    assert mine["summary"]["weight_change_kg"] is None
    assert mine["summary"]["workouts"] is None
    assert mine["suggestion"]["kind"] == "log_more"
    assert checkin(other_client)["suggestion"]["kind"] == "ease_off"


@pytest.mark.parametrize("focus, workouts, kind", [
    ("everything", {"done": 0, "planned": 3}, "log_more"),
    ("nutrition", None, "log_more"),  # never shown the Train tab, so never asked to train
    ("workouts", {"done": 0, "planned": 3}, "training"),  # here to train, so not asked to log food
])
def test_checkin_follows_what_the_person_uses_the_app_for(client, focus, workouts, kind):
    client.put("/api/profile", json=PROFILE)
    client.put("/api/training/preferences", json={**PREFS, "focus": focus})
    result = checkin(client)
    assert result["summary"]["workouts"] == workouts
    assert result["suggestion"]["kind"] == kind


def test_a_plan_counts_as_training_even_when_the_questions_were_skipped(client):
    client.put("/api/profile", json=PROFILE)
    planned = client.get("/api/training/plan").json()["settings"]["days_per_week"]
    assert checkin(client)["summary"]["workouts"] == {"done": 0, "planned": planned}


def test_under_18_gets_no_weight_trend_no_estimate_and_nothing_about_weight(anon_client, mailer):
    fifteen = (TODAY - timedelta(days=15 * 365 + 10)).isoformat()
    assert sign_in(anon_client, mailer, birth_date=fifteen).json()["is_minor"] is True
    anon_client.put("/api/profile", json={**PROFILE, "age": 15, "weight_kg": 60})
    log_food(anon_client, list(range(14)), grams=2000)  # twice the target, every day
    weigh(anon_client, {0: 50, 1: 50, 2: 50, 7: 60, 8: 60, 9: 60})

    result = checkin(anon_client)

    assert result["summary"]["weight_change_kg"] is None
    assert result["estimate"] is None
    assert result["suggestion"]["kind"] == "keep_going"
    assert "weight" not in f"{result['suggestion']['text']} {result['suggestion']['reason']}".lower()


def test_under_18_eating_very_little_is_told_without_numbers_or_sources(anon_client, mailer):
    fifteen = (TODAY - timedelta(days=15 * 365 + 10)).isoformat()
    assert sign_in(anon_client, mailer, birth_date=fifteen).json()["is_minor"] is True
    anon_client.put("/api/profile", json={**PROFILE, "age": 15, "weight_kg": 60})
    log_food(anon_client, [0, 1, 2, 3], grams=400)  # 660 kcal a day

    suggestion = checkin(anon_client)["suggestion"]

    assert suggestion["kind"] == "under_minimum"
    assert suggestion["guidelines"] == []
    assert not any(char.isdigit() for char in suggestion["text"])
    assert "talk to a parent or a doctor" in suggestion["reason"]
