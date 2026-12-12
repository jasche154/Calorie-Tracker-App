from datetime import date, timedelta

import pytest
from conftest import ADULT_BIRTH_DATE, PROFILE, USER_EMAIL, sign_in
from fastapi.testclient import TestClient

import auth
import settings
from main import app
from models import Food, FoodLog, LoginCode, Profile, User, UserSession, WeightEntry, utcnow

OTHER_EMAIL = "other@example.com"
RICE = {"name": "Rice", "calories": 130, "protein": 2.7, "carbs": 28, "fat": 0.3}


def birth_date_for_age(years: int) -> str:
    return (date.today() - timedelta(days=years * 365 + 10)).isoformat()


def count(session_factory, model) -> int:
    with session_factory() as db:
        return db.query(model).count()


def request_code(client, mailer, email=USER_EMAIL) -> str:
    assert client.post("/api/auth/request-code", json={"email": email}).status_code == 202
    return mailer.codes[email]


# --- signing up and in ---

def test_sign_up_sets_a_session_cookie_and_reports_who_you_are(anon_client, mailer):
    r = sign_in(anon_client, mailer, email="  User@Example.com ")
    assert r.status_code == 200
    assert r.json() == {"id": 1, "email": USER_EMAIL, "age": 30, "is_minor": False}
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie
    assert anon_client.get("/api/auth/me").json()["email"] == USER_EMAIL


def test_returning_user_signs_in_with_only_email_and_code(anon_client, mailer, session_factory):
    sign_in(anon_client, mailer)
    anon_client.post("/api/auth/logout")
    code = request_code(anon_client, mailer)
    r = anon_client.post("/api/auth/verify", json={"email": USER_EMAIL, "code": code})
    assert r.status_code == 200
    assert count(session_factory, User) == 1


@pytest.mark.parametrize("path, method", [
    ("/api/profile", "get"), ("/api/log?date=2026-10-01", "get"), ("/api/weights", "get"),
    ("/api/progress", "get"), ("/api/foods/search?q=rice", "get"), ("/api/auth/me", "get"),
    ("/api/account/export", "get"), ("/api/account", "delete"),
])
def test_everything_personal_needs_a_session(anon_client, path, method):
    assert getattr(anon_client, method)(path).status_code == 401


def test_codes_and_tokens_are_stored_only_as_hashes(anon_client, mailer, session_factory):
    code = request_code(anon_client, mailer)
    with session_factory() as db:
        assert db.query(LoginCode).one().code_hash != code
    token = sign_in(anon_client, mailer).cookies[auth.SESSION_COOKIE]
    with session_factory() as db:
        assert db.query(UserSession).one().token_hash == auth.hash_token(token) != token


# --- codes ---

def test_a_code_works_once(anon_client, mailer):
    code = request_code(anon_client, mailer)
    body = {"email": USER_EMAIL, "code": code, "birth_date": ADULT_BIRTH_DATE, "consent": True}
    assert anon_client.post("/api/auth/verify", json=body).status_code == 200
    assert anon_client.post("/api/auth/verify", json=body).status_code == 400


def test_wrong_codes_are_limited_and_then_even_the_right_one_fails(anon_client, mailer):
    code = request_code(anon_client, mailer)
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(auth.MAX_CODE_ATTEMPTS):
        r = anon_client.post("/api/auth/verify", json={"email": USER_EMAIL, "code": wrong})
        assert r.status_code == 400
    body = {"email": USER_EMAIL, "code": code, "birth_date": ADULT_BIRTH_DATE, "consent": True}
    assert anon_client.post("/api/auth/verify", json=body).status_code == 400


def test_code_expires(anon_client, mailer, monkeypatch):
    from routers import auth as auth_routes

    code = request_code(anon_client, mailer)
    later = utcnow() + auth.CODE_TTL + timedelta(seconds=1)
    monkeypatch.setattr(auth_routes, "utcnow", lambda: later)
    body = {"email": USER_EMAIL, "code": code, "birth_date": ADULT_BIRTH_DATE, "consent": True}
    assert anon_client.post("/api/auth/verify", json=body).status_code == 400


