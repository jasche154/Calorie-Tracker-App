"""Pure energy/macro math. No I/O so it is trivial to unit test."""

KCAL_PER_KG_FAT = 7700
DAYS_PER_WEEK = 7

ACTIVITY_MULTIPLIERS = {
    "sedentary": 1.2,
    "light": 1.375,
    "moderate": 1.55,
    "active": 1.725,
    "very_active": 1.9,
}

# kg of bodyweight change per week for each pace, as a fraction of bodyweight
GOAL_PACE_PCT_PER_WEEK = {
    "cut": {"slow": 0.0025, "moderate": 0.005, "aggressive": 0.01},
    "bulk": {"slow": 0.001, "moderate": 0.0025, "aggressive": 0.005},
}

PROTEIN_G_PER_KG = {"cut": 2.2, "maintain": 1.8, "bulk": 1.8}
FAT_PCT_OF_CALORIES = 0.27
FIBER_G_PER_1000_KCAL = 14
WATER_ML_PER_KG = 35
MIN_CALORIES = {"male": 1500, "female": 1200}
# Protein and water needs follow lean mass, so body weight above this BMI does not add to them.
REFERENCE_BMI = 25
ADULT_AGE = 18
MINOR_PACE = "slow"

WHY = {
    "calories": "Total daily energy target. Energy balance is the main driver of weight change: "
    "eat below maintenance to lose, above it to gain.",
    "protein": "Protein preserves muscle during a cut and supports growth during a bulk. "
    "It is also the most filling macro, which makes a deficit easier to stick to. "
    f"Set at {PROTEIN_G_PER_KG['cut']} g per kg on a cut and {PROTEIN_G_PER_KG['maintain']} g otherwise, counting "
    f"body weight only up to BMI {REFERENCE_BMI} for your height, because protein needs follow lean mass.",
    "fat": "Dietary fat supports hormone production (including testosterone and estrogen) and "
    "absorption of vitamins A, D, E and K. Going too low long-term can hurt both. "
    f"Set at {FAT_PCT_OF_CALORIES:.0%} of your calories.",
    "carbs": "Carbs are the body's preferred fuel for hard training. They fill the calories "
    "left after protein and fat are set.",
    "fiber": "Fiber improves fullness, digestion and blood sugar control. "
    "About 14 g per 1000 kcal is the common guideline.",
    "water": "Hydration affects performance, appetite and how your scale weight fluctuates. "
    f"Roughly {WATER_ML_PER_KG} ml per kg (body weight counted up to BMI {REFERENCE_BMI}), more when you sweat.",
    "bmr": "Basal metabolic rate: calories your body burns at complete rest "
    "(Mifflin-St Jeor equation). The floor of your energy needs.",
    "tdee": "Total daily energy expenditure: BMR plus activity. "
    "This is your estimated maintenance calories.",
    "bmi": "Body mass index: weight relative to height. A rough population screen; "
    "it does not distinguish muscle from fat.",
    "weekly_change_kg": "Expected weight change per week at this calorie target, "
    "using ~7700 kcal per kg of body fat.",
}


def calorie_floor(sex: str, tdee: float) -> float:
    """The safety minimum, but never above maintenance: the floor must not turn a cut into a surplus."""
    return min(MIN_CALORIES[sex], tdee)


def bmr_mifflin(sex: str, weight_kg: float, height_cm: float, age: int) -> float:
    base = 10 * weight_kg + 6.25 * height_cm - 5 * age
    return base + 5 if sex == "male" else base - 161


def reference_weight(weight_kg: float, height_cm: float) -> float:
    """Weight used for protein and water: the actual weight, capped at BMI 25 for this height."""
    return min(weight_kg, REFERENCE_BMI * (height_cm / 100) ** 2)


