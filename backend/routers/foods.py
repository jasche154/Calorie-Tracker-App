import asyncio
import logging
import re
import threading
import time
from collections import defaultdict, deque
from datetime import date as Date
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from sqlalchemy import func
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, joinedload

import ai_access
import auth
import food_photo
from ai_provider import AIProviderError, get_ai_provider
from database import get_db
from food_provider import FoodProviderError, get_barcode_lookup, get_food_provider
from models import Food, FoodLog, SearchCache, User, utcnow
from routers.ai import one_at_a_time
from schemas import FoodIn, FoodOut, RecentFoodOut, SearchResult

router = APIRouter(prefix="/api/foods", tags=["foods"])
logger = logging.getLogger(__name__)

LOCAL_FALLBACK_LIMIT = 20
CACHE_TTL = timedelta(days=30)
MAX_RECENT_FOODS = 50
# [0-9], not \d: \d also matches digits of other scripts, which are different strings for the same code.
BARCODE_PATTERN = r"^[0-9]{8,14}$"
# Each lookup that reaches Open Food Facts holds a request thread and spends their goodwill,
# so one person only gets this many a minute. Kept in memory: it resets on restart and is
# per process, which is enough to stop a loop.
MAX_BARCODE_LOOKUPS_PER_MINUTE = 30
EAN13_DIGITS = 13
LOOKUP_WINDOW_SECONDS = 60
_recent_lookups: dict[int, deque[float]] = defaultdict(deque)
_lookups_lock = threading.Lock()

# Enough to choose from without turning a photo of a plate into five search pages.
MAX_PHOTO_CANDIDATES = 3
PHOTO_NOTICE = "AI-generated, check before you log"
NOT_A_PHOTO = "That file is not a JPEG, PNG or WebP photo."
PHOTO_TOO_BIG = f"That photo is too large. The limit is {food_photo.MAX_IMAGE_BYTES // (1024 * 1024)} MB."
NO_PHOTO = "No photo arrived. Choose it again."
PHOTO_TOO_SLOW = "That photo took too long to arrive. Try again on a better connection."
# A scaled-down photo is a few hundred kB; one still arriving after this is on a connection too poor
# to finish, or one that has gone silent while holding a place others are waiting for.
MAX_UPLOAD_SECONDS = 30
# People whose photo is arriving right now: one each and a few in all (see one_at_a_time), so that
# photos in transit cannot fill the server's memory or hold all its database connections.
_arriving: set[int] = set()
# These say that it counted: a photo is charged against the day whether or not it could be read.
PHOTO_COUNTED = f"It still counted as {ai_access.PHOTO_COST} of today's questions"
PHOTO_UNAVAILABLE = f"That photo could not be read just now. {PHOTO_COUNTED}, so wait a little while before you try again."
PHOTO_UNREADABLE = (
    f"Nothing could be read from that photo. {PHOTO_COUNTED}. Try a sharper, closer photo, or enter the food yourself."
)
PHOTO_LIMIT_REACHED = (
    f"Reading a photo counts as {ai_access.PHOTO_COST} of your {ai_access.MAX_QUESTIONS_PER_DAY} questions a day, "
    "and you have fewer than that left today. You can read one again tomorrow."
)
PHOTO_DAY_FULL = "No more photos can be read today. You can try again tomorrow."


def may_look_up(user_id: int) -> bool:
    # Routes run in a thread pool: without the lock two requests from one person could both
    # try to drop the same old entry.
    with _lookups_lock:
        now = time.monotonic()
        recent = _recent_lookups[user_id]
        while recent and now - recent[0] > LOOKUP_WINDOW_SECONDS:
            recent.popleft()
        if len(recent) >= MAX_BARCODE_LOOKUPS_PER_MINUTE:
            return False
        recent.append(now)
        return True


def normalize_query(query: str) -> str:
    return re.sub(r"\s+", " ", query.strip().lower())


def escape_like(text: str) -> str:
    """The text with LIKE's % and _ taken literally (pass escape="\\" to like/ilike)."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def name_pattern(query: str) -> str:
    """LIKE pattern for a name search, with the user's own % and _ taken literally."""
    return f"%{escape_like(query)}%"


def search_result(db: Session, user: User, query: str, source: str, foods: list[Food]) -> dict:
    """Put the user's own foods first: the external database never knows about them."""
    custom = (
        db.query(Food)
        .filter(Food.owner_id == user.id, Food.name.ilike(name_pattern(query), escape="\\"))
        .order_by(Food.id.desc())
        .limit(LOCAL_FALLBACK_LIMIT)
        .all()
    )
    return {"query": query, "source": source, "results": custom + [f for f in foods if f not in custom]}


def upsert_food(db: Session, data: dict) -> Food:
    existing = db.query(Food).filter_by(external_id=data["external_id"]).first()
    if existing:
        if existing.serving_g is None and data.get("serving_g"):
            # Stored before servings were kept: pick the serving up now.
            existing.serving_g, existing.serving_label = data["serving_g"], data.get("serving_label")
        return existing
    food = Food(**data, source="openfoodfacts")
    db.add(food)
    return food


