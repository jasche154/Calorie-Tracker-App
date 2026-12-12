"""Curated recipe library: computed macros, meal suggestions and search.

Pure functions plus cached JSON loaders; no database, no network. Data lives in `data/`:
`ingredients.json` (USDA values per 100 g) and `recipes.json` (ingredient grams and method, no macros).
Macros are always computed from ingredient weights, never stored by hand.

Shapes the callers rely on:
- ingredient: {"id", "name", "fdc_id", "calories", "protein", "carbs", "fat", "fiber", "contains": [...]}
- recipe (as returned by `load_recipes`): the recipes.json fields, each ingredient line with its
  display `name` added, plus `per_serving` {"calories", "protein", "carbs", "fat", "fiber"}.
"""

import copy
import json
import math
import re
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path

from calculator import scale_nutrients

DATA_DIR = Path(__file__).resolve().parent / "data"

MACRO_FIELDS = ("calories", "protein", "carbs", "fat", "fiber")
MEAL_TYPES = ("breakfast", "lunch", "dinner", "snack")
DIET_FLAGS = ("vegetarian", "vegan", "gluten_free", "dairy_free")

KCAL_PER_G_PROTEIN = 4

# One serving may exceed the calories left by at most this fraction; anything larger is never suggested.
CALORIE_TOLERANCE = 0.10
# A single meal is not expected to use up a whole day's remaining calories; fit is judged against this cap.
MEAL_KCAL_CAP = {"breakfast": 600, "lunch": 750, "dinner": 850, "snack": 350}
# Cap used when the caller does not say which meal it is.
DEFAULT_MEAL_KCAL_CAP = 750
# Weight of how close one serving's calories are to the meal's calorie target.
CALORIE_FIT_WEIGHT = 0.5
# Weight of protein density relative to the density the rest of the day needs.
PROTEIN_FIT_WEIGHT = 0.3
# Penalty weight for the share of a serving's carbs or fat that overshoots what is left.
MACRO_OVERSHOOT_WEIGHT = 0.15
# Flat bonus when the recipe has any of the requested styles.
STYLE_BOOST = 0.15
# Flat bonus for recipes the user has liked.
LIKED_BOOST = 0.1


def recipe_macros(recipe: dict, ingredients: dict[str, dict]) -> dict:
    """Per-serving calories/protein/carbs/fat/fiber from ingredient grams. `ingredients` maps id -> ingredient."""
    totals = dict.fromkeys(MACRO_FIELDS, 0.0)
    for line in recipe["ingredients"]:
        per_100g = {field: ingredients[line["ingredient_id"]][field] for field in MACRO_FIELDS}
        for field, amount in scale_nutrients(per_100g, line["grams"]).items():
            totals[field] += amount
    return {field: round(total / recipe["servings"], 1) for field, total in totals.items()}


@lru_cache(maxsize=1)
def _ingredients() -> dict[str, dict]:
    items = json.loads((DATA_DIR / "ingredients.json").read_text(encoding="utf-8"))
    return {item["id"]: item for item in items}


@lru_cache(maxsize=1)
def _library() -> tuple[dict, ...]:
    ingredients = _ingredients()
    raw = json.loads((DATA_DIR / "recipes.json").read_text(encoding="utf-8"))
    return tuple(
        {
            **recipe,
            "ingredients": [
                {**line, "name": ingredients[line["ingredient_id"]]["name"]} for line in recipe["ingredients"]
            ],
            "per_serving": recipe_macros(recipe, ingredients),
        }
        for recipe in raw
    )


def load_ingredients() -> dict[str, dict]:
    """Every ingredient keyed by id. Returns a copy, so callers cannot corrupt the cache."""
    return copy.deepcopy(_ingredients())


def load_recipes() -> list[dict]:
    """Every recipe with its computed `per_serving` attached. Returns a copy of the cached library."""
    return copy.deepcopy(list(_library()))


