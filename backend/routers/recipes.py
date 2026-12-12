"""Recipe ideas for the macros left in a day, thumbs up / thumbs down, saved settings, "I ate this".

The recipes come from the read-only library in recipes.py; only a person's opinions and settings
are stored. General guidance, not medical advice: diet flags are a filter, not an allergen guarantee.
"""
import hashlib
import json
import math
from datetime import date as Date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import AfterValidator, BaseModel, Field
from sqlalchemy.orm import Session

import auth
import recipes
from database import get_db
from models import Food, FoodLog, RecipePreference, RecipeSettings, User
from routers.foods import escape_like
from routers.logs import entry_to_dict, sum_nutrients
from routers.profile import get_profile, targets_for
from schemas import MAX_LOG_GRAMS, LogDate

router = APIRouter(prefix="/api/recipes", tags=["recipes"])

# Loaded once and only read: the library does not change while the app runs.
LIBRARY = {recipe["id"]: recipe for recipe in recipes.load_recipes()}
INGREDIENT_NAMES = {key: item["name"] for key, item in recipes.load_ingredients().items()}
STYLES = tuple(sorted({style for recipe in LIBRARY.values() for style in recipe["styles"]}))

MACROS_LEFT = ("calories", "protein", "carbs", "fat")
SUMMARY_FIELDS = ("id", "name", "meal_types", "styles", "diet", "servings", "minutes", "per_serving")
MAX_EXCLUDED_INGREDIENTS = 50
MAX_SUGGESTIONS = 10
MAX_STYLES = len(STYLES)
MAX_SEARCH_RESULTS = 100
MIN_SERVINGS, MAX_SERVINGS = 0.25, 10
RECIPE_FOOD_BRAND = "Recipe"
VERSION_CHARS = 8
EARLIER_VERSION_SUFFIX = " (earlier version)"

MealType = Literal[recipes.MEAL_TYPES]
DietFlag = Literal[recipes.DIET_FLAGS]
Style = Literal[STYLES]
Rating = Literal["up", "down"]


def _known_ingredient(value: str) -> str:
    if value not in INGREDIENT_NAMES:
        raise ValueError("is not an ingredient in the recipe list")
    return value


IngredientId = Annotated[str, Field(max_length=64), AfterValidator(_known_ingredient)]


class SettingsIn(BaseModel):
    diet: list[DietFlag] = Field(default=[], max_length=len(recipes.DIET_FLAGS))
    exclude_ingredients: list[IngredientId] = Field(default=[], max_length=MAX_EXCLUDED_INGREDIENTS)
    styles: list[Style] = Field(default=[], max_length=MAX_STYLES)


class RatingIn(BaseModel):
    # None clears the thumbs up or down.
    rating: Rating | None


class AteIn(BaseModel):
    date: LogDate
    servings: float = Field(ge=MIN_SERVINGS, le=MAX_SERVINGS)


def known_recipe(recipe_id: str) -> dict:
    recipe = LIBRARY.get(recipe_id)
    if recipe is None:
        raise HTTPException(status_code=404, detail="Recipe not found")
    return recipe


def settings_of(db: Session, user: User) -> dict:
    row = db.query(RecipeSettings).filter_by(user_id=user.id).first()
    saved = {field: list(getattr(row, field)) if row else [] for field in SettingsIn.model_fields}
    # The library can change between versions. A saved choice that no longer exists is dropped
    # here, or it would block every later save and could reach the recipe core as a bad filter.
    still_valid = {"diet": recipes.DIET_FLAGS, "exclude_ingredients": INGREDIENT_NAMES, "styles": STYLES}
    return {field: [value for value in values if value in still_valid[field]] for field, values in saved.items()}


def ratings_of(db: Session, user: User) -> dict[str, str]:
    rows = db.query(RecipePreference).filter_by(user_id=user.id)
    return {row.recipe_id: "up" if row.liked else "down" for row in rows}


def rated(ratings: dict[str, str], rating: str) -> list[str]:
    return sorted(recipe_id for recipe_id, given in ratings.items() if given == rating)


def preferences_of(db: Session, user: User) -> dict:
    """Everything stored about a person's taste in recipes; also what the account export shows."""
    ratings = ratings_of(db, user)
    return {"settings": settings_of(db, user), "liked": rated(ratings, "up"), "disliked": rated(ratings, "down")}


def serving_grams(recipe: dict) -> int:
    """Weight of one serving as its ingredients are weighed, to the gram."""
    return round(sum(line["grams"] for line in recipe["ingredients"]) / recipe["servings"])


