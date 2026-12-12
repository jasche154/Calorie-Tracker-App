from datetime import date, timedelta

import pytest
from conftest import PROFILE, sign_in


def test_food_log_scales_macros_and_totals(client):
    food = client.post("/api/foods", json={
        "name": "Chicken breast", "calories": 165, "protein": 31, "carbs": 0, "fat": 3.6,
    }).json()
    today = date.today().isoformat()
    r = client.post("/api/log", json={"date": today, "food_id": food["id"], "grams": 200})
    assert r.status_code == 201
    assert r.json()["calories"] == 330
    client.post("/api/log", json={"date": today, "food_id": food["id"], "grams": 100})

    day = client.get("/api/log", params={"date": today}).json()
    assert len(day["entries"]) == 2
    assert day["totals"]["protein"] == 93

    assert client.delete(f"/api/log/{r.json()['id']}").status_code == 204
    assert client.get("/api/log", params={"date": today}).json()["totals"]["calories"] == 165


def test_log_unknown_food_is_404(client):
    r = client.post("/api/log", json={"date": "2026-01-01", "food_id": 999, "grams": 100})
    assert r.status_code == 404


def test_future_and_absurd_dates_are_rejected(client):
    client.put("/api/profile", json=PROFILE)
    food = client.post("/api/foods", json={"name": "Rice", "calories": 130, "protein": 2.7, "carbs": 28, "fat": 0.3}).json()
    next_week = (date.today() + timedelta(days=7)).isoformat()

    assert client.post("/api/weights", json={"date": next_week, "weight_kg": 50}).status_code == 422
    assert client.get("/api/profile").json()["profile"]["weight_kg"] == PROFILE["weight_kg"]
    assert client.post("/api/log", json={"date": "9999-12-31", "food_id": food["id"], "grams": 100}).status_code == 422
    assert client.get("/api/log", params={"date": "0001-01-01"}).status_code == 422
    assert client.get("/api/progress", params={"end": "0001-01-01"}).status_code == 422
    # Today is always accepted.
    assert client.post("/api/weights", json={"date": date.today().isoformat(), "weight_kg": 80}).status_code == 201


def test_date_bounds_are_inclusive(client):
    def post(day):
        return client.post("/api/weights", json={"date": day.isoformat(), "weight_kg": 80}).status_code

    assert post(date.today() + timedelta(days=1)) == 201
    assert post(date.today() + timedelta(days=2)) == 422
    assert post(date(2000, 1, 1)) == 201
    assert post(date(1999, 12, 31)) == 422


def test_nan_and_infinity_are_a_422_not_a_500(client):
    for body in ('{"date": "2026-10-01", "weight_kg": Infinity}', '{"date": "2026-10-01", "weight_kg": NaN}'):
        r = client.post("/api/weights", content=body, headers={"Content-Type": "application/json"})
        assert r.status_code == 422
        assert r.json()["detail"][0]["loc"][-1] == "weight_kg"


def test_weight_upserts_per_day_and_updates_profile(client):
    client.put("/api/profile", json=PROFILE)
    client.post("/api/weights", json={"date": "2026-10-01", "weight_kg": 80})
    client.post("/api/weights", json={"date": "2026-10-02", "weight_kg": 79.5})
    client.post("/api/weights", json={"date": "2026-10-02", "weight_kg": 79.0})
    weights = client.get("/api/weights").json()
    assert [w["weight_kg"] for w in weights] == [80, 79.0]
    assert client.get("/api/profile").json()["profile"]["weight_kg"] == 79.0

    # An older back-filled weigh-in must not overwrite the current weight.
    client.post("/api/weights", json={"date": "2026-09-01", "weight_kg": 85})
    assert client.get("/api/profile").json()["profile"]["weight_kg"] == 79.0


def test_deleting_newest_weigh_in_restores_previous_profile_weight(client):
    client.put("/api/profile", json=PROFILE)
    client.post("/api/weights", json={"date": "2026-10-01", "weight_kg": 80})
    old = client.post("/api/weights", json={"date": "2026-09-01", "weight_kg": 85}).json()
    typo = client.post("/api/weights", json={"date": "2026-10-02", "weight_kg": 180}).json()

    assert client.delete(f"/api/weights/{typo['id']}").status_code == 204
    assert client.get("/api/profile").json()["profile"]["weight_kg"] == 80

    # Deleting an older weigh-in leaves the current weight alone.
    client.delete(f"/api/weights/{old['id']}")
    assert client.get("/api/profile").json()["profile"]["weight_kg"] == 80


