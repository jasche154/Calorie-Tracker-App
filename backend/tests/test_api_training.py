from datetime import date, timedelta

import pytest
from conftest import PROFILE, lose_next_lookup, sign_in

import workouts
from exercise_library import load_exercises
from models import ExercisePref, TrainingPrefs, WorkoutPlan, WorkoutSession
from routers import workout_log
from routers.training import DISLIKED_BUT_KEPT, NOTHING_ELSE_FITS, PLAN_CHANGED
from training_plans import THUMBS_SET_ASIDE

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


def in_slot(plan: dict, slot_id: str) -> str | None:
    return next((slot["exercise_id"] for slot in slots_of(plan) if slot["slot_id"] == slot_id), None)


def swap(client, slot_id: str, exercise_id: str | None = None):
    """Swap a slot, naming the exercise that is in it now unless the test names another."""
    exercise_id = exercise_id or in_slot(client.get(PLAN).json(), slot_id)
    return client.post(f"/api/training/plan/slots/{slot_id}/swap", json={"exercise_id": exercise_id})


def bodyweight_main_lifts() -> list[str]:
    return [e["id"] for e in load_exercises().values() if e["equipment"] == "bodyweight" and e["is_compound"]]


def log(client, exercise_id: str, sets: list[tuple], day_name: str | None = None, day: str = TODAY):
    body = {"date": day, "day_name": day_name, "exercises": [
        {"exercise_id": exercise_id, "sets": [{"weight_kg": weight, "reps": reps} for weight, reps in sets]},
    ]}
    return client.post(SESSIONS, json=body)


def swap_until_nothing_is_left(client, slot_id: str) -> list[str]:
    """Every exercise the slot showed, in order, ending when the API says there is no other."""
    shown = [in_slot(client.get(PLAN).json(), slot_id)]
    while (response := swap(client, slot_id, shown[-1])).status_code == 200:
        shown.append(in_slot(response.json(), slot_id))
    assert response.status_code == 409
    assert response.json()["detail"] == NOTHING_ELSE_FITS
    return shown


