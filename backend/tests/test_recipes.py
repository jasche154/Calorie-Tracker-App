import copy
import json
import re

import pytest

import recipes
from recipes import (
    DATA_DIR,
    DIET_FLAGS,
    MACRO_FIELDS,
    MEAL_TYPES,
    load_ingredients,
    load_recipes,
    recipe_macros,
    search,
    suggest,
)
from scripts.build_ingredients import build_ingredients, per_100g

CONTAINS_TAGS = {"meat", "fish", "dairy", "egg", "gluten", "honey"}
# A diet flag is true exactly when no ingredient carries one of these tags.
BLOCKED_BY_FLAG = {
    "vegetarian": {"meat", "fish"},
    "vegan": {"meat", "fish", "dairy", "egg", "honey"},
    "gluten_free": {"gluten"},
    "dairy_free": {"dairy"},
}
CUISINES = {"mexican", "italian", "indian", "east_asian", "mediterranean", "american", "middle_eastern", "thai"}
# USDA energy uses food-specific Atwater factors and counts fibre inside carbs, so 4/4/9 runs a little high.
ATWATER_TOLERANCE = 0.12

RAW_RECIPES = json.loads((DATA_DIR / "recipes.json").read_text(encoding="utf-8"))
INGREDIENTS = load_ingredients()
LIBRARY = load_recipes()


# --- data ---------------------------------------------------------------------------------------


def test_ingredients_are_complete_per_100g_records():
    assert 120 <= len(INGREDIENTS) <= 180
    for ingredient_id, item in INGREDIENTS.items():
        assert item["id"] == ingredient_id and item["name"] and isinstance(item["fdc_id"], int)
        assert all(item[field] >= 0 for field in MACRO_FIELDS), ingredient_id
        assert item["calories"] <= 900 and item["protein"] + item["carbs"] + item["fat"] <= 101, ingredient_id
        assert set(item["contains"]) <= CONTAINS_TAGS, ingredient_id


def test_ingredients_file_matches_the_selection_it_is_built_from():
    selection = json.loads((DATA_DIR / "ingredient_selection.json").read_text(encoding="utf-8"))
    assert len({choice["id"] for choice in selection}) == len(selection)
    built = [{key: INGREDIENTS[choice["id"]][key] for key in choice} for choice in selection]
    assert built == selection and len(selection) == len(INGREDIENTS)


def test_recipes_have_the_documented_shape():
    ids = [recipe["id"] for recipe in RAW_RECIPES]
    assert len(set(ids)) == len(ids)
    for recipe in RAW_RECIPES:
        assert re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", recipe["id"])
        assert recipe["name"] and recipe["servings"] >= 1 and recipe["minutes"] >= 1
        assert recipe["meal_types"] and set(recipe["meal_types"]) <= set(MEAL_TYPES)
        assert recipe["styles"] and set(recipe["diet"]) == set(DIET_FLAGS)
        assert len(recipe["steps"]) >= 2 and all(step.strip() for step in recipe["steps"])
        # Macros are computed, never stored by hand.
        assert not {"per_serving", *MACRO_FIELDS} & set(recipe)


def test_every_recipe_ingredient_exists_with_positive_grams():
    for recipe in RAW_RECIPES:
        assert len(recipe["ingredients"]) >= 2
        for line in recipe["ingredients"]:
            assert line["ingredient_id"] in INGREDIENTS, (recipe["id"], line["ingredient_id"])
            assert line["grams"] > 0, (recipe["id"], line["ingredient_id"])
            assert set(line) <= {"ingredient_id", "grams", "note"}


def test_diet_flags_match_what_the_ingredients_contain():
    for recipe in RAW_RECIPES:
        tags = {tag for line in recipe["ingredients"] for tag in INGREDIENTS[line["ingredient_id"]]["contains"]}
        expected = {flag: not (tags & blocked) for flag, blocked in BLOCKED_BY_FLAG.items()}
        assert recipe["diet"] == expected, recipe["id"]


