"""Build backend/data/exercises.json from free-exercise-db (https://github.com/yuhonas/free-exercise-db, Unlicense).

Run from backend/:  python scripts/build_exercises.py [path/to/upstream/exercises.json]
Without a path the pinned upstream file is downloaded. The selection, its order and the
hand-written cues all live in this file, so the JSON is never edited by hand.
"""

import json
import os
import re
import sys
import urllib.request
from pathlib import Path

# Pinned to a commit so a rebuild gives the same library even if upstream changes.
UPSTREAM_COMMIT = "1932bd844ae839ec2d9bcdc95be43f49636ee0d4"
UPSTREAM_URL = f"https://raw.githubusercontent.com/yuhonas/free-exercise-db/{UPSTREAM_COMMIT}/dist/exercises.json"
IMAGE_BASE_URL = f"https://raw.githubusercontent.com/yuhonas/free-exercise-db/{UPSTREAM_COMMIT}/exercises/"
OUTPUT_PATH = Path(__file__).resolve().parent.parent / "data" / "exercises.json"

MIN_CUES, MAX_CUES = 2, 3
MAX_CUE_WORDS = 11  # "each under 12 words"
MIN_CUE_WORDS = 4  # shorter instruction sentences ("Repeat.") are not form cues

# Multi-joint patterns. This decides the published "is_compound", which the planner reads for sets, reps
# and rest, so the two cannot disagree. Upstream's per-exercise "mechanic" is not used: it is inconsistent.
COMPOUND_PATTERNS = {
    "squat", "hinge", "lunge", "push_horizontal", "push_vertical", "pull_horizontal", "pull_vertical", "carry",
}

EQUIPMENT_MAP = {
    "body only": "bodyweight", None: "bodyweight", "dumbbell": "dumbbell", "barbell": "barbell",
    "e-z curl bar": "barbell", "machine": "machine", "cable": "cable", "kettlebells": "kettlebell",
    "bands": "band", "other": "other", "medicine ball": "other", "exercise ball": "other", "foam roll": "other",
}
# Upstream's class is wrong or too vague for these; the class below is what the trainee actually needs.
EQUIPMENT_OVERRIDES = {
    "Farmers_Walk": "dumbbell",  # upstream notes heavy dumbbells work when there are no farmer handles
    "Seated_Band_Hamstring_Curl": "band",
    # Upstream calls these "body only", but nobody can do them without something to hang from.
    "Pullups": "pullup_bar", "Chin-Up": "pullup_bar", "V-Bar_Pullup": "pullup_bar",
    "Wide-Grip_Rear_Pull-Up": "pullup_bar", "Inverted_Row": "pullup_bar", "Hanging_Leg_Raise": "pullup_bar",
    # Parallel bars are a gym dip station, so they go with the machines.
    "Dips_-_Chest_Version": "machine", "Dips_-_Triceps_Version": "machine",
    "Body_Tricep_Press": "barbell",  # leans on a bar set in a rack
    "Decline_Crunch": "other",  # needs a decline bench
}