def _check_filters(meal_type: str | None, diet: Iterable[str]) -> None:
    if meal_type is not None and meal_type not in MEAL_TYPES:
        raise ValueError(f"Unknown meal type {meal_type!r}; expected one of {MEAL_TYPES}")
    unknown = set(diet) - set(DIET_FLAGS)
    if unknown:
        raise ValueError(f"Unknown diet flag(s) {sorted(unknown)}; expected any of {DIET_FLAGS}")


def _ids(value: Iterable[str], name: str) -> set[str]:
    """A set of ids from a list-like argument. A bare string is refused: set("peanut_butter")
    is a set of letters, which would make an allergy filter silently exclude nothing."""
    if isinstance(value, str):
        raise TypeError(f"{name} must be a list of ids, not a single string: {value!r}")
    return set(value)


def _checked_remaining(remaining: dict) -> dict:
    """Calories and protein left must be real numbers; carbs and fat are optional limits,
    and one that is absent or None means "no limit" rather than "none left"."""
    limits = {field: value for field, value in remaining.items() if value is not None}
    for field in ("calories", "protein", *(f for f in ("carbs", "fat") if f in limits)):
        value = limits.get(field)
        if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
            raise ValueError(f"remaining[{field!r}] must be a finite number, got {value!r}")
    return limits


def _passes_filters(recipe: dict, meal_type: str | None, diet: Iterable[str], excluded: set[str]) -> bool:
    if meal_type is not None and meal_type not in recipe["meal_types"]:
        return False
    if not all(recipe["diet"].get(flag, False) for flag in diet):
        return False
    return not any(line["ingredient_id"] in excluded for line in recipe["ingredients"])


def _left(remaining: dict, field: str) -> float:
    """What is left of one macro, never negative (being over budget counts as nothing left)."""
    return max(remaining.get(field, 0), 0)


def _score(per_serving: dict, remaining: dict, target_kcal: float) -> float:
    """Fit of one serving to what is left, before style and liked boosts. Higher is better."""
    calorie_fit = max(0.0, 1 - abs(per_serving["calories"] - target_kcal) / target_kcal)
    # Share of the remaining calories that has to come from protein to hit the protein target.
    needed_density = _left(remaining, "protein") * KCAL_PER_G_PROTEIN / remaining["calories"]
    density = per_serving["protein"] * KCAL_PER_G_PROTEIN / per_serving["calories"]
    protein_fit = min(density / needed_density, 1.0) if needed_density > 0 else 1.0
    overshoot = sum(
        max(0.0, per_serving[field] - _left(remaining, field)) / per_serving[field]
        for field in ("carbs", "fat")
        if field in remaining and per_serving[field] > 0
    )
    return CALORIE_FIT_WEIGHT * calorie_fit + PROTEIN_FIT_WEIGHT * protein_fit - MACRO_OVERSHOOT_WEIGHT * overshoot


def _reason(per_serving: dict, remaining: dict, matched_styles: list[str], liked: bool) -> str:
    kcal, kcal_left = round(per_serving["calories"]), round(remaining["calories"])
    if kcal <= kcal_left:
        text = f"Fits your remaining {kcal_left} kcal at {kcal} kcal a serving"
    else:
        text = f"About {kcal - kcal_left} kcal over your remaining {kcal_left} kcal"
    protein_left = round(_left(remaining, "protein"))
    if protein_left > 0:
        covered = min(round(per_serving["protein"]), protein_left)
        text += f" and covers {covered} g of your {protein_left} g protein"
    else:
        text += f" with {round(per_serving['protein'])} g protein"
    if matched_styles:
        text += f". Matches {', '.join(s.replace('_', ' ') for s in matched_styles)}"
    if liked:
        text += ". One you liked"
    return text


