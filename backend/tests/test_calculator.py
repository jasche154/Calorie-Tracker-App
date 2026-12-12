import pytest

from calculator import bmr_mifflin, calculate_targets, scale_nutrients

BASE = {"sex": "male", "age": 30, "height_cm": 180, "weight_kg": 80, "activity": "moderate"}


def test_bmr_mifflin_male_and_female():
    # 10*80 + 6.25*180 - 5*30 = 1775
    assert bmr_mifflin("male", 80, 180, 30) == 1780
    assert bmr_mifflin("female", 80, 180, 30) == 1614


def test_maintain_calories_equal_tdee():
    t = calculate_targets(**BASE, goal="maintain")
    assert t["tdee"]["value"] == round(1780 * 1.55)
    assert t["calories"]["value"] == t["tdee"]["value"]
    assert t["weekly_change_kg"]["value"] == 0


def test_cut_is_a_deficit_and_bulk_is_a_surplus():
    maintain = calculate_targets(**BASE, goal="maintain")["calories"]["value"]
    cut = calculate_targets(**BASE, goal="cut", pace="moderate")
    bulk = calculate_targets(**BASE, goal="bulk", pace="moderate")
    # 0.5% of 80 kg = 0.4 kg/wk -> 0.4*7700/7 = 440 kcal/day deficit
    assert cut["calories"]["value"] == pytest.approx(maintain - 440, abs=1)
    assert cut["weekly_change_kg"]["value"] == pytest.approx(-0.4, abs=0.01)
    assert bulk["calories"]["value"] > maintain
    assert bulk["weekly_change_kg"]["value"] > 0


def test_protein_higher_on_cut():
    cut = calculate_targets(**BASE, goal="cut")
    bulk = calculate_targets(**BASE, goal="bulk")
    assert cut["protein"]["value"] == 176  # 2.2 g/kg
    assert bulk["protein"]["value"] == 144  # 1.8 g/kg


SMALL = {"sex": "female", "age": 60, "height_cm": 150, "weight_kg": 45, "goal": "cut", "pace": "aggressive"}


def test_calorie_floor_applies_and_weekly_change_reflects_it():
    t = calculate_targets(**SMALL, activity="light")  # TDEE ~1274
    assert t["calories"]["value"] == 1200
    assert t["weekly_change_kg"]["value"] == pytest.approx(-0.07, abs=0.01)


def test_floor_never_turns_a_cut_into_a_surplus():
    t = calculate_targets(**SMALL, activity="sedentary")  # TDEE ~1112, below the floor
    assert t["calories"]["value"] <= t["tdee"]["value"]
    assert t["weekly_change_kg"]["value"] <= 0


def test_why_says_when_the_safety_minimum_decided_the_target():
    limited = calculate_targets(**SMALL, activity="light")
    assert "under the 1200 kcal safety minimum, so the target stays at 1200 kcal" in limited["calories"]["why"]
    assert "Slower than the pace you picked" in limited["weekly_change_kg"]["why"]

    no_deficit = calculate_targets(**SMALL, activity="sedentary")
    assert "no deficit is applied" in no_deficit["calories"]["why"]

    normal = calculate_targets(**BASE, goal="cut")
    assert "safety minimum" not in normal["calories"]["why"]
    assert "safety minimum" not in normal["weekly_change_kg"]["why"]


def test_no_floor_note_when_the_rounded_numbers_already_match(monkeypatch):
    import calculator
    # TDEE 2759, slow cut = 0.2 kg/wk = 220 kcal/day, so the pace wants 2539.0 kcal.
    # A minimum 0.3 kcal above that raises the target, but both still display as 2539.
    monkeypatch.setitem(calculator.MIN_CALORIES, "male", 1780 * 1.55 - 220 + 0.3)
    t = calculate_targets(**BASE, goal="cut", pace="slow")
    assert t["calories"]["value"] == 2539
    assert "safety minimum" not in t["calories"]["why"]
    assert "safety minimum" not in t["weekly_change_kg"]["why"]


HEAVY = {"sex": "female", "age": 40, "height_cm": 165, "weight_kg": 150, "activity": "sedentary", "goal": "cut", "pace": "aggressive"}