# Pattern -> upstream ids, most standard first. The order is the planner's preference order.
SELECTION = {
    "squat": [
        "Barbell_Squat", "Leg_Press", "Goblet_Squat", "Dumbbell_Squat", "Bodyweight_Squat", "Hack_Squat",
        "Smith_Machine_Squat", "Front_Barbell_Squat", "Box_Squat", "Plie_Dumbbell_Squat",
        "Front_Squats_With_Two_Kettlebells", "Squats_-_With_Bands", "Freehand_Jump_Squat", "Barbell_Full_Squat",
    ],
    "hinge": [
        "Romanian_Deadlift", "Barbell_Deadlift", "Stiff-Legged_Dumbbell_Deadlift", "Trap_Bar_Deadlift",
        "Sumo_Deadlift", "Good_Morning", "Pull_Through", "Hyperextensions_Back_Extensions",
        "Kettlebell_One-Legged_Deadlift", "Rack_Pulls",
        "Smith_Machine_Stiff-Legged_Deadlift", "Band_Good_Morning", "Reverse_Hyperextension",
    ],
    "lunge": [
        "Dumbbell_Lunges", "Barbell_Lunge", "Bodyweight_Walking_Lunge", "Split_Squat_with_Dumbbells",
        "Dumbbell_Rear_Lunge", "Dumbbell_Step_Ups", "Barbell_Walking_Lunge", "Step-up_with_Knee_Raise",
        "Smith_Single-Leg_Split_Squat", "Barbell_Step_Ups", "Lunge_Pass_Through", "Suspended_Split_Squat",
        "Split_Jump",
    ],
    "push_horizontal": [
        "Barbell_Bench_Press_-_Medium_Grip", "Dumbbell_Bench_Press", "Incline_Dumbbell_Press",
        "Barbell_Incline_Bench_Press_-_Medium_Grip", "Pushups", "Machine_Bench_Press", "Leverage_Chest_Press",
        "Smith_Machine_Bench_Press", "Cable_Chest_Press", "Incline_Push-Up", "Dips_-_Chest_Version",
        "Decline_Barbell_Bench_Press", "Decline_Dumbbell_Bench_Press", "Leverage_Incline_Chest_Press",
        "Push-Ups_With_Feet_Elevated", "Push-Up_Wide", "Bench_Press_-_With_Bands", "One-Arm_Kettlebell_Floor_Press",
    ],
    "push_vertical": [
        "Standing_Military_Press", "Dumbbell_Shoulder_Press", "Seated_Dumbbell_Press",
        "Machine_Shoulder_Military_Press", "Seated_Barbell_Military_Press", "Arnold_Dumbbell_Press",
        "Leverage_Shoulder_Press", "Smith_Machine_Overhead_Shoulder_Press", "Cable_Shoulder_Press",
        "Two-Arm_Kettlebell_Military_Press", "Shoulder_Press_-_With_Bands", "Handstand_Push-Ups",
    ],
    "pull_horizontal": [
        "Bent_Over_Barbell_Row", "One-Arm_Dumbbell_Row", "Seated_Cable_Rows", "Bent_Over_Two-Dumbbell_Row",
        "T-Bar_Row_with_Handle", "Leverage_Iso_Row", "Inverted_Row", "Dumbbell_Incline_Row", "Lying_T-Bar_Row",
        "Reverse_Grip_Bent-Over_Rows", "Leverage_High_Row", "Smith_Machine_Bent_Over_Row", "One-Arm_Kettlebell_Row",
        "Two-Arm_Kettlebell_Row", "Suspended_Row",
    ],
    "pull_vertical": [
        "Wide-Grip_Lat_Pulldown", "Pullups", "Chin-Up", "Close-Grip_Front_Lat_Pulldown", "Underhand_Cable_Pulldowns",
        "V-Bar_Pulldown", "V-Bar_Pullup", "Wide-Grip_Rear_Pull-Up", "Straight-Arm_Pulldown",
        "One_Arm_Lat_Pulldown",
    ],
    "core": [
        "Crunches", "Plank", "Reverse_Crunch", "Cable_Crunch", "Hanging_Leg_Raise", "Russian_Twist", "Dead_Bug",
        "Air_Bike", "Sit-Up", "Flat_Bench_Lying_Leg_Raise", "Ab_Crunch_Machine", "Ab_Roller", "Pallof_Press",
        "Standing_Cable_Wood_Chop", "Decline_Crunch", "Mountain_Climbers", "Knee_Hip_Raise_On_Parallel_Bars",
        "Dumbbell_Side_Bend", "Cross-Body_Crunch", "Barbell_Ab_Rollout", "Kettlebell_Windmill", "Exercise_Ball_Crunch",
        "Superman",
    ],
    "carry": ["Farmers_Walk", "Rickshaw_Carry", "Sled_Push"],
    "calves": [
        "Standing_Calf_Raises", "Seated_Calf_Raise", "Standing_Dumbbell_Calf_Raise",
        "Calf_Press_On_The_Leg_Press_Machine", "Standing_Barbell_Calf_Raise", "Smith_Machine_Calf_Raise",
        "Dumbbell_Seated_One-Leg_Calf_Raise", "Barbell_Seated_Calf_Raise", "Calf_Raises_-_With_Bands",
        "Donkey_Calf_Raises",
    ],
    "biceps": [
        "Barbell_Curl", "Dumbbell_Bicep_Curl", "Hammer_Curls", "EZ-Bar_Curl", "Incline_Dumbbell_Curl",
        "Preacher_Curl", "Standing_Biceps_Cable_Curl", "Concentration_Curls", "Machine_Bicep_Curl",
        "Cable_Hammer_Curls_-_Rope_Attachment", "Dumbbell_Alternate_Bicep_Curl", "Machine_Preacher_Curls",
        "Spider_Curl", "Zottman_Curl", "Reverse_Barbell_Curl",
    ],
    "triceps": [
        "Triceps_Pushdown", "Triceps_Pushdown_-_Rope_Attachment", "EZ-Bar_Skullcrusher",
        "Close-Grip_Barbell_Bench_Press", "Dips_-_Triceps_Version", "Standing_Dumbbell_Triceps_Extension",
        "Lying_Dumbbell_Tricep_Extension", "Tricep_Dumbbell_Kickback", "Cable_Rope_Overhead_Triceps_Extension",
        "Bench_Dips", "Machine_Triceps_Extension", "Dip_Machine", "Push-Ups_-_Close_Triceps_Position",
        "Seated_Triceps_Press", "Band_Skull_Crusher", "Body_Tricep_Press", "Speed_Band_Overhead_Triceps",
        "Kettlebell_Overhead_Triceps_Extension",
    ],
    "shoulders_isolation": [
        "Side_Lateral_Raise", "Reverse_Flyes", "Face_Pull", "Front_Dumbbell_Raise", "Cable_Seated_Lateral_Raise",
        "Reverse_Machine_Flyes", "Standing_Low-Pulley_Deltoid_Raise", "Seated_Bent-Over_Rear_Delt_Raise",
        "Cable_Rear_Delt_Fly", "Seated_Side_Lateral_Raise", "Lateral_Raise_-_With_Bands", "Band_Pull_Apart",
        "Upright_Barbell_Row", "Front_Cable_Raise", "Front_Plate_Raise", "Barbell_Rear_Delt_Row", "Barbell_Shrug",
        "Dumbbell_Shrug",
    ],
    "glutes_isolation": [
        "Barbell_Hip_Thrust", "Butt_Lift_Bridge", "Barbell_Glute_Bridge", "Single_Leg_Glute_Bridge",
        "Glute_Kickback", "One-Legged_Cable_Kickback", "Thigh_Abductor", "Hip_Extension_with_Bands", "Monster_Walk",
        "Hip_Lift_with_Band", "Physioball_Hip_Bridge",
    ],
    "hamstrings_isolation": [
        "Lying_Leg_Curls", "Seated_Leg_Curl", "Standing_Leg_Curl", "Ball_Leg_Curl", "Natural_Glute_Ham_Raise",
        "Glute_Ham_Raise", "Floor_Glute-Ham_Raise", "Seated_Band_Hamstring_Curl",
    ],
    "quads_isolation": ["Leg_Extensions", "Single-Leg_Leg_Extension", "Weighted_Sissy_Squat"],
    "chest_isolation": [
        "Dumbbell_Flyes", "Cable_Crossover", "Butterfly", "Incline_Dumbbell_Flyes", "Low_Cable_Crossover",
        "Flat_Bench_Cable_Flyes", "Cross_Over_-_With_Bands", "Incline_Cable_Flye", "Decline_Dumbbell_Flyes",
        "Straight-Arm_Dumbbell_Pullover",
    ],
}

