"""Rebuild data/ingredients.json from a USDA FoodData Central JSON download.

Usage (from backend/):
    python scripts/build_ingredients.py path/to/FoodData_Central_sr_legacy_food_json_2018-04.json

Get the file from https://fdc.nal.usda.gov/download-datasets (SR Legacy, JSON; no API key).
The chosen foods are listed in data/ingredient_selection.json. Every number written to
ingredients.json is copied from the dataset entry with that fdc_id, so it can be traced and rebuilt.
"""

import json
import sys
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
SELECTION_PATH = DATA_DIR / "ingredient_selection.json"
OUTPUT_PATH = DATA_DIR / "ingredients.json"

# FoodData Central nutrient id -> our field name. All values are per 100 g.
NUTRIENT_FIELDS = {1008: "calories", 1003: "protein", 1005: "carbs", 1004: "fat", 1079: "fiber"}
# USDA leaves fibre blank for some foods (mostly animal products, fats and a few others); blank counts as 0.
OPTIONAL_FIELDS = {"fiber"}


def per_100g(food: dict) -> dict:
    """Pull our five nutrient fields out of one FoodData Central food record."""
    found = {
        NUTRIENT_FIELDS[n["nutrient"]["id"]]: float(n["amount"])
        for n in food["foodNutrients"]
        if n["nutrient"]["id"] in NUTRIENT_FIELDS and n.get("amount") is not None
    }
    missing = set(NUTRIENT_FIELDS.values()) - found.keys() - OPTIONAL_FIELDS
    if missing:
        raise ValueError(f"fdc_id {food['fdcId']} ({food['description']}) has no value for {sorted(missing)}")
    return {field: found.get(field, 0.0) for field in NUTRIENT_FIELDS.values()}


def build_ingredients(selection: list[dict], foods_by_id: dict[int, dict]) -> list[dict]:
    """Join the hand-picked selection with the dataset. Fails on any fdc_id the dataset lacks."""
    ids = [choice["id"] for choice in selection]
    duplicates = sorted({i for i in ids if ids.count(i) > 1})
    if duplicates:
        # recipes.py keys ingredients by id, so a repeat would silently replace the earlier one.
        raise ValueError(f"Duplicate ingredient ids in the selection: {duplicates}")
    ingredients = []
    for choice in selection:
        food = foods_by_id.get(choice["fdc_id"])
        if food is None:
            raise ValueError(f"fdc_id {choice['fdc_id']} ({choice['id']}) is not in the dataset")
        ingredients.append(
            {
                "id": choice["id"],
                "name": choice["name"],
                "fdc_id": choice["fdc_id"],
                "usda_description": food["description"],
                **per_100g(food),
                "contains": choice["contains"],
            }
        )
    return ingredients


def main(dataset_paths: list[str]) -> None:
    foods_by_id = {}
    for path in dataset_paths:
        dataset = json.loads(Path(path).read_text(encoding="utf-8"))
        # Each download wraps its foods in one top-level key ("SRLegacyFoods", "FoundationFoods", ...).
        for foods in dataset.values():
            foods_by_id.update({food["fdcId"]: food for food in foods})
    selection = json.loads(SELECTION_PATH.read_text(encoding="utf-8"))
    ingredients = build_ingredients(selection, foods_by_id)
    lines = ",\n".join("  " + json.dumps(item, ensure_ascii=False) for item in ingredients)
    OUTPUT_PATH.write_text(f"[\n{lines}\n]\n", encoding="utf-8")
    print(f"Wrote {len(ingredients)} ingredients to {OUTPUT_PATH}")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    main(sys.argv[1:])
