"""One bounded wait for SQLite's write lock, shared by a whole run (0.8.63).

Each connection waits up to its ``busy_timeout`` (60 s) for the lock, inside SQLite, where nothing
can interrupt it. A run of one transaction per file would wait that long per file. Here the run
waits that long in all, in short steps, and a cancel ends the wait at once.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Final

from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from beatneat.db.operation_run_repository import is_busy

_STEP_SECONDS: Final = 0.05


class WriteLockWait:
    """What is left of one run's wait: the connection's own ``busy_timeout``, once."""

    def __init__(self, cancelled: Callable[[], bool] = lambda: False) -> None:
        self._cancelled = cancelled
        self._left: float | None = None

    def begin_immediate(self, session: Session) -> None:
        """``BEGIN IMMEDIATE``; the database's busy error once the run has waited long enough.
        ``KeyboardInterrupt`` when the run was cancelled meanwhile."""

        connection = session.connection()
        patience = int(connection.exec_driver_sql("PRAGMA busy_timeout").scalar_one())
        if self._left is None:
            self._left = patience / 1_000
        started = time.monotonic()
        connection.exec_driver_sql("PRAGMA busy_timeout=0")
        try:
            while True:
                try:
                    connection.exec_driver_sql("BEGIN IMMEDIATE")
                    return
                except OperationalError as error:
                    if not is_busy(error) or time.monotonic() - started >= self._left:
                        raise
                if self._cancelled():
                    raise KeyboardInterrupt
                time.sleep(_STEP_SECONDS)
        finally:
            self._left = max(0.0, self._left - (time.monotonic() - started))
            connection.exec_driver_sql(f"PRAGMA busy_timeout={patience}")


__all__ = ["WriteLockWait"]