def test_code_for_one_email_does_not_open_another(anon_client, mailer):
    code = request_code(anon_client, mailer)
    other_code = request_code(anon_client, mailer, OTHER_EMAIL)
    if code != other_code:  # a one-in-a-million coincidence would make this test meaningless, not wrong
        assert anon_client.post("/api/auth/verify", json={"email": OTHER_EMAIL, "code": code}).status_code == 400


def test_requests_are_rate_limited_per_email(anon_client, mailer):
    for _ in range(auth.MAX_CODES_PER_EMAIL_FROM_ONE_IP):
        assert anon_client.post("/api/auth/request-code", json={"email": USER_EMAIL}).status_code == 202
    assert anon_client.post("/api/auth/request-code", json={"email": USER_EMAIL}).status_code == 429
    # Another address is not affected by this one's limit.
    assert anon_client.post("/api/auth/request-code", json={"email": OTHER_EMAIL}).status_code == 202


def browser_at(ip):
    """A separate browser (own cookies) calling from the given address, on the same database."""
    return TestClient(app, client=(ip, 50000))


def test_a_stranger_cannot_use_up_someone_elses_codes(anon_client, mailer):
    with browser_at("203.0.113.9") as stranger:
        for _ in range(auth.MAX_CODES_PER_EMAIL_FROM_ONE_IP):
            assert stranger.post("/api/auth/request-code", json={"email": USER_EMAIL}).status_code == 202
        assert stranger.post("/api/auth/request-code", json={"email": USER_EMAIL}).status_code == 429
    # The owner, calling from somewhere else, still gets a code and can sign in.
    assert sign_in(anon_client, mailer).status_code == 200


@pytest.mark.parametrize("address, key, shared", [
    ("203.0.113.5", "203.0.113.5", False),
    ("127.0.0.1", "127.0.0.1", True),
    ("::1", "::1", True),  # a local proxy over IPv6 is still a local proxy
    ("::ffff:127.0.0.1", "127.0.0.1", True),
    ("::ffff:203.0.113.5", "203.0.113.5", False),  # IPv4 clients on a dual-stack listener stay separate
    ("2001:db8:1:2:aaaa::9", "2001:db8:1:2::", False),
    ("testclient", "testclient", False),
    (None, None, True),
])
def test_rate_limit_key(address, key, shared):
    assert auth.rate_limit_key(address) == key
    assert auth.is_shared_address(auth.rate_limit_key(address)) is shared


def test_addresses_in_one_ipv6_site_count_as_one_caller(anon_client, mailer):
    for i in range(auth.MAX_CODES_PER_EMAIL_FROM_ONE_IP):
        with browser_at(f"2001:db8:1:2::{i + 1}") as browser:
            assert browser.post("/api/auth/request-code", json={"email": USER_EMAIL}).status_code == 202
    with browser_at("2001:db8:1:2:ffff::9") as same_site:
        assert same_site.post("/api/auth/request-code", json={"email": USER_EMAIL}).status_code == 429
    with browser_at("2001:db8:1:3::1") as another_site:
        assert another_site.post("/api/auth/request-code", json={"email": USER_EMAIL}).status_code == 202


def test_one_email_has_an_overall_cap_whatever_the_address(anon_client, mailer, monkeypatch):
    monkeypatch.setattr(auth, "MAX_CODES_PER_EMAIL", 3)
    for i in range(3):
        with browser_at(f"203.0.113.{i}") as browser:
            assert browser.post("/api/auth/request-code", json={"email": USER_EMAIL}).status_code == 202
    assert anon_client.post("/api/auth/request-code", json={"email": USER_EMAIL}).status_code == 429


def test_callers_behind_a_local_proxy_share_one_larger_allowance(mailer, anon_client, monkeypatch, caplog):
    monkeypatch.setattr(auth, "MAX_CODES_PER_IP", 2)
    monkeypatch.setattr(auth, "MAX_CODES_FROM_SHARED_ADDRESS", 4)
    monkeypatch.setattr(settings, "DEV_MODE", False)
    with browser_at("127.0.0.1") as behind_proxy, caplog.at_level("WARNING", logger="routers.auth"):
        for i in range(4):  # not held to the per-caller limit of 2...
            assert behind_proxy.post("/api/auth/request-code", json={"email": f"p{i}@example.com"}).status_code == 202
        # ...but not unlimited either.
        assert behind_proxy.post("/api/auth/request-code", json={"email": "p9@example.com"}).status_code == 429
    assert "not passing on the client address" in caplog.text


