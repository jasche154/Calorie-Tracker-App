# Backend data

## Recipe library (`ingredients.json`, `recipes.json`)

Read by `backend/recipes.py`. Macros are never stored on a recipe; they are computed from ingredient
weights every time the library is loaded.

### `ingredients.json`

Nutrient values per 100 g (as purchased / raw unless the name says cooked, canned or dry) for the
ingredients the recipes use.

- **Source:** U.S. Department of Agriculture, FoodData Central, SR Legacy release (April 2018).
  Each entry keeps its `fdc_id` and the original `usda_description`, so any number can be checked at
  `https://fdc.nal.usda.gov/food-details/<fdc_id>/nutrients`.
- **Licence:** USDA FoodData Central data is in the public domain and published under
  [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/). No permission is needed; USDA asks
  that it be cited.
- **Suggested citation:** U.S. Department of Agriculture, Agricultural Research Service.
  FoodData Central, 2019. fdc.nal.usda.gov.
- **Do not edit the numbers by hand.** The file is generated:
  1. Download "SR Legacy" (JSON) from <https://fdc.nal.usda.gov/download-datasets> and unzip it.
  2. Add or change entries in `ingredient_selection.json` (`id`, display `name`, `fdc_id`, `contains`).
  3. From `backend/`: `python scripts/build_ingredients.py path/to/FoodData_Central_sr_legacy_food_json_2018-04.json`
- Fields copied from USDA: `calories` (Energy, kcal), `protein`, `carbs` (carbohydrate by difference,
  which includes fibre), `fat` (total lipid) and `fiber`. Where USDA has no fibre value the file stores 0.
- `contains` is our own tagging, used to check recipe diet flags: `meat`, `fish` (includes shellfish
  and fish-based sauces), `dairy`, `egg`, `gluten`, `honey`. It errs on the side of caution: oats and
  soba are tagged `gluten`, naan is tagged `dairy` and `egg`. It is a guide for filtering, not an
  allergen guarantee; packaged products vary by brand.

### `recipes.json`

Our own curated recipes. Ingredient lists are facts; every method step and tip is written in our own
words and there are no photos. Nothing is copied from a recipe site, API or dataset.

Each recipe: `id` (slug), `name`, `meal_types`, `styles`, `diet` flags, `servings`, `minutes`,
`ingredients` (`ingredient_id`, `grams` for the whole recipe, optional `note`), `steps`, optional `tips`.
Diet flags must agree with the `contains` tags of the ingredients; `tests/test_recipes.py` enforces
this along with ingredient references, calorie/macro consistency and variety counts.
