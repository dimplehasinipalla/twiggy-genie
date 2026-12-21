"""Neon and Railway hand out postgres:// URLs; make sure they reach the psycopg 3 driver."""

from app.db import make_engine

NEON = "USER:PASS@ep-example-123.ap-southeast-1.aws.neon.tech/neondb?sslmode=require&channel_binding=require"


def test_postgres_scheme_uses_psycopg3():
    for scheme in ("postgres://", "postgresql://"):
        engine = make_engine(scheme + NEON)  # create_engine is lazy: no connection is made
        assert engine.url.drivername == "postgresql+psycopg"
        assert engine.url.query["sslmode"] == "require"
        assert engine.pool._pre_ping is True


def test_sqlite_file_url_untouched():
    assert make_engine("sqlite:///./local.db").url.drivername == "sqlite"
