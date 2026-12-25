"""Bind a restart reservation to the database's actual automation writer."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from beatneat.application.upgrade_reservation import (
    UPDATE_PENDING_MESSAGE,
    UpgradeReservation,
    UpgradeReservationStore,
)
from beatneat.db.writer_lease import WriterLease, live_holder_record
from beatneat.installation_guard import check_published_installation


class ServerUpgradeHandoff:
    def __init__(self, data_dir: Path, database: Path, lease: WriterLease) -> None:
        self._store = UpgradeReservationStore(data_dir)
        self._database = database
        self._lease = lease
        self._observed = self._store.current()
        self._owned: UpgradeReservation | None = None
        self.waiting = self._store.pending()
        if self.waiting and self._observed is not None and self._observed.kind == lease.kind:
            check_published_installation()

    def before_acquire(self) -> str | None:
        if not self._store.pending():
            self.waiting = False
            return None
        self.waiting = True
        observed = self._observed
        if (
            observed is None
            or observed.kind != self._lease.kind
            or self._store.current() != observed
        ):
            return UPDATE_PENDING_MESSAGE
        return None

    def reserve_restart(self) -> str | None:
        # A read-only server can exit itself, but only the writer reserves the DB
        # between its own exit and a replacement's acquisition.
        if not self._lease.held:
            return None
        if not self._holds_writer_lease():
            raise ValueError("The background server no longer holds the database writer lease.")
        try:
            self._owned = self._store.publish(self._lease.holder, kind=self._lease.kind)
        except (OSError, RuntimeError) as exc:
            raise ValueError("BeatNeat could not reserve the database for restart.") from exc
        return self._owned.identifier

    def cancel_restart(self) -> None:
        if self._owned is None:
            return
        if not self._holds_writer_lease() or not self._store.clear(self._owned):
            raise ValueError(
                "The restart reservation changed. The background server stays drained."
            )
        self._owned = None

    def recovered(self, summary: Mapping[str, object] | None) -> None:
        observed = self._observed
        if not self.waiting or observed is None:
            return
        if summary is not None and any(name.endswith("_error") for name in summary):
            return
        if not self._holds_writer_lease():
            return
        check_published_installation()
        if self._store.clear(observed):
            self.waiting = False
            self._observed = None

    def _holds_writer_lease(self) -> bool:
        record = live_holder_record(self._database)
        return (
            self._lease.held
            and record is not None
            and record.holder == self._lease.holder
            and record.kind == self._lease.kind
        )