def calculate_targets(
    *,
    sex: str,
    age: int,
    height_cm: float,
    weight_kg: float,
    activity: str,
    goal: str,
    pace: str = "moderate",
) -> dict:
    """Return calorie/macro targets. Each metric is {value, unit, why, guidelines}.

    `guidelines` lists the keys in data/guidelines.json behind the number, so the app can show its sources.
    """
    # Under 18 the body is still growing: never a deficit, and only the gentlest surplus.
    is_minor = age < ADULT_AGE
    asked_for_cut = goal == "cut"
    asked_for_faster_pace = pace != MINOR_PACE
    if is_minor:
        goal = "maintain" if asked_for_cut else goal
        pace = MINOR_PACE

    bmr = bmr_mifflin(sex, weight_kg, height_cm, age)
    tdee = bmr * ACTIVITY_MULTIPLIERS[activity]

    weekly_change_kg = 0.0
    if goal in GOAL_PACE_PCT_PER_WEEK:
        weekly_change_kg = weight_kg * GOAL_PACE_PCT_PER_WEEK[goal][pace]
        if goal == "cut":
            weekly_change_kg = -weekly_change_kg
    daily_adjustment = weekly_change_kg * KCAL_PER_KG_FAT / DAYS_PER_WEEK

    floor = calorie_floor(sex, tdee)
    wanted = tdee + daily_adjustment
    calories = max(wanted, floor)
    # Recompute weekly change in case the safety floor kicked in.
    weekly_change_kg = (calories - tdee) * DAYS_PER_WEEK / KCAL_PER_KG_FAT

    lean_reference_kg = reference_weight(weight_kg, height_cm)
    fat_g = calories * FAT_PCT_OF_CALORIES / 9
    # Macros always add up to the calorie target: protein gives way before carbs could go negative.
    protein_room_g = (calories - fat_g * 9) / 4
    protein_wanted_g = lean_reference_kg * PROTEIN_G_PER_KG[goal]
    protein_g = min(protein_wanted_g, protein_room_g)
    # max(): when protein gives way, float leftovers could otherwise leave carbs at -0.0.
    carbs_g = max((calories - protein_g * 4 - fat_g * 9) / 4, 0.0)
    fiber_g = calories / 1000 * FIBER_G_PER_1000_KCAL
    water_l = lean_reference_kg * WATER_ML_PER_KG / 1000
    bmi = weight_kg / (height_cm / 100) ** 2

    # Say so when a limit, not the user's choice, decided a number.
    # Compared as shown (rounded), so a note can never contradict the numbers next to it.
    notes = {}
    if round(calories) > round(wanted):
        minimum = MIN_CALORIES[sex]
        if round(tdee) < minimum:
            notes["calories"] = (
                f" Your maintenance ({round(tdee)} kcal) is already under the {minimum} kcal "
                "safety minimum, so no deficit is applied."
            )
        else:
            notes["calories"] = (
                f" The pace you picked would mean {round(wanted)} kcal a day. That is under the "
                f"{minimum} kcal safety minimum, so the target stays at {minimum} kcal."
            )
        notes["weekly_change_kg"] = " Slower than the pace you picked because of the calorie safety minimum."
    if lean_reference_kg < weight_kg:
        notes["protein"] = f" For you that is {round(lean_reference_kg)} kg."
    if protein_wanted_g > protein_room_g:
        notes["protein"] = notes.get("protein", "") + " Lowered here so protein and fat fit inside your calorie target."
        notes["carbs"] = " Protein and fat already use up this calorie target, so carbs are 0."
    if is_minor:
        rough = " This is an adult formula, so treat it as a rough estimate while you are still growing."
        notes["bmr"] = rough
        notes["tdee"] = rough
        if asked_for_cut:
            notes["calories"] = (
                " The app does not set weight-loss targets under 18, so this is your maintenance estimate. "
                "If you are worried about your weight, talk to a parent or a doctor."
            )
        elif goal == "bulk" and asked_for_faster_pace:
            notes["calories"] = notes.get("calories", "") + " Under 18 the app always uses the gentlest pace."

    # After the under-18 rules, so the sources shown are for the goal and pace actually used.
    has_pace = goal in GOAL_PACE_PCT_PER_WEEK
    pace_keys = [f"{goal}_pace_{pace}", "kcal_per_kg_fat"] if has_pace else []
    guideline_keys = {
        "calories": [
            *pace_keys,
            *([f"min_calories_{sex}"] if goal == "cut" else []),
            *(["min_age_for_calorie_deficit_years"] if is_minor else []),
        ],
        "protein": [f"protein_g_per_kg_{goal}"],
        "fat": ["fat_pct_of_calories"],
        "fiber": ["fiber_g_per_1000_kcal"],
        "water": ["water_ml_per_kg"],
        "weekly_change_kg": pace_keys,
    }

    def metric(key: str, value: float, unit: str, digits: int = 0) -> dict:
        return {
            "value": round(value, digits),
            "unit": unit,
            "why": WHY[key] + notes.get(key, ""),
            "guidelines": guideline_keys.get(key, []),
        }

    return {
        "calories": metric("calories", calories, "kcal"),
        "protein": metric("protein", protein_g, "g"),
        "fat": metric("fat", fat_g, "g"),
        "carbs": metric("carbs", carbs_g, "g"),
        "fiber": metric("fiber", fiber_g, "g"),
        "water": metric("water", water_l, "L", 1),
        "bmr": metric("bmr", bmr, "kcal"),
        "tdee": metric("tdee", tdee, "kcal"),
        "bmi": metric("bmi", bmi, "", 1),
        "weekly_change_kg": metric("weekly_change_kg", weekly_change_kg, "kg/wk", 2),
    }


def scale_nutrients(per_100g: dict, grams: float) -> dict:
    """Scale per-100 g nutrient values to the amount eaten."""
    factor = grams / 100
    return {k: round((v or 0) * factor, 1) for k, v in per_100g.items()}
