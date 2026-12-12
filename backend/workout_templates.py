"""Which movement patterns go on which training day, and what stands in when equipment is missing.

Structure only; every number (sets, reps, volume caps) lives in workouts.py.
"""

# Patterns to try, in order, when the user's equipment has nothing for a slot's own pattern. A pattern
# that is not listed has no sensible stand-in, so its slot is left out.
FALLBACK_PATTERNS = {
    "squat": ("lunge",), "lunge": ("squat",), "hinge": ("glutes_isolation", "hamstrings_isolation"),
    "push_horizontal": ("push_vertical",), "push_vertical": ("push_horizontal",),
    "pull_horizontal": ("pull_vertical",), "pull_vertical": ("pull_horizontal",),
    "biceps": ("pull_vertical", "pull_horizontal"), "triceps": ("push_horizontal",),
    "chest_isolation": ("push_horizontal",),
    "quads_isolation": ("squat", "lunge"), "hamstrings_isolation": ("hinge", "glutes_isolation"),
    "glutes_isolation": ("hinge", "lunge"),
}

# Day templates, most important slot first; a day uses the first EXERCISES_PER_DAY of them.
_FULL_A = ("squat", "push_horizontal", "pull_horizontal", "core", "hamstrings_isolation", "shoulders_isolation",
           "biceps")
_FULL_B = ("hinge", "push_vertical", "pull_vertical", "lunge", "core", "triceps", "calves")
_FULL_C = ("lunge", "push_horizontal", "pull_horizontal", "hinge", "core", "biceps", "triceps")
_UPPER_A = ("push_horizontal", "pull_horizontal", "push_vertical", "pull_vertical", "biceps", "triceps",
            "shoulders_isolation")
_UPPER_B = ("push_vertical", "pull_vertical", "push_horizontal", "pull_horizontal", "triceps", "biceps",
            "chest_isolation")
_LOWER_A = ("squat", "hinge", "lunge", "core", "hamstrings_isolation", "calves", "quads_isolation")
_LOWER_B = ("hinge", "squat", "lunge", "core", "glutes_isolation", "calves", "hamstrings_isolation")
_PUSH = ("push_horizontal", "push_vertical", "push_horizontal", "triceps", "shoulders_isolation",
         "chest_isolation", "core")
_PULL = ("pull_vertical", "pull_horizontal", "pull_horizontal", "biceps", "core", "shoulders_isolation", "biceps")
_LEGS = ("squat", "hinge", "lunge", "core", "calves", "hamstrings_isolation", "quads_isolation")
# Every split trains each muscle about twice a week: full body at 2-3 days, upper/lower at 4, and
# push/pull/legs at 6. Five days is push/pull/legs plus an upper and a lower day, so legs are not left at once.
SPLITS = {
    2: (("Full Body A", _FULL_A), ("Full Body B", _FULL_B)),
    3: (("Full Body A", _FULL_A), ("Full Body B", _FULL_B), ("Full Body C", _FULL_C)),
    4: (("Upper A", _UPPER_A), ("Lower A", _LOWER_A), ("Upper B", _UPPER_B), ("Lower B", _LOWER_B)),
    5: (("Push", _PUSH), ("Pull", _PULL), ("Legs", _LEGS), ("Upper", _UPPER_B), ("Lower", _LOWER_B)),
    6: (("Push A", _PUSH), ("Pull A", _PULL), ("Legs A", _LEGS),
        ("Push B", _PUSH), ("Pull B", _PULL), ("Legs B", _LEGS)),
}
