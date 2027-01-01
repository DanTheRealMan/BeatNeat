"""Database rehearsals: run code that writes the database and keep none of its writes (0.7.82).

Full Auto's dry-run plan (``library.full_auto.plan``) decides every track with
the very code ``library.full_auto.execute`` runs, so the plan cannot drift from what a write
would do. That decision writes the database on its way: Full Auto approves the proposal it
chose (with the locks of its route), a reviewer's decision becomes the track's approval (its
research run reopened, a ``manual-values`` candidate recorded), a hold is settled as "Verified
correct as is". Each later step reads those rows back. The plan must keep none of them.

``rehearse(engine)`` opens one connection to the same database file (a separate engine, so the
writer lease's guard, which belongs to the application's engine, is not involved: nothing a
rehearsal writes is ever committed) and begins a transaction on it. For the rest of the
``with`` block every session a factory of ``engine`` opens **in this context** (this thread's
context; ``create_session_factory`` returns a ``RehearsalAwareSessionFactory``) joins that
transaction through a SAVEPOINT, so a session's commit releases its savepoint, a session's
rollback undoes only its own work and later sessions read every rehearsed write. When the
block ends the transaction is rolled back: the database is exactly as it was.

Safety nets:

* while a rehearsal runs in a context, a write statement on the application's engine from that
  context (code that bypassed the session factory) raises ``RehearsalWriteError`` before it
  runs (``refuse_writes_outside_rehearsal``, installed by ``create_database``);
* other threads are untouched: a context variable selects the rehearsal, and a new thread
  starts without it (the rehearsed code starts none);
* the rehearsal engine uses SQLAlchemy's documented pysqlite recipe (the driver's own
  transaction handling off, ``BEGIN`` emitted explicitly), without which a SAVEPOINT outside an
  explicit transaction would commit on release.

SQLite takes its write lock at a rehearsal's first write and gives it back at the rollback
(milliseconds per track). A rehearsal that began reading before another connection committed
cannot upgrade to a writer (``SQLITE_BUSY``): ``rehearse(..., immediate=True)`` takes the write
lock at once instead; ``is_busy_error`` tells such a refusal apart so the caller can repeat the
rehearsed work.
"""

from __future__ import annotations

import threading
import weakref
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from sqlalchemy import Connection, Engine, create_engine, event
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool

from beatneat.db import sqlite_library

_WRITE_VERBS = ("INSERT", "UPDATE", "DELETE", "REPLACE")
_BUSY_TIMEOUT_MILLISECONDS = 60_000


class RehearsalWriteError(RuntimeError):
    """A write that would bypass the running rehearsal (and be kept) was refused."""


class Rehearsal:
    """One running rehearsal: the application engine it stands in for and its connection."""

    def __init__(self, engine: Engine, connection: Connection) -> None:
        self.engine = engine
        self.connection = connection

    def covers(self, bind: object) -> bool:
        return bind is self.engine

    def session(self, class_: type[Session], **options: Any) -> Session:
        kept = {
            key: value
            for key, value in options.items()
            if key not in {"bind", "join_transaction_mode", "binds"}
        }
        return class_(bind=self.connection, join_transaction_mode="create_savepoint", **kept)


_ACTIVE: ContextVar[Rehearsal | None] = ContextVar("mp3_cleaner_db_rehearsal", default=None)
_ENGINES: weakref.WeakKeyDictionary[Engine, Engine] = weakref.WeakKeyDictionary()
_ENGINES_LOCK = threading.Lock()


def active_rehearsal() -> Rehearsal | None:
    """The rehearsal running in this context, if any."""

    return _ACTIVE.get()


class RehearsalAwareSessionFactory(sessionmaker[Session]):
    """A session factory whose sessions join the context's rehearsal of its engine, if any."""

    def __call__(self, **local_kw: Any) -> Session:
        rehearsal = _ACTIVE.get()
        if rehearsal is not None and rehearsal.covers(self.kw.get("bind")):
            return rehearsal.session(self.class_, **{**self.kw, **local_kw})
        return super().__call__(**local_kw)