def macro_kcal(targets):
    return targets["protein"]["value"] * 4 + targets["carbs"]["value"] * 4 + targets["fat"]["value"] * 9


def test_protein_and_water_count_weight_only_up_to_bmi_25():
    t = calculate_targets(**HEAVY)
    reference_kg = 25 * 1.65 ** 2  # 68 kg, not 150
    assert t["protein"]["value"] == round(reference_kg * 2.2)
    assert t["water"]["value"] == round(reference_kg * 35 / 1000, 1)
    assert "For you that is 68 kg" in t["protein"]["why"]
    # Used to be 330 g of protein against a 1200 kcal target, 444 kcal over.
    assert macro_kcal(t) == pytest.approx(t["calories"]["value"], abs=10)
    # At or under BMI 25 nothing changes.
    assert "For you that is" not in calculate_targets(**BASE, goal="cut")["protein"]["why"]


def test_protein_gives_way_so_macros_never_exceed_calories():
    # Very tall, very old, sedentary: a large reference weight against a small calorie target.
    t = calculate_targets(sex="female", age=100, height_cm=250, weight_kg=160, activity="sedentary", goal="cut", pace="aggressive")
    assert t["carbs"]["value"] == 0
    assert "carbs are 0" in t["carbs"]["why"]
    assert "Lowered here" in t["protein"]["why"]
    assert macro_kcal(t) == pytest.approx(t["calories"]["value"], abs=10)
    assert "carbs are 0" not in calculate_targets(**BASE, goal="cut")["carbs"]["why"]


def test_carbs_are_never_negative_zero():
    t = calculate_targets(sex="female", age=100, height_cm=241, weight_kg=200, activity="sedentary", goal="cut", pace="aggressive")
    assert str(t["carbs"]["value"]) == "0.0"


TEEN = {"sex": "male", "age": 16, "height_cm": 170, "weight_kg": 60, "activity": "moderate"}


@pytest.mark.parametrize("age", [13, 16, 17])
def test_under_18_never_gets_a_deficit(age):
    for pace in ("slow", "moderate", "aggressive"):
        t = calculate_targets(**{**TEEN, "age": age}, goal="cut", pace=pace)
        assert t["calories"]["value"] == t["tdee"]["value"]
        assert t["weekly_change_kg"]["value"] == 0
        assert "does not set weight-loss targets under 18" in t["calories"]["why"]
        assert t["protein"]["value"] == round(60 * 1.8)  # maintenance protein, not the cut value


def test_under_18_bulk_always_uses_the_slow_pace():
    slow = calculate_targets(**TEEN, goal="bulk", pace="slow")
    aggressive = calculate_targets(**TEEN, goal="bulk", pace="aggressive")
    assert aggressive["calories"]["value"] == slow["calories"]["value"]
    assert "gentlest pace" in aggressive["calories"]["why"]
    assert "gentlest pace" not in slow["calories"]["why"]  # nothing was changed, so nothing to announce
    assert "rough estimate while you are still growing" in aggressive["tdee"]["why"]


def test_adults_are_not_affected_by_the_under_18_rules():
    adult = calculate_targets(**{**TEEN, "age": 18}, goal="cut", pace="aggressive")
    assert adult["calories"]["value"] < adult["tdee"]["value"]
    assert "under 18" not in adult["calories"]["why"].lower()
    assert "still growing" not in adult["tdee"]["why"]


def test_macros_add_up_to_calories():
    t = calculate_targets(**BASE, goal="bulk")
    kcal = t["protein"]["value"] * 4 + t["carbs"]["value"] * 4 + t["fat"]["value"] * 9
    assert kcal == pytest.approx(t["calories"]["value"], abs=10)


def test_every_metric_has_a_why_explanation():
    t = calculate_targets(**BASE, goal="cut")
    assert all(m["why"] for m in t.values())


def test_scale_nutrients_handles_missing_values():
    assert scale_nutrients({"calories": 200, "fat": None}, 150) == {"calories": 300, "fat": 0}


def test_utcnow_is_naive_utc():
    from datetime import datetime, timedelta, timezone

    from models import utcnow

    assert utcnow().tzinfo is None
    assert abs(utcnow() - datetime.now(timezone.utc).replace(tzinfo=None)) < timedelta(seconds=5)
