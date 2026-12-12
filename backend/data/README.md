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

### How the app uses it (`routers/recipes.py`)

- `GET /api/recipes/suggestions` takes the day's targets minus what is logged and asks `recipes.suggest`
  for servings that fit, using the person's saved diet flags, left-out ingredients, favourite styles
  and thumbs. Recipes are never copied into the database; only those choices are
  (`recipe_preferences`, `recipe_settings`).
- "I ate this" (`POST /api/recipes/{id}/log`) logs a custom food owned by the person, one per recipe
  version and reused on every log (`external_id` `recipe:<user id>:<recipe id>:<version>`, where the
  version is a short hash of the serving weight and per-serving nutrition). Its per-100 g values are
  the per-serving macros divided by the serving weight (ingredient grams / servings, to the gram), and
  the entry stores servings x that weight, so day totals equal the macros on the card. The log,
  recent foods, export and account deletion therefore need no recipe-specific code. A recipe food is
  never rewritten: when a recipe's nutrition changes it gets a new food, and what was logged before
  keeps the numbers it was logged with.
- The interface credits USDA FoodData Central under the recipes (`frontend/src/components/Recipes.jsx`).

## Evidence library (`guidelines.json`, `guideline_sources_verified.json`)

### What this is

The evidence library keeps the numbers the app gives people (protein per kg, calorie floors, weekly sets and so on) next to the research they rest on, and finds new high-level research on the same topics.

- `guidelines.json`: one record per number, with the value the code uses, hard safety bounds (`safe_min`, `safe_max`), a short plain-language summary and its sources. It is hand-curated. Each record's `constant` names where its number lives in code (`calculator.py` or `workouts.py`; the notation is described at the top of `../guidelines.py`), and a test fails if the file and the code disagree.
- `guideline_sources_verified.json`: what NCBI returned for every cited PMID (title, journal, year, publication types, DOI, link) on the date in `verified_on`. A test fails if a cited title, year or tier does not match this file.
- `../evidence.py`: searches PubMed for new guidelines, meta-analyses and systematic reviews per topic, and screens them by rule.
- `../guidelines.py`: loads the records. `propose_update()` is the only gate for changing a value. It refuses anything outside the safe bounds and anything that would put an ordered group out of order (slow < moderate < aggressive pace, beginner < intermediate < advanced sets, isolation rest never longer than compound rest).
- `../evidence_store.py`: stores screened papers in the database (`papers`, `paper_topics`) and records every refresh (`refresh_runs`).
- `../guideline_audit.py`: `apply_guideline_update()`, the one function that passes a change through the gate and writes the audit trail (`guideline_changes`), and `current_guidelines()`, the values in force. Nothing calls the first yet. It refuses every number that code still holds as its own constant, and needs sources that are accepted papers on the guideline's own topic. When `guidelines.json` is edited by hand, the file wins over older audited changes.
- `../evidence_scheduler.py`: runs the refresh about once a week in the background (see `../README.md`).

### What this is not

- **Not fact-checking.** `evidence.screen()` looks at a paper's type and status only: is it a guideline, meta-analysis or systematic review, in a journal, about humans, not a preprint, not retracted or under an expression of concern. It does not read or judge findings. An accepted paper can still be wrong, weak or off-topic.
- **Not automatic advice.** Nothing here changes a guideline value on its own. New papers are candidates for a person (or a later, separately reviewed step) to look at.
- **Not a copy of PubMed.** Only metadata and links are stored (PMID, title, journal, year, publication types, DOI, URL). Abstract text is never stored or returned, because abstracts can be publisher copyright.
- **Not medical advice.** The summaries are general guidance for healthy adults unless a record says otherwise. Records with `"evidence": "convention"` are rules of thumb with no cited source.

Known limits: animal studies are spotted from title words only; the search is limited to English-language records; NLM can add a publication type some days after a record appears, so the weekly refresh searches at least the last 30 days and recognises stored papers by PMID; one topic search reads at most 1000 matches; the sources cited in `guidelines.json` are only re-checked for retraction when `verify_guideline_sources.py` is run by hand; records with `"constant": null` (training frequency, the load step, and the two youth training rules) are not read by any code as a named constant.

### Credit

Citation data comes from PubMed through the NCBI E-utilities, courtesy of the U.S. National Library of Medicine. NLM does not endorse this app or the guidance in it. See the [NCBI usage policies](https://www.ncbi.nlm.nih.gov/home/about/policies/).

Requests are limited to 3 per second (10 with a key) and identify themselves with `tool` and `email` parameters. Set these environment variables for real use:

| Variable | Purpose | Default |
| --- | --- | --- |
| `NCBI_TOOL` | name of this app, as NCBI asks | `calorie-tracker-evidence` |
| `NCBI_EMAIL` | contact address NCBI can use before blocking a misbehaving client | `noreply@example.com` |
| `NCBI_API_KEY` | optional, raises the limit to 10 requests per second | not set |

### Re-running the scripts

All need network access and are run from `backend/` with the project venv.

```bash
# Re-check every cited PMID against NCBI and rewrite guideline_sources_verified.json.
# Exits 1 and prints MISMATCH lines if a source is unknown, retracted, or its title, year or tier changed.
venv/Scripts/python scripts/verify_guideline_sources.py

# Dry run of the weekly refresh: search every topic and print what screening would accept. Stores nothing.
venv/Scripts/python scripts/preview_new_papers.py 30   # 30 = days to look back, default 7

# The real refresh, which the app also runs by itself about once a week: stores new papers, re-checks stored ones.
venv/Scripts/python scripts/refresh_evidence.py --force   # without --force it runs only when one is due
```

Run the first script after editing the sources in `guidelines.json`, then commit both JSON files together.