def test_per_serving_calories_agree_with_the_macros():
    for recipe in LIBRARY:
        per = recipe["per_serving"]
        from_macros = 4 * per["protein"] + 4 * per["carbs"] + 9 * per["fat"]
        assert from_macros == pytest.approx(per["calories"], rel=ATWATER_TOLERANCE), recipe["id"]


def test_per_serving_values_are_plausible():
    for recipe in LIBRARY:
        per = recipe["per_serving"]
        is_snack_only = recipe["meal_types"] == ["snack"]
        assert (100 if is_snack_only else 250) <= per["calories"] <= (400 if is_snack_only else 950), recipe["id"]
        assert 5 <= per["protein"] <= 70 and per["carbs"] <= 130 and per["fat"] <= 50, recipe["id"]
        assert 0 <= per["fiber"] <= per["carbs"], recipe["id"]


def test_library_covers_the_promised_variety():
    def count(predicate):
        return sum(1 for recipe in LIBRARY if predicate(recipe))

    assert 55 <= len(LIBRARY) <= 75
    for meal_type in MEAL_TYPES:
        assert count(lambda r, m=meal_type: m in r["meal_types"]) >= 8, meal_type
    for cuisine in CUISINES:
        assert count(lambda r, c=cuisine: c in r["styles"]) >= 4, cuisine
    assert count(lambda r: r["diet"]["vegetarian"]) >= 12
    assert count(lambda r: r["diet"]["vegan"]) >= 6
    assert count(lambda r: r["diet"]["gluten_free"]) >= 10 and count(lambda r: r["diet"]["dairy_free"]) >= 10
    assert count(lambda r: r["minutes"] <= 40) == len(LIBRARY)
    assert count(lambda r: 15 <= r["minutes"] <= 40) >= 0.6 * len(LIBRARY)
    assert count(lambda r: r["per_serving"]["protein"] >= 30) >= 0.5 * len(LIBRARY)
    assert count(lambda r: r["per_serving"]["calories"] >= 700) >= 5


# --- macros and loading -------------------------------------------------------------------------


def test_recipe_macros_scales_per_100g_values_and_divides_by_servings():
    ingredients = {
        "rice": {"calories": 360, "protein": 7, "carbs": 80, "fat": 0.5, "fiber": 1},
        "oil": {"calories": 884, "protein": 0, "carbs": 0, "fat": 100, "fiber": 0},
    }
    recipe = {
        "servings": 2,
        "ingredients": [{"ingredient_id": "rice", "grams": 150}, {"ingredient_id": "oil", "grams": 10}],
    }
    before = copy.deepcopy((recipe, ingredients))

    assert recipe_macros(recipe, ingredients) == {
        "calories": 314.2, "protein": 5.2, "carbs": 60.0, "fat": 5.4, "fiber": 0.8,
    }
    assert (recipe, ingredients) == before


def test_load_recipes_attaches_macros_and_ingredient_names():
    burrito_bowl = next(recipe for recipe in LIBRARY if recipe["id"] == "chicken-burrito-bowl")

    assert burrito_bowl["per_serving"] == recipe_macros(burrito_bowl, INGREDIENTS)
    assert burrito_bowl["ingredients"][0]["name"] == "White rice, long-grain, uncooked"
    assert len(LIBRARY) == len(RAW_RECIPES)


def test_loaders_return_copies_so_callers_cannot_corrupt_the_cache():
    load_recipes()[0]["per_serving"]["calories"] = -1
    load_ingredients()["egg"]["calories"] = -1

    assert load_recipes()[0]["per_serving"]["calories"] > 0
    assert load_ingredients()["egg"]["calories"] > 0


# --- suggest ------------------------------------------------------------------------------------