# Upstream names that a gym-goer would not search for.
NAME_OVERRIDES = {
    "Barbell_Bench_Press_-_Medium_Grip": "Barbell Bench Press",
    "Barbell_Incline_Bench_Press_-_Medium_Grip": "Incline Barbell Bench Press",
    "Pushups": "Push-Up",
    "Pullups": "Pull-Up",
    "Butt_Lift_Bridge": "Glute Bridge",
    "Hyperextensions_Back_Extensions": "Back Extension",
    "Dips_-_Chest_Version": "Chest Dip",
    "Dips_-_Triceps_Version": "Triceps Dip",
    "Standing_Military_Press": "Overhead Press",
    "Butterfly": "Pec Deck Fly",
    "Side_Lateral_Raise": "Dumbbell Lateral Raise",
    "Air_Bike": "Bicycle Crunch",
    "Split_Squat_with_Dumbbells": "Bulgarian Split Squat",
    "Wide-Grip_Lat_Pulldown": "Lat Pulldown",
    "Seated_Cable_Rows": "Seated Cable Row",
    "Bent_Over_Two-Dumbbell_Row": "Bent-Over Dumbbell Row",
    "Triceps_Pushdown_-_Rope_Attachment": "Rope Triceps Pushdown",
    "Standing_Calf_Raises": "Standing Calf Raise",
    "Lying_Leg_Curls": "Lying Leg Curl",
    "Leg_Extensions": "Leg Extension",
    "Crunches": "Crunch",
    "Hammer_Curls": "Hammer Curl",
    "Concentration_Curls": "Concentration Curl",
    "Reverse_Flyes": "Dumbbell Reverse Fly",
    "Dumbbell_Flyes": "Dumbbell Fly",
    "Dumbbell_Lunges": "Dumbbell Lunge",
}

