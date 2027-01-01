"""Serialize projection of one journal operation across service instances."""

import logging
from _thread import LockType
from collections.abc import Callable, Collection, Sequence
from threading import Lock
from weakref import WeakValueDictionary

from beatneat.application.recovery_availability import unavailable
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEvent
from beatneat.db.file_transaction_repository import FileTransactionEvent

_guard = Lock()
_locks: WeakValueDictionary[str, LockType] = WeakValueDictionary()


def projection_lock(operation_id: str) -> LockType:
    # The writer lease already excludes another process. A waiter keeps the same
    # lock alive until the last call finishes, without retaining the whole journal.
    with _guard:
        lock = _locks.get(operation_id)
        if lock is None:
            lock = Lock()
            _locks[operation_id] = lock
        return lock


def recover_projections[Event: (FileTransactionEvent, ArtworkTransactionEvent)](
    page: Callable[[int], Sequence[Event]],
    eligible: Callable[[Event], bool],
    project: Callable[[str], object],
    *,
    scanning: bool,
    cancelled: Callable[[], bool] | None,
    expected_errors: tuple[type[Exception], ...],
    only: Collection[str] | None = None,
) -> tuple[int, int, int, frozenset[str]]:
    """A scan walks all head pages. Startup keeps its single bounded pass.

    Advance by sequence, not offset: completed entries disappear, and a failed
    projection may have appended an intent. Never retry that operation in this pass.

    Last come the entries that failed for a reason that stays: the scan reads their songs like
    any other. A busy library or a drive that does not answer passes, so those can wait. ``only``
    limits the pass to these entries.
    """
    examined = completed = failed = after = 0
    refused: set[str] = set()
    visited: set[str] = set()
    while not (cancelled and cancelled()):
        batch = page(after)
        if not batch:
            break
        for event in batch:
            if cancelled and cancelled():
                return examined, completed, failed, frozenset(refused)
            if event.event_type not in {
                "FILESYSTEM_COMMITTED",
                "PROJECTION_INTENT",
                "PROJECTION_UPDATED",
            }:
                continue
            if event.operation_id in visited or (
                only is not None and event.operation_id not in only
            ):
                continue
            try:
                if not eligible(event):
                    continue
                visited.add(event.operation_id)
                lock = projection_lock(event.operation_id)
                if not lock.acquire(blocking=not scanning):
                    continue
                examined += 1
                try:
                    project(event.operation_id)
                finally:
                    lock.release()
            except Exception as exc:
                if not scanning and not isinstance(exc, expected_errors):
                    raise
                if not unavailable(exc):
                    refused.add(event.operation_id)
                if scanning and only is None:
                    # A known reason needs no stack trace on every scan.
                    known = isinstance(exc, expected_errors)
                    logging.getLogger(__name__).warning(
                        "Scan recovery failed for a journal entry: %s", exc, exc_info=not known
                    )
                failed += 1
            else:
                completed += 1
        if not scanning:
            break
        after = batch[-1].sequence
    return examined, completed, failed, frozenset(refused)