def make(recipe_id, calories, protein, *, carbs=0.0, fat=0.0, meal_types=("dinner",), styles=("american",),
         diet=(), ingredient_ids=("rice",), name=None):
    return {
        "id": recipe_id,
        "name": name or recipe_id.replace("-", " ").title(),
        "meal_types": list(meal_types),
        "styles": list(styles),
        "diet": {flag: flag in diet for flag in DIET_FLAGS},
        "ingredients": [{"ingredient_id": i, "name": i.replace("_", " "), "grams": 100} for i in ingredient_ids],
        "per_serving": {"calories": calories, "protein": protein, "carbs": carbs, "fat": fat, "fiber": 0.0},
    }


def ids(results):
    return [result["recipe"]["id"] if "recipe" in result else result["id"] for result in results]


LEFT = {"calories": 600, "protein": 40, "carbs": 60, "fat": 20}


def test_suggest_ranks_by_how_close_a_serving_is_to_the_calories_left():
    pool = [make("small", 250, 17), make("close", 580, 39), make("medium", 400, 27)]

    results = suggest(remaining=LEFT, recipes=pool)

    assert ids(results) == ["close", "medium", "small"]
    assert [r["score"] for r in results] == sorted((r["score"] for r in results), reverse=True)
    assert results[0]["per_serving"] == pool[1]["per_serving"]


def test_suggest_allows_only_a_small_calorie_overshoot():
    pool = [make("just-over", 650, 40), make("too-much", 670, 40)]

    results = suggest(remaining=LEFT, recipes=pool)

    assert ids(results) == ["just-over"]
    assert results[0]["reason"].startswith("About 50 kcal over your remaining 600 kcal")


def test_suggest_returns_nothing_when_nothing_fits():
    assert suggest(remaining={"calories": 80, "protein": 30, "carbs": 5, "fat": 2}) == []
    assert suggest(remaining={"calories": 0, "protein": 30, "carbs": 0, "fat": 0}) == []
    assert suggest(remaining={"calories": -150, "protein": -5, "carbs": 0, "fat": 0}) == []
    assert suggest(remaining=LEFT, limit=0) == []


def test_suggest_favours_protein_density_when_protein_left_is_high():
    pool = [make("a-carby", 500, 15), make("b-lean", 500, 50)]

    high_need = suggest(remaining={**LEFT, "protein": 60}, recipes=pool)
    no_need = suggest(remaining={**LEFT, "protein": 0}, recipes=pool)

    assert ids(high_need) == ["b-lean", "a-carby"]
    assert high_need[0]["score"] > high_need[1]["score"]
    assert ids(no_need) == ["a-carby", "b-lean"] and no_need[0]["score"] == no_need[1]["score"]


def test_suggest_penalises_overshooting_the_fat_or_carbs_left():
    pool = [make("a-fatty", 500, 30, fat=30), make("b-light", 500, 30, fat=5)]

    assert ids(suggest(remaining={**LEFT, "fat": 5}, recipes=pool)) == ["b-light", "a-fatty"]


def test_suggest_judges_fit_against_a_single_meal_not_the_whole_day():
    pool = [make("a-feast", 1500, 100, meal_types=["snack"]), make("b-bite", 300, 20, meal_types=["snack"])]
    plenty = {"calories": 2000, "protein": 130, "carbs": 220, "fat": 70}

    assert ids(suggest(remaining=plenty, meal_type="snack", recipes=pool)) == ["b-bite", "a-feast"]


def test_suggest_boosts_requested_styles_and_liked_recipes():
    pool = [make("a-plain", 500, 30), make("b-thai", 500, 30, styles=["thai"]), make("c-liked", 500, 30)]

    plain = suggest(remaining=LEFT, recipes=pool)
    styled = suggest(remaining=LEFT, styles=["thai", "indian"], recipes=pool)
    liked = suggest(remaining=LEFT, liked=["c-liked"], recipes=pool)

    assert ids(plain) == ["a-plain", "b-thai", "c-liked"]
    assert ids(styled)[0] == "b-thai" and styled[0]["score"] == pytest.approx(plain[0]["score"] + 0.15)
    assert "Matches thai" in styled[0]["reason"]
    assert ids(liked)[0] == "c-liked" and liked[0]["reason"].endswith("One you liked")