def max_servings(recipe: dict) -> float:
    """The most servings one log entry can hold: a soup at 700 g a serving passes the log's
    gram limit long before the general limit of servings."""
    fits = math.floor(MAX_LOG_GRAMS / serving_grams(recipe) / MIN_SERVINGS) * MIN_SERVINGS
    return min(MAX_SERVINGS, fits)


def summary(recipe: dict, ratings: dict[str, str]) -> dict:
    return {
        **{field: recipe[field] for field in SUMMARY_FIELDS},
        "rating": ratings.get(recipe["id"]),
        "max_servings": max_servings(recipe),
    }


def remaining_on(db: Session, user: User, day: Date) -> dict:
    """Targets minus what is logged that day. Negative once a target is passed."""
    profile = get_profile(db, user)
    if profile is None:
        raise HTTPException(
            status_code=409, detail="Set up your profile first, so there are targets to fit recipe ideas to."
        )
    targets = targets_for(profile, user)
    eaten = sum_nutrients([entry_to_dict(e) for e in db.query(FoodLog).filter_by(user_id=user.id, date=day)])
    return {macro: round(targets[macro]["value"] - eaten[macro], 1) for macro in MACROS_LEFT}


def why_nothing(kcal_left: float, day: Date, has_candidates: bool) -> str:
    when = "that day" if day < Date.today() else "today"
    if round(kcal_left) <= 0:
        return f"You have reached your calories for {when}, so there are no ideas to show."
    if not has_candidates:
        return "No recipes match your choices. Try another meal or change your recipe settings."
    return f"You have about {round(kcal_left)} kcal left {when}; nothing here is that small."


@router.get("/options")
def options(user: User = Depends(auth.current_user)) -> dict:
    """The choices the filters and settings offer."""
    names = sorted(INGREDIENT_NAMES.items(), key=lambda item: item[1].lower())
    return {
        "meal_types": recipes.MEAL_TYPES,
        "styles": STYLES,
        "diet_flags": recipes.DIET_FLAGS,
        "ingredients": [{"id": key, "name": name} for key, name in names],
    }


@router.get("/preferences")
def read_preferences(user: User = Depends(auth.current_user), db: Session = Depends(get_db)) -> dict:
    return preferences_of(db, user)


@router.put("/preferences")
def save_settings(body: SettingsIn, user: User = Depends(auth.current_user), db: Session = Depends(get_db)) -> dict:
    row = db.query(RecipeSettings).filter_by(user_id=user.id).first()
    if row is None:
        # user_id is unique, so a racing second insert is a conflict, not a second row.
        row = RecipeSettings(user_id=user.id)
        db.add(row)
    for field, chosen in body.model_dump().items():
        setattr(row, field, sorted(set(chosen)))
    db.commit()
    return preferences_of(db, user)