@pytest.mark.parametrize("path, method", [
    (PREFS, "get"), (PREFS, "put"), (PLAN, "get"), (f"{PLAN}/rebuild", "post"), (f"{PLAN}/slots/d1s1/swap", "post"),
    ("/api/training/exercises/Pushups/rating", "put"), ("/api/training/ratings", "get"), (SESSIONS, "get"),
    (SESSIONS, "post"),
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


def test_thumbing_down_everything_that_fits_still_leaves_a_plan_and_says_why(client):
    client.get(PLAN)
    for exercise_id in bodyweight_main_lifts():
        assert rate(client, exercise_id, "down").status_code == 200
    # Any change that rebuilds the plan used to end in a 409 with no way back.
    client.put(PREFS, json={**DEFAULTS, "days_per_week": 2})
    response = client.get(PLAN)
    assert response.status_code == 200
    plan = response.json()
    assert plan["notes"][-1] == THUMBS_SET_ASIDE
    assert set(exercise_ids(plan)) & set(bodyweight_main_lifts())
    # The thumbs are still there to be changed, and once one is cleared a rebuild honours the rest.
    assert {slot["rating"] for slot in slots_of(plan)} >= {"down"}
    rate(client, "Bodyweight_Squat", None)
    rate(client, "Pushups", None)
    rebuilt = client.post(f"{PLAN}/rebuild").json()
    assert THUMBS_SET_ASIDE not in rebuilt["notes"]
    assert set(exercise_ids(rebuilt)) & set(bodyweight_main_lifts()) == {"Bodyweight_Squat", "Pushups"}


def test_the_first_plan_ever_survives_every_main_lift_being_thumbed_down(client):
    for exercise_id in bodyweight_main_lifts():
        rate(client, exercise_id, "down")
    assert client.get(PLAN).json()["notes"][-1] == THUMBS_SET_ASIDE


def test_two_first_visits_at_once_both_get_the_plan(client, monkeypatch, session_factory):
    plan = client.get(PLAN).json()
    # This request does not see the row the other one just wrote, and tries to write its own.
    lose_next_lookup(monkeypatch, WorkoutPlan)
    response = client.get(PLAN)
    assert response.status_code == 200
    assert response.json() == plan
    with session_factory() as db:
        assert db.query(WorkoutPlan).count() == 1


# --- rebuilds keep what the person chose ---

def test_a_goal_change_keeps_every_swap_and_says_nothing(client):
    client.put("/api/profile", json=PROFILE)
    slot_id = slots_of(client.get(PLAN).json())[0]["slot_id"]
    before = swap(client, slot_id).json()
    assert before["settings"]["goal"] == "cut"

    client.put("/api/profile", json={**PROFILE, "goal": "bulk"})
    after = client.get(PLAN).json()
    assert after["settings"]["goal"] == "bulk"
    assert after["built_at"] != before["built_at"]
    assert exercise_ids(after) == exercise_ids(before)
    assert after["rebuilt_because"] is None
    # The slot still knows what it has shown: the next swap moves on, never back.
    shown = swap_until_nothing_is_left(client, slot_id)
    assert "Bodyweight_Squat" not in shown and len(set(shown)) == len(shown)


def test_an_equipment_change_keeps_a_swap_that_still_fits(client):
    slot_id = slots_of(client.get(PLAN).json())[0]["slot_id"]
    chosen = in_slot(swap(client, slot_id).json(), slot_id)
    client.put(PREFS, json={**DEFAULTS, "equipment": ["dumbbell"]})
    after = client.get(PLAN).json()
    assert "dumbbell" in {slot["exercise"]["equipment"] for slot in slots_of(after)}  # it was rebuilt
    assert in_slot(after, slot_id) == chosen
    assert after["rebuilt_because"] is None
    # Neither the exercise first put there nor the one the rebuild would have put there comes back.
    assert not {"Bodyweight_Squat", chosen} & set(swap_until_nothing_is_left(client, slot_id)[1:])


def test_a_rebuild_that_drops_a_choice_or_changes_the_days_says_why_once_per_build(client):
    client.put(PREFS, json={**DEFAULTS, "equipment": ["dumbbell"]})
    plan = client.get(PLAN).json()
    assert plan["rebuilt_because"] is None  # a first plan was not rebuilt
    slot = next(s for s in slots_of(plan) if s["exercise"]["equipment"] == "dumbbell")
    # Swap until the slot holds another dumbbell exercise: a choice that needs the dumbbells.
    while load_exercises()[in_slot(swap(client, slot["slot_id"]).json(), slot["slot_id"])]["equipment"] != "dumbbell":
        pass

    client.put(PREFS, json=DEFAULTS)
    without = client.get(PLAN).json()
    assert without["rebuilt_because"] == "Your plan was rebuilt because your equipment changed."
    assert {s["exercise"]["equipment"] for s in slots_of(without)} == {"bodyweight"}
    # The same build says the same thing, so the screen can show it once.
    again = client.get(PLAN).json()
    assert (again["rebuilt_because"], again["built_at"]) == (without["rebuilt_because"], without["built_at"])

    client.put(PREFS, json={**DEFAULTS, "experience": "intermediate", "days_per_week": 4})
    assert client.get(PLAN).json()["rebuilt_because"] == (
        "Your plan was rebuilt because your experience level changed and your training days changed."
    )
    # Asking for a rebuild needs no explanation.
    assert client.post(f"{PLAN}/rebuild").json()["rebuilt_because"] is None


def test_a_swap_onto_an_exercise_the_library_dropped_is_explained(client, session_factory):
    slot_id = slots_of(client.get(PLAN).json())[0]["slot_id"]
    swap(client, slot_id)
    with session_factory() as db:
        row = db.query(WorkoutPlan).one()
        gone = {**row.plan["days"][0]["slots"][0], "exercise_id": "Removed_Exercise"}
        slots = [gone, *row.plan["days"][0]["slots"][1:]]
        row.plan = {**row.plan, "days": [{**row.plan["days"][0], "slots": slots}, *row.plan["days"][1:]]}
        db.commit()
    plan = client.get(PLAN).json()
    assert in_slot(plan, slot_id) == "Bodyweight_Squat"
    assert plan["rebuilt_because"] == "Your plan was rebuilt because an exercise in it is no longer available."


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


def test_a_swap_from_a_page_that_is_out_of_date_changes_nothing(client):
    plan = client.get(PLAN).json()
    for slot_id, exercise_id in (("d1s1", "Pushups"), ("d9s9", "Bodyweight_Squat")):
        response = swap(client, slot_id, exercise_id)
        assert response.status_code == 409
        assert response.json()["detail"] == PLAN_CHANGED
    assert client.post(f"{PLAN}/slots/d1s1/swap", json={}).status_code == 422
    assert client.get(PLAN).json() == plan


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


def test_thumbs_down_acts_on_the_plan_as_it_is_now_not_a_stale_one(client, session_factory):
    client.get(PLAN)
    client.put(PREFS, json=GYM)  # the stored plan is now out of date
    assert rate(client, "Pushups", "down").json()["message"] is None
    with session_factory() as db:
        assert db.query(WorkoutPlan).one().inputs["days_per_week"] == GYM["days_per_week"]
    assert "Pushups" not in exercise_ids(client.get(PLAN).json())


def test_every_thumb_is_listed_by_name_wherever_the_exercise_is(client, other_client, session_factory):
    assert client.get("/api/training/ratings").json() == []
    rate(client, "Pushups", "down")
    rate(client, "Barbell_Squat", "up")  # not in a bodyweight plan, and still listed
    assert client.get("/api/training/ratings").json() == [
        {"exercise_id": "Barbell_Squat", "name": "Barbell Squat", "rating": "up"},
        {"exercise_id": "Pushups", "name": "Push-Up", "rating": "down"},
    ]
    assert other_client.get("/api/training/ratings").json() == []
    rate(client, "Pushups", None)
    assert [r["exercise_id"] for r in client.get("/api/training/ratings").json()] == ["Barbell_Squat"]


def test_a_thumb_on_an_exercise_the_library_dropped_can_be_cleared(client, session_factory):
    with session_factory() as db:
        db.add(ExercisePref(user_id=1, exercise_id="Removed_Exercise", liked=False))
        db.commit()
    assert client.get("/api/training/ratings").json() == [
        {"exercise_id": "Removed_Exercise", "name": "Removed_Exercise", "rating": "down"},
    ]
    assert rate(client, "Removed_Exercise", "up").status_code == 404  # it cannot be given a new thumb
    assert rate(client, "Removed_Exercise", None).status_code == 200
    assert client.get("/api/training/ratings").json() == []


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


def test_a_day_and_a_whole_log_can_only_hold_so_many_workouts(client, other_client, monkeypatch):
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    for _ in range(workout_log.MAX_SESSIONS_PER_DAY):
        assert log(client, "Pushups", [(None, 8)]).status_code == 201
    full_day = log(client, "Pushups", [(None, 8)])
    assert full_day.status_code == 409
    assert full_day.json()["detail"] == "That day already has 10 workouts. Remove one to log another."
    # Another day, and another person, are not affected.
    assert log(client, "Pushups", [(None, 8)], day=yesterday).status_code == 201
    assert log(other_client, "Pushups", [(None, 8)]).status_code == 201

    monkeypatch.setattr(workout_log, "MAX_SESSIONS", 11)
    full_log = log(client, "Pushups", [(None, 8)], day=yesterday)
    assert full_log.status_code == 409
    assert full_log.json()["detail"] == "Your workout log is full. Remove old workouts to log new ones."
    assert len(client.get(SESSIONS, params={"limit": 100}).json()) == 11
    client.delete(f"{SESSIONS}/{client.get(SESSIONS).json()[0]['id']}")
    assert log(client, "Pushups", [(None, 8)], day=yesterday).status_code == 201


def test_consistency_counts_against_current_choices_not_a_plan_built_from_old_ones(client):
    client.get(PLAN)  # built for the default 3 days
    client.put(PREFS, json=GYM)  # now 4 days; the Train tab has not been opened since
    assert client.get("/api/training/consistency").json()["target_sessions"] == 3


@pytest.mark.parametrize("is_minor", [False, True])
def test_a_plan_can_always_be_built_when_nothing_is_thumbed_down(is_minor):
    # The fallback for "every fitting lift was thumbed down" relies on this never raising.
    for experience in workouts.EXPERIENCE_LEVELS:
        for days in range(2, 7):
            for goal in workouts.GOALS:
                plan = workouts.generate_plan(
                    experience=experience, days_per_week=days, equipment=[], goal=goal, is_minor=is_minor,
                )
                assert plan["days"]


def test_consistency_reads_only_the_window_it_counts(client, session_factory):
    long_ago = date.today() - workout_log.STREAK_WINDOW - timedelta(days=1)
    with session_factory() as db:
        db.add(WorkoutSession(user_id=1, date=long_ago, exercises=[]))
        db.commit()
    assert "first session" in client.get("/api/training/consistency").json()["message"]
    with session_factory() as db:
        db.add(WorkoutSession(user_id=1, date=date.today() - workout_log.STREAK_WINDOW, exercises=[]))
        db.commit()
    assert "fresh start" in client.get("/api/training/consistency").json()["message"]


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
    assert export["exercise_ratings"] == [{"exercise_id": "Pushups", "name": "Push-Up", "rating": "down"}]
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
