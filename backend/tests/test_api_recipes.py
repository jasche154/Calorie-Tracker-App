from datetime import date, timedelta

import pytest
from conftest import PROFILE, sign_in
from fastapi.testclient import TestClient

import recipes
from main import app
from models import Food, RecipePreference, RecipeSettings
from routers.recipes import LIBRARY, MAX_EXCLUDED_INGREDIENTS, STYLES, serving_grams

OTHER_EMAIL = "other@example.com"
TODAY = date.today().isoformat()
MACROS = ("calories", "protein", "carbs", "fat")
# 100 kcal per 100 g and nothing else, so a gram is a kcal.
FILLER = {"name": "Filler", "calories": 100, "protein": 0, "carbs": 0, "fat": 0}
HEAVIEST = max(LIBRARY.values(), key=serving_grams)["id"]


@pytest.fixture
def other_client(client, mailer):
    """A second signed-in browser on the same database as `client`."""
    with TestClient(app) as second:
        assert sign_in(second, mailer, email=OTHER_EMAIL).status_code == 200
        yield second


@pytest.fixture
def ready(client):
    """Signed in with a profile, so there are targets."""
    assert client.put("/api/profile", json=PROFILE).status_code == 200
    return client


def suggest(client, **params) -> dict:
    r = client.get("/api/recipes/suggestions", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def ids(payload: dict) -> list[str]:
    return [item["id"] for item in payload.get("suggestions", payload.get("results"))]


def rate(client, recipe_id: str, rating: str | None):
    return client.put(f"/api/recipes/{recipe_id}/rating", json={"rating": rating})


def eat_all_but(client, kcal_left: float) -> None:
    """Log filler until only `kcal_left` of today's calorie target remains."""
    target = client.get("/api/profile").json()["targets"]["calories"]["value"]
    food = client.post("/api/foods", json=FILLER).json()
    assert client.post("/api/log", json={"date": TODAY, "food_id": food["id"], "grams": target - kcal_left}).status_code == 201


# --- access ---

@pytest.mark.parametrize("method, path", [
    ("get", "/api/recipes"), ("get", "/api/recipes/options"), ("get", "/api/recipes/preferences"),
    ("put", "/api/recipes/preferences"), ("get", "/api/recipes/suggestions"), ("get", f"/api/recipes/{HEAVIEST}"),
    ("put", f"/api/recipes/{HEAVIEST}/rating"), ("post", f"/api/recipes/{HEAVIEST}/log"),
])
def test_every_recipe_route_needs_a_session(anon_client, method, path):
    assert getattr(anon_client, method)(path).status_code == 401


def test_options_list_what_the_filters_offer(client):
    options = client.get("/api/recipes/options").json()
    assert options["meal_types"] == list(recipes.MEAL_TYPES)
    assert options["diet_flags"] == list(recipes.DIET_FLAGS)
    assert "mexican" in options["styles"] and "italian" in options["styles"]
    assert {"id": "chicken_breast", "name": "Chicken breast, skinless"} in options["ingredients"]


# --- what is left today ---

def test_no_profile_is_a_plain_409(client):
    r = client.get("/api/recipes/suggestions")
    assert r.status_code == 409
    assert r.json()["detail"].startswith("Set up your profile first")


def test_remaining_is_targets_minus_what_is_logged_that_day(ready):
    food = ready.post("/api/foods", json={"name": "Chicken", "calories": 165, "protein": 31, "carbs": 2, "fat": 3.6}).json()
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    ready.post("/api/log", json={"date": TODAY, "food_id": food["id"], "grams": 200})
    ready.post("/api/log", json={"date": TODAY, "food_id": food["id"], "grams": 50})
    ready.post("/api/log", json={"date": yesterday, "food_id": food["id"], "grams": 1000})
    targets = ready.get("/api/profile").json()["targets"]
    totals = ready.get("/api/log", params={"date": TODAY}).json()["totals"]

    answer = suggest(ready)

    assert answer["date"] == TODAY
    assert totals["calories"] == 412.5  # 250 g of it; yesterday's kilo is not counted
    assert answer["remaining"] == {m: round(targets[m]["value"] - totals[m], 1) for m in MACROS}
    # And the recipe core is asked about exactly those numbers.
    expected = recipes.suggest(remaining=answer["remaining"])
    assert ids(answer) == [item["recipe"]["id"] for item in expected]
    assert suggest(ready, date=yesterday)["remaining"]["calories"] == targets["calories"]["value"] - 1650


def test_a_suggestion_carries_macros_score_and_a_reason(ready):
    answer = suggest(ready, limit=3)
    assert answer["message"] is None and len(answer["suggestions"]) == 3
    top = answer["suggestions"][0]
    assert top["per_serving"] == LIBRARY[top["id"]]["per_serving"]
    assert top["name"] and top["minutes"] > 0 and top["rating"] is None
    assert isinstance(top["score"], float) and top["reason"].startswith("Fits your remaining")
    assert "ingredients" not in top  # the full recipe is one request away, not sent five times


@pytest.mark.parametrize("params", [
    {"meal_type": "brunch"}, {"styles": "martian"}, {"limit": 0}, {"limit": 11},
    {"date": "1999-12-31"}, {"styles": ["thai"] * (len(STYLES) + 1)},
])
def test_bad_suggestion_filters_are_refused(ready, params):
    assert ready.get("/api/recipes/suggestions", params=params).status_code == 422


# --- filters and saved settings ---

def test_meal_type_narrows_suggestions_and_search(ready):
    assert all("breakfast" in item["meal_types"] for item in suggest(ready, meal_type="breakfast")["suggestions"])
    found = ready.get("/api/recipes", params={"meal_type": "snack", "limit": 100}).json()["results"]
    assert found and all("snack" in item["meal_types"] for item in found)


def test_requested_styles_come_first_and_fall_back_to_saved_favourites(ready):
    asked = suggest(ready, styles=["mexican"])
    assert asked["styles"] == ["mexican"]
    assert "mexican" in asked["suggestions"][0]["styles"]
    assert "Matches mexican" in asked["suggestions"][0]["reason"]

    saved = ready.put("/api/recipes/preferences", json={"styles": ["thai", "thai"]}).json()
    assert saved["settings"]["styles"] == ["thai"]
    assert suggest(ready)["styles"] == ["thai"]
    assert "thai" in suggest(ready)["suggestions"][0]["styles"]
    assert suggest(ready, styles=["italian"])["styles"] == ["italian"]


def test_saved_diet_and_left_out_ingredients_apply_everywhere(ready):
    ready.put("/api/recipes/preferences", json={"diet": ["vegan"]})
    assert all(item["diet"]["vegan"] for item in suggest(ready, limit=10)["suggestions"])
    browse = ready.get("/api/recipes", params={"limit": 100}).json()["results"]
    assert browse and all(item["diet"]["vegan"] for item in browse)

    top = suggest(ready)["suggestions"][0]["id"]
    unwanted = LIBRARY[top]["ingredients"][0]["ingredient_id"]
    saved = ready.put("/api/recipes/preferences", json={"diet": ["vegan"], "exclude_ingredients": [unwanted]}).json()
    assert saved["settings"] == {"diet": ["vegan"], "exclude_ingredients": [unwanted], "styles": []}
    for found in (ids(suggest(ready, limit=10)), ids(ready.get("/api/recipes", params={"limit": 100}).json())):
        assert top not in found
        assert all(unwanted not in [line["ingredient_id"] for line in LIBRARY[i]["ingredients"]] for i in found)


@pytest.mark.parametrize("body", [
    {"diet": ["carnivore"]}, {"styles": ["martian"]}, {"exclude_ingredients": ["unobtainium"]},
    {"exclude_ingredients": "chicken_breast"},
    {"exclude_ingredients": ["chicken_breast"] * (MAX_EXCLUDED_INGREDIENTS + 1)},
])
def test_settings_are_checked_at_the_door(client, body):
    assert client.put("/api/recipes/preferences", json=body).status_code == 422
    assert client.get("/api/recipes/preferences").json()["settings"]["exclude_ingredients"] == []


# --- thumbs up, thumbs down ---

def test_a_liked_recipe_is_boosted_and_says_so(ready):
    before = {item["id"]: item for item in suggest(ready, limit=10)["suggestions"]}
    liked = list(before)[-1]

    assert rate(ready, liked, "up").json() == {"recipe_id": liked, "rating": "up"}

    after = {item["id"]: item for item in suggest(ready, limit=10)["suggestions"]}
    assert after[liked]["rating"] == "up"
    assert after[liked]["score"] == pytest.approx(before[liked]["score"] + recipes.LIKED_BOOST)
    assert after[liked]["reason"].endswith("One you liked")
    assert ready.get("/api/recipes/preferences").json()["liked"] == [liked]


def test_a_thumbs_down_removes_it_from_ideas_until_cleared(ready):
    top = suggest(ready)["suggestions"][0]["id"]
    rate(ready, top, "up")
    assert rate(ready, top, "down").status_code == 200  # changing your mind replaces, never doubles

    assert top not in ids(suggest(ready, limit=10))
    assert ready.get("/api/recipes/preferences").json() | {"settings": None} == {
        "settings": None, "liked": [], "disliked": [top],
    }
    # Still findable by browsing, marked, so the thumbs down can be taken back.
    found = ready.get("/api/recipes", params={"q": LIBRARY[top]["name"]}).json()["results"]
    assert found[0]["id"] == top and found[0]["rating"] == "down"
    assert ready.get(f"/api/recipes/{top}").json()["rating"] == "down"

    assert rate(ready, top, None).json()["rating"] is None
    assert rate(ready, top, None).status_code == 200  # clearing twice is not an error
    assert suggest(ready)["suggestions"][0]["id"] == top


def test_unknown_recipes_are_404_and_odd_ratings_422(ready):
    assert rate(ready, "no-such-recipe", "up").status_code == 404
    assert ready.get("/api/recipes/no-such-recipe").status_code == 404
    assert ready.post("/api/recipes/no-such-recipe/log", json={"date": TODAY, "servings": 1}).status_code == 404
    assert rate(ready, HEAVIEST, "sideways").status_code == 422


# --- nothing to suggest ---

def test_too_little_left_gives_an_empty_list_and_says_why(ready):
    eat_all_but(ready, 80)
    answer = suggest(ready)
    assert answer["suggestions"] == []
    assert answer["message"] == "You have about 80 kcal left today; nothing here is that small."


def test_target_reached_is_said_without_judgement(ready):
    eat_all_but(ready, -300)
    answer = suggest(ready)
    assert answer["suggestions"] == [] and answer["remaining"]["calories"] == -300
    assert answer["message"] == "You have reached your calories for today, so there are no ideas to show."


def test_filters_that_leave_no_recipe_say_so(ready):
    for recipe_id in LIBRARY:
        rate(ready, recipe_id, "down")
    answer = suggest(ready)
    assert answer["suggestions"] == []
    assert answer["message"].startswith("No recipes match your choices")


def test_another_day_is_not_called_today(ready):
    yesterday = date.today() - timedelta(days=1)
    food = ready.post("/api/foods", json=FILLER).json()
    ready.post("/api/log", json={"date": yesterday.isoformat(), "food_id": food["id"], "grams": 4000})
    assert "for that day" in suggest(ready, date=yesterday.isoformat())["message"]


# --- browsing and the full recipe ---

def test_search_matches_text_and_an_empty_query_browses(client):
    everything = client.get("/api/recipes", params={"limit": 100}).json()
    assert everything["query"] == "" and len(everything["results"]) == len(LIBRARY)
    assert len(client.get("/api/recipes").json()["results"]) == 20
    found = client.get("/api/recipes", params={"q": "parfait"}).json()["results"]
    assert [item["id"] for item in found] == ["greek-yogurt-berry-parfait"]
    assert client.get("/api/recipes", params={"q": "x" * 101}).status_code == 422


def test_full_recipe_has_ingredients_steps_and_macros(client):
    recipe = client.get("/api/recipes/greek-yogurt-berry-parfait").json()
    assert {"ingredient_id": "strawberries", "grams": 75, "note": "sliced", "name": "Strawberries"} in recipe["ingredients"]
    assert len(recipe["steps"]) == 3 and recipe["tips"].startswith("Add the granola")
    assert recipe["per_serving"] == LIBRARY[recipe["id"]]["per_serving"]
    assert recipe["serving_g"] == 448 and recipe["rating"] is None
    without_tips = next(r for r in LIBRARY.values() if "tips" not in r)
    assert client.get(f"/api/recipes/{without_tips['id']}").json()["tips"] is None


# --- "I ate this" ---

def test_eating_a_recipe_twice_logs_exact_macros_on_one_food(ready, session_factory):
    recipe = LIBRARY["greek-yogurt-berry-parfait"]
    before = suggest(ready)["remaining"]

    first = ready.post(f"/api/recipes/{recipe['id']}/log", json={"date": TODAY, "servings": 1.5})
    second = ready.post(f"/api/recipes/{recipe['id']}/log", json={"date": TODAY, "servings": 1})

    assert first.status_code == second.status_code == 201
    assert first.json()["food"]["name"] == "Greek Yogurt Berry Parfait"
    assert first.json()["grams"] == 1.5 * serving_grams(recipe)
    assert second.json() | {"id": 0, "food": None, "date": None, "grams": 0} == {
        "id": 0, "food": None, "date": None, "grams": 0, **recipe["per_serving"],
    }
    assert first.json()["food"]["id"] == second.json()["food"]["id"]
    with session_factory() as db:
        assert db.query(Food).count() == 1
    totals = ready.get("/api/log", params={"date": TODAY}).json()["totals"]
    after = suggest(ready)["remaining"]
    for macro in MACROS:
        assert totals[macro] == pytest.approx(recipe["per_serving"][macro] * 2.5, abs=0.1)
        assert after[macro] == pytest.approx(before[macro] - totals[macro], abs=0.1)
    # It is an ordinary food of theirs from here on: recent list, export, grams or servings.
    recent = ready.get("/api/foods/recent").json()
    assert [(f["name"], f["brand"], f["serving_label"]) for f in recent] == [("Greek Yogurt Berry Parfait", "Recipe", "1 serving")]


def test_a_corrected_recipe_does_not_rewrite_what_was_logged_before(ready, session_factory, monkeypatch):
    recipe = LIBRARY["greek-yogurt-berry-parfait"]
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    logged = ready.post(f"/api/recipes/{recipe['id']}/log", json={"date": yesterday, "servings": 1}).json()

    # A data update: same dish, corrected to 100 kcal more per serving.
    corrected = {**recipe, "per_serving": {**recipe["per_serving"], "calories": recipe["per_serving"]["calories"] + 100}}
    monkeypatch.setitem(LIBRARY, recipe["id"], corrected)
    relogged = ready.post(f"/api/recipes/{recipe['id']}/log", json={"date": TODAY, "servings": 1}).json()

    assert relogged["calories"] == pytest.approx(logged["calories"] + 100, abs=0.1)
    assert relogged["food"]["id"] != logged["food"]["id"]
    # The two foods can be told apart wherever foods are listed.
    names = [f["name"] for f in ready.get("/api/foods/recent").json()]
    assert names == ["Greek Yogurt Berry Parfait", "Greek Yogurt Berry Parfait (earlier version)"]
    # Yesterday still shows what was eaten as it was counted then.
    assert ready.get("/api/log", params={"date": yesterday}).json()["totals"]["calories"] == logged["calories"]

    # And if the recipe goes back to its first numbers, the plain name goes back with them.
    monkeypatch.undo()
    back = ready.post(f"/api/recipes/{recipe['id']}/log", json={"date": TODAY, "servings": 1}).json()
    assert back["food"]["id"] == logged["food"]["id"]
    by_id = {f["id"]: f["name"] for f in ready.get("/api/foods/recent").json()}
    assert by_id[logged["food"]["id"]] == "Greek Yogurt Berry Parfait"
    assert by_id[relogged["food"]["id"]] == "Greek Yogurt Berry Parfait (earlier version)"


def test_a_new_recipe_food_does_not_rename_a_sibling_whose_id_differs_only_where_it_has_an_underscore(ready, monkeypatch):
    recipe = LIBRARY["greek-yogurt-berry-parfait"]
    # "_" is LIKE's any-one-character: "side_dish" must not match "sideXdish".
    monkeypatch.setitem(LIBRARY, "sideXdish", {**recipe, "id": "sideXdish", "name": "Sibling"})
    monkeypatch.setitem(LIBRARY, "side_dish", {**recipe, "id": "side_dish", "name": "Side dish"})
    assert ready.post("/api/recipes/sideXdish/log", json={"date": TODAY, "servings": 1}).status_code == 201
    assert ready.post("/api/recipes/side_dish/log", json={"date": TODAY, "servings": 1}).status_code == 201
    assert sorted(f["name"] for f in ready.get("/api/foods/recent").json()) == ["Sibling", "Side dish"]


def test_recipe_food_ids_fit_the_column(ready):
    from routers.recipes import nutrition_version

    longest = max(LIBRARY.values(), key=lambda r: len(r["id"]))
    assert len(f"recipe:{10**9}:{longest['id']}:{nutrition_version(longest)}") <= 64


@pytest.mark.parametrize("body", [
    {"date": TODAY, "servings": 0.2}, {"date": TODAY, "servings": 10.5}, {"date": TODAY},
    {"date": "9999-12-31", "servings": 1}, {"servings": 1},
])
def test_servings_and_date_are_checked(ready, body):
    assert ready.post("/api/recipes/greek-yogurt-berry-parfait/log", json=body).status_code == 422


def test_more_than_one_entry_can_hold_is_refused_plainly(ready, session_factory):
    r = ready.post(f"/api/recipes/{HEAVIEST}/log", json={"date": TODAY, "servings": 10})
    assert r.status_code == 422 and "Add it in two smaller parts" in r.json()["detail"]
    with session_factory() as db:
        assert db.query(Food).count() == 0


def test_each_recipe_says_how_many_servings_one_entry_can_hold(ready):
    listed = {r["id"]: r["max_servings"] for r in ready.get("/api/recipes", params={"limit": 100}).json()["results"]}
    most = listed[HEAVIEST]
    # A heavy recipe passes the log's gram limit before the general limit of 10 servings.
    assert most < 10 and most * serving_grams(LIBRARY[HEAVIEST]) <= 5000 < (most + 0.25) * serving_grams(LIBRARY[HEAVIEST])
    assert listed["greek-yogurt-berry-parfait"] == 10

    assert ready.post(f"/api/recipes/{HEAVIEST}/log", json={"date": TODAY, "servings": most}).status_code == 201
    over = ready.post(f"/api/recipes/{HEAVIEST}/log", json={"date": TODAY, "servings": most + 0.25})
    assert over.status_code == 422 and f"up to {most:g} servings" in over.json()["detail"]
    # The rule is grams, not the rounded step: an amount between steps that still fits is accepted.
    just_fits = 5000 / serving_grams(LIBRARY[HEAVIEST])
    if most < just_fits:
        assert ready.post(f"/api/recipes/{HEAVIEST}/log", json={"date": TODAY, "servings": just_fits}).status_code == 201


def test_saved_choices_the_library_no_longer_has_are_dropped_not_fatal(ready, session_factory):
    with session_factory() as db:
        user_id = db.query(RecipeSettings.user_id).scalar() or 1
        db.query(RecipeSettings).delete()
        db.add(RecipeSettings(
            user_id=user_id, diet=["vegan", "paleo"], exclude_ingredients=["unicorn_meat", "tofu_firm"],
            styles=["mexican", "martian"],
        ))
        db.commit()

    saved = ready.get("/api/recipes/preferences").json()["settings"]
    assert saved == {"diet": ["vegan"], "exclude_ingredients": ["tofu_firm"], "styles": ["mexican"]}
    assert suggest(ready)["remaining"]["calories"] > 0  # the stale flag did not reach the recipe core
    assert ready.get("/api/recipes", params={"q": ""}).status_code == 200
    # And saving what the screen shows works, instead of being refused over a choice it never showed.
    assert ready.put("/api/recipes/preferences", json=saved).status_code == 200


# --- one person never sees another's ---

def test_recipe_data_is_private_to_its_owner(ready, other_client, session_factory):
    other_client.put("/api/profile", json=PROFILE)
    top = suggest(ready)["suggestions"][0]["id"]
    rate(ready, top, "down")
    ready.put("/api/recipes/preferences", json={"diet": ["vegan"], "styles": ["thai"], "exclude_ingredients": ["tofu_firm"]})
    mine = ready.post(f"/api/recipes/{HEAVIEST}/log", json={"date": TODAY, "servings": 1}).json()

    assert other_client.get("/api/recipes/preferences").json() == {
        "settings": {"diet": [], "exclude_ingredients": [], "styles": []}, "liked": [], "disliked": [],
    }
    theirs = suggest(other_client)
    assert theirs["styles"] == [] and theirs["suggestions"][0]["id"] == top  # not vegan-only, not thumbed down
    assert theirs["remaining"]["calories"] == other_client.get("/api/profile").json()["targets"]["calories"]["value"]
    assert other_client.get("/api/log", params={"date": TODAY}).json()["entries"] == []
    assert other_client.get("/api/account/export").json()["custom_foods"] == []
    # Nor use or change it: the food behind a logged recipe is the owner's alone.
    assert other_client.post("/api/log", json={"date": TODAY, "food_id": mine["food"]["id"], "grams": 1}).status_code == 404
    assert other_client.delete(f"/api/log/{mine['id']}").status_code == 404

    # Each gets their own food for the same recipe, and their own opinion of it.
    own = other_client.post(f"/api/recipes/{HEAVIEST}/log", json={"date": TODAY, "servings": 2}).json()
    assert own["food"]["id"] != mine["food"]["id"]
    rate(other_client, top, "up")
    assert ready.get(f"/api/recipes/{top}").json()["rating"] == "down"
    with session_factory() as db:
        assert db.query(Food).count() == 2 and db.query(RecipePreference).count() == 2


def test_export_has_recipe_choices_and_delete_removes_them(ready, other_client, session_factory):
    rate(ready, HEAVIEST, "up")
    rate(ready, "greek-yogurt-berry-parfait", "down")
    ready.put("/api/recipes/preferences", json={"diet": ["vegetarian"], "styles": ["indian"]})
    ready.post("/api/recipes/greek-yogurt-berry-parfait/log", json={"date": TODAY, "servings": 1})
    rate(other_client, HEAVIEST, "down")
    other_client.put("/api/recipes/preferences", json={"styles": ["thai"]})

    export = ready.get("/api/account/export").json()
    assert export["recipes"] == {
        "settings": {"diet": ["vegetarian"], "exclude_ingredients": [], "styles": ["indian"]},
        "liked": [HEAVIEST], "disliked": ["greek-yogurt-berry-parfait"],
    }
    assert [f["name"] for f in export["custom_foods"]] == ["Greek Yogurt Berry Parfait"]

    assert ready.delete("/api/account").status_code == 204
    with session_factory() as db:
        assert [(p.recipe_id, p.liked) for p in db.query(RecipePreference)] == [(HEAVIEST, False)]
        assert [s.styles for s in db.query(RecipeSettings)] == [["thai"]]
        assert db.query(Food).count() == 0
