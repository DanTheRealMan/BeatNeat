"""Checkpoints while preparing an earlier-writes audit, before the file count is known."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

_observer: ContextVar[Callable[[int], None] | None] = ContextVar("history_step", default=None)


@contextmanager
def watching_history(report: Callable[[int], None]) -> Iterator[None]:
    """Scope the observer to this read. Never hand a partially built index to a caller."""
    examined = 0

    def advance(rows: int) -> None:
        nonlocal examined
        examined += rows
        if not rows or examined == 1 or examined % 128 == 0:
            report(examined)

    token = _observer.set(advance)
    try:
        yield
    finally:
        _observer.reset(token)


def history_row() -> None:
    if observer := _observer.get():
        observer(1)


def history_poll() -> bool:
    """A waiting worker pool must also check for interruption, without counting a record."""
    if observer := _observer.get():
        observer(0)
    return False


@contextmanager
def reading_history(session: Session) -> Iterator[None]:
    """Also poll during scans that can take minutes to return even their first row."""
    if _observer.get() is None:
        yield
        return
    history_poll()
    driver = session.connection().connection.driver_connection
    if driver is None:
        yield
        return
    stopped: Exception | None = None

    def check() -> int:
        nonlocal stopped
        try:
            history_poll()
        except Exception as error:
            # SQLite turns a callback exception into a generic interrupted statement.
            stopped = error
            return 1
        return 0

    driver.set_progress_handler(check, 10_000)
    try:
        yield
    except OperationalError as error:
        if stopped is not None:
            raise stopped from error
        raise
    finally:
        driver.set_progress_handler(None, 0)
