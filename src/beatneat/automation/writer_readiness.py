"""Whether this server may write right now, and draining it for a restart (0.7.69).

A server that holds the database writer lease runs startup recovery before it writes. Until 0.7.69
recovery ran only when the lease was taken at start: a server started while the previous process
still held it took the lease later from its heartbeat, never recovered, and its first
``library.full_auto.execute`` failed with HTTP 500 ``WriterLeaseUnavailableError``.

``WriterReadiness`` is attached to the lease (``attach``) and to the activity registry
(``admit_operation``):

* **Recovery whenever the lease is taken.** The acquisition inside ``WriterLease.start`` recovers
  in the starting thread, as before; a later acquisition (heartbeat or a write's retry) recovers
  in its own thread. While recovery runs, writes are refused: every write statement outside the
  recovery's own thread (``admit_statement``, ``WriterRecoveringError``) and every new write
  operation (``admit_operation``). When a check cannot list its files, changes that could
  touch those files stay on hold. Unrelated work can continue.
* **Refusals instead of a 500.** A write operation is refused before it starts while another
  process holds the lease (``WriterLeaseUnavailableError``), while recovery runs
  (``WriterRecoveringError``) or while the server drains (``WriterDrainingError``); the HTTP API
  answers 503 with ``Retry-After`` and the code, MCP and the terminal name the code.
* **Drain and restart.** ``request_drain`` stops accepting new write operations at once, waits
  until no write operation is in flight (each finishes as it would: a Full Auto batch, a
  duplicates removal or an artist unification ends at its own boundary, its results returned to
  its client) and then, with ``exit_when_drained``, ends the process through ``exit_hook`` (the
  API server shuts down gracefully and releases the lease). ``cancel_drain`` accepts writes
  again if the process has not exited. Reads, status and playback are never refused.

``document`` is the ``writer`` part of ``system.activity`` / ``GET /v1/status/busy``.

0.8.59: ``take_lease`` (``system.take_writing``) takes a free lease at once instead of at the
next heartbeat: a desktop that hands writing to this server releases the lease and asks for it.
"""

from __future__ import annotations

import contextlib
import socket
import sys
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final, Literal
from uuid import UUID

from beatneat.application.upgrade_reservation import UPDATE_PENDING_MESSAGE
from beatneat.automation.upgrade_handoff import ServerUpgradeHandoff
from beatneat.db.writer_lease import (
    WriterDrainingError,
    WriterLease,
    WriterLeaseUnavailableError,
    WriterRecoveringError,
)
from beatneat.installation_guard import INSTALLATION_CHANGED_MESSAGE

WriterState = Literal["no_lease", "read_only", "recovering", "ready", "draining", "drained"]
RecoveryState = Literal["not_run", "running", "completed", "failed"]
type PreviewWriterIdentity = tuple[UUID, int]

DRAIN_POLL_SECONDS: Final = 0.5
# The drain's exit waits this long after the last write finished, so the response of the call
# that finished it (and of the drain request itself) reaches its client first.
EXIT_DELAY_SECONDS: Final = 1.0
MAX_DRAIN_WAIT_SECONDS: Final = 86_400.0
# 0.8.59: system.take_writing waits at most this long for another holder to let go.
MAX_TAKE_WAIT_SECONDS: Final = 60.0
TAKE_POLL_SECONDS: Final = 0.25


class WriterExitingError(ValueError):
    """A drain can no longer be cancelled because the server has started to exit."""


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _plain_writer(record: Any) -> str:
    """Who writes, in plain words ("The desktop app on this computer")."""

    kind = getattr(record, "kind", None)
    host = str(getattr(record, "host", "") or "")
    where = (
        "on this computer" if host.casefold() == socket.gethostname().casefold() else "elsewhere"
    )
    names = {
        "desktop app": "The desktop app",
        "automation API server": "Another background server",
        "automation MCP server": "The MCP server",
    }
    if not isinstance(kind, str):
        return "Another BeatNeat process"
    return f"{names.get(kind, 'Another BeatNeat process')} {where}"


