from datetime import date as Date
from datetime import timedelta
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