def test_a_code_only_works_in_the_browser_that_asked_for_it(anon_client, mailer):
    code = request_code(anon_client, mailer)
    body = {"email": USER_EMAIL, "code": code, "birth_date": ADULT_BIRTH_DATE, "consent": True}
    with browser_at("203.0.113.9") as elsewhere:
        # Right code, wrong browser. Nor can guessing from elsewhere use up the attempts.
        for _ in range(auth.MAX_CODE_ATTEMPTS + 1):
            assert elsewhere.post("/api/auth/verify", json=body).status_code == 400
    assert anon_client.post("/api/auth/verify", json=body).status_code == 200


def test_cookies_require_https_outside_dev_mode(anon_client, mailer, monkeypatch):
    monkeypatch.setattr(auth, "COOKIE_SECURE", True)
    r = anon_client.post("/api/auth/request-code", json={"email": USER_EMAIL})
    assert "secure" in r.headers["set-cookie"].lower()


def test_requests_are_rate_limited_per_address(anon_client, mailer, monkeypatch):
    monkeypatch.setattr(auth, "MAX_CODES_PER_IP", 2)
    for i in range(2):
        assert anon_client.post("/api/auth/request-code", json={"email": f"a{i}@example.com"}).status_code == 202
    assert anon_client.post("/api/auth/request-code", json={"email": "a9@example.com"}).status_code == 429


def test_same_answer_whether_or_not_the_account_exists(anon_client, mailer):
    sign_in(anon_client, mailer)
    known = anon_client.post("/api/auth/request-code", json={"email": USER_EMAIL})
    unknown = anon_client.post("/api/auth/request-code", json={"email": OTHER_EMAIL})
    assert (known.status_code, known.json()) == (unknown.status_code, unknown.json())


def test_ordinary_addresses_are_accepted(anon_client, mailer):
    for email in ("first.last+tag@sub.example.co", "a_b-c@example-site.org"):
        assert anon_client.post("/api/auth/request-code", json={"email": email}).status_code == 202


def test_mail_outage_is_reported_and_failed_sends_still_count(anon_client, mailer):
    mailer.fail = True
    for _ in range(auth.MAX_CODES_PER_EMAIL_FROM_ONE_IP):
        assert anon_client.post("/api/auth/request-code", json={"email": USER_EMAIL}).status_code == 502
    # Each failure cost a connection to the mail server, so the limit applies to them too.
    assert anon_client.post("/api/auth/request-code", json={"email": USER_EMAIL}).status_code == 429


def test_a_code_already_used_by_a_parallel_request_is_refused(anon_client, mailer, session_factory, monkeypatch):
    code = request_code(anon_client, mailer)
    real_match = auth.codes_match

    def used_elsewhere_meanwhile(login, email, given):
        # Both requests passed the check; the other one finished first.
        with session_factory() as db:
            db.query(LoginCode).delete()
            db.commit()
        return real_match(login, email, given)

    monkeypatch.setattr(auth, "codes_match", used_elsewhere_meanwhile)
    body = {"email": USER_EMAIL, "code": code, "birth_date": ADULT_BIRTH_DATE, "consent": True}
    assert anon_client.post("/api/auth/verify", json=body).status_code == 400
    assert count(session_factory, User) == 0  # nothing half-created
    assert count(session_factory, UserSession) == 0


@pytest.mark.parametrize("email", [
    "", "no-at-sign", "a@b", "two words@example.com",
    # Characters that would add recipients or break out of the To header:
    "x,victim@example.com", "x;victim@example.com", "a<b@example.com", 'a"b@example.com', "a@exa(mple).com",
    # Characters an old mail relay could read as routing:
    "a%victim.example@relay.example", "a!b@example.com", "a|b@example.com", "a/b@example.com",
    "me@localhost",
])
def test_bad_email_is_rejected(anon_client, email):
    assert anon_client.post("/api/auth/request-code", json={"email": email}).status_code == 422


# --- who may have an account ---

def test_unknown_email_without_a_birth_date_is_sent_to_sign_up_and_the_code_still_works(anon_client, mailer, session_factory):
    code = request_code(anon_client, mailer)
    assert anon_client.post("/api/auth/verify", json={"email": USER_EMAIL, "code": code}).status_code == 409
    assert count(session_factory, User) == 0
    body = {"email": USER_EMAIL, "code": code, "birth_date": ADULT_BIRTH_DATE, "consent": True}
    assert anon_client.post("/api/auth/verify", json=body).status_code == 200


