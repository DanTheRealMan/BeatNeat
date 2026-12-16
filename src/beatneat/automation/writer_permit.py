"""A plugin run's writer permit: its commits bound to the writer acquisition it was admitted
under (plugins that propose; Codex T0998).

``AutomationService.derived_writes_allowed`` answers from this process's cached state: the
desktop's gate, or a server's readiness, which trusts the local ``WriterLease.held``. Between
another process taking the lease over and this one noticing at its next heartbeat, both still
say yes. A plugin run's commits (a batch's proposals, evidence, store writes, journals and
receipt; the finish's transaction) must not land in that window.

:class:`WriterPermit` is taken when a run's segment starts (:meth:`WriterPermit.admit`): the
cached state must allow writes, and this process's lease must be held, with the database's
lease row naming this process's acquisition (its holder and the ``acquired_at`` of that claim).
It is checked again before each batch and each journal (:meth:`__call__`, a short read) and,
just before each commit, inside the commit's own transaction (:meth:`holds_in`): the row must
still name the same acquisition, the lease must still be the one taken then
(``acquired_count``), and the cached state must still allow writes (a drain, a recovery, a
closing window). :meth:`holds_in` checks the row with a write that changes nothing and applies
only to that acquisition's row. The driver begins a transaction only at its first write, so a
plain read would not bind the commit; this write begins it and takes SQLite's write lock, and no
other process can take the lease over until the commit ends (a lock it cannot get refuses the
permit). A commit never lands after a takeover; the run pauses instead. A process without a
writer lease (a one-shot command) holds the permit as it writes today.

0.8.64 review (T1013f): a measurement's segment takes a permit the same way
(``automation/tempo_key_batch.admit_writes``), and so does the overnight schedule's look. Their
commits check :meth:`holds_lease_in`: the lease part alone, so a drain or a closing window still
saves a run's last checkpoint and its pause, and a busy database is waited out rather than
taken for a lost lease.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, cast

from sqlalchemy import Connection, CursorResult, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from beatneat.db.writer_lease import WriterLeaseUnavailableError

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

_LEASE_ROW: Final = "SELECT holder, acquired_at FROM writer_leases WHERE id = 1"
# Changes nothing; applies only while the row is still this acquisition's, and takes the lock.
_HOLD_ROW: Final = (
    "UPDATE writer_leases SET holder = holder "
    "WHERE id = 1 AND holder = :holder AND acquired_at = :acquired_at"
)


class WriterPermitRefused(ValueError):
    """0.8.64 review (T1013h): a segment of a lease-bound run (``RunSpec.lease_bound``: a
    measurement) refused its writer permit when it started (this process may not write now, or
    the lease row names another acquisition). The run ends interrupted, not failed, so the
    overnight schedule does not count the night as done for its kind."""


@dataclass(frozen=True, slots=True)
class WriterPermit:
    """The writer acquisition a run's segment was admitted under (see the module)."""

    service: AutomationService
    holder: str | None = None
    acquired_count: int | None = None
    acquired_at: str | None = None

    @classmethod
    def admit(cls, service: AutomationService) -> WriterPermit | None:
        """The permit of this process's current acquisition, or None when it may not write."""

        if not service.derived_writes_allowed():
            return None
        lease = getattr(service, "writer_lease", None)
        if lease is None:
            return cls(service)
        if not bool(getattr(lease, "held", False)):
            return None
        with service.session_factory() as session:
            row = session.execute(text(_LEASE_ROW)).first()
        if row is None or str(row[0]) != str(lease.holder):
            return None
        return cls(
            service,
            holder=str(lease.holder),
            acquired_count=int(getattr(lease, "acquired_count", 0)),
            acquired_at=str(row[1]),
        )

    def _cached(self) -> bool:
        if not self.service.derived_writes_allowed():
            return False
        if self.holder is None:
            return True
        lease: Any = getattr(self.service, "writer_lease", None)
        return (
            lease is not None
            and bool(getattr(lease, "held", False))
            and str(lease.holder) == self.holder
            and int(getattr(lease, "acquired_count", -1)) == self.acquired_count
        )

    def __call__(self) -> bool:
        """Whether the run may still write: the cached state and a short read of the lease."""

        if not self._cached():
            return False
        if self.holder is None:
            return True
        with self.service.session_factory() as session:
            row = session.execute(text(_LEASE_ROW)).first()
        return row is not None and str(row[0]) == self.holder and str(row[1]) == self.acquired_at

    def holds_in(self, session: Session) -> bool:
        """The same check inside ``session`` (the commit's transaction), holding the write lock
        from here to the commit: false when the row names another acquisition, or when this
        transaction cannot take the lock."""

        if not self._cached():
            return False
        if self.holder is None:
            return True
        try:
            result = session.execute(
                text(_HOLD_ROW), {"holder": self.holder, "acquired_at": self.acquired_at}
            )
        except (OperationalError, WriterLeaseUnavailableError):
            return False
        return cast("CursorResult[Any]", result).rowcount == 1

    def holds_lease_in(self, session: Session | Connection) -> bool:
        """0.8.64 review (T1013f): the lease part of :meth:`holds_in` alone, inside ``session``
        (the commit's transaction, holding the write lock from here to the commit): this
        acquisition's lease still held here and its row still naming it. For a run's own
        writes (a measurement's checkpoints, the overnight schedule's changes, a run's progress
        and end), with two differences: whether writes are allowed now is not asked (a drain or
        a closing window still saves the run's last checkpoint and its pause), and a busy
        database raises (``retry_when_busy`` waits it out) instead of refusing."""

        if self.holder is None:
            return True
        lease: Any = getattr(self.service, "writer_lease", None)
        if (
            lease is None
            or not bool(getattr(lease, "held", False))
            or str(lease.holder) != self.holder
            or int(getattr(lease, "acquired_count", -1)) != self.acquired_count
        ):
            return False
        try:
            result = session.execute(
                text(_HOLD_ROW), {"holder": self.holder, "acquired_at": self.acquired_at}
            )
        except WriterLeaseUnavailableError:
            return False
        return cast("CursorResult[Any]", result).rowcount == 1


__all__ = ["WriterPermit", "WriterPermitRefused"]