def refuse_writes_outside_rehearsal(
    connection: Any,
    _cursor: object,
    statement: str,
    _parameters: object,
    _context: object,
    _executemany: bool,
) -> None:
    """``before_cursor_execute`` of an application engine: no write escapes a rehearsal."""

    rehearsal = _ACTIVE.get()
    if rehearsal is None or getattr(connection, "engine", None) is not rehearsal.engine:
        return
    if statement.lstrip()[:8].upper().startswith(_WRITE_VERBS):
        raise RehearsalWriteError(
            "A database write bypassed the rehearsal's session factory while a dry run was "
            "rehearsing; it was refused so that nothing is kept."
        )


def _file_url(engine: Engine) -> str:
    url = engine.url
    database = url.database
    if url.get_backend_name() != "sqlite" or not database or database == ":memory:":
        raise ValueError("A rehearsal needs a file-backed SQLite database.")
    return url.render_as_string(hide_password=False)


def _rehearsal_engine(engine: Engine) -> Engine:
    with _ENGINES_LOCK:
        found = _ENGINES.get(engine)
        if found is not None:
            return found
        created = create_engine(
            _file_url(engine),
            future=True,
            poolclass=NullPool,
            # 0.7.95: the same SQLite library as the engine it rehearses.
            module=sqlite_library.dbapi(),
            connect_args={
                "factory": sqlite_library.connection_factory(sqlite_library.dbapi()),
                "check_same_thread": False,
                "timeout": _BUSY_TIMEOUT_MILLISECONDS / 1_000,
            },
        )

        @event.listens_for(created, "connect")
        def _connect(dbapi_connection: Any, _record: object) -> None:
            from beatneat.db.engine import register_sqlite_validation_functions

            register_sqlite_validation_functions(dbapi_connection)
            # The documented pysqlite recipe: the driver emits no BEGIN of its own, so a
            # SAVEPOINT is always inside the transaction this module begins.
            dbapi_connection.isolation_level = None
            cursor = dbapi_connection.cursor()
            cursor.execute(f"PRAGMA busy_timeout={_BUSY_TIMEOUT_MILLISECONDS}")
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        @event.listens_for(created, "begin")
        def _begin(connection: Connection) -> None:
            mode = connection.info.get("mp3_cleaner_begin", "BEGIN")
            connection.exec_driver_sql(str(mode))

        _ENGINES[engine] = created
        return created


@contextmanager
def rehearse(engine: Engine, *, immediate: bool = False) -> Iterator[Rehearsal]:
    """Run the block's database work on ``engine`` in a transaction that is rolled back.

    ``immediate`` takes SQLite's write lock at the start (``BEGIN IMMEDIATE``) instead of at the
    first write. Rehearsals do not nest.
    """

    if _ACTIVE.get() is not None:
        raise RuntimeError("A database rehearsal is already running in this context.")
    connection = _rehearsal_engine(engine).connect()
    try:
        connection.info["mp3_cleaner_begin"] = "BEGIN IMMEDIATE" if immediate else "BEGIN"
        transaction = connection.begin()
        rehearsal = Rehearsal(engine, connection)
        token = _ACTIVE.set(rehearsal)
        try:
            yield rehearsal
        finally:
            _ACTIVE.reset(token)
            if transaction.is_active:
                transaction.rollback()
    finally:
        connection.close()


def is_busy_error(error: BaseException) -> bool:
    """SQLite refused the rehearsal its write lock (``database is locked``): repeat the work."""

    current: BaseException | None = error
    while current is not None:
        if isinstance(current, OperationalError) and "locked" in str(current).lower():
            return True
        if "database is locked" in str(current).lower():
            return True
        current = current.__cause__ or current.__context__
    return False
