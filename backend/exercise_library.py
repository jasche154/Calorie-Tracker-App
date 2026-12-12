"""Read access to the exercise library in data/exercises.json (built by scripts/build_exercises.py)."""

import json
from collections.abc import Collection, Mapping
from functools import lru_cache
from pathlib import Path
from types import MappingProxyType

DATA_PATH = Path(__file__).parent / "data" / "exercises.json"

# "bodyweight" means no equipment at all and is always available; "pullup_bar" is anything to hang from.
EQUIPMENT_CLASSES = (
    "bodyweight", "pullup_bar", "dumbbell", "barbell", "machine", "cable", "kettlebell", "band", "other",
)
LEVEL_RANK = {"beginner": 0, "intermediate": 1, "expert": 2}


@lru_cache(maxsize=1)
def load_exercises() -> Mapping[str, dict]:
    """The exercise library keyed by id, in preference order. Treat the entries as read-only."""
    with DATA_PATH.open(encoding="utf-8") as file:
        return MappingProxyType({exercise["id"]: exercise for exercise in json.load(file)["exercises"]})


def get_exercise(exercise_id: str) -> dict:
    try:
        return load_exercises()[exercise_id]
    except KeyError:
        raise ValueError(f"unknown exercise id: {exercise_id!r}") from None


def check_equipment(equipment: Collection[str]) -> None:
    """Reject misspelt equipment classes, which would otherwise just look like "nothing fits"."""
    unknown = sorted(set(equipment) - set(EQUIPMENT_CLASSES))
    if unknown:
        raise ValueError(f"unknown equipment {unknown}; use {EQUIPMENT_CLASSES}")