def test_suggest_never_returns_disliked_recipes():
    pool = [make("a", 500, 30), make("b", 500, 30)]

    assert ids(suggest(remaining=LEFT, disliked=["a"], liked=["a"], recipes=pool)) == ["b"]


def test_suggest_filters_by_meal_type_diet_and_excluded_ingredients():
    pool = [
        make("oats", 400, 20, meal_types=["breakfast"], diet=["vegetarian", "vegan"], ingredient_ids=["oats"]),
        make("omelette", 400, 30, meal_types=["breakfast", "lunch"], diet=["vegetarian", "gluten_free"],
             ingredient_ids=["egg"]),
        make("steak", 500, 45, diet=["gluten_free", "dairy_free"], ingredient_ids=["beef", "peanuts"]),
    ]

    assert ids(suggest(remaining=LEFT, meal_type="breakfast", recipes=pool)) == ["omelette", "oats"]
    assert ids(suggest(remaining=LEFT, diet=["vegetarian", "gluten_free"], recipes=pool)) == ["omelette"]
    assert ids(suggest(remaining=LEFT, exclude_ingredients=["peanuts", "egg"], recipes=pool)) == ["oats"]
    assert suggest(remaining=LEFT, meal_type="snack", recipes=pool) == []


def test_suggest_rejects_unknown_filters():
    with pytest.raises(ValueError, match="diet flag"):
        suggest(remaining=LEFT, diet=["glutenfree"])
    with pytest.raises(ValueError, match="meal type"):
        suggest(remaining=LEFT, meal_type="brunch")


@pytest.mark.parametrize("argument", ["exclude_ingredients", "styles", "liked", "disliked", "diet"])
def test_a_bare_string_is_refused_instead_of_silently_filtering_nothing(argument):
    # set("peanut_butter") is a set of letters: an allergy filter that excludes nothing.
    with pytest.raises(TypeError, match=argument):
        suggest(remaining=LEFT, **{argument: "peanut_butter"})
    if argument in ("exclude_ingredients", "diet"):
        with pytest.raises(TypeError, match=argument):
            search("rice", **{argument: "peanut_butter"})


@pytest.mark.parametrize("remaining", [
    {"calories": 600},
    {"calories": 600, "protein": None},
    {"calories": float("nan"), "protein": 40},
    {"calories": float("inf"), "protein": 40},
    {"calories": "600", "protein": 40},
    {"protein": 40},
    # Carbs and fat are optional, but when given they must be numbers too:
    {"calories": 600, "protein": 40, "carbs": ""},
    {"calories": 600, "protein": 40, "fat": "30"},
    {"calories": 600, "protein": 40, "carbs": float("nan")},
])
def test_suggest_needs_real_numbers_for_calories_and_protein_left(remaining):
    with pytest.raises(ValueError, match="finite number"):
        suggest(remaining=remaining, recipes=[make("any", 400, 30)])


def test_a_missing_carb_or_fat_limit_means_no_limit_either_way():
    pool = [make("fatty", 500, 30, fat=40), make("lean", 500, 30, fat=5)]
    base = {"calories": 600, "protein": 40}

    absent = suggest(remaining=base, recipes=pool)
    as_none = suggest(remaining={**base, "carbs": None, "fat": None}, recipes=pool)

    assert [r["score"] for r in absent] == [r["score"] for r in as_none]
    assert absent[0]["score"] == absent[1]["score"]  # no fat limit, so no penalty for the fatty one


