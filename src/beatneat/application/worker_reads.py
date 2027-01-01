"""Database reads in worker processes, one read connection each (0.8.36, part RC).

A whole-journal or whole-queue read runs Python for every row it decodes (a compressed payload
inflated, a JSON document parsed, a row projected), on one core however many threads run it,
and the window or the server waits for the interpreter lock beside it. Such a read is split
here into slices of the table's key, each read by a worker process (``parallel_work``) on its
own read-only connection (SQLite's write-ahead log lets every connection read at once); the
slices come back in key order, so the caller assembles exactly what one read in key order gives.

* :func:`worker_database`: the file a worker may read, or None when the read must stay in this
  process: an in-memory database, or a database rehearsal running in the caller's context (its
  writes are visible only to its own connection).
* :func:`read_connection`: a worker's read-only connection, with the application's SQL functions
  (the compressed documents' ``mp3_cleaner_document`` among them) and its SQLite library;
  :func:`read_engine`: the same as a SQLAlchemy engine (for ORM reads).
* :func:`session_database`: the file of a session's database, or None when the session holds a
  write it has not committed (workers would not see it) or a worker may not read it.
* :func:`key_slices`: ``[low, high]`` ranges of an integer key, in order.
* :func:`slice_processes`: the worker processes a read of so many rows uses (1: read here).
* :func:`read_in_worker` (0.8.37, part SC): one whole read (a module-level function of a session
  factory) in a worker process of the shared pool, on its own read-only engine; in this process
  when no worker may read the database. A background read of the desktop then no longer takes
  turns with the window (and the other reads) on this process's interpreter lock (U-01).
"""

from __future__ import annotations

import contextlib
import math
import os
import threading
from collections.abc import Callable, Iterator
from concurrent.futures.process import BrokenProcessPool
from typing import Any, Final

from beatneat.application.parallel_work import (
    READ_POOL,
    WHOLE_READ_PROCESSES,
    configured_worker_processes,
    in_worker_process,
)

# Slices per worker process (a slow slice then holds up less of the read), and at most this many
# rows of the key in one slice: a slice's result comes back as one pickle, and taking it holds
# this process's interpreter lock (a slice of 40,000 journal events with their tag snapshots:
# 170-350 ms; of 4,000: a few tens of ms).
SLICES_PER_PROCESS: Final = 4
ROWS_PER_SLICE: Final = 4_000
# Fewer rows than this are read in this process: starting workers and connections costs more.
MINIMUM_ROWS: Final = 20_000
_BUSY_TIMEOUT_SECONDS: Final = 60.0


def worker_database(session_factory: Any) -> str | None:
    """The database file ``session_factory`` opens, for workers to read; None for an in-memory
    database or while a database rehearsal runs in this context."""

    from beatneat.db.engine import database_path_of
    from beatneat.db.rehearsal import active_rehearsal

    if active_rehearsal() is not None:
        return None
    try:
        path = database_path_of(session_factory)
    except (AttributeError, TypeError, OSError):
        return None
    return None if path is None else str(path)


def session_database(session: Any) -> str | None:
    """The database file ``session`` reads, for workers; None when it holds an uncommitted write
    (workers read only what is committed), while a database rehearsal runs, or in memory."""

    from beatneat.db.rehearsal import active_rehearsal

    if active_rehearsal() is not None or writes_pending(session):
        return None
    try:
        database = getattr(session.get_bind().url, "database", None)
    except (AttributeError, TypeError):
        return None
    if not isinstance(database, str) or database in {"", ":memory:"} or "mode=memory" in database:
        return None
    # Absolute, never resolved: a mapped drive stays a drive (``db/sqlite_uri``).
    return os.path.abspath(database)


def writes_pending(session: Any) -> bool:
    """Whether ``session`` holds a write it has not committed."""

    if session.new or session.dirty or session.deleted:
        return True
    try:
        raw = session.connection().connection.dbapi_connection
    except Exception:  # no plain connection to ask: assume a write
        return True
    return bool(getattr(raw, "in_transaction", True))


def slice_processes(rows: int, processes: int | None = None) -> int:
    """How many worker processes read ``rows`` rows: ``processes`` (default: the machine-local
    ``worker_processes`` setting this process was given), 1 below :data:`MINIMUM_ROWS`."""

    if rows < MINIMUM_ROWS:
        return 1
    count = configured_worker_processes() if processes is None else processes
    return max(1, int(count))


def slice_count(rows: int, processes: int) -> int:
    """How many slices a read of ``rows`` rows in ``processes`` workers is cut into."""

    return max(processes * SLICES_PER_PROCESS, math.ceil(max(0, rows) / ROWS_PER_SLICE))


def key_slices(low: int, high: int, count: int) -> list[tuple[int, int]]:
    """``count`` (or fewer) consecutive ``[low, high]`` ranges covering ``low..high``, in order."""

    if high < low:
        return []
    total = high - low + 1
    width = max(1, math.ceil(total / max(1, count)))
    return [(start, min(high, start + width - 1)) for start in range(low, high + 1, width)]


def _connect(database: str) -> Any:
    from beatneat.db import sqlite_library
    from beatneat.db.engine import register_sqlite_validation_functions
    from beatneat.db.sqlite_uri import sqlite_file_uri

    sqlite_library.activate(sqlite_library.folder_of_database(database))
    connection = sqlite_library.dbapi().connect(
        sqlite_file_uri(database, mode="ro"),
        factory=sqlite_library.connection_factory(sqlite_library.dbapi()),
        uri=True,
        timeout=_BUSY_TIMEOUT_SECONDS,
        check_same_thread=False,
    )
    try:
        register_sqlite_validation_functions(connection)
        connection.execute("PRAGMA query_only = ON")
    except BaseException:
        connection.close()
        raise
    return connection


