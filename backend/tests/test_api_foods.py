from datetime import timedelta

import pytest
from conftest import FAKE_FOODS, sign_in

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


def test_image_recognition_does_not_exist_while_ai_is_off(client):
    # The switched-on states are covered in test_api_ai.py.
    r = client.post("/api/foods/recognize")
    assert (r.status_code, r.json()["detail"]) == (404, "Not available")


def test_create_custom_food(client):
    r = client.post("/api/foods", json={
        "name": "Chicken breast", "calories": 165, "protein": 31, "carbs": 0, "fat": 3.6,
    })
    assert r.status_code == 201
    assert r.json()["source"] == "custom"


# --- servings ---

def test_custom_food_keeps_its_serving_and_foods_without_one_say_so(client):
    slice_of = {**LASAGNA, "serving_g": 250, "serving_label": "1 slice"}
    assert client.post("/api/foods", json=slice_of).json()["serving_label"] == "1 slice"
    plain = client.post("/api/foods", json=LASAGNA).json()
    assert plain["serving_g"] is None and plain["serving_label"] is None


@pytest.mark.parametrize("serving", [{"serving_g": 0}, {"serving_g": 2000.1}, {"serving_label": "x" * 101}])
def test_custom_food_rejects_an_absurd_serving(client, serving):
    assert client.post("/api/foods", json={**LASAGNA, **serving}).status_code == 422


def test_a_food_stored_before_servings_picks_one_up_on_the_next_lookup(client, provider):
    client.get("/api/foods/search", params={"q": "yogurt"})
    provider.foods = [{**FAKE_FOODS[0], "serving_g": 150.0, "serving_label": "1 pot (150 g)"}]

    again = client.get("/api/foods/search", params={"q": "fage"}).json()["results"]
    assert (again[0]["serving_g"], again[0]["serving_label"]) == (150.0, "1 pot (150 g)")


# --- recent foods ---

def log(client, food_id, grams, day="2026-10-01"):
    return client.post("/api/log", json={"date": day, "food_id": food_id, "grams": grams})


def test_recent_foods_are_distinct_newest_first_with_the_last_amount(client):
    rice = client.post("/api/foods", json={**LASAGNA, "name": "Rice"}).json()
    lasagna = client.post("/api/foods", json=LASAGNA).json()
    client.post("/api/foods", json={**LASAGNA, "name": "Never logged"})
    log(client, rice["id"], 100)
    log(client, lasagna["id"], 300)
    # Logged again later, on an earlier day: "recent" is when it was logged, not the day it was for.
    log(client, rice["id"], 180, day="2026-09-01")

    recent = client.get("/api/foods/recent").json()
    assert [(f["name"], f["last_grams"]) for f in recent] == [("Rice", 180), ("Mom's lasagna", 300)]
    assert recent[0]["calories"] == LASAGNA["calories"]  # per 100 g, like every food
    assert [f["name"] for f in client.get("/api/foods/recent", params={"limit": 1}).json()] == ["Rice"]


def test_recent_foods_are_only_your_own(client, anon_client, mailer):
    food = client.post("/api/foods", json=LASAGNA).json()
    log(client, food["id"], 100)
    assert sign_in(anon_client, mailer, email="other@example.com").status_code == 200
    assert anon_client.get("/api/foods/recent").json() == []


@pytest.mark.parametrize("limit", [0, 51, "many"])
def test_recent_foods_limit_is_checked(client, limit):
    assert client.get("/api/foods/recent", params={"limit": limit}).status_code == 422


# --- barcode lookup ---

COLA = {"external_id": "off:5449000000996", "name": "Cola", "brand": "Coca-Cola", "calories": 42,
        "protein": 0, "carbs": 10.6, "fat": 0, "fiber": 0, "serving_g": 330.0, "serving_label": "1 can (330 ml)"}


def test_barcode_lookup_stores_the_product_once(client, provider):
    provider.foods = [COLA]
    first = client.get("/api/foods/barcode/5449000000996")
    assert first.status_code == 200
    assert first.json()["name"] == "Cola"
    assert first.json()["serving_label"] == "1 can (330 ml)"
    assert first.json()["source"] == "openfoodfacts"

    # The same product found by a search is the same row.
    searched = client.get("/api/foods/search", params={"q": "cola"}).json()["results"]
    assert [f["id"] for f in searched] == [first.json()["id"]]
    assert client.get("/api/foods/barcode/5449000000996").json()["id"] == first.json()["id"]
    assert log(client, first.json()["id"], 330).status_code == 201