def test_under_13_is_refused_and_nothing_is_kept(anon_client, mailer, session_factory):
    r = sign_in(anon_client, mailer, birth_date=birth_date_for_age(12))
    assert r.status_code == 403
    assert "set-cookie" not in r.headers
    assert count(session_factory, User) == 0
    assert count(session_factory, LoginCode) == 0


def test_under_13_refusal_does_not_reset_the_rate_limit(anon_client, mailer):
    for _ in range(auth.MAX_CODES_PER_EMAIL_FROM_ONE_IP - 1):
        request_code(anon_client, mailer)
    assert sign_in(anon_client, mailer, birth_date=birth_date_for_age(12)).status_code == 403
    # Four earlier requests still count; only the used code is gone.
    assert anon_client.post("/api/auth/request-code", json={"email": USER_EMAIL}).status_code == 202
    assert anon_client.post("/api/auth/request-code", json={"email": USER_EMAIL}).status_code == 429


@pytest.mark.parametrize("birth_date", ["1899-12-31", (date.today() + timedelta(days=1)).isoformat()])
def test_impossible_birth_dates_are_rejected(anon_client, mailer, session_factory, birth_date):
    assert sign_in(anon_client, mailer, birth_date=birth_date).status_code == 422
    assert count(session_factory, User) == 0


def test_a_very_old_person_can_still_use_the_calculator(anon_client, mailer):
    assert sign_in(anon_client, mailer, birth_date="1901-01-01").json()["age"] == auth.MAX_CALCULATOR_AGE
    saved = anon_client.put("/api/profile", json=PROFILE)
    assert saved.status_code == 200
    assert saved.json()["profile"]["age"] == auth.MAX_CALCULATOR_AGE
    assert anon_client.get("/api/account/export").status_code == 200


def test_thirteen_is_old_enough(anon_client, mailer):
    r = sign_in(anon_client, mailer, birth_date=birth_date_for_age(13))
    assert r.json()["age"] == 13 and r.json()["is_minor"] is True


def test_no_account_without_health_data_consent(anon_client, mailer, session_factory):
    assert sign_in(anon_client, mailer, consent=False).status_code == 422
    assert count(session_factory, User) == 0


def test_age_comes_from_the_birth_date_not_from_the_form(anon_client, mailer):
    sign_in(anon_client, mailer, birth_date=birth_date_for_age(16))
    saved = anon_client.put("/api/profile", json={**PROFILE, "age": 40}).json()
    assert saved["profile"]["age"] == 16
    # Under-18 rule from the calculator: a requested cut becomes maintenance.
    assert saved["targets"]["calories"]["value"] == saved["targets"]["tdee"]["value"]
    preview = anon_client.post("/api/targets/calculate", json={**PROFILE, "age": 40}).json()
    assert preview["calories"]["value"] == preview["tdee"]["value"]


@pytest.mark.parametrize("birth, today, expected", [
    (date(2000, 6, 15), date(2026, 6, 14), 25),
    (date(2000, 6, 15), date(2026, 6, 15), 26),
    (date(2004, 2, 29), date(2026, 2, 28), 21),
    (date(2004, 2, 29), date(2026, 3, 1), 22),
])
def test_age_on(birth, today, expected):
    assert auth.age_on(birth, today) == expected


# --- sessions ---

def test_logout_ends_the_session_even_if_the_cookie_is_replayed(anon_client, mailer):
    token = sign_in(anon_client, mailer).cookies[auth.SESSION_COOKIE]
    assert anon_client.post("/api/auth/logout").status_code == 204
    anon_client.cookies.set(auth.SESSION_COOKIE, token)
    assert anon_client.get("/api/auth/me").status_code == 401


def test_session_expires(client, monkeypatch):
    later = utcnow() + auth.SESSION_TTL + timedelta(seconds=1)
    monkeypatch.setattr(auth, "utcnow", lambda: later)
    assert client.get("/api/auth/me").status_code == 401


def test_made_up_cookie_is_not_a_session(anon_client):
    anon_client.cookies.set(auth.SESSION_COOKIE, "guess")
    assert anon_client.get("/api/auth/me").status_code == 401


