from datetime import date, timedelta

import pytest
from conftest import PROFILE, sign_in

import workouts
from exercise_library import load_exercises
from models import ExercisePref, TrainingPrefs, WorkoutPlan, WorkoutSession
from routers.training import DISLIKED_BUT_KEPT, NOTHING_ELSE_FITS
from training_plans import NO_PLAN_FITS

TODAY = date.today().isoformat()
DEFAULTS = {"focus": "everything", "experience": "beginner", "days_per_week": 3, "equipment": ["bodyweight"]}
GYM = {"focus": "workouts", "experience": "intermediate", "days_per_week": 4, "equipment": ["barbell", "dumbbell"]}
PLAN, PREFS, SESSIONS = "/api/training/plan", "/api/training/preferences", "/api/training/sessions"


def slots_of(plan: dict) -> list[dict]:
    return [slot for day in plan["days"] for slot in day["slots"]]


def exercise_ids(plan: dict) -> list[str]:
    return [slot["exercise_id"] for slot in slots_of(plan)]


def rate(client, exercise_id: str, rating: str | None):
    return client.put(f"/api/training/exercises/{exercise_id}/rating", json={"rating": rating})


def swap(client, slot_id: str):
    return client.post(f"/api/training/plan/slots/{slot_id}/swap")


def log(client, exercise_id: str, sets: list[tuple], day_name: str | None = None, day: str = TODAY):
    body = {"date": day, "day_name": day_name, "exercises": [
        {"exercise_id": exercise_id, "sets": [{"weight_kg": weight, "reps": reps} for weight, reps in sets]},
    ]}
    return client.post(SESSIONS, json=body)


def swap_until_nothing_is_left(client, slot_id: str) -> list[str]:
    """Every exercise the slot showed, in order, ending when the API says there is no other."""
    shown = [next(s["exercise_id"] for s in slots_of(client.get(PLAN).json()) if s["slot_id"] == slot_id)]
    while (response := swap(client, slot_id)).status_code == 200:
        shown.append(next(s["exercise_id"] for s in slots_of(response.json()) if s["slot_id"] == slot_id))
    assert response.status_code == 409
    assert response.json()["detail"] == NOTHING_ELSE_FITS
    return shown


@pytest.mark.parametrize("path, method", [
    (PREFS, "get"), (PREFS, "put"), (PLAN, "get"), (f"{PLAN}/rebuild", "post"), (f"{PLAN}/slots/d1s1/swap", "post"),
    ("/api/training/exercises/Pushups/rating", "put"), (SESSIONS, "get"), (SESSIONS, "post"),
    (f"{SESSIONS}/1", "delete"), ("/api/training/consistency", "get"),
])
def test_training_needs_a_session(anon_client, path, method):
    assert getattr(anon_client, method)(path).status_code == 401


# --- preferences ---

def test_someone_who_skipped_the_questions_gets_sensible_defaults(client):
    assert client.get(PREFS).json() == {**DEFAULTS, "is_set": False}
    plan = client.get(PLAN).json()
    assert len(plan["days"]) == 3
    assert {slot["exercise"]["equipment"] for slot in slots_of(plan)} == {"bodyweight"}


def test_preferences_are_saved_with_bodyweight_always_included(client):
    body = {**GYM, "equipment": ["dumbbell", "barbell", "dumbbell"]}
    saved = {**GYM, "equipment": ["bodyweight", "dumbbell", "barbell"], "is_set": True}
    assert client.put(PREFS, json=body).json() == saved
    assert client.get(PREFS).json() == saved
    # Saving again changes the same row.
    assert client.put(PREFS, json={**GYM, "days_per_week": 5}).json()["days_per_week"] == 5
    assert client.put(PREFS, json={}).json() == {**DEFAULTS, "is_set": True}


@pytest.mark.parametrize("change", [
    {"focus": "cardio"}, {"experience": "expert"}, {"days_per_week": 1}, {"days_per_week": 7},
    {"equipment": ["trampoline"]}, {"equipment": ["barbell"] * 10},
])
def test_preferences_are_validated(client, change):
    assert client.put(PREFS, json={**GYM, **change}).status_code == 422


