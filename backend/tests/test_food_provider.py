import httpx
import pytest

import food_provider
from food_provider import FoodProviderError, lookup_barcode, search_open_food_facts


def fake_get(payload=None, status=200, exc=None):
    def _get(url, **kwargs):
        if exc:
            raise exc
        return httpx.Response(status, json=payload, request=httpx.Request("GET", url))
    return _get


OATS = {"energy-kcal_100g": "379", "proteins_100g": 13.0423529, "carbohydrates_100g": 67.7,
        "fat_100g": "6.5", "fiber_100g": 10}


def test_parses_products_and_skips_incomplete_or_duplicate(monkeypatch):
    payload = {"products": [
        {"code": "1", "product_name": "Oats", "brands": "Quaker, PepsiCo", "nutriments": OATS},
        {"code": "1", "product_name": "Oats", "nutriments": OATS},
        {"code": "2", "product_name": "", "nutriments": OATS},
        {"code": "3", "product_name": "No kcal", "nutriments": {}},
    ]}
    monkeypatch.setattr(food_provider.httpx, "get", fake_get(payload))
    results = search_open_food_facts("oats")
    assert len(results) == 1
    assert results[0] == {
        "external_id": "off:1", "name": "Oats", "brand": "Quaker", "calories": 379.0,
        "protein": 13.0, "carbs": 67.7, "fat": 6.5, "fiber": 10.0,
    }


@pytest.mark.parametrize("product", [
    {"product_name": "No barcode", "nutriments": OATS},
    {"code": "", "product_name": "Empty barcode", "nutriments": OATS},
    {"code": "4", "product_name": "Missing carbs", "nutriments": {k: v for k, v in OATS.items() if k != "carbohydrates_100g"}},
    {"code": "5", "product_name": "Unparsable fat", "nutriments": {**OATS, "fat_100g": "n/a"}},
    {"code": "6", "product_name": "kJ entered as kcal", "nutriments": {**OATS, "energy-kcal_100g": 1586}},
    {"code": "7", "product_name": "Negative", "nutriments": {**OATS, "proteins_100g": -5}},
])
def test_skips_products_the_app_could_not_store_or_serve(monkeypatch, product):
    monkeypatch.setattr(food_provider.httpx, "get", fake_get({"products": [product]}))
    assert search_open_food_facts("oats") == []


@pytest.mark.parametrize("fiber", [None, "n/a", 150, -1, "nan", "inf"])
def test_missing_or_nonsense_fiber_becomes_zero_and_keeps_the_product(monkeypatch, fiber):
    payload = {"products": [{"code": "8", "product_name": "Oats", "nutriments": {**OATS, "fiber_100g": fiber}}]}
    monkeypatch.setattr(food_provider.httpx, "get", fake_get(payload))
    assert search_open_food_facts("oats")[0]["fiber"] == 0.0


@pytest.mark.parametrize("nutriments, kept", [
    ({"energy-kcal_100g": 900, "fat_100g": 100}, True),
    ({"energy-kcal_100g": 900.1}, False),
    ({"fat_100g": 100.1}, False),
])
def test_limits_match_the_api_schema(monkeypatch, nutriments, kept):
    payload = {"products": [{"code": "9", "product_name": "Oil", "nutriments": {**OATS, **nutriments}}]}
    monkeypatch.setattr(food_provider.httpx, "get", fake_get(payload))
    assert len(search_open_food_facts("oil")) == kept


def test_no_warning_when_the_api_simply_has_no_matches(monkeypatch, caplog):
    monkeypatch.setattr(food_provider.httpx, "get", fake_get({"products": []}))
    with caplog.at_level("WARNING", logger="food_provider"):
        assert search_open_food_facts("oats") == []
    assert "none were usable" not in caplog.text


def test_warns_when_every_product_is_unusable(monkeypatch, caplog):
    monkeypatch.setattr(food_provider.httpx, "get", fake_get({"products": [{"product_name": "No barcode", "nutriments": OATS}]}))
    with caplog.at_level("WARNING", logger="food_provider"):
        assert search_open_food_facts("oats") == []
    assert "none were usable" in caplog.text


@pytest.mark.parametrize("kwargs", [
    {"status": 503, "payload": {}},
    {"exc": httpx.ConnectTimeout("timeout")},
])
def test_network_errors_raise_provider_error(monkeypatch, kwargs):
    monkeypatch.setattr(food_provider.httpx, "get", fake_get(**kwargs))
    with pytest.raises(FoodProviderError):
        search_open_food_facts("oats")


# --- servings ---

