"""Observe committed SQLite changes across Review's background reads."""

from __future__ import annotations

from contextlib import ExitStack
from pathlib import Path
from threading import Lock
from typing import Any

from sqlalchemy.orm import Session

from beatneat.application.worker_reads import read_connection, session_database

# SQLite's data version is comparable only on the same physical connection.
type ReviewReadVersion = tuple[object, int]


class ReviewReadObserver:
    """One read-only connection watches a library across pooled Review readers.

    The observer never holds a read transaction open. Reopening a database or losing the
    connection invalidates every stamp from the previous connection.
    """

    def __init__(self) -> None:
        self._resources = ExitStack()
        self._lock = Lock()
        self._closed = False
        self._file: tuple[str, int, int] | None = None
        self._connection: Any = None
        self._key = object()

    def version(self, session: Session) -> ReviewReadVersion | None:
        database = session_database(session)
        if database is None:
            return None
        try:
            with self._lock:
                if self._closed:
                    return None
                try:
                    identity = Path(database).stat()
                    file = database, identity.st_dev, identity.st_ino
                    if self._file != file:
                        self._forget_connection()
                        self._connection = self._resources.enter_context(read_connection(database))
                        self._file = file
                    cursor = self._connection.execute("PRAGMA data_version")
                    try:
                        return self._key, int(cursor.fetchone()[0])
                    finally:
                        cursor.close()
                except Exception:
                    # The normal queue read can still report an unavailable library or continue
                    # without reuse if only this observing connection could not be opened.
                    self._forget_connection()
                    return None
        finally:
            if self._closed:
                self.close()

    def _forget_connection(self) -> None:
        self._resources.close()
        self._connection = None
        self._file = None
        self._key = object()

    def close(self) -> None:
        """Release the observer without waiting on a read while the window is closing."""

        self._closed = True
        if self._lock.acquire(blocking=False):
            try:
                self._forget_connection()
            finally:
                self._lock.release()