# Hand-written cues for the most common lifts; everything else is derived from the instructions.
CUES = {
    "Barbell_Squat": ["Brace your core before you descend", "Knees track in line with your toes",
                      "Drive up through your whole foot"],
    "Front_Barbell_Squat": ["Keep elbows high and chest tall", "Sit straight down between your hips",
                            "Drive up through mid-foot"],
    "Leg_Press": ["Lower until knees reach about ninety degrees", "Keep hips and lower back on the pad",
                  "Press without snapping your knees locked"],
    "Goblet_Squat": ["Hold the weight tight against your chest", "Elbows travel inside your knees",
                     "Stay tall and push the floor away"],
    "Dumbbell_Squat": ["Dumbbells at your sides, chest up", "Sit back and down with heels planted",
                       "Stand by driving through your feet"],
    "Bodyweight_Squat": ["Feet shoulder width, toes slightly out", "Sit back as if into a chair",
                         "Keep heels down and chest lifted"],
    "Romanian_Deadlift": ["Push hips back with a soft knee bend", "Keep the bar close to your legs",
                          "Stop before your lower back starts to round"],
    "Barbell_Deadlift": ["Bar over mid-foot, shins close to it", "Flat back, brace, then push the floor away",
                         "Keep the bar close all the way up"],
    "Stiff-Legged_Dumbbell_Deadlift": ["Hinge at the hips with a flat back", "Lower the dumbbells along your legs",
                                       "Squeeze glutes to stand tall"],
    "Sumo_Deadlift": ["Wide stance, toes out, knees over toes", "Chest up, hips close to the bar",
                      "Push the floor apart as you stand"],
    "Trap_Bar_Deadlift": ["Stand centred inside the bar", "Flat back, chest proud, brace hard",
                          "Push through the floor to stand"],
    "Barbell_Hip_Thrust": ["Upper back on the bench, bar over hips", "Tuck your chin and drive through heels",
                           "Squeeze glutes hard at the top"],
    "Butt_Lift_Bridge": ["Feet flat, knees bent, arms by your sides", "Drive through heels to lift your hips",
                         "Squeeze glutes without arching your lower back"],
    "Dumbbell_Lunges": ["Take a long step and drop straight down", "Front knee stays over your foot",
                        "Push through the front heel to stand"],
    "Barbell_Lunge": ["Stay tall with the bar on your upper back", "Back knee lowers to just above the floor",
                      "Push through the front heel to return"],
    "Bodyweight_Walking_Lunge": ["Stay tall and step forward into each rep", "Back knee lowers just above the floor",
                                 "Push through the front heel"],
    "Split_Squat_with_Dumbbells": ["Most of your weight on the front leg", "Drop the back knee straight down",
                                   "Keep torso tall and front heel planted"],
    "Dumbbell_Step_Ups": ["Plant your whole foot on the step", "Drive up with the top leg only",
                          "Lower slowly under control"],
    "Barbell_Bench_Press_-_Medium_Grip": ["Pull shoulder blades back and down", "Lower the bar to mid-chest with control",
                                          "Keep feet planted and press straight up"],
    "Dumbbell_Bench_Press": ["Squeeze shoulder blades into the bench", "Lower until elbows are just below shoulders",
                             "Press up and slightly together"],
    "Incline_Dumbbell_Press": ["Set the bench to a low incline", "Lower the dumbbells to upper-chest level",
                               "Press up without flaring elbows wide"],
    "Barbell_Incline_Bench_Press_-_Medium_Grip": ["Lower the bar to your upper chest", "Keep wrists stacked over elbows",
                                                  "Keep shoulder blades pinned back"],
    "Pushups": ["Body in a straight line, head to heels", "Elbows about 45 degrees from your sides",
                "Chest to the floor, then press away"],
    "Incline_Push-Up": ["Hands on a bench, body in a straight line", "Lower your chest to the edge",
                        "Keep hips from sagging or piking"],
    "Machine_Bench_Press": ["Set the seat so handles sit at mid-chest", "Keep shoulder blades back against the pad",
                            "Press smoothly, stop just short of lockout"],
    "Dips_-_Chest_Version": ["Lean your torso slightly forward", "Lower until shoulders are just below elbows",
                             "Press up without shrugging"],
    "Standing_Military_Press": ["Squeeze glutes and brace your core", "Press the bar straight up past your face",
                                "Finish with arms by your ears"],
    "Dumbbell_Shoulder_Press": ["Start with the dumbbells at ear height", "Press up without arching your lower back",
                                "Lower slowly back to ear level"],
    "Seated_Dumbbell_Press": ["Back supported, dumbbells at ear height", "Press up until arms are nearly straight",
                              "Lower slowly, elbows under wrists"],
    "Arnold_Dumbbell_Press": ["Start palms facing you at chin height", "Rotate palms forward as you press",
                              "Reverse the twist on the way down"],
    "Bent_Over_Barbell_Row": ["Hinge forward with a flat back", "Pull the bar to your lower ribs",
                              "Lower under control without jerking"],
    "One-Arm_Dumbbell_Row": ["Flat back, one hand braced on the bench", "Pull your elbow toward your hip",
                             "Don't twist your torso to lift"],
    "Seated_Cable_Rows": ["Sit tall with a slight knee bend", "Pull the handle to your belly button",
                          "Squeeze shoulder blades, then reach forward slowly"],
    "Bent_Over_Two-Dumbbell_Row": ["Hinge forward with a flat back", "Pull both elbows toward your hips",
                                   "Pause, then lower slowly"],
    "Inverted_Row": ["Body straight like a reverse plank", "Pull your chest up to the bar",
                     "Lower slowly until arms are straight"],
    "Wide-Grip_Lat_Pulldown": ["Lean back slightly with your chest up", "Pull the bar to your upper chest",
                               "Drive elbows down without swinging"],
    "Pullups": ["Start from a full hang, shoulders engaged", "Pull elbows down toward your ribs",
                "Chin over the bar, lower with control"],
    "Chin-Up": ["Palms facing you, shoulder-width grip", "Pull your chest toward the bar",
                "Lower all the way with control"],
    "Crunches": ["Keep your lower back pressed into the floor", "Curl ribs toward hips without pulling your neck",
                 "Lower slowly"],
    "Plank": ["Elbows under shoulders, body in a straight line", "Squeeze glutes and brace your abs",
              "Don't let your hips sag or pike"],
    "Cable_Crunch": ["Kneel and hold the rope by your head", "Curl your ribs down toward your hips",
                     "Keep hips still so your abs do the work"],
    "Hanging_Leg_Raise": ["Hang tall without swinging", "Raise legs by curling your pelvis up",
                          "Lower slowly to stop the swing"],
    "Russian_Twist": ["Lean back with a straight spine", "Rotate your ribs, not just your arms",
                      "Move slowly from side to side"],
    "Dead_Bug": ["Press your lower back into the floor", "Extend opposite arm and leg slowly",
                 "Exhale as you reach, ribs down"],
    "Standing_Calf_Raises": ["Rise onto the balls of your feet", "Pause and squeeze at the top",
                             "Lower heels below the platform for a stretch"],
    "Seated_Calf_Raise": ["Pad snug on your lower thighs", "Push up through the balls of your feet",
                          "Pause at the top, lower slowly"],
    "Barbell_Curl": ["Elbows pinned to your sides", "Curl without swinging your torso",
                     "Lower slowly to full extension"],
    "Dumbbell_Bicep_Curl": ["Keep upper arms still by your sides", "Turn palms up as you curl",
                            "Lower with control, no swinging"],
    "Hammer_Curls": ["Palms face each other throughout", "Keep elbows tucked by your ribs",
                     "Lower slowly with no body swing"],
    "Triceps_Pushdown": ["Elbows locked to your sides", "Push down until your arms are straight",
                         "Let the bar rise slowly to chest height"],
    "Triceps_Pushdown_-_Rope_Attachment": ["Elbows stay tucked by your ribs", "Spread the rope apart at the bottom",
                                           "Control the way back up"],
    "EZ-Bar_Skullcrusher": ["Upper arms stay vertical and still", "Lower the bar toward your forehead",
                            "Extend elbows without flaring them out"],
    "Close-Grip_Barbell_Bench_Press": ["Hands shoulder-width on the bar", "Tuck elbows close to your body",
                                       "Lower to your lower chest, press straight up"],
    "Dips_-_Triceps_Version": ["Stay upright with elbows tucked back", "Lower until elbows reach ninety degrees",
                               "Press up to straight arms"],
    "Side_Lateral_Raise": ["Keep a slight bend in your elbows", "Raise arms out to shoulder height",
                           "Lead with elbows and lower slowly"],
    "Reverse_Flyes": ["Hinge forward with a flat back", "Raise arms wide, squeezing shoulder blades",
                      "Use a light weight with no swinging"],
    "Face_Pull": ["Set the rope at upper-chest height", "Pull toward your face with elbows high",
                  "Squeeze shoulder blades, return slowly"],
    "Leg_Extensions": ["Line knees up with the machine pivot", "Extend until legs are nearly straight",
                       "Lower slowly, don't drop the weight"],
    "Lying_Leg_Curls": ["Keep hips pressed into the pad", "Curl heels toward your glutes",
                        "Lower slowly to a full stretch"],
    "Dumbbell_Flyes": ["Keep a slight bend in your elbows", "Open arms wide until your chest stretches",
                       "Hug the weights back together over your chest"],
    "Cable_Crossover": ["Step forward with a slight lean, soft elbows", "Bring hands together in a wide arc",
                        "Return slowly until your chest stretches"],
    "Butterfly": ["Back flat against the pad", "Bring handles together with soft elbows",
                  "Open slowly to a comfortable stretch"],
    "Farmers_Walk": ["Stand tall, shoulders back and down", "Take short, quick, steady steps",
                     "Grip hard and brace your core"],
}

