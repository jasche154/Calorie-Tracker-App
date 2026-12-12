"""The numbers this app gives people, each with its reasoning, hard safety bounds and sources.

`data/guidelines.json` is hand-curated. `propose_update()` is the single gate any future automatic
update must pass: a value outside `[safe_min, safe_max]` is refused, whatever the evidence says, and
so is one that would put an ordered group (slow < moderate < aggressive) out of order.

Guideline record: key, topic, value, unit, safe_min, safe_max, summary, applies_to
("adults" | "minors" | "all"), evidence ("cited" | "convention"), constant, sources
[{pmid, title, year, tier}].

`constant` names where the number lives in code, or is None when no code holds it. It is a dotted
path: "FAT_PCT_OF_CALORIES" and "MIN_CALORIES.male" are in calculator.py, a lowercase first part
names another module ("workouts.REST_SECONDS_COMPOUND"), and a number picks an item of a tuple
("workouts.COMPOUND_REPS.beginner.1"). Where the code holds a (low, high) pair, as in
"workouts.WEEKLY_SETS_RANGE.beginner", the value must lie inside it. tests/test_guidelines.py
fails when the file and the code disagree.
"""

import copy
import itertools
import json
import math
import operator
from collections.abc import Iterable
from pathlib import Path

GUIDELINES_PATH = Path(__file__).parent / "data" / "guidelines.json"
VERIFIED_SOURCES_PATH = GUIDELINES_PATH.with_name("guideline_sources_verified.json")

APPLIES_TO = ("adults", "minors", "all")
EVIDENCE_KINDS = ("cited", "convention")
# Wider than evidence.TIERS: position stands and narrative reviews are fine as hand-picked sources,
# but evidence.screen() would not let them in automatically.
SOURCE_TIERS = ("guideline", "position_stand", "meta_analysis", "systematic_review", "review")
_PUBLICATION_TYPES_BY_TIER = {
    "guideline": {"Practice Guideline", "Guideline"},
    "position_stand": {"Consensus Statement"},
    "meta_analysis": {"Meta-Analysis", "Network Meta-Analysis"},
    "systematic_review": {"Systematic Review"},
    "review": {"Review"},
}
# Guidelines whose values must stay strictly increasing in this order. The safe ranges of
# neighbours overlap, so each value passing its own range does not keep the group in order.
ORDERED_GROUPS = (
    ("cut_pace_slow", "cut_pace_moderate", "cut_pace_aggressive"),
    ("bulk_pace_slow", "bulk_pace_moderate", "bulk_pace_aggressive"),
    (
        "weekly_hard_sets_per_muscle_beginner",
        "weekly_hard_sets_per_muscle_intermediate",
        "weekly_hard_sets_per_muscle_advanced",
    ),
)
# Pairs that may be equal but never the other way round: (never above, this one).
NOT_ABOVE_GROUPS = (("rest_seconds_isolation", "rest_seconds_compound"),)
_POSITION_TITLE_WORD = "position"  # NLM has no "position stand" type, so the title has to say it


def source_tier_matches(tier: str, title: str, publication_types: list[str]) -> bool:
    """True when what NCBI says about a paper supports the tier we recorded for it."""
    if tier not in SOURCE_TIERS:
        return False
    if _PUBLICATION_TYPES_BY_TIER[tier] & set(publication_types):
        return True
    return tier == "position_stand" and _POSITION_TITLE_WORD in title.lower()


def load_guidelines() -> list[dict]:
    """All guideline records, freshly read, so callers cannot change each other's copy."""
    return json.loads(GUIDELINES_PATH.read_text(encoding="utf-8"))


def load_verified_sources() -> dict[str, dict]:
    """What NCBI returned for every cited PMID (journal, DOI, link), keyed by PMID."""
    return json.loads(VERIFIED_SOURCES_PATH.read_text(encoding="utf-8"))["papers"]


def get(key: str) -> dict:
    """One guideline by key. Raises KeyError for an unknown key."""
    for guideline in load_guidelines():
        if guideline["key"] == key:
            return guideline
    raise KeyError(key)


def _check_order(guideline: dict, new_value: float, others: Iterable[dict]) -> None:
    current = {g["key"]: g["value"] for g in others}
    for groups, is_out_of_order, sign in ((ORDERED_GROUPS, operator.ge, "<"), (NOT_ABOVE_GROUPS, operator.gt, "<=")):
        group = next((g for g in groups if guideline["key"] in g), None)
        if group is None:
            continue
        values = {**{key: current[key] for key in group if key in current}, guideline["key"]: new_value}
        in_order = [values[key] for key in group if key in values]
        if any(is_out_of_order(lower, higher) for lower, higher in itertools.pairwise(in_order)):
            raise ValueError(
                f"{guideline['key']}: {new_value} would break the order {f' {sign} '.join(group)} "
                f"(the values would be {in_order})"
            )


def _is_finite_number(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:  # an int too large to be a float, such as 10**400
        return False


def propose_update(guideline: dict, new_value: float, *, others: Iterable[dict] | None = None) -> dict:
    """Return a NEW guideline with `value` changed and the old one kept as `previous_value`.

    Raises ValueError when `new_value` is not a finite number inside [safe_min, safe_max], or when
    it would put the guideline's ordered group (see ORDERED_GROUPS) out of order. `others` is the
    current state of every guideline; left out, the records in guidelines.json are used.
    The guideline passed in is never modified.
    """
    if not _is_finite_number(new_value):
        raise ValueError(f"{guideline['key']}: new value must be a finite number, got {new_value!r}")
    if not guideline["safe_min"] <= new_value <= guideline["safe_max"]:
        raise ValueError(
            f"{guideline['key']}: {new_value} is outside the safe range "
            f"{guideline['safe_min']} to {guideline['safe_max']} {guideline['unit']}"
        )
    _check_order(guideline, new_value, load_guidelines() if others is None else others)
    return {**copy.deepcopy(guideline), "value": new_value, "previous_value": guideline["value"]}
