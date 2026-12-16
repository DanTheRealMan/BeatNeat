"""Apply a scheduled database restore when a process starts, under the writer-lease rule (0.7.83).

``maintenance.database.restore`` (and the terminal's ``database-restore``) stage a verified
backup; it replaces the database "at the next start". Until 0.7.83 only the desktop applied it
(``ui/app.py``), so with only the automation API or MCP server running a scheduled restore was
never applied. Every process that opens the database as its writer now calls
:func:`apply_pending_restore_at_startup` before it creates an engine:

* the desktop (``beatneat``),
* the automation servers (``automation api``, ``automation mcp``; not their client or
  playback-only modes, which never open the database as a writer),
* ``automation restore-apply``, which applies it with no server running.

The rule is 0.7.80's: the database file is replaced (and its WAL moved aside) only while no
other live process holds the writer lease (``db/writer_lease.live_holder``); otherwise the
restore is postponed, stays scheduled and is reported. A restore that fails validation leaves
the current database in place and is reported too.

0.8.36 (part LM): a compaction scheduled with ``maintenance.database.compact`` (``at_next_start``)
or the desktop's Make the database smaller is applied here too, after a scheduled restore, by
:mod:`application.database_compaction`: it needs every other process to have closed the
database (SQLite's exclusive lock), so it waits for a later start otherwise.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from beatneat.application.database_compaction import (
    CompactionReceipt,
    DatabaseCompactionError,
    DatabaseCompactionService,
)
from beatneat.application.database_maintenance import (
    DatabaseMaintenanceError,
    DatabaseMaintenanceService,
    DatabaseRestoreReceipt,
    PendingRestore,
)
from beatneat.application.startup_progress import (
    COMPACTION_POSTPONED_DETAIL,
    RESTORE_POSTPONED_DETAIL,
    StartupStep,
    startup_step,
)
from beatneat.db.writer_lease import live_holder

type StartupRestoreStatus = Literal["none", "applied", "postponed", "failed"]


@dataclass(frozen=True, slots=True)
class StartupCompactionOutcome:
    """What a start did with a scheduled compaction (0.8.36, part LM)."""

    status: StartupRestoreStatus
    receipt: CompactionReceipt | None = None
    holder: str | None = None
    error: str | None = None

    def document(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "holder": self.holder,
            "error": self.error,
            "receipt": None if self.receipt is None else self.receipt.document(),
            "message": self.message(),
        }

    def message(self) -> str | None:
        receipt = self.receipt
        if self.status == "applied" and receipt is not None:
            return (
                f"the database was made smaller ({receipt.before_bytes:,} -> "
                f"{receipt.after_bytes:,} bytes, {receipt.rows:,} rows checked, "
                f"{receipt.seconds:.0f} s); the previous file was kept as {receipt.kept_as}"
            )
        if self.status == "postponed":
            reason = (
                f"{self.holder} holds the database writer lease"
                if self.holder is not None
                else self.error or "another process has the database open"
            )
            return (
                f"the scheduled compaction was postponed: {reason}. It stays scheduled for a "
                "start while no other BeatNeat process has the database open."
            )
        if self.status == "failed":
            return f"the scheduled compaction failed and the database was kept: {self.error}"
        return None


@dataclass(frozen=True, slots=True)
class StartupRestoreOutcome:
    """What a start did with a scheduled restore."""

    status: StartupRestoreStatus
    checked_at: str
    pending: PendingRestore | None = None
    receipt: DatabaseRestoreReceipt | None = None
    holder: str | None = None
    error: str | None = None
    compaction: StartupCompactionOutcome | None = None

    def document(self) -> dict[str, Any]:
        """JSON-safe: ``system.activity`` / ``GET /v1/status/busy`` ``database_restore.startup``."""

        pending = self.pending
        receipt = self.receipt
        return {
            "status": self.status,
            "checked_at": self.checked_at,
            "holder": self.holder,
            "error": self.error,
            "pending_sha256": None if pending is None else pending.sha256,
            "pending_schema_revision": None if pending is None else pending.schema_revision,
            "restored_sha256": None if receipt is None else receipt.restored_sha256,
            "schema_revision": None if receipt is None else receipt.schema_revision,
            "rescue_backup": (
                None
                if receipt is None or receipt.rescue_backup is None
                else str(receipt.rescue_backup)
            ),
            "message": self.message(),
            "compaction": None if self.compaction is None else self.compaction.document(),
        }

    def message(self) -> str | None:
        """The startup log line (``None`` when neither a restore nor a compaction was due)."""

        restore = self._restore_message()
        compaction = None if self.compaction is None else self.compaction.message()
        if restore is not None and compaction is not None:
            return f"{restore}; {compaction}"
        return restore or compaction

    def _restore_message(self) -> str | None:

        if self.status == "applied":
            rescue = (
                ""
                if self.receipt is None or self.receipt.rescue_backup is None
                else f"; the previous database was kept as {self.receipt.rescue_backup}"
            )
            revision = "" if self.receipt is None else f" (schema {self.receipt.schema_revision})"
            return f"the scheduled database restore was applied{revision}{rescue}"
        if self.status == "postponed":
            return (
                f"the scheduled database restore was postponed: {self.holder} holds the "
                "database writer lease, and replacing the database under a process that writes "
                "it would lose that process's work. It stays scheduled; it is applied at the "
                "next start while no other BeatNeat process writes (or run `beatneat "
                "automation restore-apply` once every server and desktop has stopped)."
            )
        if self.status == "failed":
            return (
                f"the scheduled database restore failed and the current database was kept: "
                f"{self.error}"
            )
        return None


def apply_pending_restore_at_startup(
    database_path: Path,
    data_dir: Path,
    *,
    holder: Callable[[Path], str | None] = live_holder,
) -> StartupRestoreOutcome:
    """Apply a scheduled restore unless another live process holds the writer lease.

    Call it before this process creates its database engine. Never raises for a restore that
    cannot be applied: the outcome says ``postponed`` (the holder named) or ``failed`` (the
    current database kept).
    """

    with startup_step(StartupStep.RESTORE) as progress:
        restore = _apply_restore(database_path, data_dir, holder)
        if restore.status == "failed":
            progress.fail("The current database was kept.")
        elif restore.status == "postponed":
            progress.skip(RESTORE_POSTPONED_DETAIL)
        elif restore.status == "none":
            progress.skip("No restore was scheduled.")
    with startup_step(StartupStep.COMPACTION) as progress:
        compaction = _apply_compaction(database_path, data_dir, holder, restore)
        if compaction is None:
            progress.skip("No compaction was scheduled.")
        elif compaction.status == "postponed":
            progress.skip(COMPACTION_POSTPONED_DETAIL)
        elif compaction.status == "failed":
            progress.fail("The current database was kept.")
    if compaction is None:
        return restore
    return replace(restore, compaction=compaction)


def _apply_restore(
    database_path: Path, data_dir: Path, holder: Callable[[Path], str | None]
) -> StartupRestoreOutcome:
    checked_at = datetime.now(UTC).isoformat()
    try:
        maintenance = DatabaseMaintenanceService(database_path, data_dir)
        pending = maintenance.pending_restore()
    except (DatabaseMaintenanceError, OSError) as exc:
        return StartupRestoreOutcome("failed", checked_at, error=_reason(exc))
    if pending is None:
        return StartupRestoreOutcome("none", checked_at)
    other = holder(database_path)
    if other is not None:
        return StartupRestoreOutcome("postponed", checked_at, pending=pending, holder=other)
    try:
        receipt = maintenance.apply_pending_restore()
    except (DatabaseMaintenanceError, OSError) as exc:
        return StartupRestoreOutcome("failed", checked_at, pending=pending, error=_reason(exc))
    if receipt is None:  # cancelled between the two reads
        return StartupRestoreOutcome("none", checked_at)
    return StartupRestoreOutcome("applied", checked_at, pending=pending, receipt=receipt)


def _apply_compaction(
    database_path: Path,
    data_dir: Path,
    holder: Callable[[Path], str | None],
    restore: StartupRestoreOutcome,
) -> StartupCompactionOutcome | None:
    """A scheduled compaction, after the restore (0.8.36, part LM); ``None`` when none is."""

    service = DatabaseCompactionService(database_path, data_dir)
    try:
        if service.pending() is None:
            return None
    except DatabaseCompactionError as exc:
        return StartupCompactionOutcome("failed", error=_reason(exc))
    if restore.status in {"postponed", "failed"}:
        # The restore decides first: it would replace whatever a compaction wrote.
        return StartupCompactionOutcome(
            "postponed", holder=restore.holder, error="the scheduled restore was not applied"
        )
    other = holder(database_path)
    if other is not None:
        return StartupCompactionOutcome("postponed", holder=other)
    try:
        receipt = service.apply()
    except DatabaseCompactionError as exc:
        status: StartupRestoreStatus = "postponed" if exc.retry_later else "failed"
        return StartupCompactionOutcome(status, error=_reason(exc))
    if receipt is None:
        return None
    return StartupCompactionOutcome("applied", receipt=receipt)


def pending_restore_document(database_path: Path, data_dir: Path) -> dict[str, Any]:
    """The restore scheduled now (read from its small plan file; no database read)."""

    try:
        pending = DatabaseMaintenanceService(database_path, data_dir).pending_restore()
    except (DatabaseMaintenanceError, OSError) as exc:
        return {"scheduled": True, "valid": False, "error": _reason(exc)}
    if pending is None:
        return {"scheduled": False}
    return {
        "scheduled": True,
        "valid": True,
        "sha256": pending.sha256,
        "size_bytes": pending.size_bytes,
        "schema_revision": pending.schema_revision,
        "applies": (
            "at the next start of the desktop or an automation server (automation api / mcp) "
            "while no other BeatNeat process holds the writer lease, or with `beatneat "
            "automation restore-apply` while none runs"
        ),
    }


def _reason(exc: BaseException) -> str:
    text = str(exc).strip()
    return f"{type(exc).__name__}: {text}" if text else type(exc).__name__