# --- the plan ---

def test_plan_is_the_same_on_every_visit_and_shows_each_exercise(client, session_factory):
    plan = client.get(PLAN).json()
    assert client.get(PLAN).json() == plan
    with session_factory() as db:
        assert db.query(WorkoutPlan).count() == 1
    assert plan["next_day"] == plan["days"][0]["name"] == "Full Body A"
    assert plan["settings"] == {"experience": "beginner", "days_per_week": 3, "goal": "general", "is_minor": False}
    for slot in slots_of(plan):
        exercise = load_exercises()[slot["exercise_id"]]
        shown = slot["exercise"]
        assert shown["name"] == exercise["name"] and shown["cues"] == exercise["cues"]
        assert shown["instructions"] and shown["primary_muscles"] and shown["images"] == exercise["images"]
        assert slot["rating"] is None
        assert slot["targets"]["weight_kg"] is None
        assert slot["targets"]["target_reps"] == [slot["rep_min"]] * slot["sets"]
        assert "Starting light is fine" in slot["targets"]["message"]


def test_demo_link_is_a_search_never_one_video(client):
    slot = slots_of(client.get(PLAN).json())[0]
    assert slot["exercise_id"] == "Bodyweight_Squat"
    assert slot["exercise"]["demo_url"] == "https://www.youtube.com/results?search_query=bodyweight+squat+proper+form"


def test_plan_follows_the_profile_goal_and_the_preferences(client):
    assert client.get(PLAN).json()["settings"]["goal"] == "general"
    client.put("/api/profile", json=PROFILE)
    assert client.get(PLAN).json()["settings"]["goal"] == "cut"

    client.put(PREFS, json=GYM)
    plan = client.get(PLAN).json()
    assert [day["name"] for day in plan["days"]] == ["Upper A", "Lower A", "Upper B", "Lower B"]
    assert plan["settings"]["experience"] == "intermediate"
    assert "barbell" in {slot["exercise"]["equipment"] for slot in slots_of(plan)}


def test_a_change_that_does_not_affect_the_plan_keeps_it_with_its_swaps(client):
    slot_id = slots_of(client.get(PLAN).json())[0]["slot_id"]
    swapped = swap(client, slot_id).json()
    client.put(PREFS, json={**DEFAULTS, "focus": "workouts"})
    assert exercise_ids(client.get(PLAN).json()) == exercise_ids(swapped)
    # Rebuilding starts over from the preferences.
    rebuilt = client.post(f"{PLAN}/rebuild").json()
    assert exercise_ids(rebuilt)[0] == "Bodyweight_Squat" != exercise_ids(swapped)[0]


def test_a_plan_using_an_exercise_the_library_dropped_is_rebuilt(client, session_factory):
    plan = client.get(PLAN).json()
    with session_factory() as db:
        row = db.query(WorkoutPlan).one()
        gone = {**row.plan["days"][0]["slots"][0], "exercise_id": "Removed_Exercise"}
        row.plan = {**row.plan, "days": [{**row.plan["days"][0], "slots": [gone]}, *row.plan["days"][1:]]}
        db.commit()
    assert exercise_ids(client.get(PLAN).json()) == exercise_ids(plan)


def test_no_plan_fits_is_said_plainly(client):
    for exercise in load_exercises().values():
        if exercise["equipment"] == "bodyweight" and exercise["is_compound"]:
            assert rate(client, exercise["id"], "down").status_code == 200
    response = client.get(PLAN)
    assert response.status_code == 409
    assert response.json()["detail"] == NO_PLAN_FITS


def test_under_18s_get_the_cautious_plan_with_its_notes_first(anon_client, mailer):
    fifteen = (date.today() - timedelta(days=15 * 365 + 10)).isoformat()
    assert sign_in(anon_client, mailer, birth_date=fifteen).json()["is_minor"] is True
    anon_client.put(PREFS, json={**GYM, "experience": "advanced"})
    plan = anon_client.get(PLAN).json()
    assert plan["settings"]["is_minor"] is True
    assert plan["notes"][:3] == list(workouts.MINOR_NOTES)
    assert all(slot["rep_min"] >= 8 and slot["sets"] <= workouts.MINOR_MAX_SETS for slot in slots_of(plan))
    assert all(load_exercises()[i]["level"] != "expert" for i in exercise_ids(plan))


