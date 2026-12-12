from datetime import date, datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Table,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from database import Base


def utcnow() -> datetime:
    """Current time as naive UTC, which is how SQLite stores every datetime here."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


search_cache_foods = Table(
    "search_cache_foods",
    Base.metadata,
    Column("search_id", ForeignKey("search_cache.id"), primary_key=True),
    Column("food_id", ForeignKey("foods.id"), primary_key=True),
)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True, index=True)
    birth_date: Mapped[date] = mapped_column(Date)
    # When the person agreed to the app storing their weight, intake and goals.
    consented_at: Mapped[datetime] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class LoginCode(Base):
    """A one-time sign-in code that was emailed. Only its hash is kept."""

    __tablename__ = "login_codes"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254), index=True)
    code_hash: Mapped[str] = mapped_column(String(64))
    # Hash of a cookie set in the browser that asked for the code: only that browser can use it.
    request_hash: Mapped[str] = mapped_column(String(64), index=True)
    ip: Mapped[str | None] = mapped_column(String(45), index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime)


class UserSession(Base):
    """A signed-in browser. Only the hash of the cookie value is kept."""

    __tablename__ = "sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    user: Mapped[User] = relationship()


# user_id / owner_id are nullable only for rows from before accounts existed;
# the first account created adopts them (auth.adopt_rows_from_before_accounts).


class Profile(Base):
    __tablename__ = "profile"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), unique=True)
    sex: Mapped[str] = mapped_column(String(10))
    age: Mapped[int] = mapped_column(Integer)
    height_cm: Mapped[float] = mapped_column(Float)
    weight_kg: Mapped[float] = mapped_column(Float)
    activity: Mapped[str] = mapped_column(String(20))
    goal: Mapped[str] = mapped_column(String(10))
    pace: Mapped[str] = mapped_column(String(12), default="moderate")


class Food(Base):
    __tablename__ = "foods"

    id: Mapped[int] = mapped_column(primary_key=True)
    external_id: Mapped[str | None] = mapped_column(String(64), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200))
    brand: Mapped[str | None] = mapped_column(String(200))
    source: Mapped[str] = mapped_column(String(20), default="openfoodfacts")
    # Set for custom foods, which only their creator can see. Shared foods have no owner.
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    # All nutrient values are per 100 g.
    calories: Mapped[float] = mapped_column(Float, default=0)
    protein: Mapped[float] = mapped_column(Float, default=0)
    carbs: Mapped[float] = mapped_column(Float, default=0)
    fat: Mapped[float] = mapped_column(Float, default=0)
    fiber: Mapped[float] = mapped_column(Float, default=0)
    # One serving in grams and the pack's own wording for it; unknown for most foods.
    serving_g: Mapped[float | None] = mapped_column(Float)
    serving_label: Mapped[str | None] = mapped_column(String(100))


class SearchCache(Base):
    __tablename__ = "search_cache"

    id: Mapped[int] = mapped_column(primary_key=True)
    query: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    foods: Mapped[list[Food]] = relationship(secondary=search_cache_foods)


class FoodLog(Base):
    __tablename__ = "food_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    date: Mapped[date] = mapped_column(Date, index=True)
    food_id: Mapped[int] = mapped_column(ForeignKey("foods.id"))
    grams: Mapped[float] = mapped_column(Float)
    food: Mapped[Food] = relationship()


class WeightEntry(Base):
    __tablename__ = "weights"
    # One weigh-in per person per day.
    __table_args__ = (UniqueConstraint("user_id", "date"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    date: Mapped[date] = mapped_column(Date, index=True)
    weight_kg: Mapped[float] = mapped_column(Float)


class TrainingPrefs(Base):
    """What the person said they want from the app. No row means they were never asked or skipped."""

    __tablename__ = "training_prefs"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), unique=True)
    focus: Mapped[str] = mapped_column(String(12))
    experience: Mapped[str] = mapped_column(String(12))
    days_per_week: Mapped[int] = mapped_column(Integer)
    equipment: Mapped[list] = mapped_column(JSON)


class ExercisePref(Base):
    """A thumbs up or down on one exercise of the library (ids from data/exercises.json)."""

    __tablename__ = "exercise_prefs"
    __table_args__ = (UniqueConstraint("user_id", "exercise_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    exercise_id: Mapped[str] = mapped_column(String(100))
    liked: Mapped[bool] = mapped_column(Boolean)


class WorkoutPlan(Base):
    """The person's current plan, kept so it is the same on every visit."""

    __tablename__ = "workout_plans"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), unique=True)
    # What the plan was built from; when these no longer match, the plan is rebuilt.
    inputs: Mapped[dict] = mapped_column(JSON)
    plan: Mapped[dict] = mapped_column(JSON)
    # Per slot id, every exercise already shown there, so a swap never offers one twice.
    offered: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class WorkoutSession(Base):
    __tablename__ = "workout_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    date: Mapped[date] = mapped_column(Date, index=True)
    # The plan day it was logged against; plans change, so this is a label, not a reference.
    day_name: Mapped[str | None] = mapped_column(String(60))
    # [{"exercise_id": str, "sets": [{"weight_kg": float | None, "reps": int}]}], weights in kg.
    exercises: Mapped[list] = mapped_column(JSON)