@router.get("/suggestions")
def suggestions(
    date: LogDate | None = None,
    meal_type: MealType | None = None,
    styles: list[Style] = Query(default=[], max_length=MAX_STYLES),
    limit: int = Query(default=5, ge=1, le=MAX_SUGGESTIONS),
    user: User = Depends(auth.current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Recipes whose serving fits what is left of the day's targets, best first."""
    day = date or Date.today()
    remaining = remaining_on(db, user, day)
    saved, ratings = settings_of(db, user), ratings_of(db, user)
    asked_styles = sorted(set(styles)) or saved["styles"]
    filters = {"meal_type": meal_type, "diet": saved["diet"], "exclude_ingredients": saved["exclude_ingredients"]}
    disliked = rated(ratings, "down")
    found = recipes.suggest(
        remaining=remaining, styles=asked_styles, liked=rated(ratings, "up"), disliked=disliked, limit=limit, **filters
    )
    message = None
    if not found:
        candidates = recipes.search("", limit=len(LIBRARY), **filters)
        message = why_nothing(remaining["calories"], day, any(r["id"] not in disliked for r in candidates))
    return {
        "date": day.isoformat(),
        "remaining": remaining,
        "styles": asked_styles,
        "suggestions": [
            {**summary(item["recipe"], ratings), "score": item["score"], "reason": item["reason"]} for item in found
        ],
        "message": message,
    }


@router.get("")
def search_recipes(
    q: str = Query(default="", max_length=100),
    meal_type: MealType | None = None,
    limit: int = Query(default=20, ge=1, le=MAX_SEARCH_RESULTS),
    user: User = Depends(auth.current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Browse by name, style or ingredient. Thumbed-down recipes stay findable, so a thumbs down can be undone."""
    saved, ratings = settings_of(db, user), ratings_of(db, user)
    found = recipes.search(
        q, meal_type=meal_type, diet=saved["diet"], exclude_ingredients=saved["exclude_ingredients"], limit=limit
    )
    return {"query": q, "results": [summary(recipe, ratings) for recipe in found]}


@router.get("/{recipe_id}")
def read_recipe(recipe_id: str, user: User = Depends(auth.current_user), db: Session = Depends(get_db)) -> dict:
    recipe = known_recipe(recipe_id)
    return {
        **recipe,
        "tips": recipe.get("tips"),
        "serving_g": serving_grams(recipe),
        "rating": ratings_of(db, user).get(recipe_id),
    }


@router.put("/{recipe_id}/rating")
def rate_recipe(
    recipe_id: str, body: RatingIn, user: User = Depends(auth.current_user), db: Session = Depends(get_db)
) -> dict:
    known_recipe(recipe_id)
    row = db.query(RecipePreference).filter_by(user_id=user.id, recipe_id=recipe_id).first()
    if body.rating is None:
        if row is not None:
            db.delete(row)
    elif row is None:
        db.add(RecipePreference(user_id=user.id, recipe_id=recipe_id, liked=body.rating == "up"))
    else:
        row.liked = body.rating == "up"
    db.commit()
    return {"recipe_id": recipe_id, "rating": body.rating}


def nutrition_version(recipe: dict) -> str:
    """Changes whenever the recipe's serving weight or per-serving nutrition changes."""
    facts = json.dumps([serving_grams(recipe), recipe["per_serving"]], sort_keys=True)
    return hashlib.sha256(facts.encode()).hexdigest()[:VERSION_CHARS]


def food_for(db: Session, user: User, recipe: dict) -> Food:
    """The person's own food that stands for one recipe in the log: made on first use, then reused.

    Log entries keep only grams and read their nutrition from the food, so a food is never
    rewritten. When a recipe's nutrition changes it gets a new food; what was logged before
    keeps the numbers it was logged with.
    """
    # The user id is part of the key because external_id is unique across everyone's foods.
    external_id = f"recipe:{user.id}:{recipe['id']}:{nutrition_version(recipe)}"
    food = db.query(Food).filter_by(external_id=external_id).first()
    if food is None:
        serving_g = serving_grams(recipe)
        per_100g = {nutrient: amount * 100 / serving_g for nutrient, amount in recipe["per_serving"].items()}
        food = Food(
            external_id=external_id, owner_id=user.id, source=auth.CUSTOM_SOURCE, name=recipe["name"],
            brand=RECIPE_FOOD_BRAND, serving_g=serving_g, serving_label="1 serving", **per_100g,
        )
        db.add(food)
    # Other versions stay (old log entries point at them) but carry a name that says so, or
    # recent foods and search would show identical rows with different numbers. Done on every
    # use, not only when a food is new: a recipe can also go back to earlier numbers.
    food.name = recipe["name"]
    unversioned = f"recipe:{user.id}:{recipe['id']}"
    others = db.query(Food).filter(
        Food.owner_id == user.id,
        # Escaped, or an id with "_" in it would also match a sibling recipe's foods.
        (Food.external_id == unversioned) | Food.external_id.like(f"{escape_like(unversioned)}:%", escape="\\"),
        Food.external_id != external_id,
    )
    for other in others:
        other.name = f"{recipe['name']}{EARLIER_VERSION_SUFFIX}"
    return food


@router.post("/{recipe_id}/log", status_code=201)
def log_recipe(
    recipe_id: str, body: AteIn, user: User = Depends(auth.current_user), db: Session = Depends(get_db)
) -> dict:
    """"I ate this": adds the servings eaten to that day's food log."""
    recipe = known_recipe(recipe_id)
    grams = body.servings * serving_grams(recipe)
    # The gram limit is the rule; max_servings is the same limit rounded down to the UI's step.
    if grams > MAX_LOG_GRAMS:
        raise HTTPException(
            status_code=422,
            detail=f"One entry holds up to {max_servings(recipe):g} servings of this ({MAX_LOG_GRAMS} g). "
            "Add it in two smaller parts.",
        )
    entry = FoodLog(user_id=user.id, date=body.date, food=food_for(db, user, recipe), grams=grams)
    db.add(entry)
    db.commit()
    db.refresh(entry)
    return entry_to_dict(entry)