# --- swaps and thumbs ---

def test_swapping_moves_on_through_the_options_and_then_says_there_are_no_more(client):
    slot = slots_of(client.get(PLAN).json())[0]
    shown = swap_until_nothing_is_left(client, slot["slot_id"])
    assert len(shown) > 1 and len(set(shown)) == len(shown)  # never bounces back
    assert {load_exercises()[exercise_id]["pattern"] for exercise_id in shown} == {slot["pattern"]}
    # The last one stays, and the rest of the plan was not touched.
    after = slots_of(client.get(PLAN).json())
    assert after[0]["exercise_id"] == shown[-1]
    assert (after[0]["sets"], after[0]["rep_min"], after[0]["rep_max"]) == (slot["sets"], slot["rep_min"], slot["rep_max"])


def test_swapping_a_slot_that_is_not_in_the_plan_is_a_404(client):
    assert swap(client, "d9s9").status_code == 404


def test_thumbs_are_saved_shown_and_cleared(client, session_factory):
    assert rate(client, "Bodyweight_Squat", "up").json() == {
        "exercise_id": "Bodyweight_Squat", "rating": "up", "message": None,
    }
    assert slots_of(client.get(PLAN).json())[0]["rating"] == "up"
    assert rate(client, "Bodyweight_Squat", None).status_code == 200
    assert rate(client, "Bodyweight_Squat", None).status_code == 200  # clearing nothing is fine
    assert slots_of(client.get(PLAN).json())[0]["rating"] is None
    with session_factory() as db:
        assert db.query(ExercisePref).count() == 0


def test_rating_an_unknown_exercise_or_with_an_unknown_thumb_is_refused(client):
    assert rate(client, "Not_An_Exercise", "up").status_code == 404
    assert rate(client, "Bodyweight_Squat", "sideways").status_code == 422
    assert client.put("/api/training/exercises/Bodyweight_Squat/rating", json={}).status_code == 422


def test_thumbs_down_swaps_the_exercise_out_of_the_plan(client):
    before = client.get(PLAN).json()
    assert "Pushups" in exercise_ids(before)
    assert rate(client, "Pushups", "down").json()["message"] is None
    after = client.get(PLAN).json()
    assert "Pushups" not in exercise_ids(after)
    assert [s["pattern"] for s in slots_of(after)] == [s["pattern"] for s in slots_of(before)]
    # Changing your mind keeps the plan as it is now; a thumbs-down is never offered again.
    slot_id = next(s["slot_id"] for s in slots_of(before) if s["exercise_id"] == "Pushups")
    assert "Pushups" not in swap_until_nothing_is_left(client, slot_id)
    assert "Pushups" not in exercise_ids(client.post(f"{PLAN}/rebuild").json())


def test_thumbs_down_with_nothing_else_to_offer_keeps_the_exercise_and_says_so(client):
    slot_id = slots_of(client.get(PLAN).json())[0]["slot_id"]
    last = swap_until_nothing_is_left(client, slot_id)[-1]
    assert rate(client, last, "down").json()["message"] == DISLIKED_BUT_KEPT
    assert slots_of(client.get(PLAN).json())[0]["exercise_id"] == last


def test_thumbs_down_before_there_is_a_plan_just_saves_it(client):
    assert rate(client, "Pushups", "down").json()["message"] is None
    assert "Pushups" not in exercise_ids(client.get(PLAN).json())


def test_a_liked_exercise_is_chosen_when_the_plan_is_rebuilt(client):
    slot_id = slots_of(client.get(PLAN).json())[0]["slot_id"]
    alternative = slots_of(swap(client, slot_id).json())[0]["exercise_id"]
    rate(client, alternative, "up")
    rate(client, alternative, "down")
    rate(client, alternative, "up")  # the last thumb wins
    assert slots_of(client.post(f"{PLAN}/rebuild").json())[0]["exercise_id"] == alternative


# --- the workout log ---