class RecipePreference(Base):
    """A thumbs up or down on one recipe of the built-in library. No row means no opinion."""

    __tablename__ = "recipe_preferences"
    __table_args__ = (UniqueConstraint("user_id", "recipe_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    recipe_id: Mapped[str] = mapped_column(String(64))
    liked: Mapped[bool] = mapped_column(Boolean)


class RecipeSettings(Base):
    """What a person set once for every recipe suggestion: one row each, lists of ids."""

    __tablename__ = "recipe_settings"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), unique=True)
    diet: Mapped[list] = mapped_column(JSON, default=list)
    exclude_ingredients: Mapped[list] = mapped_column(JSON, default=list)
    styles: Mapped[list] = mapped_column(JSON, default=list)


class AiSettings(Base):
    """A person's choice about the AI features, and how many questions they asked today.

    The row outlives opting out (consented_at goes back to None) so that opting out and in again
    does not reset the day's count. No question or answer is ever stored.
    """

    __tablename__ = "ai_settings"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), unique=True)
    # When the person agreed to what they enter being sent to Anthropic; None = not opted in.
    consented_at: Mapped[datetime | None] = mapped_column(DateTime)
    # sha256 of the disclosure text they agreed to; a changed text means asking again.
    disclosure_hash: Mapped[str | None] = mapped_column(String(64))
    usage_date: Mapped[date | None] = mapped_column(Date)
    usage_count: Mapped[int] = mapped_column(Integer, default=0)


# --- evidence library: shared by everyone, nothing here belongs to a user -------------------------


class PaperTopic(Base):
    """A topic search that found the paper. One paper can turn up under several topics."""

    __tablename__ = "paper_topics"

    paper_id: Mapped[int] = mapped_column(ForeignKey("papers.id"), primary_key=True)
    topic: Mapped[str] = mapped_column(String(40), primary_key=True, index=True)


class Paper(Base):
    """A PubMed record the weekly refresh found. Metadata and links only: abstracts can be
    publisher copyright and are never stored."""

    __tablename__ = "papers"

    id: Mapped[int] = mapped_column(primary_key=True)
    pmid: Mapped[str] = mapped_column(String(16), unique=True, index=True)
    title: Mapped[str] = mapped_column(Text)
    journal: Mapped[str | None] = mapped_column(String(300))
    year: Mapped[int | None] = mapped_column(Integer)
    published: Mapped[date | None] = mapped_column(Date, index=True)
    publication_types: Mapped[list] = mapped_column(JSON)
    doi: Mapped[str | None] = mapped_column(String(200))
    url: Mapped[str] = mapped_column(String(100))
    # From evidence.screen(): guideline | meta_analysis | systematic_review, or None when turned away.
    tier: Mapped[str | None] = mapped_column(String(20))
    # accepted | rejected (never passed screening) | retracted (was accepted, since retracted or flagged)
    # | gone (was accepted, PubMed stopped returning it)
    status: Mapped[str] = mapped_column(String(10), index=True)
    reasons: Mapped[list] = mapped_column(JSON)  # evidence.REASON_* codes; empty when accepted
    first_seen_at: Mapped[datetime] = mapped_column(DateTime)
    last_checked_at: Mapped[datetime] = mapped_column(DateTime)
    # Re-checks in a row that PubMed did not answer for this paper; back to 0 as soon as it does.
    missing_runs: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    topic_links: Mapped[list[PaperTopic]] = relationship(cascade="all, delete-orphan", lazy="selectin")

    @property
    def topics(self) -> list[str]:
        return sorted(link.topic for link in self.topic_links)


class RefreshRun(Base):
    """One run of the library refresh and everything it did."""

    __tablename__ = "refresh_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    # running | ok | partial (something failed, e.g. a topic or the re-check) | failed (nothing could be searched)
    status: Mapped[str] = mapped_column(String(10))
    topics: Mapped[dict] = mapped_column(JSON)  # {topic: {"found": n, "accepted": n, "rejected": n}}
    errors: Mapped[list] = mapped_column(JSON)
    rechecked: Mapped[int] = mapped_column(Integer, default=0)
    retracted: Mapped[int] = mapped_column(Integer, default=0)
    # Accepted papers PubMed did not return when re-checked.
    not_found: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # Topics whose search stopped at the paging cap, so some matches were never read.
    capped: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")


class GuidelineChange(Base):
    """Audit trail: every change to a number the app gives people. Written only by
    guideline_audit.apply_guideline_update, after guidelines.propose_update allowed it."""

    __tablename__ = "guideline_changes"

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(80), index=True)
    old_value: Mapped[float] = mapped_column(Float)
    new_value: Mapped[float] = mapped_column(Float)
    changed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    why: Mapped[str] = mapped_column(Text)
    source_pmids: Mapped[list] = mapped_column(JSON)