def parse_one(monkeypatch, **product):
    payload = {"products": [{"code": "10", "product_name": "Yogurt", "nutriments": OATS, **product}]}
    monkeypatch.setattr(food_provider.httpx, "get", fake_get(payload))
    return search_open_food_facts("yogurt")[0]


def test_serving_is_kept_when_the_product_has_one(monkeypatch):
    food = parse_one(monkeypatch, serving_quantity="150", serving_size=" 1 pot (150 g) ")
    assert (food["serving_g"], food["serving_label"]) == (150.0, "1 pot (150 g)")


def test_serving_weight_without_wording_has_no_label(monkeypatch):
    food = parse_one(monkeypatch, serving_quantity=30)
    assert (food["serving_g"], food["serving_label"]) == (30.0, None)


@pytest.mark.parametrize("quantity", [None, "", "n/a", 0, -30, 2000.1, "nan", "inf"])
def test_missing_or_absurd_serving_is_ignored_and_keeps_the_product(monkeypatch, quantity):
    food = parse_one(monkeypatch, serving_quantity=quantity, serving_size="1 pot")
    assert "serving_g" not in food and "serving_label" not in food


def test_search_asks_for_the_serving_fields(monkeypatch):
    asked = {}

    def _get(url, **kwargs):
        asked.update(kwargs["params"])
        return httpx.Response(200, json={"products": []}, request=httpx.Request("GET", url))

    monkeypatch.setattr(food_provider.httpx, "get", _get)
    search_open_food_facts("oats")
    assert {"serving_quantity", "serving_size"} <= set(asked["fields"].split(","))


# --- barcode lookup ---

def test_barcode_lookup_asks_for_one_product_and_parses_it(monkeypatch):
    seen = {}

    def _get(url, **kwargs):
        seen.update(url=url, **kwargs)
        product = {"code": "3017620422003", "product_name": "Spread", "nutriments": OATS, "serving_quantity": 15}
        return httpx.Response(200, json={"status": 1, "product": product}, request=httpx.Request("GET", url))

    monkeypatch.setattr(food_provider.httpx, "get", _get)
    food = lookup_barcode("3017620422003")

    assert seen["url"] == "https://world.openfoodfacts.org/api/v2/product/3017620422003.json"
    assert seen["params"] == {"fields": food_provider.OFF_FIELDS}
    assert seen["headers"] == {"User-Agent": food_provider.USER_AGENT}
    assert seen["timeout"] == food_provider.TIMEOUT_SECONDS
    assert (food["external_id"], food["name"], food["serving_g"]) == ("off:3017620422003", "Spread", 15.0)


def test_barcode_lookup_falls_back_to_the_requested_code(monkeypatch):
    payload = {"product": {"product_name": "Spread", "nutriments": OATS}}
    monkeypatch.setattr(food_provider.httpx, "get", fake_get(payload))
    assert lookup_barcode("3017620422003")["external_id"] == "off:3017620422003"


@pytest.mark.parametrize("kwargs", [
    {"status": 404, "payload": {"status": 0, "status_verbose": "product not found"}},
    {"payload": {"status": 0}},
    {"payload": {"product": {"code": "1", "product_name": "No macros", "nutriments": {}}}},
    {"payload": {"product": "not a product"}},
    {"payload": ["not", "an", "object"]},
])
def test_barcode_lookup_is_none_when_there_is_no_usable_product(monkeypatch, kwargs):
    monkeypatch.setattr(food_provider.httpx, "get", fake_get(**kwargs))
    assert lookup_barcode("12345678") is None


@pytest.mark.parametrize("kwargs", [
    {"status": 503, "payload": {}},
    {"exc": httpx.ConnectTimeout("timeout")},
])
def test_barcode_lookup_network_errors_raise_provider_error(monkeypatch, kwargs):
    monkeypatch.setattr(food_provider.httpx, "get", fake_get(**kwargs))
    with pytest.raises(FoodProviderError):
        lookup_barcode("12345678")


def test_dependencies_hand_out_the_real_clients():
    assert food_provider.get_food_provider() is search_open_food_facts
    assert food_provider.get_barcode_lookup() is lookup_barcode


@pytest.mark.parametrize("code", ["12ab34", "١٢٣٤٥٦٧٨", "1" * 40])
def test_products_with_an_implausible_code_are_skipped(monkeypatch, code):
    monkeypatch.setattr(food_provider.httpx, "get", fake_get({"products": [{"code": code, "product_name": "Oats", "nutriments": OATS}]}))
    assert search_open_food_facts("oats") == []
