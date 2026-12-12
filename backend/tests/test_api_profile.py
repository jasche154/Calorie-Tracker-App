import pytest
from conftest import PROFILE
from sqlalchemy.orm import Query

from models import SearchCache, WeightEntry


def test_health(client):
    assert client.get("/api/health").json() == {"status": "ok"}


def test_cors_allows_vite_dev_server(client):
    r = client.options(
        "/api/health",
        headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "GET"},
    )
    assert r.headers["access-control-allow-origin"] == "http://localhost:5173"


def test_calculate_targets_is_stateless(client):
    r = client.post("/api/targets/calculate", json=PROFILE)
    assert r.status_code == 200
    assert {"calories", "protein"} <= r.json().keys()
    assert client.get("/api/profile").status_code == 404


def test_calculate_rejects_invalid_input(client):
    assert client.post("/api/targets/calculate", json={**PROFILE, "age": 5}).status_code == 422
    assert client.post("/api/targets/calculate", json={**PROFILE, "goal": "shred"}).status_code == 422


def test_save_and_update_profile(client):
    r = client.put("/api/profile", json=PROFILE)
    assert r.status_code == 200
    first_id = r.json()["profile"]["id"]
    r = client.put("/api/profile", json={**PROFILE, "goal": "bulk"})
    assert r.json()["profile"]["id"] == first_id
    assert client.get("/api/profile").json()["profile"]["goal"] == "bulk"


def test_racing_second_profile_insert_is_a_conflict_not_a_second_row(client, monkeypatch):
    from routers import profile

    client.put("/api/profile", json=PROFILE)
    # Both requests saw "no profile yet": the loser of the race must not create row 2.
    monkeypatch.setattr(profile, "get_profile", lambda db, user: None)
    r = client.put("/api/profile", json={**PROFILE, "weight_kg": 90})
    assert r.status_code == 409
    monkeypatch.undo()
    assert client.get("/api/profile").json()["profile"] == {**PROFILE, "id": 1}


def lose_next_lookup(monkeypatch, model):
    """Make the next lookup of `model` miss, as it does for the request that loses a race."""
    real_first = Query.first
    state = {"missed": False}

    def first(self):
        if not state["missed"] and self.column_descriptions[0]["entity"] is model:
            state["missed"] = True
            return None
        return real_first(self)

    monkeypatch.setattr(Query, "first", first)


def test_racing_weigh_in_for_the_same_date_is_a_conflict(client, monkeypatch):
    client.post("/api/weights", json={"date": "2026-10-01", "weight_kg": 80})
    lose_next_lookup(monkeypatch, WeightEntry)
    assert client.post("/api/weights", json={"date": "2026-10-01", "weight_kg": 81}).status_code == 409
    assert [w["weight_kg"] for w in client.get("/api/weights").json()] == [80]


def test_racing_search_for_the_same_new_term_is_a_conflict(client, monkeypatch):
    client.get("/api/foods/search", params={"q": "yogurt"})
    lose_next_lookup(monkeypatch, SearchCache)
    assert client.get("/api/foods/search", params={"q": "yogurt"}).status_code == 409
    monkeypatch.undo()
    assert client.get("/api/foods/search", params={"q": "yogurt"}).json()["source"] == "cache"


def test_sqlite_enforces_foreign_keys():
    from database import engine

    if engine.dialect.name != "sqlite":
        pytest.skip("only SQLite needs the pragma")
    with engine.connect() as connection:
        assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