def suggest(
    *,
    remaining: dict,
    meal_type: str | None = None,
    styles: Iterable[str] = (),
    diet: Iterable[str] = (),
    liked: Iterable[str] = (),
    disliked: Iterable[str] = (),
    exclude_ingredients: Iterable[str] = (),
    limit: int = 5,
    recipes: Iterable[dict] | None = None,
) -> list[dict]:
    """Recipes whose single serving best fits the macros left for the day, best first.

    `remaining` is {"calories", "protein", "carbs", "fat"} still to eat today. `diet` flags must all
    hold; `liked`/`disliked` are recipe ids; `exclude_ingredients` are ingredient ids. `recipes`
    defaults to the built-in library (pass your own list, each with `per_serving`, to rank other recipes).
    Returns [{"recipe", "per_serving", "score", "reason"}], or [] when nothing fits.
    """
    diet, styles = tuple(_ids(diet, "diet")), _ids(styles, "styles")
    liked, disliked = _ids(liked, "liked"), _ids(disliked, "disliked")
    excluded = _ids(exclude_ingredients, "exclude_ingredients")
    _check_filters(meal_type, diet)
    remaining = _checked_remaining(remaining)
    kcal_left = remaining["calories"]
    if kcal_left <= 0 or limit <= 0:
        return []
    target_kcal = min(kcal_left, MEAL_KCAL_CAP.get(meal_type, DEFAULT_MEAL_KCAL_CAP))
    results = []
    for recipe in _library() if recipes is None else recipes:
        per_serving = recipe["per_serving"]
        if recipe["id"] in disliked or not _passes_filters(recipe, meal_type, diet, excluded):
            continue
        if per_serving["calories"] <= 0 or per_serving["calories"] > kcal_left * (1 + CALORIE_TOLERANCE):
            continue
        matched_styles = sorted(styles.intersection(recipe["styles"]))
        is_liked = recipe["id"] in liked
        score = _score(per_serving, remaining, target_kcal)
        score += STYLE_BOOST * bool(matched_styles) + LIKED_BOOST * is_liked
        results.append(
            {
                "recipe": copy.deepcopy(recipe),
                "per_serving": dict(per_serving),
                "score": round(score, 3),
                "reason": _reason(per_serving, remaining, matched_styles, is_liked),
            }
        )
    return sorted(results, key=lambda result: (-result["score"], result["recipe"]["id"]))[:limit]


def _starts_a_word(word: str, text: str) -> bool:
    """True when `word` begins a word of `text`: "pea" finds "peas" and "peanut", not "chickpeas"."""
    return re.search(rf"(?<!\w){re.escape(word)}", text) is not None


def search(
    query: str,
    *,
    meal_type: str | None = None,
    diet: Iterable[str] = (),
    exclude_ingredients: Iterable[str] = (),
    limit: int = 20,
    recipes: Iterable[dict] | None = None,
) -> list[dict]:
    """Recipes where every word of `query` appears in the name, styles or ingredient names (any case).

    Same meal type, diet and excluded-ingredient filters as `suggest`. An empty query lists everything
    that passes the filters. Name matches come first, then by id.
    """
    diet = tuple(_ids(diet, "diet"))
    excluded = _ids(exclude_ingredients, "exclude_ingredients")
    _check_filters(meal_type, diet)
    if limit <= 0:
        return []
    # Style ids use underscores ("east_asian"); the searchable text uses spaces.
    words = query.lower().replace("_", " ").split()
    matches = []
    for recipe in _library() if recipes is None else recipes:
        if not _passes_filters(recipe, meal_type, diet, excluded):
            continue
        name = recipe["name"].lower()
        styles = [style.lower().replace("_", " ") for style in recipe["styles"]]
        # Recipes passed in by a caller may not carry ingredient display names; fall back to the id.
        ingredient_names = [
            line.get("name", line["ingredient_id"].replace("_", " ")).lower() for line in recipe["ingredients"]
        ]
        haystack = " ".join([name, *styles, *ingredient_names])
        if all(_starts_a_word(word, haystack) for word in words):
            in_name = all(_starts_a_word(word, name) for word in words)
            matches.append((not in_name, recipe["id"], recipe))
    return [copy.deepcopy(recipe) for _, _, recipe in sorted(matches, key=lambda match: match[:2])[:limit]]