# Top-up cues when an exercise's instructions hold fewer than MIN_CUES short sentences.
PATTERN_CUES = {
    "squat": ["Brace your core before each rep", "Keep knees in line with your toes"],
    "hinge": ["Hinge at the hips with a flat back", "Keep the weight close to your body"],
    "lunge": ["Keep your torso tall", "Front knee stays over your foot"],
    "push_horizontal": ["Keep shoulder blades pulled back", "Lower with control, press smoothly"],
    "push_vertical": ["Brace your core, don't arch your back", "Press straight up and lower with control"],
    "pull_horizontal": ["Keep your back flat", "Pull with your elbows, squeeze shoulder blades"],
    "pull_vertical": ["Start each rep from a full stretch", "Drive your elbows down, don't swing"],
    "core": ["Move slowly, no momentum", "Breathe out as you tighten your abs"],
    "carry": ["Stand tall with shoulders back", "Brace your core and take steady steps"],
    "calves": ["Pause at the top of each rep", "Lower slowly into a full stretch"],
    "biceps": ["Keep your elbows still", "Lower slowly, no swinging"],
    "triceps": ["Keep your upper arms still", "Straighten fully, return with control"],
    "shoulders_isolation": ["Use a light weight and no momentum", "Lower slowly under control"],
    "glutes_isolation": ["Squeeze your glutes at the top", "Don't arch your lower back"],
    "hamstrings_isolation": ["Keep your hips still", "Lower slowly to a full stretch"],
    "quads_isolation": ["Pause briefly at the top", "Lower slowly under control"],
    "chest_isolation": ["Keep a slight bend in your elbows", "Move slowly and feel the chest stretch"],
}

