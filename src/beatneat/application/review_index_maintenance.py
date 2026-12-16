"""Recheck and repair Review's disposable evidence after the application is ready.

0.8.65: the check reads first and takes the write lock only for what differs, so a check that
finds nothing never waits for a writer and never makes one wait. A database another connection
holds is no fault: the check lets it go and tries again a minute later, and says nothing until it
found the database held at :data:`LOCKED_TRIES_REPORTED` tries in a row.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Event, Thread
from typing import Any, Final

from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session

from beatneat import __version__
from beatneat.db.engine import SessionFactory
from beatneat.db.review_release_projection import (
    PROJECTION_RULES_VERSION,
    release_projection_differences,
    repair_release_projections,
)
from beatneat.db.review_spelling_index import (
    SPELLING_INDEXES,
    SPELLING_RULES_STAMP,
    mismatched_spelling_indexes,
    rebuild_spelling_indexes,
    spelling_indexes_available,
    spelling_rules_state_available,
)
from beatneat.db.trigger_health import (
    held_elsewhere,
    release_projections_trusted,
    repair_release_triggers,
)
from beatneat.logging import diagnostic_event

_MAX_CHECK_AGE: Final = 7 * 24 * 60 * 60
_CHECK_INTERVAL: Final = 60 * 60
_RETRY_INTERVAL: Final = 60
_FIRST_REQUEST_GRACE: Final = 1.0
_ADMISSION_POLL: Final = 0.25
# Tries in a row that found the database held by another connection before the owner is told: one
# a minute, so about half an hour. A long scan, Apply or copy writes for minutes and is no fault.
LOCKED_TRIES_REPORTED: Final = 30
REVIEW_CHECK_NAME: Final = "review-spelling-check-v1.json"
RELEASE_CHECK_NAME: Final = "review-release-check-v1.json"


def _spelling_state(connection: Connection, database: Path) -> list[Any] | None:
    identity = database.stat()
    revision = connection.exec_driver_sql(
        "SELECT version_num FROM alembic_version ORDER BY version_num"
    ).scalars()
    definitions = [
        list(row)
        for row in connection.exec_driver_sql(
            """
            SELECT name, sql FROM sqlite_schema
            WHERE type = 'index' AND name IN (SELECT value FROM json_each(?))
            ORDER BY name
            """,
            (json.dumps([index.name for index in SPELLING_INDEXES]),),
        )
    ]
    rules = connection.exec_driver_sql(
        "SELECT rules_stamp FROM review_spelling_rules WHERE id = 1"
    ).scalar()
    inventory = connection.exec_driver_sql(
        "SELECT generation FROM data_generations WHERE name = 'inventory'"
    ).scalar()
    if not identity.st_ino or inventory is None or rules is None:
        return None
    return [
        identity.st_dev,
        identity.st_ino,
        list(revision),
        __version__,
        SPELLING_RULES_STAMP,
        PROJECTION_RULES_VERSION,
        rules,
        definitions,
        inventory,
    ]


def _recent_check(path: Path, state: list[Any], now: float) -> bool:
    try:
        previous = json.loads(path.read_text(encoding="utf-8"))
        return bool(
            previous["state"] == state and 0 <= now - float(previous["checked"]) < _MAX_CHECK_AGE
        )
    except (KeyError, OSError, TypeError, ValueError):
        return False


def _save_checkpoint(path: Path, document: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
            temporary = Path(file.name)
            json.dump(document, file)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _release_position(path: Path, identity: list[int]) -> int:
    try:
        checkpoint = json.loads(path.read_text(encoding="utf-8"))
        position = checkpoint["after"]
        if checkpoint["identity"] == identity and type(position) is int and 0 < position < 2**63:
            return position
    except (KeyError, OSError, TypeError, ValueError):
        pass
    return 0


@contextmanager
def _verification_connection(
    connection: Connection, cancelled: Callable[[], bool] | None
) -> Iterator[Any]:
    driver = connection.connection.driver_connection
    if driver is None:
        raise RuntimeError("Review index verification needs a SQLite connection.")
    if cancelled is None:
        yield driver
        return
    timeout = int(connection.exec_driver_sql("PRAGMA busy_timeout").scalar_one())
    connection.exec_driver_sql("PRAGMA busy_timeout = 200")
    driver.set_progress_handler(lambda: int(cancelled()), 4096)
    try:
        yield driver
    finally:
        # A pooled connection must behave normally even when the check is interrupted.
        driver.set_progress_handler(None, 0)
        cursor = driver.execute("PRAGMA busy_timeout = " + str(timeout))
        cursor.close()


@contextmanager
def _transaction(
    session_factory: SessionFactory, begin: str, cancelled: Callable[[], bool] | None
) -> Iterator[Session]:
    """One transaction of the check, opened by ``begin`` and given up when ``cancelled``."""
    with session_factory.begin() as session:
        connection = session.connection()
        with _verification_connection(connection, cancelled) as driver:
            if not driver.in_transaction:
                connection.exec_driver_sql(begin)
            yield session


def verify_review_spelling_indexes(
    session_factory: SessionFactory,
    *,
    database: Path | None = None,
    certificate: Path | None = None,
    now: float | None = None,
    cancelled: Callable[[], bool] | None = None,
    check_release_projections: bool = True,
) -> tuple[str, ...]:
    """Verify due spelling indexes and, at startup, one slice of release projections.

    Everything is compared in one read transaction. Only what differs is then repaired, in a
    second, short transaction that holds the write lock."""
    timestamp = time.time() if now is None else now
    verified: list[Any] | None = None
    spellings: tuple[str, ...] = ()
    recordings: tuple[str, ...] = ()
    release_checkpoint: Path | None = None
    release_identity: list[int] = []
    after = next_position = 0
    if cancelled is not None and cancelled():
        return ()
    with _transaction(session_factory, "BEGIN", cancelled) as session:
        connection = session.connection()
        rules_state = spelling_rules_state_available(connection)
        recent = False
        if database is not None and certificate is not None and rules_state:
            state = _spelling_state(connection, database)
            recent = state is not None and _recent_check(certificate, state, timestamp)
        if not recent:
            if rules_state or spelling_indexes_available(session):
                spellings = mismatched_spelling_indexes(connection)
            if not spellings and rules_state and database is not None and certificate is not None:
                verified = _spelling_state(connection, database)
        if (
            rules_state
            and check_release_projections
            and release_projections_trusted(connection.engine)
        ):
            if database is not None and certificate is not None:
                identity = database.stat()
                if identity.st_ino:
                    release_identity = [identity.st_dev, identity.st_ino, PROJECTION_RULES_VERSION]
                    release_checkpoint = certificate.with_name(RELEASE_CHECK_NAME)
                    after = _release_position(release_checkpoint, release_identity)
            recordings, next_position = release_projection_differences(connection, after=after)
    if cancelled is not None and cancelled():
        return ()
    if certificate is not None and verified is not None:
        with suppress(OSError):
            _save_checkpoint(certificate, {"state": verified, "checked": timestamp})
    rebuilt: tuple[str, ...] = ()
    repaired = 0
    if spellings or recordings:
        # Rebuilt indexes get their certificate from the next check, which reads all of them.
        with _transaction(session_factory, "BEGIN IMMEDIATE", cancelled) as session:
            if spellings:
                rebuilt = rebuild_spelling_indexes(session.connection(), spellings)
            if recordings:
                repaired = repair_release_projections(session.connection(), recordings)
            if cancelled is not None and cancelled():
                session.rollback()
                return ()
    if release_checkpoint is not None and next_position != after:
        # Advancement follows the comparison and, where one was due, the commit of its repair.
        # Losing this advisory checkpoint only repeats work. Recording progress never changes the
        # queue's database version.
        with suppress(OSError):
            _save_checkpoint(
                release_checkpoint, {"identity": release_identity, "after": next_position}
            )
    if rebuilt:
        diagnostic_event("review_spelling_indexes_rebuilt", indexes=rebuilt)
    if repaired:
        diagnostic_event("review_release_projections_repaired", count=repaired)
        rebuilt += ("review_release_projections",)
    return rebuilt


class ReviewIndexMaintenance:
    """One check owned by a desktop or a server. Callbacks carry data, never widgets."""

    def __init__(
        self,
        session_factory: SessionFactory,
        database: Path,
        cache: Path,
        *,
        ready: Callable[[], bool],
        may_write: Callable[[], bool],
        report: Callable[[tuple[str, ...], str | None], None],
        foreground_quiet: Callable[[float], bool] = lambda _seconds: True,
    ) -> None:
        self._factory = session_factory
        self._database = database
        self._certificate = cache / REVIEW_CHECK_NAME
        self._ready = ready
        self._may_write = may_write
        self._report = report
        self._foreground_quiet = foreground_quiet
        self._stop = Event()
        self._reported_failure: str | None = None
        self._locked_tries = 0
        self._checked_release_projections = False
        self._thread = Thread(target=self._run, name="review-index-maintenance", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self, *, wait: bool = True) -> None:
        self._stop.set()
        if wait and self._thread.ident is not None:
            self._thread.join(timeout=0.8)

    def _cancelled(self) -> bool:
        return self._stop.is_set() or not self._may_write()

    def _run(self) -> None:
        while not self._stop.wait(_ADMISSION_POLL):
            if self._ready() and self._may_write():
                break
        else:
            return
        if self._stop.wait(_FIRST_REQUEST_GRACE):
            return
        while not self._stop.is_set():
            if self._stop.wait(self._check() if self._may_write() else _RETRY_INTERVAL):
                return

    def _check(self) -> float:
        """Check once; the seconds until the next try."""
        interrupted = False

        def cancelled() -> bool:
            nonlocal interrupted
            # Keep the interruption latched while SQLite unwinds and rolls back its snapshot.
            interrupted = (
                interrupted or self._cancelled() or not self._foreground_quiet(_FIRST_REQUEST_GRACE)
            )
            return interrupted

        if cancelled():
            return _ADMISSION_POLL
        try:
            repaired = repair_release_triggers(self._factory.kw["bind"], retry_busy=True)
            repaired += verify_review_spelling_indexes(
                self._factory,
                database=self._database,
                certificate=self._certificate,
                cancelled=cancelled,
                check_release_projections=not self._checked_release_projections,
            )
        except Exception as error:
            if cancelled():
                return _ADMISSION_POLL
            if held_elsewhere(error):
                self._locked_tries += 1
                if self._locked_tries < LOCKED_TRIES_REPORTED:
                    return _RETRY_INTERVAL
            failure = type(error).__name__
            if failure != self._reported_failure:
                self._reported_failure = failure
                diagnostic_event("review_spelling_index_check_failed", error=failure)
                self._report((), failure)
            return _RETRY_INTERVAL
        if repaired and not self._cancelled():
            self._report(repaired, None)
        if interrupted:
            return _ADMISSION_POLL
        self._checked_release_projections = True
        self._reported_failure = None
        self._locked_tries = 0
        return _CHECK_INTERVAL
