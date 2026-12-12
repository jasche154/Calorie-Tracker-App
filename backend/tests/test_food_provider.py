import httpx
import pytest

import food_provider
from food_provider import FoodProviderError, search_open_food_facts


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
