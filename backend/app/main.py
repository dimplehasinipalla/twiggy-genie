"""FastAPI application: Twiggy Commerce API (and, from Day 3, the /mcp endpoint)."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import func, select

from app.config import CORS_ORIGINS
from app.db import Base, SessionLocal, engine
from app.deps import DbSession
from app.errors import DomainError
from app.models import Dish, Restaurant
from app.routers import auth, commerce
from app.routers import eval as eval_router
from app.seed import seed


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    # Create tables and load the dataset on startup, so a fresh deploy works with no manual steps.
    # Trade-off: no migrations (Alembic) yet; fine while the schema is still changing daily.
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        seed(db)
    yield


app = FastAPI(title="Twiggy Commerce API", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(eval_router.router)
app.include_router(commerce.router)


@app.exception_handler(DomainError)
async def domain_error_handler(_: Request, exc: DomainError) -> JSONResponse:
    # Business-rule failures (allergen conflict, closed restaurant, ...) become clear JSON errors.
    return JSONResponse(status_code=exc.http_status, content=exc.to_dict())


@app.get("/health", tags=["meta"])
def health(db: DbSession) -> dict:
    return {
        "status": "ok",
        "restaurants": db.scalar(select(func.count()).select_from(Restaurant)),
        "dishes": db.scalar(select(func.count()).select_from(Dish)),
    }