# --- one person never sees another's data ---

@pytest.fixture
def other_client(client, mailer):
    """A second signed-in browser on the same database as `client`."""
    with TestClient(app) as second:
        assert sign_in(second, mailer, email=OTHER_EMAIL).status_code == 200
        yield second


def test_data_is_private_to_its_owner(client, other_client):
    client.put("/api/profile", json=PROFILE)
    food = client.post("/api/foods", json=RICE).json()
    entry = client.post("/api/log", json={"date": "2026-10-01", "food_id": food["id"], "grams": 200}).json()
    weight = client.post("/api/weights", json={"date": "2026-10-01", "weight_kg": 79}).json()

    assert other_client.get("/api/profile").status_code == 404
    assert other_client.get("/api/log", params={"date": "2026-10-01"}).json()["entries"] == []
    assert other_client.get("/api/weights").json() == []
    progress = other_client.get("/api/progress", params={"days": 7, "end": "2026-10-01"}).json()
    assert progress["targets"] is None
    assert all(day["calories"] is None and day["weight"] is None for day in progress["days"])
    names = [f["name"] for f in other_client.get("/api/foods/search", params={"q": "rice"}).json()["results"]]
    assert "Rice" not in names
    assert other_client.get("/api/account/export").json()["custom_foods"] == []

    # Nor change it.
    assert other_client.delete(f"/api/log/{entry['id']}").status_code == 404
    assert other_client.delete(f"/api/weights/{weight['id']}").status_code == 404
    assert other_client.post("/api/log", json={"date": "2026-10-01", "food_id": food["id"], "grams": 1}).status_code == 404
    assert len(client.get("/api/log", params={"date": "2026-10-01"}).json()["entries"]) == 1


def test_each_person_has_their_own_profile_and_weigh_in_per_day(client, other_client):
    client.put("/api/profile", json=PROFILE)
    other_client.put("/api/profile", json={**PROFILE, "weight_kg": 60})
    assert client.post("/api/weights", json={"date": "2026-10-01", "weight_kg": 81}).status_code == 201
    assert other_client.post("/api/weights", json={"date": "2026-10-01", "weight_kg": 61}).status_code == 201
    assert client.get("/api/profile").json()["profile"]["weight_kg"] == 81
    assert other_client.get("/api/profile").json()["profile"]["weight_kg"] == 61


def test_offline_search_does_not_leak_other_peoples_foods(client, other_client, provider):
    client.post("/api/foods", json=RICE)
    provider.fail = True
    assert other_client.get("/api/foods/search", params={"q": "rice"}).status_code == 502
    assert client.get("/api/foods/search", params={"q": "rice"}).json()["source"] == "local"


# --- export, delete, and data from before accounts ---

def test_export_has_everything_and_delete_removes_it(client, other_client, session_factory):
    client.put("/api/profile", json=PROFILE)
    food = client.post("/api/foods", json=RICE).json()
    client.post("/api/log", json={"date": "2026-10-01", "food_id": food["id"], "grams": 200})
    client.post("/api/weights", json={"date": "2026-10-01", "weight_kg": 79})
    other_client.put("/api/profile", json=PROFILE)

    export = client.get("/api/account/export").json()
    assert export["account"]["email"] == USER_EMAIL
    assert export["profile"]["weight_kg"] == 79
    assert export["profile"]["age"] == 30  # from the birth date, like everywhere else
    assert [w["weight_kg"] for w in export["weights"]] == [79]
    assert export["food_log"][0]["food"]["name"] == "Rice"
    assert [f["name"] for f in export["custom_foods"]] == ["Rice"]

    assert client.delete("/api/account").status_code == 204
    assert client.get("/api/auth/me").status_code == 401
    with session_factory() as db:
        assert [u.email for u in db.query(User)] == [OTHER_EMAIL]
        assert db.query(Profile).count() == 1  # the other person's
        for model in (FoodLog, WeightEntry, Food):
            assert db.query(model).count() == 0
        assert db.query(UserSession).count() == 1


def add_data_from_before_accounts(session_factory):
    with session_factory() as db:
        db.add(Profile(**PROFILE))
        db.add(Food(id=1, name="Old custom", source="custom", calories=100, protein=1, carbs=1, fat=1))
        db.add(FoodLog(date=date(2026, 10, 1), food_id=1, grams=100))
        db.add(WeightEntry(date=date(2026, 10, 1), weight_kg=80))
        db.commit()


