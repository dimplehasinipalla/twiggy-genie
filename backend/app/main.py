"""FastAPI application: the Twiggy Commerce API, the /mcp endpoint and (later) the Genie chat."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, select
from starlette.routing import Route

from app.config import BASE_DIR, CORS_ORIGINS
from app.db import Base, SessionLocal, engine
from app.deps import DbSession
from app.errors import DomainError
from app.keepalive import keep_awake, keepalive_url
from app.mcp_server import MCPEndpoint, mcp
from app.models import Dish, Restaurant
from app.routers import auth, chat, commerce
from app.routers import eval as eval_router
from app.seed import seed


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    # Create tables and load the dataset on startup, so a fresh deploy works with no manual steps.
    # Trade-off: no migrations (Alembic) yet; fine while the schema is still changing daily.
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        seed(db)
    # Free Render instances sleep after 15 idle minutes; ping ourselves so /mcp stays fast.
    url = keepalive_url()
    pinger = asyncio.create_task(keep_awake(url)) if url else None
    # The MCP session manager must run for the whole life of the app.
    try:
        async with mcp.session_manager.run():
            yield
    finally:
        if pinger:
            pinger.cancel()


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
app.include_router(chat.router)

# Exactly /mcp (no trailing-slash redirect, which some MCP clients won't follow for a POST).
app.router.routes.append(Route("/mcp", endpoint=MCPEndpoint(), methods=["GET", "POST", "DELETE"]))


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


class FreshStaticFiles(StaticFiles):
    """The web app's files, re-checked by the browser on every load ("no-cache" still uses the
    ETag, so an unchanged file costs a 304). Without it a browser could keep running an old
    app.js against a newer server after a deploy."""

    async def get_response(self, path: str, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


# Genie web app. Mounted last, so every API route above takes precedence.
app.mount("/", FreshStaticFiles(directory=BASE_DIR / "app" / "static", html=True), name="genie")
