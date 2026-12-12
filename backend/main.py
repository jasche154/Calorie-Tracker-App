import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError

import evidence_scheduler
import migrate
from database import engine
from routers import ai, checkin, foods, logs, profile, recipes, training, workout_log
from routers import auth as auth_routes
from routers import evidence as evidence_routes

logger = logging.getLogger(__name__)

FRONTEND_ORIGINS = os.getenv("FRONTEND_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",")

migrate.upgrade(engine)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    # Returns at once: the weekly evidence refresh runs in its own thread, never in a request.
    stop_evidence_refresh = evidence_scheduler.start()
    yield
    stop_evidence_refresh.set()


app = FastAPI(title="Calorie Tracker API", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=FRONTEND_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(auth_routes.router)
app.include_router(profile.router)
app.include_router(foods.router)
app.include_router(logs.router)
app.include_router(evidence_routes.router)
app.include_router(training.router)
app.include_router(workout_log.router)
app.include_router(recipes.router)
app.include_router(checkin.router)
app.include_router(ai.router)


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok"}


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    # Don't echo the rejected input back: a NaN or Infinity in it cannot be
    # serialized, which turned the 422 into a 500.
    errors = [{k: v for k, v in e.items() if k not in ("input", "ctx")} for e in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": jsonable_encoder(errors)})


@app.exception_handler(IntegrityError)
async def write_conflict(request: Request, exc: IntegrityError) -> JSONResponse:
    # Two requests wrote the same row at once (double submit, two tabs): the first one won.
    logger.warning("Write conflict on %s %r: %s", request.method, request.url.path, exc.orig)
    return JSONResponse(
        status_code=409,
        content={"detail": "That was saved by another request at the same moment. Refresh to see it."},
    )