def test_progress_series_has_every_day_and_trend(client):
    client.put("/api/profile", json=PROFILE)
    end = date(2026, 10, 20)
    for i, kg in enumerate([80, 79.8, 79.6]):
        client.post("/api/weights", json={"date": (end - timedelta(days=2 - i)).isoformat(), "weight_kg": kg})
    food = client.post("/api/foods", json={
        "name": "Rice", "calories": 130, "protein": 2.7, "carbs": 28, "fat": 0.3,
    }).json()
    client.post("/api/log", json={"date": end.isoformat(), "food_id": food["id"], "grams": 300})

    p = client.get("/api/progress", params={"days": 7, "end": end.isoformat()}).json()
    assert len(p["days"]) == 7
    last = p["days"][-1]
    assert last["calories"] == 390
    assert last["weight"] == 79.6
    assert last["weight_trend"] == 79.8
    assert p["days"][0]["calories"] is None
    assert p["targets"]["calories"]["value"] > 0


def test_trend_for_a_date_is_the_same_in_every_range(client):
    end = date(2026, 10, 20)
    for i in range(40):
        client.post("/api/weights", json={"date": (end - timedelta(days=i)).isoformat(), "weight_kg": 80 + i * 0.1})

    week = client.get("/api/progress", params={"days": 7, "end": end.isoformat()}).json()["days"]
    month = client.get("/api/progress", params={"days": 30, "end": end.isoformat()}).json()["days"]
    assert week[0]["date"] == month[-7]["date"]
    # First day of the 7-day view: average of that day and the six before it, not just the raw weigh-in.
    assert week[0]["weight"] == 80.6
    assert week[0]["weight_trend"] == month[-7]["weight_trend"] == 80.9


# --- editing an entry ---

RICE = {"name": "Rice", "calories": 130, "protein": 2.7, "carbs": 28, "fat": 0.3}


@pytest.fixture
def entry(client):
    food = client.post("/api/foods", json=RICE).json()
    return client.post("/api/log", json={"date": "2026-10-01", "food_id": food["id"], "grams": 100}).json()


def test_editing_the_amount_rescales_the_entry(client, entry):
    r = client.patch(f"/api/log/{entry['id']}", json={"grams": 250})
    assert r.status_code == 200
    assert (r.json()["grams"], r.json()["calories"], r.json()["date"]) == (250, 325, "2026-10-01")
    assert client.get("/api/log", params={"date": "2026-10-01"}).json()["totals"]["calories"] == 325


def test_editing_the_date_moves_the_entry_and_keeps_the_amount(client, entry):
    r = client.patch(f"/api/log/{entry['id']}", json={"date": "2026-10-02"})
    assert (r.json()["date"], r.json()["grams"]) == ("2026-10-02", 100)
    assert client.get("/api/log", params={"date": "2026-10-01"}).json()["entries"] == []
    assert len(client.get("/api/log", params={"date": "2026-10-02"}).json()["entries"]) == 1


def test_an_edit_with_nothing_in_it_is_refused_and_changes_nothing(client, entry):
    for body in ({}, {"grams": None, "date": None}):
        assert client.patch(f"/api/log/{entry['id']}", json=body).status_code == 422
    assert client.get("/api/log", params={"date": "2026-10-01"}).json()["entries"] == [entry]


def test_one_edit_can_change_the_amount_and_the_date_together(client, entry):
    r = client.patch(f"/api/log/{entry['id']}", json={"grams": 250, "date": "2026-10-02"})
    assert (r.json()["grams"], r.json()["date"], r.json()["calories"]) == (250, "2026-10-02", 325)
    assert client.get("/api/log", params={"date": "2026-10-01"}).json()["entries"] == []


@pytest.mark.parametrize("body", [
    {"grams": 0}, {"grams": -5}, {"grams": 5000.1}, {"grams": "lots"},
    {"date": "1999-12-31"}, {"date": "9999-12-31"}, {"date": "yesterday"},
])
def test_an_edit_is_checked_like_a_new_entry(client, entry, body):
    assert client.patch(f"/api/log/{entry['id']}", json=body).status_code == 422
    assert client.get("/api/log", params={"date": "2026-10-01"}).json()["entries"] == [entry]


def test_editing_a_missing_or_someone_elses_entry_is_404(client, entry, mailer):
    assert client.patch("/api/log/999", json={"grams": 50}).status_code == 404

    client.post("/api/auth/logout")
    assert sign_in(client, mailer, email="other@example.com").status_code == 200
    assert client.patch(f"/api/log/{entry['id']}", json={"grams": 50}).status_code == 404
    assert client.delete(f"/api/log/{entry['id']}").status_code == 404


# --- weigh-in history ---

def test_weights_limit_returns_the_newest_first(client):
    for day, kg in (("2026-10-01", 80), ("2026-10-03", 79), ("2026-10-02", 79.5)):
        client.post("/api/weights", json={"date": day, "weight_kg": kg})

    assert [w["date"] for w in client.get("/api/weights", params={"limit": 2}).json()] == ["2026-10-03", "2026-10-02"]
    # Without a limit the list is unchanged: everything, oldest first.
    assert [w["date"] for w in client.get("/api/weights").json()] == ["2026-10-01", "2026-10-02", "2026-10-03"]


@pytest.mark.parametrize("limit", [0, 367, "all"])
def test_weights_limit_is_checked(client, limit):
    assert client.get("/api/weights", params={"limit": limit}).status_code == 422
