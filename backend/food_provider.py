"""External food database client (Open Food Facts — free, no API key)."""

import logging

import httpx
from pydantic import ValidationError

from schemas import FoodIn

logger = logging.getLogger(__name__)

OFF_SEARCH_URL = "https://world.openfoodfacts.org/cgi/search.pl"
OFF_FIELDS = "code,product_name,brands,nutriments"
PAGE_SIZE = 20
TIMEOUT_SECONDS = 15
USER_AGENT = "CalorieTrackerApp/0.1 (student project)"
REQUIRED_NUTRIMENTS = {
    "calories": "energy-kcal_100g",
    "protein": "proteins_100g",
    "carbs": "carbohydrates_100g",
    "fat": "fat_100g",
}


class FoodProviderError(Exception):
    pass


def _num(value) -> float | None:
    """OFF values are sometimes strings or long floats (10.5882352941176)."""
    try:
        return round(float(value), 1)
    except (TypeError, ValueError):
        return None


def _parse_product(product: dict) -> dict | None:
    name = (product.get("product_name") or "").strip()
    # Without a barcode every product would share the id "off:None" and overwrite each other.
    code = str(product.get("code") or "").strip()
    nutriments = product.get("nutriments") or {}
    values = {key: _num(nutriments.get(off_key)) for key, off_key in REQUIRED_NUTRIMENTS.items()}
    # Skip rather than guess: a missing macro stored as 0 would silently understate the day's totals.
    if not name or not code or None in values.values():
        return None
    food = {
        "name": name[:200],
        "brand": (product.get("brands") or "").split(",")[0].strip()[:200] or None,
        **values,
        "fiber": _num(nutriments.get("fiber_100g")) or 0.0,
    }
    try:
        # The API refuses to serve a food outside these limits, so storing one breaks its search for good.
        FoodIn(**food)
    except ValidationError:
        return None
    return {"external_id": f"off:{code}", **food}


def search_open_food_facts(query: str) -> list[dict]:
    params = {
        "search_terms": query,
        "search_simple": 1,
        "action": "process",
        "json": 1,
        "page_size": PAGE_SIZE,
        "fields": OFF_FIELDS,
    }
    try:
        resp = httpx.get(
            OFF_SEARCH_URL,
            params=params,
            headers={"User-Agent": USER_AGENT},
            timeout=TIMEOUT_SECONDS,
        )
        resp.raise_for_status()
        products = resp.json().get("products", [])
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("Open Food Facts search failed for %r: %s", query, exc)
        raise FoodProviderError(str(exc)) from exc

    parsed = (_parse_product(p) for p in products)
    seen: set[str] = set()
    results = []
    for food in parsed:
        if food and food["external_id"] not in seen:
            seen.add(food["external_id"])
            results.append(food)
    return results


def get_food_provider():
    """FastAPI dependency so tests can swap in a fake provider."""
    return search_open_food_facts
