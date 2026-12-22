"""Database engine, session factory and the declarative base for models."""

from collections.abc import Iterator
from datetime import UTC, datetime

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app import timing
from app.config import DATABASE_URL


class Base(DeclarativeBase):
    pass


def utcnow() -> datetime:
    """Current UTC time without tzinfo.

    SQLite drops timezone info when it stores a datetime, Postgres keeps it.
    Storing naive UTC everywhere means comparisons behave the same on both.
    """
    return datetime.now(UTC).replace(tzinfo=None)


def make_engine(url: str) -> Engine:
    # Neon and Railway hand out "postgres://" URLs; SQLAlchemy needs the driver named.
    if url.startswith("postgres://"):
        url = "postgresql+psycopg://" + url.removeprefix("postgres://")
    elif url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url.removeprefix("postgresql://")

    if url.startswith("sqlite"):
        kwargs: dict = {"connect_args": {"check_same_thread": False}}
        if ":memory:" in url:
            # One shared connection, otherwise every session would see an empty database.
            kwargs["poolclass"] = StaticPool
        return create_engine(url, **kwargs)

    # pool_pre_ping drops connections that Neon closed while idle.
    # prepare_threshold=None turns off psycopg's server-side prepared statements, which
    # can break behind a connection pooler like Neon's "-pooler" endpoint (PgBouncer).
    return create_engine(url, pool_pre_ping=True, connect_args={"prepare_threshold": None})


engine = make_engine(DATABASE_URL)
timing.install(engine)  # per-request database time, reported with each chat turn
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    """FastAPI dependency: one session per request, always closed."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