@router.get("/search", response_model=SearchResult)
def search_foods(
    q: str = Query(min_length=2, max_length=100),
    user: User = Depends(auth.current_user),
    db: Session = Depends(get_db),
    provider=Depends(get_food_provider),
):
    """Serve from the local cache when this query was searched recently; otherwise
    call the external API once and store the products + query for next time."""
    query = normalize_query(q)
    cached = db.query(SearchCache).filter_by(query=query).first()
    # Rows without foods predate the "never cache an empty answer" rule; treat them as a miss.
    known = cached.foods if cached else []
    if known and utcnow() - cached.created_at < CACHE_TTL:
        return search_result(db, user, query, "cache", known)

    try:
        found = provider(query)
    except FoodProviderError:
        if known:  # expired results beat none
            return search_result(db, user, query, "cache", known)
        # API down — fall back to whatever matching foods we already have locally.
        local = (
            db.query(Food)
            # Shared foods and the person's own; never an unowned custom food (see auth.food_is_usable_by).
            .filter((Food.owner_id == user.id) | (Food.owner_id.is_(None) & (Food.source != auth.CUSTOM_SOURCE)))
            .filter(Food.name.ilike(name_pattern(query), escape="\\"))
            .limit(LOCAL_FALLBACK_LIMIT)
            .all()
        )
        if local:
            return search_result(db, user, query, "local", local)
        raise HTTPException(status_code=502, detail="Food database is unavailable, try again shortly") from None

    foods = [upsert_food(db, item) for item in found]
    if not foods:
        # An empty answer is never cached and never replaces results we already have:
        # one bad response would otherwise hide the term for good.
        return search_result(db, user, query, "cache" if known else "api", known)
    if cached:
        cached.foods, cached.created_at = foods, utcnow()
    else:
        db.add(SearchCache(query=query, foods=foods))
    db.commit()
    return search_result(db, user, query, "api", foods)


@router.get("/recent", response_model=list[RecentFoodOut])
def recent_foods(
    limit: int = Query(default=10, ge=1, le=MAX_RECENT_FOODS),
    user: User = Depends(auth.current_user),
    db: Session = Depends(get_db),
):
    """The foods this person logged last, newest first, each with the amount they last used."""
    last_entry_per_food = (
        db.query(func.max(FoodLog.id).label("id")).filter(FoodLog.user_id == user.id).group_by(FoodLog.food_id).subquery()
    )
    entries = (
        db.query(FoodLog)
        .join(last_entry_per_food, FoodLog.id == last_entry_per_food.c.id)
        .options(joinedload(FoodLog.food))
        .order_by(FoodLog.id.desc())
        .limit(limit)
    )
    return [{**FoodOut.model_validate(e.food).model_dump(), "last_grams": e.grams} for e in entries]


def stored_product(db: Session, code: str) -> Food | None:
    """A product already stored for this barcode. Open Food Facts files a 12-digit UPC under
    its 13-digit form (a leading 0), so the code as scanned and as stored can differ."""
    spellings = {code, code.zfill(EAN13_DIGITS), code.lstrip("0")}
    return db.query(Food).filter(Food.external_id.in_([f"off:{c}" for c in spellings if c])).first()


@router.get("/barcode/{code}", response_model=FoodOut)
def food_by_barcode(
    code: str = Path(pattern=BARCODE_PATTERN),
    user: User = Depends(auth.current_user),
    db: Session = Depends(get_db),
    lookup=Depends(get_barcode_lookup),
):
    stored = stored_product(db, code)
    if stored and stored.serving_g is not None:
        return stored  # already complete: no need to ask again
    if not may_look_up(user.id):
        if stored:
            return stored  # over the limit, but this one needs no lookup to answer
        raise HTTPException(status_code=429, detail="Too many barcode lookups. Try again in a minute.")
    try:
        found = lookup(code)
    except FoodProviderError:
        # A product scanned or searched before still works while the food database is down.
        if stored:
            return stored
        raise HTTPException(status_code=502, detail="Food database is unavailable, try again shortly") from None
    if found is None:
        # Open Food Facts no longer has it (deleted, merged, data removed): what was stored still stands.
        if stored:
            return stored
        raise HTTPException(status_code=404, detail="No product with usable nutrition data has that barcode")
    food = upsert_food(db, found)
    db.commit()
    db.refresh(food)
    return food


@router.post("", response_model=FoodOut, status_code=201)
def create_custom_food(body: FoodIn, user: User = Depends(auth.current_user), db: Session = Depends(get_db)):
    food = Food(**body.model_dump(), source="custom", owner_id=user.id)
    db.add(food)
    db.commit()
    db.refresh(food)
    return food


def room_for_a_photo(user: User = Depends(ai_access.require_opted_in), db: Session = Depends(get_db)) -> None:
    """Refuse before the photo is read when it could not be charged anyway: someone out of questions
    should not cost the server an upload. The route asks again, for good, when it charges."""
    today = Date.today()
    if ai_access.day_is_full(db, today, cost=ai_access.PHOTO_COST):
        raise HTTPException(status_code=429, detail=PHOTO_DAY_FULL)
    if not ai_access.has_room(db, user, today, cost=ai_access.PHOTO_COST):
        raise HTTPException(status_code=429, detail=PHOTO_LIMIT_REACHED)