def _stderr(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def _recovery_kinds(operation: str) -> frozenset[str]:
    """Which interrupted writes can conflict with this operation?

    The activity registry checks the actual operation again on submission or resume.
    A retry reconciles a previous intent under its own journal checks.
    """

    if operation in {
        "operations.runs.submit",
        "operations.runs.resume",
        "history.file_recovery.retry",
    }:
        return frozenset()

    from beatneat.automation.lanes import MEDIA_WRITE_EFFECTS
    from beatneat.automation.service import capability_effects

    if capability_effects().get(operation) not in MEDIA_WRITE_EFFECTS:
        return frozenset()
    if operation.startswith(
        ("library.playlists.", "media_servers.kodi.playlists.", "plex.playlists.recipes.")
    ):
        return frozenset({"playlist"})
    if operation.startswith(("history.sidecar_settlement.", "plex.nfo.")):
        return frozenset({"folder file"})
    if operation.startswith(
        ("artwork.artist_images.", "media_servers.kodi.album_covers.", "library.folder_art.")
    ):
        return frozenset({"picture", "folder file"})
    # An embedded cover also changes its song. Moving or removing a song can change
    # a companion file and a playlist, even when the caller requests only a rename.
    kinds = {"song"}
    if operation.startswith(("artwork.", "review.saved_covers.", "library.albums.mixed_covers.")):
        kinds.add("picture")
    if operation.startswith(
        (
            "review.apply.",
            "review.album.apply.",
            "review.undo",
            "review.bulk_undo",
            "review.stopped_batch_undo.",
            "library.full_auto.",
            "library.tranche.",
        )
    ):
        kinds.update(("picture", "folder file", "playlist"))
    if operation.startswith(
        (
            "library.rename.",
            "library.content_mismatch.rename.",
            "library.delete.",
            "library.unreadable.recycle.",
            "library.duplicates.remove.",
            "library.duplicates.restore",
            "library.duplicates.reaudit.",
            "duplicates.",
            "library.recovery.restore.",
            "library.convert_",
            "library.mp2_in_mp3.",
            "library.riff_wrapped_mp3.",
        )
    ):
        kinds.update(("folder file", "playlist"))
    return frozenset(kinds)


@dataclass(frozen=True, slots=True, eq=False)
class LocalDrain:
    """A single local request, held by identity and never reconstructed from an argument."""

    restart: bool
    jobs_pending: Callable[[], bool]


class WriterReadiness:
    """The writer lease, startup recovery and drain state of one server (see the module)."""

    def __init__(
        self,
        *,
        recover: Callable[[], Mapping[str, Any] | None],
        writes_in_flight: Callable[[], int],
        activities_in_flight: Callable[[], int] | None = None,
        label: str = "background server",
        report: Callable[[str], None] = _stderr,
        clock: Callable[[], float] = time.monotonic,
        poll_seconds: float = DRAIN_POLL_SECONDS,
        exit_delay_seconds: float = EXIT_DELAY_SECONDS,
        upgrade_handoff: ServerUpgradeHandoff | None = None,
    ) -> None:
        self._recover = recover
        self._writes_in_flight = writes_in_flight
        self._activities_in_flight = activities_in_flight or writes_in_flight
        self._label = label
        self._report = report
        self._clock = clock
        self._poll_seconds = max(0.01, float(poll_seconds))
        self._exit_delay_seconds = max(0.0, float(exit_delay_seconds))
        self._upgrade_handoff = upgrade_handoff
        self._condition = threading.Condition()
        self.lease: Any | None = None
        self.exit_hook: Callable[[], None] | None = None
        # 0.8.65 verification: work that starts once recovery has finished and writes are
        # accepted (the saved covers' catch-up run), never inside recovery.
        self.after_recovery: Callable[[], None] | None = None
        # Recovery.
        self._recovery_state: RecoveryState = "not_run"
        self._recovery_runs = 0
        self._recovery_late = False
        self._recovery_started_at: str | None = None
        self._recovery_finished_at: str | None = None
        self._recovery_started_monotonic: float | None = None
        self._recovery_seconds: float | None = None
        self._recovery_error: str | None = None
        self._recovery_summary: dict[str, Any] | None = None
        self._recovery_thread: threading.Thread | None = None
        # Drain.
        self._drain: dict[str, Any] | None = None
        self._local_drain: LocalDrain | None = None
        self._drain_revision = 0
        self._drain_thread: threading.Thread | None = None
        self._drain_monitor_closed = False
        self._exiting = False
        self._installation_restart = False
        # 0.9.11: this server ends without a drain (its app or its terminal closed).
        self._closing = False
        # Until when the end of this server waits for its running changes (monotonic).
        self.ends_by: float | None = None

    # ---- wiring -------------------------------------------------------------------------------
    def attach(self, lease: Any) -> None:
        """Recover whenever ``lease`` is taken and refuse writes while recovery runs."""

        self.lease = lease
        lease.on_acquired = self._lease_acquired
        lease.admit = self.admit_statement
        if self._upgrade_handoff is not None:
            lease.before_acquire = self._before_acquire

    def _before_acquire(self) -> str | None:
        if self._closing:
            return "The background server is closing."
        if self.draining:
            return "The background server is draining for restart."
        handoff = self._upgrade_handoff
        return None if handoff is None else handoff.before_acquire()

    # ---- recovery -----------------------------------------------------------------------------
    def _lease_acquired(self, at_start: bool) -> None:
        if at_start:
            self._run_recovery(late=False)
            return
        with self._condition:
            if self._recovery_state == "running":
                return
            # Marked running before the thread starts, so writes are refused at once.
            self._begin_recovery(late=True)
        self._report(
            f"{self._label}: took the database writer lease; running startup recovery now "
            "(writes are refused until it has finished)"
        )
        thread = threading.Thread(
            target=self._recover_in_thread, name="mp3-cleaner-writer-recovery", daemon=True
        )
        self._recovery_thread = thread
        thread.start()

    def _begin_recovery(self, *, late: bool) -> None:
        self._recovery_state = "running"
        self._recovery_runs += 1
        self._recovery_late = late
        self._recovery_started_at = _now()
        self._recovery_started_monotonic = self._clock()
        self._recovery_finished_at = None
        self._recovery_seconds = None
        self._recovery_error = None
        self._recovery_summary = None

    def _recover_in_thread(self) -> None:
        self._finish_recovery()
        self._report(
            f"{self._label}: startup recovery "
            + ("finished; writes are accepted" if self.writes_accepted else "finished")
        )

    def _run_recovery(self, *, late: bool) -> None:
        with self._condition:
            if self._recovery_state == "running":
                return
            self._begin_recovery(late=late)
        self._finish_recovery()

    def _finish_recovery(self) -> None:
        summary: Mapping[str, Any] | None = None
        error: str | None = None
        try:
            lease = self.lease
            if lease is not None and hasattr(lease, "exempt"):
                with lease.exempt():
                    summary = self._recover()
            else:
                summary = self._recover()
            if self._upgrade_handoff is not None:
                self._upgrade_handoff.recovered(summary)
        except Exception as exc:  # recovery must never keep the server from writing at all
            error = type(exc).__name__
        with self._condition:
            started = self._recovery_started_monotonic
            self._recovery_seconds = (
                None if started is None else round(max(0.0, self._clock() - started), 3)
            )
            self._recovery_finished_at = _now()
            self._recovery_error = error
            self._recovery_summary = None if summary is None else dict(summary)
            self._recovery_state = "failed" if error is not None else "completed"
            self._condition.notify_all()
        after = self.after_recovery
        if after is not None and self.writes_accepted:
            # What it starts reports its own refusal; recovery's outcome stands either way.
            with contextlib.suppress(Exception):
                after()

    def wait_for_recovery(self, timeout: float | None = None) -> bool:
        """Block until no recovery runs (tests and the drain); ``False`` on timeout."""

        with self._condition:
            return self._condition.wait_for(
                lambda: self._recovery_state != "running", timeout=timeout
            )

    @property
    def recovering(self) -> bool:
        return self._recovery_state == "running"

    # ---- admission ----------------------------------------------------------------------------
    def admit_statement(self) -> None:
        """The write guard's check while the lease is held: no writes while recovery runs."""

        if self._recovery_state == "running":
            raise WriterRecoveringError(self._recovering_message())
        if self._upgrade_handoff is not None and self._upgrade_handoff.waiting:
            raise WriterLeaseUnavailableError(UPDATE_PENDING_MESSAGE)

    def refuse_new_writes(self, ends_by: float) -> float:
        """0.9.11: this server ends: no new write operation starts. The running ones go on to
        their next safe point (``automation/end_writing``), until ``ends_by`` (monotonic; the
        first call's is kept and returned). Unlike a drain it reserves nothing for a successor.
        No lock: a stop signal asks this too."""

        self._closing = True
        if self.ends_by is None:
            self.ends_by = ends_by
        return self.ends_by

    def admit_operation(self, operation: str) -> None:
        """Refuse a new write operation that this server cannot run now (see the module)."""

        if self._closing:
            raise WriterDrainingError(
                f"writer_draining: this {self._label} is closing and accepts no new writes "
                f"({operation} refused)."
            )
        if self._drain is not None:
            raise WriterDrainingError(
                f"writer_draining: this {self._label} is draining for a restart and accepts no "
                f"new writes ({operation} refused); retry against the restarted server."
            )
        if self._upgrade_handoff is not None and self._upgrade_handoff.waiting:
            raise WriterLeaseUnavailableError(UPDATE_PENDING_MESSAGE)
        lease = self.lease
        if lease is None:
            return
        if not bool(getattr(lease, "held", False)):
            if reason := getattr(lease, "waiting_for_owner", None):
                raise WriterRecoveringError(f"writer_recovering: {reason}")
            raise WriterLeaseUnavailableError(
                f"writer_lease_unavailable: another BeatNeat process holds the database write "
                f"lease ({getattr(lease, 'other_holder', None) or 'unknown holder'}); this "
                f"{self._label} is read-only until that process stops or releases writing "
                f"({operation} refused). It takes the lease within about "
                f"{WriterLeaseUnavailableError.retry_after_seconds} s of that and recovers "
                "before it writes."
            )
        if self._recovery_state == "running":
            raise WriterRecoveringError(self._recovering_message(operation))
        # 0.9.13: one long change to the library is being made now.
        if isinstance(lease, WriterLease) and (refusal := lease.long_write_refusal()) is not None:
            raise refusal
        self.check_recovery(operation)

    def check_recovery(self, operation: str) -> None:
        """Refuse only writes that depend on a failed listing in the current run."""

        summary = self._recovery_summary or {}
        if self._recovery_error is None and "transactions_error" not in summary:
            return
        kinds = _recovery_kinds(operation)
        if not kinds:
            return
        failures = summary.get("transactions", {}).get("step_failures", ())
        if failures:
            # The open-change index covers songs, pictures and folder files.
            # Playlist receipts have their own independent journal.
            if kinds.intersection({"song", "picture", "folder file"}):
                kinds = kinds.union({"file"})
            steps = [f["step"] for f in failures if f["kind"] in kinds]
            if not steps:
                return
            what = ", ".join(steps)
        else:
            # A failure outside the named checks gives no evidence of which files
            # were checked. Reads, settings and other non-media work stay available.
            what = "interrupted file changes"
        raise WriterLeaseUnavailableError(
            f"BeatNeat could not check {what}. Restart the server before making this change."
        )

    def preview_writer_identity(self) -> PreviewWriterIdentity | None:
        """Bind an exact preview to this recovered lease and uninterrupted admission window."""
        lease = self.lease
        revision = self._drain_revision
        if not isinstance(lease, WriterLease) or not self._can_bind_preview():
            return None
        acquisition = lease.acquisition_identity()
        # Admission can check this under the activity registry lock. The drain counts registered
        # writes under its condition, so do not take the condition from here.
        if (
            acquisition is None
            or lease is not self.lease
            or revision != self._drain_revision
            or not self._can_bind_preview()
        ):
            return None
        return acquisition, revision

    def _can_bind_preview(self) -> bool:
        return (
            self._drain is None
            and self._recovery_state == "completed"
            and (self._upgrade_handoff is None or not self._upgrade_handoff.waiting)
        )

    def _recovering_message(self, operation: str | None = None) -> str:
        refused = "" if operation is None else f" ({operation} refused)"
        return (
            f"writer_recovering: this {self._label} took the database write lease and is "
            f"running startup recovery; writes are refused until it has finished{refused}."
        )

    # ---- drain --------------------------------------------------------------------------------
    def stop_drain_monitor(self) -> None:
        """End polling at shutdown, keeping the drain and any restart reservation in force."""
        with self._condition:
            self._drain_monitor_closed = True
            self._condition.notify_all()
            thread = self._drain_thread
        # The MCP exit hook closes its service from this very thread.
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=5.0)

    def request_drain(
        self,
        *,
        exit_when_drained: bool = True,
        reason: str | None = None,
        wait_seconds: float = 0.0,
        local: LocalDrain | None = None,
    ) -> dict[str, Any]:
        """Stop accepting new writes and (optionally) exit once none is in flight."""

        wait = float(wait_seconds)
        if not 0.0 <= wait <= MAX_DRAIN_WAIT_SECONDS:
            raise ValueError(f"wait_seconds must be between 0 and {MAX_DRAIN_WAIT_SECONDS:.0f}.")
        if reason is not None and len(reason) > 500:
            raise ValueError("reason must not exceed 500 characters.")
        reservation = None
        with self._condition:
            if self._drain_monitor_closed:
                raise ValueError("The background server has closed.")
            if local is not None and (
                self._drain is not None or self._installation_restart or self.exit_hook is None
            ):
                raise ValueError("The server is already stopping or cannot stop here.")
            if self._local_drain is not None and not self._installation_restart:
                raise ValueError("The server is already stopping from the status menu.")
            if self._drain is None:
                # Keep a restart's handoff. An ordinary local Stop has no replacement
                # process to claim it, so it must leave writing free after the exit.
                if self._upgrade_handoff is not None and (local is None or local.restart):
                    try:
                        reservation = self._upgrade_handoff.reserve_restart()
                    except ValueError:
                        if not self._installation_restart:
                            raise
                self._drain_revision += 1
                self._local_drain = local
                self._drain = {
                    "requested_at": _now(),
                    "exit_when_drained": bool(exit_when_drained),
                    "reason": reason,
                    "drained": False,
                    "drained_at": None,
                    "exiting": False,
                }
                self._report(
                    f"{self._label}: draining for a restart: new writes are refused"
                    + ("; the server exits once none is in flight" if exit_when_drained else "")
                )
            else:
                # A second request may only make the drain stricter (exit once drained).
                self._drain["exit_when_drained"] = (
                    bool(self._drain["exit_when_drained"]) or exit_when_drained
                )
                if reason and not self._drain.get("reason"):
                    self._drain["reason"] = reason
            if self._drain_thread is None or not self._drain_thread.is_alive():
                self._drain_thread = threading.Thread(
                    target=self._drain_loop, name="mp3-cleaner-writer-drain", daemon=True
                )
                self._drain_thread.start()
        if wait > 0:
            with self._condition:
                self._condition.wait_for(
                    lambda: (
                        self._drain_monitor_closed
                        or self._drain is None
                        or bool(self._drain.get("drained"))
                    ),
                    timeout=wait,
                )
        document = self.document()
        # Only the authenticated request that initiated this drain receives the
        # exact handoff. A second request cannot take over an existing deployment.
        if reservation is not None:
            document["restart_reservation"] = reservation
        return document

    def may_cancel_local(self, request: LocalDrain) -> bool:
        with self._condition:
            return (
                self._local_drain is request
                and not self._installation_restart
                and not self._drain_monitor_closed
                and not self._exiting
            )

    def cancel_drain(self, *, local: LocalDrain | None = None) -> dict[str, Any]:
        """Accept writes again; refused once the drain has started the process's exit."""

        with self._condition:
            if self._drain_monitor_closed:
                raise ValueError("The background server has closed.")
            if self._installation_restart:
                raise ValueError(INSTALLATION_CHANGED_MESSAGE)
            if self._local_drain is not local:
                raise ValueError("Only the program that asked for this stop can cancel it.")
            if self._drain is not None and self._drain.get("exiting"):
                raise WriterExitingError("The server is already exiting; start it again instead.")
            cancelled = self._drain is not None
            if cancelled and self._upgrade_handoff is not None:
                self._upgrade_handoff.cancel_restart()
            self._drain = None
            self._local_drain = None
            self._condition.notify_all()
        if cancelled:
            self._report(f"{self._label}: drain cancelled; writes are accepted again")
        return {**self.document(), "cancelled": cancelled}

    def restart_after_installation_change(self) -> None:
        """Let already-admitted work settle and exit with the usual restart cleanup."""
        with self._condition:
            self._installation_restart = True
        self._report(self._label + ": " + INSTALLATION_CHANGED_MESSAGE)
        self.request_drain(reason=INSTALLATION_CHANGED_MESSAGE)

    def _drain_loop(self) -> None:
        while True:
            with self._condition:
                if self._drain_monitor_closed:
                    return
                drain = self._drain
                if drain is None:
                    # A new drain must not mistake this departing thread for its own.
                    self._drain_thread = None
                    return
                # The activity registry admits a write and registers it under one lock, and
                # admission reads ``_drain``, so no write can start unseen once this counts 0.
                in_flight = (
                    self._activities_in_flight
                    if self._installation_restart
                    else self._writes_in_flight
                )
                local = self._local_drain
                busy = (
                    self._recovery_state == "running"
                    or in_flight() > 0
                    or (local is not None and local.jobs_pending())
                )
                if busy:
                    drain["drained"] = False
                    drain["drained_at"] = None
                elif not drain["drained"]:
                    drain["drained"] = True
                    drain["drained_at"] = _now()
                    self._condition.notify_all()
                if (
                    drain["drained"]
                    and drain["exit_when_drained"]
                    and self.exit_hook is not None
                    and not drain["exiting"]
                ):
                    drain["exiting"] = True
                    self._exiting = True
                    break
                self._condition.wait(timeout=self._poll_seconds)
        self._report(f"{self._label}: drained (no write in flight); exiting for restart")
        with self._condition:
            if self._condition.wait_for(
                lambda: self._drain_monitor_closed, timeout=self._exit_delay_seconds
            ):
                return
        hook = self.exit_hook
        if hook is not None:
            hook()

    @property
    def draining(self) -> bool:
        return self._drain is not None

    # ---- take writing (0.8.59) ----------------------------------------------------------------
    def take_lease(
        self,
        *,
        wait_seconds: float = 0.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> dict[str, Any]:
        """Take the writer lease now when no other process holds it (``system.take_writing``).

        A read-only server takes a freed lease by its heartbeat, within about 20 s; a desktop
        that hands writing to this server (``ui/writer_handover.py``) releases the lease and asks
        for it at once. ``wait_seconds`` (0-60) keeps trying while another process still holds
        it. Taking it starts startup recovery, as every acquisition does: writes are accepted
        once that has finished. Never takes a lease another live process holds, and refuses
        while this server drains.
        """

        wait = float(wait_seconds)
        if not 0.0 <= wait <= MAX_TAKE_WAIT_SECONDS:
            raise ValueError(
                f"wait_seconds must be between 0 and {MAX_TAKE_WAIT_SECONDS:.0f} for "
                "system.take_writing."
            )
        lease = self.lease
        if lease is None:
            raise ValueError(
                "Taking over writing requires a running automation API or MCP server. "
                "This process holds no writer lease."
            )
        if self.draining:
            raise ValueError(
                f"This {self._label} is draining for a restart, so it does not take writing."
            )
        deadline = self._clock() + wait
        while not (bool(getattr(lease, "held", False)) or lease.acquire()):
            remaining = deadline - self._clock()
            if remaining <= 0:
                break
            sleep(min(TAKE_POLL_SECONDS, remaining))
        taken = bool(getattr(lease, "held", False))
        document: dict[str, Any] = {"taken": taken, "writer": self.document()}
        if taken:
            document["message"] = (
                f"This {self._label} is writing now. It checks for interrupted work first; writes "
                "are accepted once that has finished."
            )
            return document
        refusal = getattr(lease, "_acquisition_refusal", None) or getattr(
            lease, "waiting_for_owner", None
        )
        record = getattr(lease, "other_holder_record", None)
        if record is not None:
            document["other_writer"] = {
                "kind": record.kind,
                "on_this_computer": record.host.casefold() == socket.gethostname().casefold(),
            }
        document["message"] = (
            str(refusal)
            if refusal
            else f"{_plain_writer(record)} is writing, so this {self._label} stays read-only. "
            "It takes writing when that process hands it over (the desktop app's Hand writing "
            "to the server) or stops."
        )
        return document

    # ---- state --------------------------------------------------------------------------------
    @property
    def state(self) -> WriterState:
        if self._drain is not None:
            return "drained" if self._drain.get("drained") else "draining"
        lease = self.lease
        if lease is None:
            return "no_lease"
        if not bool(getattr(lease, "held", False)):
            return "read_only"
        if self._recovery_state == "running":
            return "recovering"
        if self._upgrade_handoff is not None and self._upgrade_handoff.waiting:
            return "read_only"
        return "ready"

    @property
    def writes_accepted(self) -> bool:
        return self.state == "ready" and not self._closing

    def document(self) -> dict[str, Any]:
        """The ``writer`` part of ``system.activity`` (no database read, no lock a write holds)."""

        with self._condition:
            lease = self.lease
            drain = None if self._drain is None else dict(self._drain)
            running = self._recovery_state == "running"
            started = self._recovery_started_monotonic
            recovery = {
                "state": self._recovery_state,
                "runs": self._recovery_runs,
                "late": self._recovery_late,
                "started_at": self._recovery_started_at,
                "finished_at": self._recovery_finished_at,
                "seconds": (
                    round(max(0.0, self._clock() - started), 3)
                    if running and started is not None
                    else self._recovery_seconds
                ),
                "error": self._recovery_error,
                "summary": self._recovery_summary,
            }
        if drain is not None:
            drain["writes_in_flight"] = self._writes_in_flight()
        state = self.state
        return {
            "state": state,
            "writes_accepted": state == "ready" and not self._closing,
            "lease_held": None if lease is None else bool(getattr(lease, "held", False)),
            "lease_acquisitions": None if lease is None else getattr(lease, "acquired_count", None),
            "recovery": recovery,
            "drain": drain,
        }