def test_suggest_is_deterministic_and_breaks_ties_by_id():
    pool = [make(recipe_id, 500, 30) for recipe_id in ("delta", "alpha", "charlie", "bravo")]

    first = suggest(remaining=LEFT, recipes=pool, limit=3)

    assert ids(first) == ["alpha", "bravo", "charlie"]
    assert first == suggest(remaining=LEFT, recipes=list(reversed(pool)), limit=3)


def test_suggest_reason_is_plain_language():
    left = {"calories": 620, "protein": 60, "carbs": 50, "fat": 20}

    with_protein = suggest(remaining=left, recipes=[make("a", 520, 45)])[0]["reason"]
    without = suggest(remaining={**left, "protein": 0}, recipes=[make("a", 520, 45)])[0]["reason"]

    assert with_protein == "Fits your remaining 620 kcal at 520 kcal a serving and covers 45 g of your 60 g protein"
    assert without == "Fits your remaining 620 kcal at 520 kcal a serving with 45 g protein"


def test_suggest_does_not_mutate_its_inputs_or_the_library():
    pool = [make("a", 500, 30), make("b", 450, 35, styles=["thai"])]
    left, styles, liked = dict(LEFT), ["thai"], ["a"]
    before = copy.deepcopy((pool, left, styles, liked))

    results = suggest(remaining=left, styles=styles, liked=liked, recipes=pool)
    results[0]["recipe"]["name"] = "changed"
    results[0]["per_serving"]["calories"] = -1
    suggest(remaining=LEFT)[0]["recipe"]["name"] = "changed"

    assert (pool, left, styles, liked) == before
    assert load_recipes() == LIBRARY


def test_suggest_on_the_real_library_fits_the_day():
    left = {"calories": 620, "protein": 60, "carbs": 60, "fat": 20}

    results = suggest(remaining=left, meal_type="dinner", diet=["gluten_free"], styles=["mexican"])

    assert 1 <= len(results) <= 5
    for result in results:
        assert set(result) == {"recipe", "per_serving", "score", "reason"}
        assert result["per_serving"]["calories"] <= 620 * (1 + recipes.CALORIE_TOLERANCE)
        assert result["recipe"]["diet"]["gluten_free"] and "dinner" in result["recipe"]["meal_types"]
    assert "mexican" in results[0]["recipe"]["styles"]


# --- search -------------------------------------------------------------------------------------


def test_search_matches_name_style_and_ingredient_names_ignoring_case():
    assert "chicken-burrito-bowl" in ids(search("BURRITO"))
    assert {"thai-basil-chicken", "chicken-pad-thai"} <= set(ids(search("thai")))
    assert "smoked-salmon-bagel" in ids(search("Cream Cheese"))
    assert "korean-beef-rice-bowl" in ids(search("east asian beef"))
    assert search("zzz-not-a-food") == []


def test_search_understands_style_ids_and_matches_from_the_start_of_a_word():
    pool = [
        make("pb-toast", 400, 15, ingredient_ids=["peanut_butter"]),
        make("hummus", 300, 10, ingredient_ids=["chickpeas"]),
        make("pea-soup", 300, 15, ingredient_ids=["peas"], styles=["east_asian"]),
    ]
    # A word may be typed part-way ("pea" for peas or peanut), but it must start one:
    # "pea" inside "chickpeas" is not a match.
    assert ids(search("pea", recipes=pool)) == ["pea-soup", "pb-toast"]
    assert ids(search("peas", recipes=pool)) == ["pea-soup"]
    assert ids(search("chick", recipes=pool)) == ["hummus"]
    assert ids(search("east_asian", recipes=pool)) == ["pea-soup"]
    assert ids(search("a.b", recipes=pool)) == []  # the query is text, never a pattern


def test_search_finds_ingredients_by_id_words_when_a_recipe_has_no_display_names():
    bare = make("pb-toast", 400, 15)
    bare["ingredients"] = [{"ingredient_id": "peanut_butter", "grams": 30}]
    assert ids(search("butter", recipes=[bare])) == ["pb-toast"]
    assert ids(search("peanut_butter", recipes=[bare])) == ["pb-toast"]