# A short instruction sentence only counts as a form cue when it says how to move...
FORM_WORDS = ("keep", "should ", "don't", "do not", "squeeze", "pause", "only ", "focus", "ensure", "make sure",
              "maintain", "refrain", "until", "slowly", "control", "for a second")
# ...and is not setup, breathing or bookkeeping.
BOILERPLATE = ("repeat", "starting position", "tip:", "variation", "caution", "note:", "you can", "switch",
               "recommended", "for this exercise", "inhale", "exhale", "breath", "adjust", "select", "someone",
               "when you are done", "also", "if not", "alternatively", "repetition", "rack", "this ", "now ")


def derive_cues(instructions: list[str], pattern: str) -> list[str]:
    """Short form sentences from the upstream instructions, topped up with generic cues for the pattern."""
    cues: list[str] = []
    for sentence in re.split(r"(?<=[.!?])\s+", " ".join(instructions)):
        text = sentence.strip().rstrip(".!")
        lowered = f"{text.lower()} "
        is_short = MIN_CUE_WORDS <= len(text.split()) <= MAX_CUE_WORDS
        is_form = any(word in lowered for word in FORM_WORDS) and not any(phrase in lowered for phrase in BOILERPLATE)
        if is_short and is_form and text not in cues:
            cues.append(text)
    top_up = [cue for cue in PATTERN_CUES[pattern] if cue not in cues]
    return (cues[:MAX_CUES] + top_up)[: max(MIN_CUES, min(len(cues), MAX_CUES))]


