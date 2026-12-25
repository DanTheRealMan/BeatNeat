"""Who owns a durable run, and when its work has settled (0.8.64 review, T1013d to T1013f).

A run's owner is ``host:pid:token`` (``automation/runs.OperationRunManager.owner``). Its process
number alone is not enough: a number is reused once the process ends (even by this very
process). So since 0.9.9 the token ends with the process's start (:func:`new_owner`), and a
process that started at another time is another one (``process_alive.program_still_runs``).
A process on another computer cannot be asked. A run that measures writes its
checkpoints, which only the writer may (the process that holds the database writer lease), so
each segment records the lease it runs under (``progress.writer``: the lease's holder, whose
token is new with every program) and one decision, :func:`owns`, serves both the lane share
(``automation/tempo_key_batch.measurement_running``) and recovery:

* an owner in this process owns the run while it is one of this process's run managers
  (:func:`register`); this process's number with another token is an earlier program's;
* an owner elsewhere on this computer owns it while its process exists *and* the run's recorded
  lease is the current one (the lease row names it, with a fresh heartbeat);
* an owner on another computer owns it while the run's recorded lease is the current one.

A run without an owner or a process number is not known to have ended (it counts, as before).

A run its owner no longer owns is *recoverable* by the lease holder (:func:`recoverable`; the
schedule's look marks it interrupted, ``OperationRunManager.reconcile_stale_runs``) once its
work has positively settled: its process here is gone or its number reused, or it has not been
written for longer than a lease lasts, or (an owner on this computer, one clock) not since the
current lease was acquired. An owner on another computer always needs the lease's length of
quiet (T1013f): the two computers' clocks may differ. A former writer whose process still runs
but no longer holds the lease is not the owner: its run is recovered once settled so.

What makes "settled" hold (T1013f): every commit of a run's segment is fenced to the writer
permit it started under (``automation/writer_permit``, ``WriterPermit.holds_lease_in``): a
measurement's checkpoints, current measurements and mood observations
(``TempoKeyBatchRepository.save``) and the run's own progress and end
(``OperationRunManager._write``). Each takes the write lock and finds the lease row still naming
that acquisition, so once the lease is another process's, a former writer's chunk still in
flight can no longer land; its run is the writer's to recover.
"""

from __future__ import annotations

import os
import socket
import threading
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any, Final
from uuid import uuid4

from beatneat.db.writer_lease import LEASE_TTL, _is_stale
from beatneat.process_alive import process_started_at, program_still_runs

_LOCK: Final = threading.Lock()
_LOCAL: set[str] = set()
# The lease row as ``owns`` reads it: its holder, heartbeat and acquisition time.
LEASE_SQL: Final = "SELECT holder, heartbeat_at, acquired_at FROM writer_leases WHERE id = 1"


def new_owner() -> str:
    """A new owner in this process, with its start time as the writer lease's holder has it."""

    pid = os.getpid()
    started = process_started_at(pid)
    birth = "" if started is None else f".p{started}"
    return f"{socket.gethostname()}:{pid}:{uuid4().hex[:8]}{birth}"


def register(owner: str) -> None:
    """``owner`` is one of this process's run managers (it runs the runs it owns)."""

    with _LOCK:
        _LOCAL.add(owner)


def unregister(owner: str) -> None:
    with _LOCK:
        _LOCAL.discard(owner)


def local(owner: str) -> bool:
    with _LOCK:
        return owner in _LOCAL


def _parts(owner: str) -> tuple[str, str]:
    host, _, rest = owner.partition(":")
    return host, rest.partition(":")[0]


def _moment(value: object) -> datetime | None:
    try:
        stamp = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return stamp if stamp.tzinfo is not None else stamp.replace(tzinfo=UTC)


def _here(owner: str, host: str | None) -> bool:
    return _parts(owner)[0].casefold() == (host or socket.gethostname()).casefold()


def holds_lease(
    writer: str | None, lease: Sequence[Any] | None, *, now: datetime | None = None
) -> bool:
    """Whether ``writer`` (the lease a run's segment runs under) is the current writer lease:
    the lease row (``holder``, ``heartbeat_at``, ...) names it, with a fresh heartbeat."""

    if not writer or lease is None or lease[0] is None:
        return False
    return str(lease[0]) == writer and not _is_stale(lease[1], now or datetime.now(UTC))


def owns(
    owner: str | None,
    process_id: int | None,
    writer: str | None,
    *,
    lease: Sequence[Any] | None,
    process_exists: Callable[[int], bool],
    now: datetime | None = None,
    host: str | None = None,
) -> bool | None:
    """Whether the run's owner still owns it (see the module); None when the run names no owner
    or process (not known to have ended). A process on another computer is never asked."""

    if not owner or not process_id:
        return None
    if _here(owner, host):
        if not program_still_runs(owner, int(process_id), process_exists):
            return False
        if int(process_id) == os.getpid():
            return local(owner)
    return holds_lease(writer, lease, now=now)


def owner_live(
    owner: str | None,
    process_id: int | None,
    *,
    lease: Sequence[Any] | None,
    process_exists: Callable[[int], bool],
    now: datetime | None = None,
    host: str | None = None,
    writer: str | None = None,
) -> bool:
    """For the lane share: the run's owner still owns it, or the run names none."""

    found = owns(
        owner, process_id, writer, lease=lease, process_exists=process_exists, now=now, host=host
    )
    return found is not False


def recoverable(
    owner: str | None,
    process_id: int | None,
    updated_at: str | None,
    *,
    lease: Sequence[Any] | None,
    process_exists: Callable[[int], bool],
    now: datetime | None = None,
    host: str | None = None,
    writer: str | None = None,
) -> bool:
    """Whether the lease holder may take the run for interrupted: its owner no longer owns it
    and its work has positively settled (see the module)."""

    moment = now or datetime.now(UTC)
    found = owns(
        owner, process_id, writer, lease=lease, process_exists=process_exists, now=moment, host=host
    )
    if found is not False or owner is None or process_id is None:
        return False
    if _here(owner, host) and (
        int(process_id) == os.getpid()
        or not program_still_runs(owner, int(process_id), process_exists)
    ):
        # Its process is gone, or its number is this process's now: ended.
        return True
    written = _moment(updated_at)
    if written is None:
        return True
    acquired = _moment(lease[2]) if lease is not None and len(lease) > 2 else None
    if _here(owner, host) and acquired is not None and written <= acquired:
        # Not written since the current lease was acquired (by this computer's one clock): its
        # owner may write no more (its commits are fenced to its own lease).
        return True
    # T1013f: another computer's clock may differ from this one's: a lease's length of quiet.
    return moment - written > LEASE_TTL


def owner_gone(
    owner: str | None,
    process_id: int | None,
    updated_at: str | None,
    *,
    lease: Sequence[Any] | None,
    process_exists: Callable[[int], bool],
    now: datetime | None = None,
    host: str | None = None,
    writer: str | None = None,
) -> bool:
    """The look's first answer (:func:`recoverable`); the write checks again, in its own
    transaction, with the lease row it reads there."""

    return recoverable(
        owner,
        process_id,
        updated_at,
        lease=lease,
        process_exists=process_exists,
        now=now,
        host=host,
        writer=writer,
    )


__all__ = [
    "LEASE_SQL",
    "holds_lease",
    "local",
    "new_owner",
    "owner_gone",
    "owner_live",
    "owns",
    "recoverable",
    "register",
    "unregister",
]
