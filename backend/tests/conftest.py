import importlib
import os
import sys
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Query, sessionmaker
from sqlalchemy.pool import StaticPool

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
os.environ.setdefault("DATABASE_URL", "sqlite://")
# Tests talk plain http to the app, like local development.
os.environ.setdefault("DEV_MODE", "1")
# No background thread and no calls to PubMed while testing.
os.environ["EVIDENCE_REFRESH"] = "off"
# The AI section is off unless a test switches it on, whatever the machine running the tests has set.
os.environ["AI_FEATURES"] = "off"
os.environ.pop("ANTHROPIC_API_KEY", None)

from ai_provider import AIProviderError, get_ai_provider
from database import Base, enable_foreign_keys, get_db
from food_provider import FoodProviderError, get_barcode_lookup, get_food_provider
from mailer import MailError, get_mailer
from main import app

FAKE_FOODS = [
    {"external_id": "off:1", "name": "Greek Yogurt", "brand": "Fage", "calories": 97,
     "protein": 9, "carbs": 3.9, "fat": 5, "fiber": 0},
    {"external_id": "off:2", "name": "Greek Yogurt 0%", "brand": "Chobani", "calories": 59,
     "protein": 10, "carbs": 3.6, "fat": 0.4, "fiber": 0},
]


class FakeProvider:
    def __init__(self):
        self.calls: list[str] = []
        self.fail = False
        self.foods = FAKE_FOODS

    def __call__(self, query: str) -> list[dict]:
        self.calls.append(query)
        if self.fail:
            raise FoodProviderError("down")
        return [dict(f) for f in self.foods]

    def lookup(self, code: str) -> dict | None:
        """Barcode lookup: finds the fake food whose id is that barcode."""
        self.calls.append(code)
        if self.fail:
            raise FoodProviderError("down")
        return next((dict(f) for f in self.foods if f["external_id"] == f"off:{code}"), None)


class FakeCoach:
    """Stands in for Claude: records what it was sent; `fail` simulates an outage."""

    def __init__(self):
        self.calls: list[dict] = []
        self.fail = False
        self.reply = "Add a pot of yogurt to breakfast."
        self.before_answering = None  # called while the question is "at the provider"

    def __call__(self, system: str, content: str) -> str:
        self.calls.append({"system": system, "content": content})
        if self.before_answering:
            self.before_answering()
        if self.fail:
            raise AIProviderError("down")
        return self.reply


class FakeMailer:
    """Collects the codes instead of sending them; `fail` simulates a mail outage."""

    def __init__(self):
        self.codes: dict[str, str] = {}
        self.fail = False

    def __call__(self, email: str, code: str) -> None:
        if self.fail:
            raise MailError("down")
        self.codes[email] = code


# About 30 years ago, so the signed-in test user is the same age as PROFILE.
ADULT_BIRTH_DATE = (date.today() - timedelta(days=30 * 365 + 10)).isoformat()
USER_EMAIL = "user@example.com"
OTHER_EMAIL = "other@example.com"


def sign_in(client, mailer, email=USER_EMAIL, birth_date=ADULT_BIRTH_DATE, consent=True):
    """Go through the real sign-in flow; returns the verify response."""
    assert client.post("/api/auth/request-code", json={"email": email}).status_code == 202
    body = {"email": email, "code": mailer.codes[email.strip().lower()], "birth_date": birth_date, "consent": consent}
    return client.post("/api/auth/verify", json=body)


@pytest.fixture
def provider():
    return FakeProvider()


@pytest.fixture
def mailer():
    return FakeMailer()


@pytest.fixture
def coach():
    return FakeCoach()


@pytest.fixture
def session_factory():
    """Sessions on the same in-memory database the client uses, for rows no endpoint can create."""
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    event.listen(engine, "connect", enable_foreign_keys)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False)


@pytest.fixture
def anon_client(provider, mailer, coach, session_factory):
    """A browser that has not signed in."""
    def override_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_food_provider] = lambda: provider
    app.dependency_overrides[get_barcode_lookup] = lambda: provider.lookup
    app.dependency_overrides[get_mailer] = lambda: mailer
    app.dependency_overrides[get_ai_provider] = lambda: coach
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def client(anon_client, mailer):
    """Signed in as a 30-year-old, which is what almost every test needs."""
    assert sign_in(anon_client, mailer).status_code == 200
    return anon_client


@pytest.fixture
def other_client(client, mailer):
    """A second signed-in browser on the same database as `client`."""
    with TestClient(app) as second:
        assert sign_in(second, mailer, email=OTHER_EMAIL).status_code == 200
        yield second


def lose_next_lookup(monkeypatch, model):
    """Make the next lookup of `model` miss, as it does for the request that loses a race."""
    real_first = Query.first
    state = {"missed": False}

    def first(self):
        if not state["missed"] and self.column_descriptions[0]["entity"] is model:
            state["missed"] = True
            return None
        return real_first(self)

    monkeypatch.setattr(Query, "first", first)


PROFILE = {
    "sex": "male", "age": 30, "height_cm": 180, "weight_kg": 80,
    "activity": "moderate", "goal": "cut", "pace": "moderate",
}


def code_constant(path: str):
    """The value in code that a guideline's `constant` names (the notation is in guidelines.py)."""
    parts = path.split(".")
    module = importlib.import_module(parts.pop(0) if parts[0].islower() else "calculator")
    value = getattr(module, parts.pop(0))
    for part in parts:
        value = value[int(part)] if isinstance(value, tuple) else value[part]
    return value


def agrees_with_code(value: float, constant) -> bool:
    """Equal to the constant, or inside it when the code holds a (low, high) pair."""
    low, high = constant if isinstance(constant, tuple) else (constant, constant)
    return low <= value <= high