def demo_query(name: str) -> str:
    """A YouTube search phrase; we never link to a specific video."""
    words = re.sub(r"[^a-z0-9' -]", " ", name.lower()).replace(" - ", " ").split()
    return " ".join([*words, "proper", "form"])


def build_entry(upstream: dict, pattern: str) -> dict:
    exercise_id = upstream["id"]
    if not upstream["instructions"]:
        raise ValueError(f"{exercise_id} has no upstream instructions; pick another exercise")
    name = NAME_OVERRIDES.get(exercise_id, upstream["name"])
    return {
        "id": exercise_id,
        "name": name,
        "pattern": pattern,
        "is_compound": pattern in COMPOUND_PATTERNS,
        "equipment": EQUIPMENT_OVERRIDES.get(exercise_id, EQUIPMENT_MAP[upstream["equipment"]]),
        "level": upstream["level"],
        "primary_muscles": upstream["primaryMuscles"],
        "secondary_muscles": upstream["secondaryMuscles"],
        "instructions": upstream["instructions"],
        "cues": CUES.get(exercise_id) or derive_cues(upstream["instructions"], pattern),
        "images": upstream["images"],
        "demo_query": demo_query(name),
    }


def build_library(upstream_exercises: list[dict]) -> dict:
    by_id = {exercise["id"]: exercise for exercise in upstream_exercises}
    selected = [(exercise_id, pattern) for pattern, ids in SELECTION.items() for exercise_id in ids]
    missing = sorted({exercise_id for exercise_id, _ in selected} - by_id.keys())
    if missing:
        raise ValueError(f"not in the upstream file: {missing}")
    if len({exercise_id for exercise_id, _ in selected}) != len(selected):
        raise ValueError("an exercise is listed under two patterns")
    return {
        "_source": {
            "name": "free-exercise-db",
            "url": "https://github.com/yuhonas/free-exercise-db",
            "license": "Unlicense (public domain)",
            "commit": UPSTREAM_COMMIT,
            "image_base_url": IMAGE_BASE_URL,
            "note": (
                "Generated by backend/scripts/build_exercises.py; do not edit by hand. Order within a pattern "
                "is the planner's preference order. Equipment 'bodyweight' means no equipment at all: anything "
                "hung from a bar is 'pullup_bar' and dips on parallel bars are 'machine'."
            ),
        },
        "exercises": [build_entry(by_id[exercise_id], pattern) for exercise_id, pattern in selected],
    }


def main() -> None:
    if len(sys.argv) > 1:
        raw = Path(sys.argv[1]).read_text(encoding="utf-8")
    else:
        with urllib.request.urlopen(UPSTREAM_URL, timeout=30) as response:
            raw = response.read().decode("utf-8")
    library = build_library(json.loads(raw))
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    # Written beside the target and swapped in, so a failed run never leaves a half-written library.
    partial = OUTPUT_PATH.with_suffix(".json.tmp")
    partial.write_text(json.dumps(library, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    os.replace(partial, OUTPUT_PATH)
    print(f"wrote {len(library['exercises'])} exercises to {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
