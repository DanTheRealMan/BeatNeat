"""Bounded, read-only, timed database reads for Review in a browser (0.8.62, T0913).

Every read a browser request makes runs on a worker thread, never on the event loop, through a
**read-only engine of its own**: ``mode=ro`` and ``query_only`` connections with a short busy
timeout (``READ_BUSY_SECONDS``), a small pool (``READ_CONNECTIONS``) whose wait is bounded too.
A read never queues behind the service's writer connections, their 60-second busy timeout or
their pool, and a request that cannot get a worker or a connection in time answers "busy, try
again" (:class:`ReadsBusy`) instead of hanging.

Each request carries a :class:`RequestTiming`: how long it waited for a worker (queue), how
long the work ran (run), how much of that was SQL and how many statements, and how many workers
were busy when it arrived. The app sends it as a ``Server-Timing`` header and logs a slow one,
so a slow page says where its time went.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

READ_BUSY_SECONDS: Final = 2.0
READ_CONNECTIONS: Final = 6
POOL_WAIT_SECONDS: Final = 3.0
# A request that waits this long for a worker answers "busy, try again".
QUEUE_SECONDS: Final = 8.0
SLOW_SECONDS: Final = 1.0


class ReadsBusy(Exception):
    """No worker or read connection could be had in time; the page says to try again."""


@dataclass(slots=True)
class RequestTiming:
    """One request's timeline (seconds)."""

    started: float = field(default_factory=time.perf_counter)
    queue: float = 0.0
    run: float = 0.0
    sql: float = 0.0
    statements: int = 0
    busy_workers: int = 0
    calls: int = 0

    def add(self, *, queue: float, run: float, sql: float, statements: int, busy: int) -> None:
        self.queue += queue
        self.run += run
        self.sql += sql
        self.statements += statements
        self.busy_workers = max(self.busy_workers, busy)
        self.calls += 1

    @property
    def total(self) -> float:
        return time.perf_counter() - self.started

    def header(self) -> str:
        """The ``Server-Timing`` value: durations in milliseconds, no data."""

        def ms(value: float) -> str:
            return f"{value * 1000:.1f}"

        return (
            f"queue;dur={ms(self.queue)}, run;dur={ms(self.run)}, sql;dur={ms(self.sql)}, "
            f"python;dur={ms(max(0.0, self.run - self.sql))}, total;dur={ms(self.total)}, "
            f'statements;desc="{self.statements}", workers;desc="{self.busy_workers}"'
        )

    def document(self) -> dict[str, float | int]:
        return {
            "queue_ms": round(self.queue * 1000, 1),
            "run_ms": round(self.run * 1000, 1),
            "sql_ms": round(self.sql * 1000, 1),
            "statements": self.statements,
            "busy_workers": self.busy_workers,
            "total_ms": round(self.total * 1000, 1),
        }


CURRENT: ContextVar[RequestTiming | None] = ContextVar("browser_review_timing", default=None)
_THREAD = threading.local()
_TIMED_ENGINES: set[int] = set()
_TIMED_LOCK = threading.Lock()


def time_sql(engine: Engine) -> None:
    """Count the statement time of ``engine`` on the thread that runs a timed read (once)."""

    with _TIMED_LOCK:
        if id(engine) in _TIMED_ENGINES:
            return
        _TIMED_ENGINES.add(id(engine))

    @event.listens_for(engine, "before_cursor_execute")
    def _before(
        conn: Any, _cursor: Any, _statement: Any, _params: Any, _context: Any, _many: Any
    ) -> None:
        conn.info["browser_review_started"] = time.perf_counter()

    @event.listens_for(engine, "after_cursor_execute")
    def _after(
        conn: Any, _cursor: Any, _statement: Any, _params: Any, _context: Any, _many: Any
    ) -> None:
        started = conn.info.pop("browser_review_started", None)
        if started is not None and getattr(_THREAD, "active", False):
            _THREAD.sql += time.perf_counter() - started
            _THREAD.statements += 1


def timed_call[R](call: Callable[[], R]) -> tuple[R, float, float, float, int]:
    """Run ``call`` on this worker thread, counting its SQL: (result, begun, ended, sql, n)."""

    begun = time.perf_counter()
    _THREAD.active = True
    _THREAD.sql = 0.0
    _THREAD.statements = 0
    try:
        result = call()
        return result, begun, time.perf_counter(), float(_THREAD.sql), int(_THREAD.statements)
    finally:
        _THREAD.active = False


def note_raw_sql(seconds: float) -> None:
    """A statement run on a raw DB-API cursor (no engine event) counts too."""

    if getattr(_THREAD, "active", False):
        _THREAD.sql += seconds
        _THREAD.statements += 1


def read_session_factory(database: Path | None, fallback: Callable[[], Session] | None) -> Any:
    """A session factory of read-only connections to ``database`` with a short busy timeout
    and a bounded pool; ``fallback`` (the service's) for a database that is not a file."""

    if database is None:
        return fallback
    from sqlalchemy import create_engine
    from sqlalchemy.pool import QueuePool

    from beatneat.application.worker_reads import _connect
    from beatneat.db import sqlite_library
    from beatneat.db.engine import LibrarySession

    path = str(Path(database))
    sqlite_library.activate(sqlite_library.folder_of_database(path))

    def connect() -> Any:
        connection = _connect(path)
        connection.execute(f"PRAGMA busy_timeout={int(READ_BUSY_SECONDS * 1000)}")
        return connection

    engine = create_engine(
        "sqlite://",
        # The library the connections come from, so its errors arrive as SQLAlchemy's (a
        # locked database answers busy).
        module=sqlite_library.dbapi(),
        creator=connect,
        poolclass=QueuePool,
        pool_size=READ_CONNECTIONS,
        max_overflow=0,
        pool_timeout=POOL_WAIT_SECONDS,
        pool_pre_ping=False,
    )
    event.listen(engine, "reset", sqlite_library.reset_reads)
    time_sql(engine)
    return sessionmaker(bind=engine, class_=LibrarySession, expire_on_commit=False, future=True)


__all__ = [
    "CURRENT",
    "POOL_WAIT_SECONDS",
    "QUEUE_SECONDS",
    "READ_BUSY_SECONDS",
    "READ_CONNECTIONS",
    "SLOW_SECONDS",
    "ReadsBusy",
    "RequestTiming",
    "note_raw_sql",
    "read_session_factory",
    "time_sql",
    "timed_call",
]
