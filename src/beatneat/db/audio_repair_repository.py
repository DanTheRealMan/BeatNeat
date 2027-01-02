"""Receipts for audio repairs (truncated final MPEG frames, 0.7.11).

0.8.37 (part LA, migration 0100): a receipt keeps the trimmed bytes and where they began
(``removed_offset``, ``removed_data``), so its Undo needs no backup.

0.8.64 (migration 0165): a receipt has a ``state``. The trim writes it ``pending`` before
anything moves and finishes it (``done``) after the swap; a pending receipt that start-up recovery
or Undo resolves without the trim ends ``rolled_back`` (``undone_at`` set too: the original is at
its name, or the file the swap moved aside is back there). Every receipt written before 0165 is
``done``. Only a ``done`` receipt is a repair that happened: the readers of finished repairs read
those alone.

An Undo's swap has its own open state (``undo_pending``), one receipt of a file is open at a time
(``uq_audio_repair_receipts_open``), and ``projection_pending`` marks a receipt whose Library row
has not followed the file yet (``application/frame_trim_receipts``).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, Literal

from sqlalchemy import text
from sqlalchemy.orm import Session

ReceiptState = Literal["pending", "done", "rolled_back", "undo_pending"]
PENDING: Final = "pending"
DONE: Final = "done"
ROLLED_BACK: Final = "rolled_back"
UNDO_PENDING: Final = "undo_pending"
OPEN_STATES: Final = frozenset({PENDING, UNDO_PENDING})


@dataclass(frozen=True, slots=True)
class AudioRepairReceipt:
    operation_id: str
    inventory_record_id: int | None
    path: Path
    repair_kind: str
    removed_bytes: int
    before_size: int
    before_sha256: str
    after_size: int
    after_sha256: str
    backup_path: Path | None
    created_at: str
    undone_at: str | None
    removed_offset: int | None = None
    removed_data: bytes | None = None
    # 0.8.64: pending (before the swap), done, rolled back or undo_pending (see the module).
    state: str = DONE
    projection_pending: bool = False
    before_modified_time_ns: int | None = None
    after_modified_time_ns: int | None = None

    @property
    def undoable(self) -> bool:
        """Whether Undo can rebuild the original: a finished repair, not undone, with trimmed
        bytes or a kept backup. A pending receipt's Undo resolves it first (see the service)."""

        return (
            self.state == DONE
            and self.undone_at is None
            and (
                (self.removed_data is not None and self.removed_offset is not None)
                or self.backup_path is not None
            )
        )


class AudioRepairRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add(
        self,
        *,
        operation_id: str,
        inventory_record_id: int | None,
        path: Path,
        removed_bytes: int,
        before_size: int,
        before_sha256: str,
        after_size: int,
        after_sha256: str,
        backup_path: Path | None,
        repair_kind: str = "truncated_final_frame",
        removed_offset: int | None = None,
        removed_data: bytes | None = None,
        state: ReceiptState = DONE,
        before_modified_time_ns: int | None = None,
    ) -> None:
        if state == "pending":
            from beatneat.application.inbox_rules import check_running_permission

            check_running_permission(self._session, (path,))
        self._session.execute(
            text(
                "INSERT INTO audio_repair_receipts (operation_id, inventory_record_id, path, "
                "repair_kind, removed_bytes, before_size, before_sha256, after_size, after_sha256, "
                "backup_path, created_at, removed_offset, removed_data, state, "
                "before_modified_time_ns) VALUES "
                "(:operation_id, :inventory_record_id, :path, :repair_kind, :removed_bytes, "
                ":before_size, :before_sha256, :after_size, :after_sha256, :backup_path, "
                ":created_at, :removed_offset, :removed_data, :state, :before_modified_time_ns)"
            ),
            {
                "operation_id": operation_id,
                "inventory_record_id": inventory_record_id,
                "path": str(path),
                "repair_kind": repair_kind,
                "removed_bytes": removed_bytes,
                "before_size": before_size,
                "before_sha256": before_sha256,
                "after_size": after_size,
                "after_sha256": after_sha256,
                "backup_path": None if backup_path is None else str(backup_path),
                "created_at": datetime.now(UTC).isoformat(),
                "removed_offset": removed_offset,
                "removed_data": removed_data,
                "state": state,
                "before_modified_time_ns": before_modified_time_ns,
            },
        )

    def open_receipts(self) -> tuple[AudioRepairReceipt, ...]:
        """0.8.64: the receipts a stop left open (a trim's or an Undo's swap that never finished)
        or owing their projection, oldest first."""

        rows = (
            self._session.execute(
                text(
                    "SELECT * FROM audio_repair_receipts WHERE state IN ('pending', "
                    "'undo_pending') OR projection_pending = 1 ORDER BY created_at, operation_id"
                )
            )
            .mappings()
            .all()
        )
        return tuple(_receipt(row) for row in rows)

    def swap_owner(self, receipt: AudioRepairReceipt) -> str | None:
        """0.8.64: another finished repair of the same file with the same bytes before and after
        (its swap is the one at the name), or None."""

        row = self._session.execute(
            text(
                "SELECT operation_id FROM audio_repair_receipts WHERE state = 'done' "
                "AND undone_at IS NULL AND operation_id != :id AND path = :path "
                "AND before_sha256 = :before AND after_sha256 = :after "
                "ORDER BY created_at DESC LIMIT 1"
            ),
            {
                "id": receipt.operation_id,
                "path": str(receipt.path),
                "before": receipt.before_sha256,
                "after": receipt.after_sha256,
            },
        ).first()
        return None if row is None else str(row[0])

    def finish(self, operation_id: str) -> bool:
        """0.8.64: the trim took the name: the pending receipt is done and owes its projection
        (its backup is kept until then). False when it was not pending."""

        return self._move(operation_id, PENDING, "state = 'done', projection_pending = 1")

    def roll_back(self, operation_id: str, *, project: bool) -> bool:
        """0.8.64: the trim is settled without it: the pending receipt is rolled back (and
        undone). ``project``: the original is proven at its name, so the Library row may follow
        it and the backup go after that. False when it was not pending."""

        return self._move(
            operation_id,
            PENDING,
            "state = 'rolled_back', undone_at = :now, projection_pending = :project",
            project=int(project),
            now=datetime.now(UTC).isoformat(),
        )

    def begin_undo(
        self, operation_id: str, *, after_modified_time_ns: int, backup_path: Path | None = None
    ) -> bool:
        """0.8.64: an Undo's swap begins. False when the repair is not in effect (already undone,
        or another Undo began). ``backup_path``: the backup that this Undo made first."""

        return self._move(
            operation_id,
            DONE,
            "state = 'undo_pending', after_modified_time_ns = :time, "
            "backup_path = COALESCE(:backup, backup_path)",
            condition="undone_at IS NULL",
            time=after_modified_time_ns,
            backup=None if backup_path is None else str(backup_path),
        )

    def finish_undo(self, operation_id: str) -> bool:
        """0.8.64: the original has its name again: the repair is undone and owes its projection."""

        return self._move(
            operation_id,
            UNDO_PENDING,
            "state = 'done', undone_at = :now, projection_pending = 1",
            now=datetime.now(UTC).isoformat(),
        )

    def cancel_undo(self, operation_id: str) -> bool:
        """0.8.64: the Undo is settled without it: the repair is in effect again."""

        return self._move(operation_id, UNDO_PENDING, "state = 'done'")

    def projected(self, operation_id: str, *, backup_path: Path | None) -> None:
        """0.8.64: the Library row follows the file (or must not), and ``backup_path`` is the
        backup that stays."""

        self._session.execute(
            text(
                "UPDATE audio_repair_receipts SET projection_pending = 0, backup_path = :backup "
                "WHERE operation_id = :id"
            ),
            {"id": operation_id, "backup": None if backup_path is None else str(backup_path)},
        )

    def _move(
        self,
        operation_id: str,
        from_state: ReceiptState,
        changes: str,
        *,
        condition: str = "1",
        **values: object,
    ) -> bool:
        result = self._session.execute(
            text(
                f"UPDATE audio_repair_receipts SET {changes} "  # nosec B608 # fixed literals
                f"WHERE operation_id = :id AND state = :from_state AND {condition}"
            ),
            {"id": operation_id, "from_state": from_state, **values},
        )
        return bool(getattr(result, "rowcount", 0))

    def get(self, operation_id: str) -> AudioRepairReceipt | None:
        row = (
            self._session.execute(
                text("SELECT * FROM audio_repair_receipts WHERE operation_id = :id"),
                {"id": operation_id},
            )
            .mappings()
            .first()
        )
        return None if row is None else _receipt(row)

    def list_for_path(self, path: Path) -> tuple[AudioRepairReceipt, ...]:
        rows = (
            self._session.execute(
                text(
                    "SELECT * FROM audio_repair_receipts WHERE path = :path "
                    "ORDER BY created_at DESC"
                ),
                {"path": str(path)},
            )
            .mappings()
            .all()
        )
        return tuple(_receipt(row) for row in rows)

    def list_for_paths(self, paths: Sequence[Path]) -> tuple[AudioRepairReceipt, ...]:
        """0.9.10: :meth:`list_for_path` for many songs, in no order."""

        found: list[AudioRepairReceipt] = []
        for start in range(0, len(paths), 500):
            chunk = {f"p{n}": str(path) for n, path in enumerate(paths[start : start + 500])}
            names = ",".join(f":{name}" for name in chunk)
            rows = self._session.execute(
                text(f"SELECT * FROM audio_repair_receipts WHERE path IN ({names})"),  # nosec B608
                chunk,
            ).mappings()
            found += [_receipt(row) for row in rows]
        return tuple(found)

    def clear_backup(self, operation_id: str) -> None:
        self._session.execute(
            text("UPDATE audio_repair_receipts SET backup_path = NULL WHERE operation_id = :id"),
            {"id": operation_id},
        )

    def mark_undone(self, operation_id: str) -> None:
        self._session.execute(
            text(
                "UPDATE audio_repair_receipts SET undone_at = :now, backup_path = NULL "
                "WHERE operation_id = :id"
            ),
            {"id": operation_id, "now": datetime.now(UTC).isoformat()},
        )


def _receipt(row: object) -> AudioRepairReceipt:
    values = dict(row)  # type: ignore[call-overload]
    backup = values.get("backup_path")
    return AudioRepairReceipt(
        operation_id=str(values["operation_id"]),
        inventory_record_id=values.get("inventory_record_id"),
        path=Path(str(values["path"])),
        repair_kind=str(values["repair_kind"]),
        removed_bytes=int(values["removed_bytes"]),
        before_size=int(values["before_size"]),
        before_sha256=str(values["before_sha256"]),
        after_size=int(values["after_size"]),
        after_sha256=str(values["after_sha256"]),
        backup_path=None if not backup else Path(str(backup)),
        created_at=str(values["created_at"]),
        undone_at=values.get("undone_at"),
        removed_offset=values.get("removed_offset"),
        removed_data=None if values.get("removed_data") is None else bytes(values["removed_data"]),
        state=str(values.get("state") or DONE),
        projection_pending=bool(values.get("projection_pending")),
        before_modified_time_ns=values.get("before_modified_time_ns"),
        after_modified_time_ns=values.get("after_modified_time_ns"),
    )