def test_logging_a_workout_updates_the_next_targets_and_the_next_day(client):
    plan = client.get(PLAN).json()
    slot = slots_of(plan)[0]
    top = slot["rep_max"]
    response = log(client, slot["exercise_id"], [(20, top)] * slot["sets"], day_name=plan["days"][0]["name"])
    assert response.status_code == 201
    assert response.json()["exercises"][0]["name"] == slot["exercise"]["name"]

    after = client.get(PLAN).json()
    assert after["next_day"] == plan["days"][1]["name"]
    targets = slots_of(after)[0]["targets"]
    assert targets["weight_kg"] == 25  # every set topped out: one lower-body step up
    assert targets["target_reps"] == [slot["rep_min"]] * slot["sets"]
    # After the last day the plan starts again.
    log(client, slot["exercise_id"], [(20, top)], day_name=plan["days"][-1]["name"])
    assert client.get(PLAN).json()["next_day"] == plan["days"][0]["name"]


def test_lighter_sets_do_not_count_towards_moving_up(client):
    slot = slots_of(client.get(PLAN).json())[0]
    sets = [(20, slot["rep_max"])] * (slot["sets"] - 1) + [(10, slot["rep_max"])]
    assert log(client, slot["exercise_id"], sets).status_code == 201
    assert slots_of(client.get(PLAN).json())[0]["targets"]["weight_kg"] == 20


def test_work_without_added_weight_progresses_by_reps(client):
    slot = slots_of(client.get(PLAN).json())[0]
    response = log(client, slot["exercise_id"], [(0, 9), (None, 8), (None, 8)])
    assert [s["weight_kg"] for s in response.json()["exercises"][0]["sets"]] == [None, None, None]
    targets = slots_of(client.get(PLAN).json())[0]["targets"]
    assert targets["weight_kg"] is None
    assert targets["target_reps"] == [9, 9, 8]


@pytest.mark.parametrize("change", [
    {"date": "1999-12-31"}, {"date": (date.today() + timedelta(days=2)).isoformat()}, {"exercises": []},
    {"day_name": "x" * 61}, {"exercises": [{"exercise_id": "Pushups", "sets": []}]},
    {"exercises": [{"exercise_id": "Pushups", "sets": [{"weight_kg": 500.5, "reps": 5}]}]},
    {"exercises": [{"exercise_id": "Pushups", "sets": [{"weight_kg": -1, "reps": 5}]}]},
    {"exercises": [{"exercise_id": "Pushups", "sets": [{"reps": 0}]}]},
    {"exercises": [{"exercise_id": "Pushups", "sets": [{"reps": 101}]}]},
    {"exercises": [{"exercise_id": "Pushups", "sets": [{"reps": 5}] * 21}]},
    {"exercises": [{"exercise_id": "Not_An_Exercise", "sets": [{"reps": 5}]}]},
])
def test_a_workout_is_validated(client, change, session_factory):
    body = {"date": TODAY, "exercises": [{"exercise_id": "Pushups", "sets": [{"reps": 5}]}], **change}
    assert client.post(SESSIONS, json=body).status_code == 422
    with session_factory() as db:
        assert db.query(WorkoutSession).count() == 0


def test_recent_workouts_are_listed_newest_first_and_can_be_removed(client, session_factory):
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    older = log(client, "Pushups", [(None, 8)], day=yesterday).json()
    newer = log(client, "Pushups", [(None, 9)]).json()
    newest = log(client, "Crunches", [(None, 15)]).json()
    assert [s["id"] for s in client.get(SESSIONS).json()] == [newest["id"], newer["id"], older["id"]]
    assert [s["id"] for s in client.get(SESSIONS, params={"limit": 1}).json()] == [newest["id"]]
    assert client.get(SESSIONS, params={"limit": 0}).status_code == 422

    assert client.delete(f"{SESSIONS}/{newest['id']}").status_code == 204
    assert client.delete(f"{SESSIONS}/{newest['id']}").status_code == 404
    assert [s["id"] for s in client.get(SESSIONS).json()] == [newer["id"], older["id"]]
    # An exercise the library no longer has is still listed, under its id.
    with session_factory() as db:
        db.query(WorkoutSession).filter_by(id=older["id"]).update(
            {"exercises": [{"exercise_id": "Removed_Exercise", "sets": [{"weight_kg": None, "reps": 8}]}]}
        )
        db.commit()
    assert client.get(SESSIONS).json()[1]["exercises"][0]["name"] == "Removed_Exercise"
    assert client.get(PLAN).status_code == 200


