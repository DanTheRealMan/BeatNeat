"""Whether a stopped Bulk Apply's batch Undo is running now (0.8.65 review).

A batch Undo (``stopped_batch_undo``) marks its batch ``running`` in the batch's journal for as
long as it runs, and that mark outlives a run that stopped with the program. Whether the run
behind a mark is still going is decided here:

* **Acting on a batch** (a new run, start-up recovery, Reconcile inventory) is done only by the
  process that holds writing, and only that process runs batch Undos. For it a run is live only
  while this process registered it (``claim``): a mark left by another process is over, since
  that process no longer writes. ``live_here`` says so.
* **Showing a batch** (the recovery list, Activity's row) may happen in a process that does not
  write while the writer runs the Undo. There a mark of another process counts as live while
  that process still exists. ``may_be_live`` says so; it never decides an action.
* **Which applies** (0.8.65 verification): ``counts_as_running`` asks whether this process
  writes the database (``writes_here``: it holds its writer lease, or runs without one). The
  process that writes is the only one that can run a batch Undo, so for it a mark of another
  process is over even when another program now has that process's number; the recovery list,
  the row and Reconcile inventory then settle the batch. ``may_be_live`` is for a process that
  only reads.

Example: the server runs a batch Undo while the desktop only reads. The desktop's recovery list
leaves the batch out (``may_be_live``: the server's process exists) and Activity says it is being
undone. The server stops with the program; at its next start its recovery finds the mark and
closes it (``live_here`` is false for a mark of an earlier process).
"""

from __future__ import annotations

import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Final
from uuid import uuid4

BATCH_UNDO_KEY: Final = "batch_undo"
RUNNING: Final = "running"
ALREADY_RUNNING: Final = (
    "An Undo of this Bulk Apply is already running. Wait for it to end; its result is shown on "
    "the Bulk Apply's row in Activity."
)

# One per process: a mark that carries another token was left by another process.
_PROCESS_TOKEN: Final = uuid4().hex
_LOCK: Final = threading.Lock()
# The batches whose Undo runs in this process: batch operation id -> run id.
_LIVE: Final[dict[str, str]] = {}


def process_fields() -> dict[str, object]:
    """What a ``running`` mark records about the process that runs it."""

    return {"process_id": os.getpid(), "process_token": _PROCESS_TOKEN}


def running_mark(payload: object) -> dict[str, object] | None:
    """The batch Undo a batch's journal says is running, else None."""

    if not isinstance(payload, dict):
        return None
    run = payload.get(BATCH_UNDO_KEY)
    if isinstance(run, dict) and run.get("state") == RUNNING:
        return run
    return None


def live_here(payload: object) -> bool:
    """Whether the batch Undo marked running in ``payload`` runs in this process now."""

    run = running_mark(payload)
    if run is None or run.get("process_token") != _PROCESS_TOKEN:
        return False
    with _LOCK:
        return run.get("run_id") in _LIVE.values()


def may_be_live(payload: object) -> bool:
    """For showing only: whether the run behind a ``running`` mark may still be going (this
    process runs it, or the process that started it still exists)."""

    run = running_mark(payload)
    if run is None:
        return False
    if run.get("process_token") == _PROCESS_TOKEN:
        return live_here(payload)
    process_id = run.get("process_id")
    if isinstance(process_id, bool) or not isinstance(process_id, int):
        return False  # a mark from before the process was recorded
    if process_id == os.getpid():
        return False  # an earlier process with this process's number
    from beatneat.db.writer_lease import _process_exists

    return _process_exists(process_id)


def writes_here(session_factory: object) -> bool:
    """Whether this process writes the database behind ``session_factory``: it holds that
    database's writer lease, or it runs without one (a script, a test)."""

    from beatneat.db.writer_lease import started_lease, writing_has_ended

    keywords = getattr(session_factory, "kw", None)
    engine = keywords.get("bind") if isinstance(keywords, dict) else None
    if engine is None:
        return True
    lease = started_lease(engine)
    return not writing_has_ended(engine) if lease is None else bool(lease.held)


def counts_as_running(payload: object, session_factory: object) -> bool:
    """Whether the batch Undo marked running in ``payload`` counts as running here: in a
    process that writes, only a run this process registered (``live_here``); in one that only
    reads, any run whose process may still exist (``may_be_live``)."""

    if writes_here(session_factory):
        return live_here(payload)
    return may_be_live(payload)


@contextmanager
def claim(operation_id: str, run_id: str) -> Iterator[None]:
    """Register the batch Undo ``run_id`` of ``operation_id`` as running in this process for
    the ``with`` block; raises ``ValueError`` (``ALREADY_RUNNING``) when one already runs."""

    with _LOCK:
        if operation_id in _LIVE:
            raise ValueError(ALREADY_RUNNING)
        _LIVE[operation_id] = run_id
    try:
        yield
    finally:
        with _LOCK:
            _LIVE.pop(operation_id, None)


__all__ = [
    "ALREADY_RUNNING",
    "BATCH_UNDO_KEY",
    "RUNNING",
    "claim",
    "counts_as_running",
    "live_here",
    "may_be_live",
    "process_fields",
    "running_mark",
    "writes_here",
]
