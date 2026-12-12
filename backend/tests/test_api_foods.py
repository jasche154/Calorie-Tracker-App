from datetime import timedelta

import pytest
from conftest import FAKE_FOODS

from models import SearchCache, utcnow
from routers import foods


def test_search_calls_api_once_then_uses_cache(client, provider):
    first = client.get("/api/foods/search", params={"q": "Greek Yogurt"}).json()
    assert first["source"] == "api"
    assert len(first["results"]) == 2

    # Different casing/whitespace is the same normalized query.
    second = client.get("/api/foods/search", params={"q": "  greek   YOGURT "}).json()
    assert second["source"] == "cache"
    assert [f["id"] for f in second["results"]] == [f["id"] for f in first["results"]]
    assert provider.calls == ["greek yogurt"]


def test_empty_result_is_not_cached(client, provider):
    provider.foods = []
    assert client.get("/api/foods/search", params={"q": "skyr"}).json()["results"] == []

    provider.foods = FAKE_FOODS
    again = client.get("/api/foods/search", params={"q": "skyr"}).json()
    assert again["source"] == "api"
    assert len(again["results"]) == 2


def test_expired_cache_is_refreshed_from_the_api(client, provider, monkeypatch):
    client.get("/api/foods/search", params={"q": "yogurt"})
    monkeypatch.setattr(foods, "CACHE_TTL", timedelta(0))
    provider.foods = FAKE_FOODS[:1]

    refreshed = client.get("/api/foods/search", params={"q": "yogurt"}).json()
    assert refreshed["source"] == "api"
    assert len(refreshed["results"]) == 1
    assert len(provider.calls) == 2

    # The refresh restarted the clock: with the normal TTL back, the new result is a cache hit.
    monkeypatch.undo()
    again = client.get("/api/foods/search", params={"q": "yogurt"}).json()
    assert again["source"] == "cache"
    assert len(again["results"]) == 1
    assert len(provider.calls) == 2


def test_cache_row_without_foods_counts_as_a_miss(client, provider, session_factory):
    # Older versions cached empty answers; such a row must not hide the term.
    with session_factory() as db:
        db.add(SearchCache(query="yogurt", foods=[]))
        db.commit()

    first = client.get("/api/foods/search", params={"q": "yogurt"}).json()
    assert first["source"] == "api"
    assert len(first["results"]) == 2
    assert client.get("/api/foods/search", params={"q": "yogurt"}).json()["source"] == "cache"
    assert len(provider.calls) == 1


def test_empty_refresh_keeps_the_expired_results(client, provider, monkeypatch):
    client.get("/api/foods/search", params={"q": "yogurt"})
    monkeypatch.setattr(foods, "CACHE_TTL", timedelta(0))
    provider.foods = []

    assert len(client.get("/api/foods/search", params={"q": "yogurt"}).json()["results"]) == 2
    # The entry survived the empty answer, so an outage can still fall back to it.
    provider.fail = True
    assert len(client.get("/api/foods/search", params={"q": "yogurt"}).json()["results"]) == 2


@pytest.mark.parametrize("age_days, expected_source, expected_calls", [(29, "cache", 1), (31, "api", 2)])
def test_cache_expires_after_thirty_days(client, provider, monkeypatch, age_days, expected_source, expected_calls):
    client.get("/api/foods/search", params={"q": "yogurt"})

    monkeypatch.setattr(foods, "utcnow", lambda: utcnow() + timedelta(days=age_days))
    assert client.get("/api/foods/search", params={"q": "yogurt"}).json()["source"] == expected_source
    assert len(provider.calls) == expected_calls


def test_expired_cache_is_still_served_when_api_down(client, provider, monkeypatch):
    client.get("/api/foods/search", params={"q": "yogurt"})
    monkeypatch.setattr(foods, "CACHE_TTL", timedelta(0))
    provider.fail = True

    r = client.get("/api/foods/search", params={"q": "yogurt"}).json()
    assert r["source"] == "cache"
    assert len(r["results"]) == 2


def test_overlapping_searches_do_not_duplicate_foods(client, provider):
    a = client.get("/api/foods/search", params={"q": "yogurt"}).json()
    b = client.get("/api/foods/search", params={"q": "greek yogurt"}).json()
    assert {f["id"] for f in a["results"]} == {f["id"] for f in b["results"]}
    assert len(provider.calls) == 2


def test_search_falls_back_to_local_db_when_api_down(client, provider):
    client.get("/api/foods/search", params={"q": "greek yogurt"})
    provider.fail = True
    r = client.get("/api/foods/search", params={"q": "yogurt"})
    assert r.status_code == 200
    assert r.json()["source"] == "local"


def test_search_returns_502_when_api_down_and_nothing_local(client, provider):
    provider.fail = True
    assert client.get("/api/foods/search", params={"q": "pizza"}).status_code == 502


LASAGNA = {"name": "Mom's lasagna", "calories": 160, "protein": 9, "carbs": 14, "fat": 7}


def test_custom_foods_come_first_in_every_search(client, provider):
    custom = client.post("/api/foods", json=LASAGNA).json()
    client.post("/api/foods", json={**LASAGNA, "name": "Rice bowl"})

    from_api = client.get("/api/foods/search", params={"q": "lasagna"}).json()
    assert from_api["source"] == "api"
    assert from_api["results"][0]["id"] == custom["id"]
    assert len(from_api["results"]) == 3  # the custom match plus the two provider foods, not "Rice bowl"

    from_cache = client.get("/api/foods/search", params={"q": "LASAGNA"}).json()
    assert from_cache["source"] == "cache"
    assert from_cache["results"][0]["id"] == custom["id"]


def test_custom_food_is_found_when_the_api_has_no_match(client, provider):
    custom = client.post("/api/foods", json=LASAGNA).json()
    provider.foods = []
    results = client.get("/api/foods/search", params={"q": "mom's lasagna"}).json()["results"]
    assert [f["id"] for f in results] == [custom["id"]]


def test_offline_search_takes_wildcards_literally(client, provider):
    client.post("/api/foods", json=LASAGNA)
    provider.fail = True
    assert client.get("/api/foods/search", params={"q": "%%"}).status_code == 502
    assert client.get("/api/foods/search", params={"q": "l_sagna"}).status_code == 502
    assert client.get("/api/foods/search", params={"q": "lasagna"}).json()["source"] == "local"


def test_offline_search_handles_backslashes_and_does_not_repeat_custom_foods(client, provider):
    client.post("/api/foods", json={**LASAGNA, "name": "Mom\\lasagna"})
    provider.fail = True
    r = client.get("/api/foods/search", params={"q": "mom\\lasagna"}).json()
    assert r["source"] == "local"
    assert [f["name"] for f in r["results"]] == ["Mom\\lasagna"]


def test_search_rejects_too_short_query(client):
    assert client.get("/api/foods/search", params={"q": "a"}).status_code == 422


def test_image_recognition_is_stubbed(client):
    assert client.post("/api/foods/recognize").status_code == 501


def test_create_custom_food(client):
    r = client.post("/api/foods", json={
        "name": "Chicken breast", "calories": 165, "protein": 31, "carbs": 0, "fat": 3.6,
    })
    assert r.status_code == 201
    assert r.json()["source"] == "custom"