def test_consistency_counts_this_weeks_sessions_against_the_plan(client):
    first = client.get("/api/training/consistency").json()
    assert first == {**first, "sessions_this_week": 0, "target_sessions": 2, "streak_weeks": 0}
    assert "first session" in first["message"]

    log(client, "Pushups", [(None, 8)])
    done = client.get("/api/training/consistency", params={"today": TODAY}).json()
    assert done["sessions_this_week"] == 1
    assert done["message"] == "1 of 3 done this week. Every session counts."
    # The plan as built decides the target once there is one.
    client.put(PREFS, json={**DEFAULTS, "days_per_week": 2})
    client.get(PLAN)
    assert client.get("/api/training/consistency").json()["target_sessions"] == 1
    assert client.get("/api/training/consistency", params={"today": "1999-01-01"}).status_code == 422


# --- privacy, export, delete ---

def test_training_data_is_private_to_its_owner(client, other_client):
    client.put(PREFS, json=GYM)
    plan = client.get(PLAN).json()
    slot = slots_of(plan)[0]
    rate(client, slot["exercise_id"], "up")
    session = log(client, slot["exercise_id"], [(60, slot["rep_max"])] * slot["sets"], day_name="Upper A").json()

    assert other_client.get(PREFS).json() == {**DEFAULTS, "is_set": False}
    other_client.put(PREFS, json=GYM)
    theirs = other_client.get(PLAN).json()
    assert theirs["next_day"] == "Upper A"
    assert slots_of(theirs)[0]["rating"] is None
    assert slots_of(theirs)[0]["targets"]["weight_kg"] is None
    assert other_client.get(SESSIONS).json() == []
    assert other_client.get("/api/training/consistency").json()["sessions_this_week"] == 0
    export = other_client.get("/api/account/export").json()["training"]
    assert export["workouts"] == [] and export["exercise_ratings"] == []

    # Nor change it.
    assert other_client.delete(f"{SESSIONS}/{session['id']}").status_code == 404
    swap(other_client, slot["slot_id"])
    rate(other_client, slot["exercise_id"], "down")
    mine = client.get(PLAN).json()
    assert exercise_ids(mine) == exercise_ids(plan)
    assert slots_of(mine)[0]["rating"] == "up"
    assert len(client.get(SESSIONS).json()) == 1


def test_export_has_the_training_data_and_delete_removes_it(client, other_client, session_factory):
    client.put(PREFS, json=GYM)
    plan = client.get(PLAN).json()
    rate(client, "Pushups", "down")
    log(client, exercise_ids(plan)[0], [(40, 8)], day_name="Upper A")
    other_client.put(PREFS, json=GYM)
    other_client.get(PLAN)
    rate(other_client, "Pushups", "up")
    log(other_client, "Pushups", [(None, 10)])

    export = client.get("/api/account/export").json()["training"]
    assert export["preferences"]["experience"] == "intermediate"
    assert export["exercise_ratings"] == [{"exercise_id": "Pushups", "rating": "down"}]
    assert exercise_ids(export["plan"]) == exercise_ids(plan)
    assert export["workouts"][0]["exercises"][0]["sets"] == [{"weight_kg": 40, "reps": 8}]
    assert client.get("/api/account/export").status_code == 200

    assert client.delete("/api/account").status_code == 204
    with session_factory() as db:
        for model in (TrainingPrefs, ExercisePref, WorkoutPlan, WorkoutSession):
            assert db.query(model).count() == 1  # the other person's


def test_export_before_any_training_is_empty_not_an_error(client):
    export = client.get("/api/account/export").json()["training"]
    assert export == {"preferences": {**DEFAULTS, "is_set": False}, "exercise_ratings": [], "plan": None, "workouts": []}
