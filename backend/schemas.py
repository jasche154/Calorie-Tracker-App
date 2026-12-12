from datetime import date as Date
from datetime import datetime, timedelta
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

Sex = Literal["male", "female"]
Activity = Literal["sedentary", "light", "moderate", "active", "very_active"]
Goal = Literal["cut", "maintain", "bulk"]
Pace = Literal["slow", "moderate", "aggressive"]

EARLIEST_DATE = Date(2000, 1, 1)
MAX_LOG_GRAMS = 5000
MAX_SERVING_G = 2000
SERVING_LABEL_LENGTH = 100


def _check_date(value: Date) -> Date:
    # One day of slack: the browser's local date can be ahead of the server's.
    if not EARLIEST_DATE <= value <= Date.today() + timedelta(days=1):
        raise ValueError("Date must be from 2000-01-01 to tomorrow")
    return value


# A future-dated weigh-in would stay "newest" forever and pin the profile weight.
LogDate = Annotated[Date, AfterValidator(_check_date)]


class ProfileIn(BaseModel):
    sex: Sex
    age: int = Field(ge=13, le=100)
    height_cm: float = Field(ge=100, le=250)
    weight_kg: float = Field(ge=30, le=350)
    activity: Activity
    goal: Goal
    pace: Pace = "moderate"


class ProfileOut(ProfileIn):
    model_config = ConfigDict(from_attributes=True)
    id: int


class FoodIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    brand: str | None = Field(default=None, max_length=200)
    calories: float = Field(ge=0, le=900)
    protein: float = Field(ge=0, le=100)
    carbs: float = Field(ge=0, le=100)
    fat: float = Field(ge=0, le=100)
    fiber: float = Field(default=0, ge=0, le=100)
    # Optional: what one serving weighs and what the pack calls it ("1 pot (150 g)").
    serving_g: float | None = Field(default=None, gt=0, le=MAX_SERVING_G)
    serving_label: str | None = Field(default=None, max_length=SERVING_LABEL_LENGTH)


class FoodOut(FoodIn):
    model_config = ConfigDict(from_attributes=True)
    id: int
    source: str


class RecentFoodOut(FoodOut):
    last_grams: float


class SearchResult(BaseModel):
    query: str
    source: Literal["cache", "api", "local"]
    results: list[FoodOut]


class LogIn(BaseModel):
    date: LogDate
    food_id: int
    grams: float = Field(gt=0, le=MAX_LOG_GRAMS)


class LogEdit(BaseModel):
    """Only the fields that are sent change."""

    date: LogDate | None = None
    grams: float | None = Field(default=None, gt=0, le=MAX_LOG_GRAMS)


class WeightIn(BaseModel):
    date: LogDate
    weight_kg: float = Field(ge=30, le=350)


class WeightOut(BaseModel):
    # Not derived from WeightIn: rows saved before the date check must still be listable.
    model_config = ConfigDict(from_attributes=True)
    id: int
    date: Date
    weight_kg: float


# --- evidence library ---


class SourceOut(BaseModel):
    pmid: str
    title: str
    journal: str | None
    year: int | None
    tier: str
    url: str


class GuidelineOut(BaseModel):
    key: str
    topic: str
    value: float
    unit: str
    safe_min: float
    safe_max: float
    summary: str
    applies_to: Literal["adults", "minors", "all"]
    # "cited": backed by the listed sources. "convention": a rule of thumb with no single study behind it.
    evidence: Literal["cited", "convention"]
    sources: list[SourceOut]


class PaperOut(BaseModel):
    """Metadata and links only; abstract text is never stored or returned."""

    model_config = ConfigDict(from_attributes=True)
    pmid: str
    title: str
    journal: str | None
    year: int | None
    published: Date | None
    publication_types: list[str]
    doi: str | None
    url: str
    tier: str | None
    topics: list[str]


class PaperPage(BaseModel):
    total: int
    limit: int
    offset: int
    papers: list[PaperOut]


class TopicCount(BaseModel):
    topic: str
    papers: int


class ReasonCount(BaseModel):
    reason: str
    papers: int


class TurnedAway(BaseModel):
    total: int
    reasons: list[ReasonCount]


class EvidenceStatus(BaseModel):
    # The last refresh in which everything worked. The last attempt is reported separately,
    # so a library that keeps failing to update does not look up to date.
    last_refreshed_at: datetime | None
    # The last attempt that has ended, so its findings stay up while a retry runs.
    last_attempt_at: datetime | None
    last_attempt_status: Literal["ok", "partial", "failed"] | None
    failing_topics: list[str]  # could not be searched
    capped_topics: list[str]  # searched, but there were more results than one search reads
    papers: int
    topics: list[TopicCount]
    turned_away: TurnedAway
    screening: str
    credit: str
