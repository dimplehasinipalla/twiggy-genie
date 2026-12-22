"""Per-request database timing, so a chat turn can report LLM, tool and database time apart.

`install(engine)` hooks SQLAlchemy's cursor events once. `start()` begins a counter for the
current request (a context variable, so concurrent requests don't mix); every query run in
that context, including in worker threads that inherit it, adds its time and count.
"""

import time
from contextvars import ContextVar

from sqlalchemy import event
from sqlalchemy.engine import Engine

_current: ContextVar["DbTimer | None"] = ContextVar("db_timer", default=None)


class DbTimer:
    def __init__(self) -> None:
        self.ms = 0.0
        self.queries = 0


def start() -> DbTimer:
    timer = DbTimer()
    _current.set(timer)
    return timer


def install(engine: Engine) -> None:
    @event.listens_for(engine, "before_cursor_execute")
    def _before(conn, cursor, statement, parameters, context, executemany):
        conn.info.setdefault("query_start", []).append(time.perf_counter())

    @event.listens_for(engine, "after_cursor_execute")
    def _after(conn, cursor, statement, parameters, context, executemany):
        started = conn.info["query_start"].pop()
        timer = _current.get()
        if timer is not None:
            timer.ms += (time.perf_counter() - started) * 1000
            timer.queries += 1