@contextlib.contextmanager
def read_connection(database: str) -> Iterator[Any]:
    """A read-only connection to ``database`` in this (worker) process, with the application's
    SQL functions; closed afterwards (a worker keeps no handle on the file between reads)."""

    connection = _connect(database)
    try:
        yield connection
    finally:
        connection.close()


@contextlib.contextmanager
def read_engine(database: str) -> Iterator[Any]:
    """:func:`read_connection` as a SQLAlchemy engine (no pooled connection outlives it)."""

    from sqlalchemy import create_engine
    from sqlalchemy.pool import NullPool

    from beatneat.db import sqlite_library

    sqlite_library.activate(sqlite_library.folder_of_database(database))
    engine = create_engine(
        "sqlite://",
        creator=lambda: _connect(database),
        poolclass=NullPool,
        module=sqlite_library.dbapi(),
    )
    try:
        yield engine
    finally:
        engine.dispose()


# 0.8.37 (part SC): a worker process's session factory per database file, kept for the
# process's life, so what a read remembers per engine (Activity's facts of committed writes, the
# Albums caches) is remembered across the reads that worker serves. Each session opens and closes
# its own connection (no file handle is held between reads). Kept per file *identity* too (its
# volume, file number and creation time): a file put in place of the first at the same path (a
# restore) gets an engine of its own, so nothing remembered per engine answers for it.
_WORKER_FACTORIES: dict[str, tuple[tuple[object, ...] | None, Any]] = {}
_WORKER_FACTORIES_LOCK = threading.Lock()


def _file_identity(database: str) -> tuple[object, ...] | None:
    try:
        found = os.stat(database)
    except OSError:
        return None
    return (found.st_dev, found.st_ino, getattr(found, "st_birthtime_ns", None))


def worker_session_factory(database: str) -> Any:
    """In a worker: a read-only session factory of ``database``, made once per process and
    file (a file replaced at the same path gets a new one)."""

    identity = _file_identity(database)
    with _WORKER_FACTORIES_LOCK:
        kept = _WORKER_FACTORIES.get(database)
        factory = kept[1] if kept is not None and kept[0] == identity else None
        if factory is None and kept is not None:
            kept[1].kw["bind"].dispose()
        if factory is None:
            from sqlalchemy import create_engine
            from sqlalchemy.orm import sessionmaker
            from sqlalchemy.pool import NullPool

            from beatneat.db import sqlite_library
            from beatneat.db.engine import LibrarySession

            sqlite_library.activate(sqlite_library.folder_of_database(database))
            engine = create_engine(
                "sqlite://",
                creator=lambda: _connect(database),
                poolclass=NullPool,
                module=sqlite_library.dbapi(),
            )
            factory = sessionmaker(bind=engine, class_=LibrarySession, expire_on_commit=False)
            _WORKER_FACTORIES[database] = (identity, factory)
        return factory


def _read_with_factory(
    function: Callable[..., Any], database: str, args: tuple[Any, ...], keywords: dict[str, Any]
) -> Any:
    """In a worker: ``function(factory, *args, **keywords)`` on the worker's read-only factory."""

    return function(worker_session_factory(database), *args, **keywords)


def inventory_rows_estimate(session_factory: Any) -> int:
    """About how many inventory rows there are: the largest row id (one index lookup); the
    ``rows`` a whole-inventory read gives :func:`read_in_worker`."""

    from sqlalchemy import text

    with session_factory() as session:
        found = session.execute(text("SELECT coalesce(max(id), 0) FROM inventory_records"))
        return int(found.scalar() or 0)


def read_in_worker[R](
    function: Callable[..., R],
    session_factory: Any,
    args: tuple[Any, ...] = (),
    keywords: dict[str, Any] | None = None,
    *,
    rows: int | None = None,
) -> R:
    """``function(session_factory, *args, **keywords)``, run in a worker process of the whole
    reads' pool (``parallel_work.READ_POOL``, beside the shared pool) on a read-only session
    factory of the same database file (0.8.37, part SC).

    ``function`` must be a module-level function that only reads and returns a picklable result
    (what it returns crosses back as one pickle). It runs in this process instead, with the
    caller's own factory, when the read covers fewer than :data:`MINIMUM_ROWS` ``rows`` (a worker
    costs more than it saves), when no worker may read the database (in memory, a database
    rehearsal in this context), in a worker process, with one worker process configured, when
    the pool cannot start, or when it was shut down or broke meanwhile: the result is the same
    either way."""

    keywords = keywords or {}
    database = worker_database(session_factory)
    if (
        database is None
        or (rows is not None and rows < MINIMUM_ROWS)
        or in_worker_process()
        or configured_worker_processes() <= 1
    ):
        return function(session_factory, *args, **keywords)
    executor = READ_POOL.acquire(min(WHOLE_READ_PROCESSES, configured_worker_processes()))
    if executor is None:
        return function(session_factory, *args, **keywords)
    broken = False
    try:
        try:
            future = executor.submit(_read_with_factory, function, database, args, keywords)
        except RuntimeError:  # the pool was shut down meanwhile (the window closing)
            return function(session_factory, *args, **keywords)
        try:
            result: R = future.result()
            return result
        except BrokenProcessPool:
            broken = True
            return function(session_factory, *args, **keywords)
    finally:
        READ_POOL.release(executor, broken=broken)


__all__ = [
    "MINIMUM_ROWS",
    "ROWS_PER_SLICE",
    "SLICES_PER_PROCESS",
    "inventory_rows_estimate",
    "key_slices",
    "read_connection",
    "read_engine",
    "read_in_worker",
    "session_database",
    "slice_count",
    "slice_processes",
    "worker_database",
    "worker_session_factory",
    "writes_pending",
]