@pytest.fixture(autouse=True)
def fresh_lookup_allowance():
    foods._recent_lookups.clear()


def test_a_complete_stored_product_is_not_looked_up_again(client, provider):
    provider.foods = [COLA]
    client.get("/api/foods/barcode/5449000000996")
    assert client.get("/api/foods/barcode/5449000000996").json()["name"] == "Cola"
    assert provider.calls == ["5449000000996"]  # the second answer came from the database


def test_a_stored_product_is_found_by_either_spelling_of_its_barcode_during_an_outage(client, provider):
    # Open Food Facts files this 12-digit UPC under its 13-digit form.
    provider.foods = [{**COLA, "external_id": "off:0049000006346", "serving_g": None, "serving_label": None}]
    client.get("/api/foods/search", params={"q": "cola"})
    provider.fail = True
    assert client.get("/api/foods/barcode/049000006346").json()["name"] == "Cola"
    assert client.get("/api/foods/barcode/0049000006346").json()["name"] == "Cola"


def test_a_stored_product_survives_being_removed_from_the_food_database(client, provider):
    provider.foods = [{**COLA, "serving_g": None, "serving_label": None}]
    stored = client.get("/api/foods/barcode/5449000000996").json()
    provider.foods = []  # deleted or merged upstream
    again = client.get("/api/foods/barcode/5449000000996")
    assert again.status_code == 200 and again.json()["id"] == stored["id"]


def test_barcode_lookups_are_limited_per_person(client, provider, monkeypatch):
    monkeypatch.setattr(foods, "MAX_BARCODE_LOOKUPS_PER_MINUTE", 2)
    assert client.get("/api/foods/barcode/10000001").status_code == 404
    assert client.get("/api/foods/barcode/10000002").status_code == 404
    limited = client.get("/api/foods/barcode/10000003")
    assert limited.status_code == 429
    assert len(provider.calls) == 2  # the third never reached the food database

    # A minute later the allowance is back.
    later = foods.time.monotonic() + foods.LOOKUP_WINDOW_SECONDS + 1
    monkeypatch.setattr(foods.time, "monotonic", lambda: later)
    assert client.get("/api/foods/barcode/10000003").status_code == 404


def test_over_the_lookup_limit_a_stored_product_is_still_answered(client, provider, monkeypatch):
    provider.foods = [{**COLA, "serving_g": None, "serving_label": None}]  # stored, but incomplete
    client.get("/api/foods/search", params={"q": "cola"})
    monkeypatch.setattr(foods, "MAX_BARCODE_LOOKUPS_PER_MINUTE", 0)
    assert client.get("/api/foods/barcode/5449000000996").json()["name"] == "Cola"
    assert client.get("/api/foods/barcode/10000001").status_code == 429


def test_barcode_digits_must_be_ascii(client, provider):
    arabic_indic = "١٢٣٤٥٦٧٨"  # eight digits, as str.isdigit() sees them
    assert client.get(f"/api/foods/barcode/{arabic_indic}").status_code == 422
    assert provider.calls == []


def test_unknown_barcode_is_404(client, provider):
    r = client.get("/api/foods/barcode/12345678")
    assert r.status_code == 404
    assert provider.calls == ["12345678"]


@pytest.mark.parametrize("code", ["1234567", "123456789012345", "12345abc", "1234 5678"])
def test_barcode_must_be_8_to_14_digits(client, provider, code):
    assert client.get(f"/api/foods/barcode/{code}").status_code == 422
    assert provider.calls == []


def test_barcode_lookup_is_502_when_the_food_database_is_down(client, provider):
    provider.fail = True
    assert client.get("/api/foods/barcode/5449000000996").status_code == 502


def test_a_product_seen_before_is_still_found_when_the_food_database_is_down(client, provider):
    provider.foods = [COLA]
    stored = client.get("/api/foods/barcode/5449000000996").json()
    provider.fail = True
    assert client.get("/api/foods/barcode/5449000000996").json() == stored


def test_new_food_routes_need_a_session(anon_client):
    assert anon_client.get("/api/foods/recent").status_code == 401
    assert anon_client.get("/api/foods/barcode/5449000000996").status_code == 401