def test_search_matches_words_that_start_with_punctuation():
    pool = [make("mac", 500, 20, name="Mac & cheese"), make("chicken", 400, 40, name="Chicken (grilled)")]
    assert ids(search("&", recipes=pool)) == ["mac"]
    assert ids(search("(grilled)", recipes=pool)) == ["chicken"]


@pytest.mark.parametrize("limit", [0, -1])
def test_search_with_no_room_for_results_returns_none(limit):
    assert search("", limit=limit) == []


def test_search_lists_name_matches_first_then_by_id():
    pool = [
        make("b-stew", 500, 30, ingredient_ids=["lentils"]),
        make("a-stew", 500, 30, ingredient_ids=["lentils"]),
        make("z-lentil-soup", 400, 20),
    ]

    assert ids(search("lentil", recipes=pool)) == ["z-lentil-soup", "a-stew", "b-stew"]


def test_search_applies_the_same_filters_as_suggest():
    vegan_dinners = search("", meal_type="dinner", diet=["vegan"], limit=100)
    no_chicken = search("chicken", exclude_ingredients=["chicken_breast"], limit=100)

    assert vegan_dinners and all(r["diet"]["vegan"] and "dinner" in r["meal_types"] for r in vegan_dinners)
    assert no_chicken and all(
        line["ingredient_id"] != "chicken_breast" for r in no_chicken for line in r["ingredients"]
    )
    assert len(search("", limit=100)) == len(LIBRARY) and len(search("", limit=3)) == 3
    with pytest.raises(ValueError, match="diet flag"):
        search("rice", diet=["keto"])


def test_search_returns_copies_and_accepts_recipes_without_ingredient_names():
    search("burrito")[0]["name"] = "changed"
    unnamed = {**make("x", 300, 10), "ingredients": [{"ingredient_id": "tofu_firm", "grams": 100}]}

    assert load_recipes() == LIBRARY
    assert ids(search("tofu", recipes=[unnamed])) == ["x"]


# --- build script -------------------------------------------------------------------------------


def usda_food(fdc_id, **amounts):
    nutrient_ids = {"calories": 1008, "protein": 1003, "carbs": 1005, "fat": 1004, "fiber": 1079}
    nutrients = [{"nutrient": {"id": nutrient_ids[name]}, "amount": amount} for name, amount in amounts.items()]
    # 1062 is energy in kJ: present in the real data and must be ignored.
    return {"fdcId": fdc_id, "description": "Test food", "foodNutrients": [*nutrients, {"nutrient": {"id": 1062}}]}


def test_build_script_copies_usda_values_and_treats_blank_fibre_as_zero():
    food = usda_food(1, calories=120, protein=22.5, carbs=0, fat=2.62)
    choice = {"id": "chicken", "name": "Chicken", "fdc_id": 1, "contains": ["meat"]}

    assert per_100g(food) == {"calories": 120.0, "protein": 22.5, "carbs": 0.0, "fat": 2.62, "fiber": 0.0}
    assert build_ingredients([choice], {1: food}) == [
        {**choice, "usda_description": "Test food", **per_100g(food)},
    ]


def test_build_script_refuses_duplicate_ingredient_ids():
    twice = [{"id": "rice", "name": "Rice", "fdc_id": 1, "contains": []}] * 2
    with pytest.raises(ValueError, match="Duplicate ingredient ids"):
        build_ingredients(twice, {})


def test_build_script_fails_loudly_on_missing_data():
    with pytest.raises(ValueError, match="protein"):
        per_100g(usda_food(2, calories=100, carbs=5, fat=1))
    with pytest.raises(ValueError, match="not in the dataset"):
        build_ingredients([{"id": "ghost", "name": "Ghost", "fdc_id": 99, "contains": []}], {})