def test_on_a_server_the_first_visitor_does_not_get_the_existing_data(anon_client, mailer, provider, session_factory, monkeypatch):
    add_data_from_before_accounts(session_factory)
    monkeypatch.setattr(settings, "DEV_MODE", False)
    monkeypatch.setattr(settings, "ADOPT_EXISTING_DATA_FOR", OTHER_EMAIL)

    sign_in(anon_client, mailer)
    assert anon_client.get("/api/profile").status_code == 404
    assert anon_client.get("/api/weights").json() == []
    # The old custom food has no owner, but that does not make it a shared food.
    assert anon_client.post("/api/log", json={"date": "2026-10-01", "food_id": 1, "grams": 100}).status_code == 404
    provider.fail = True
    assert anon_client.get("/api/foods/search", params={"q": "old custom"}).status_code == 502
    provider.fail = False

    # The address the operator named gets it, even though it is not the first account.
    with TestClient(app) as owner:
        sign_in(owner, mailer, email=OTHER_EMAIL)
        assert owner.get("/api/profile").json()["profile"]["weight_kg"] == 80
        assert len(owner.get("/api/weights").json()) == 1


def test_adopting_old_data_never_collides_with_what_the_owner_already_has(anon_client, mailer, session_factory, monkeypatch):
    add_data_from_before_accounts(session_factory)  # a profile at 80 kg and a weigh-in on 2026-10-01
    monkeypatch.setattr(settings, "DEV_MODE", False)
    sign_in(anon_client, mailer)
    anon_client.put("/api/profile", json={**PROFILE, "weight_kg": 70})
    anon_client.post("/api/weights", json={"date": "2026-10-01", "weight_kg": 70})
    with session_factory() as db:
        db.add(WeightEntry(date=date(2026, 9, 1), weight_kg=82))  # an old weigh-in on a day the owner has not logged
        db.commit()

    monkeypatch.setattr(settings, "ADOPT_EXISTING_DATA_FOR", USER_EMAIL)
    anon_client.post("/api/auth/logout")
    code = request_code(anon_client, mailer)
    # Used to fail on the unique profile and weigh-in-per-day rules, at every sign-in.
    assert anon_client.post("/api/auth/verify", json={"email": USER_EMAIL, "code": code}).status_code == 200

    assert anon_client.get("/api/profile").json()["profile"]["weight_kg"] == 70  # their own profile stays
    weights = {w["date"]: w["weight_kg"] for w in anon_client.get("/api/weights").json()}
    assert weights == {"2026-09-01": 82, "2026-10-01": 70}  # the free day adopted, the clash left alone
    assert len(anon_client.get("/api/log", params={"date": "2026-10-01"}).json()["entries"]) == 1


def test_owner_named_after_their_account_exists_gets_the_data_at_the_next_sign_in(anon_client, mailer, session_factory, monkeypatch):
    add_data_from_before_accounts(session_factory)
    monkeypatch.setattr(settings, "DEV_MODE", False)
    sign_in(anon_client, mailer)
    assert anon_client.get("/api/profile").status_code == 404

    monkeypatch.setattr(settings, "ADOPT_EXISTING_DATA_FOR", USER_EMAIL)
    anon_client.post("/api/auth/logout")
    code = request_code(anon_client, mailer)
    anon_client.post("/api/auth/verify", json={"email": USER_EMAIL, "code": code})
    assert anon_client.get("/api/profile").json()["profile"]["weight_kg"] == 80


def test_first_account_adopts_data_from_before_accounts_and_the_second_does_not(anon_client, mailer, session_factory):
    add_data_from_before_accounts(session_factory)

    sign_in(anon_client, mailer)
    assert anon_client.get("/api/profile").json()["profile"]["weight_kg"] == 80
    assert len(anon_client.get("/api/log", params={"date": "2026-10-01"}).json()["entries"]) == 1
    assert len(anon_client.get("/api/weights").json()) == 1

    with TestClient(app) as second:
        sign_in(second, mailer, email=OTHER_EMAIL)
        assert second.get("/api/profile").status_code == 404
        assert second.get("/api/weights").json() == []