async def read_photo(
    request: Request,
    kind: food_photo.Kind,  # named here too, so a request without a valid kind is refused before its photo is read
    user: User = Depends(ai_access.require_opted_in),
    _room: None = Depends(room_for_a_photo),
) -> tuple[str, bytearray]:
    """The request body as (media type, bytes) when it really is a photo of a kind and size we take.

    Held in memory only: it is never written to disk and never logged.
    """
    media_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    has_signature = food_photo.SIGNATURES.get(media_type)
    if has_signature is None:
        raise HTTPException(status_code=415, detail=NOT_A_PHOTO)
    declared = request.headers.get("content-length", "")
    # isascii: isdigit alone is also true for digits int() cannot read, such as "²".
    if declared.isascii() and declared.isdigit() and int(declared) > food_photo.MAX_IMAGE_BYTES:
        raise HTTPException(status_code=413, detail=PHOTO_TOO_BIG)
    photo = bytearray()
    try:
        # The time limit covers waiting as well as reading: a sender that goes quiet is cut off too.
        with one_at_a_time(user.id, _arriving):
            async with asyncio.timeout(MAX_UPLOAD_SECONDS):
                # The declared length can be missing or untrue, so the reading itself stops at the limit too.
                async for chunk in request.stream():
                    photo += chunk
                    if len(photo) > food_photo.MAX_IMAGE_BYTES:
                        raise HTTPException(status_code=413, detail=PHOTO_TOO_BIG)
    except TimeoutError:
        raise HTTPException(status_code=408, detail=PHOTO_TOO_SLOW) from None
    if not photo:
        raise HTTPException(status_code=400, detail=NO_PHOTO)
    if not has_signature(photo):
        raise HTTPException(status_code=415, detail=NOT_A_PHOTO)
    return media_type, photo


def candidates_for(db: Session, user: User, provider, name: str) -> list[dict] | None:
    """The first few foods the food search finds for a name the model gave: that is where the numbers
    come from. None when the food database could not be asked, which is not the same as no match."""
    try:
        found = search_foods(q=name, user=user, db=db, provider=provider)["results"]
    except (HTTPException, SQLAlchemyError) as exc:
        # The photo is already paid for, so one failed lookup must not lose the whole answer.
        db.rollback()
        logger.warning("Food lookup for an item from a photo failed: %s", type(exc).__name__)
        return None
    return [FoodOut.model_validate(food).model_dump() for food in found[:MAX_PHOTO_CANDIDATES]]


@router.post("/recognize")
def read_food_photo(
    kind: food_photo.Kind,
    user: User = Depends(ai_access.require_opted_in),  # before the photo: where AI is not available, nothing is read
    photo: tuple[str, bytearray] = Depends(read_photo),
    db: Session = Depends(get_db),
    ask=Depends(get_ai_provider),
    provider=Depends(get_food_provider),
) -> dict:
    """Read a photo of a nutrition label (a draft custom food) or of a meal (names, rough grams and matching
    foods). The photo and the reply are not stored or logged, and nothing is saved or logged to the diary:
    the person checks the result and does that themselves. For a meal, each name goes through the food
    search like a typed one, so the products found for it are kept in the shared search cache."""
    # Asked again here: the person may have opted out, or AI been switched off, while the photo arrived.
    if not ai_access.still_opted_in(db, user):
        raise HTTPException(status_code=403, detail=ai_access.NOT_OPTED_IN)
    today = Date.today()
    if ai_access.day_is_full(db, today, cost=ai_access.PHOTO_COST):
        raise HTTPException(status_code=429, detail=PHOTO_DAY_FULL)
    with one_at_a_time(user.id):
        # Counted before the call, and whether or not it succeeds: every call costs the operator money.
        if not ai_access.take_question(db, user, today, cost=ai_access.PHOTO_COST):
            raise HTTPException(status_code=429, detail=PHOTO_LIMIT_REACHED)
        try:
            reply = ask(food_photo.RULES[kind], food_photo.message_for(kind, *photo))
        except AIProviderError:
            raise HTTPException(status_code=502, detail=PHOTO_UNAVAILABLE) from None
    result = food_photo.label_draft(reply) if kind == "label" else food_photo.seen_foods(reply)
    if not result:
        logger.warning("Photo reply discarded: nothing usable for kind %s", kind)
        raise HTTPException(status_code=422, detail=PHOTO_UNREADABLE)
    if kind == "label":
        return {"kind": kind, "draft": result.model_dump(), "notice": PHOTO_NOTICE}
    items = []
    for seen in result:
        found = candidates_for(db, user, provider, seen.name)
        items.append(
            {"name": seen.name, "grams": round(seen.grams), "candidates": found or [], "lookup_failed": found is None}
        )
    return {"kind": kind, "items": items, "notice": PHOTO_NOTICE}
