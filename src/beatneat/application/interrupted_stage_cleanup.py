"""Clear the interrupted-stage copies, previewed and then confirmed (0.8.37, part LA).

Startup recovery moves an interrupted operation's own incomplete copy (a half-written staged copy,
a partial backup, an Undo's partial safety copy) into the backup folder's ``interrupted-stage``
folder, one folder per operation with a ``receipt.json`` (``application/interrupted_stage``), and
never deletes it. Until 0.8.37 nothing else did either: Clear All and backup retention never
select the folder, so it had to be removed by hand. Now a confirmed action clears it:

* **Preview** (``build_interrupted_stage_plan``): every operation folder below
  ``interrupted-stage`` with its files (exact size, modification time, device and file index), its
  receipt's kind and when the copy was set aside. A folder whose operation the file or cover
  journals still list as running or needing recovery (its latest event is not a closing outcome)
  is **protected**: a later recovery may still need its receipt. The plan's ``plan_id`` binds the
  folders, their files and the destination.
* **Clear** (``clear_interrupted_stage``): only while every planned file is unchanged (otherwise
  ``plan_changed``, nothing removed). A run moves one folder at a time to the Recycle Bin, with
  a stop boundary between folders. No link or reparse point is followed.

Every interface reaches it: ``maintenance.interrupted_stage.preview`` and
``maintenance.interrupted_stage.clear`` (HTTP, MCP, ``automation call``) and the desktop's
Settings > Safety & recovery > Clear interrupted-stage copies. A refusal is a
``BackupRetentionError`` with its reason and next steps (a structured 400 on HTTP and MCP).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from sqlalchemy import select

from beatneat.application.backup_retention import (
    BackupFileIdentity,
    BackupRetentionEntry,
    BackupRetentionError,
    ClearDestination,
    _is_owned_operation_path,
    _recycle_revalidated_entries,
    _reject_link_or_reparse,
    _revalidate_entries,
    _scan_operation_directory,
    network_recycle_bin,
    resolve_destination,
)
from beatneat.application.interrupted_stage import INTERRUPTED_STAGE_FOLDER, read_receipt
from beatneat.db.engine import SessionFactory
from beatneat.db.models import ArtworkTransactionEventModel, FileTransactionEventModel

# The journal events after which an operation needs nothing more of its set-aside copy.
CLOSED_EVENTS: Final = frozenset(
    {"COMMITTED", "ABORTED", "ROLLED_BACK", "RECOVERED_COMMITTED", "RECOVERED_NOT_PROMOTED"}
)
DESTINATIONS: Final = ("recycle_bin", "automatic")


@dataclass(frozen=True, slots=True)
class InterruptedStageFolder:
    """One operation's folder below ``interrupted-stage``."""

    operation_id: str
    path: Path
    files: tuple[BackupFileIdentity, ...]
    copy_kind: str | None
    set_aside_at: str | None
    protected_reason: str | None = None

    @property
    def total_bytes(self) -> int:
        return sum(file.size for file in self.files)

    def document(self) -> dict[str, Any]:
        return {
            "operation_id": self.operation_id,
            "path": str(self.path),
            "file_count": len(self.files),
            "total_bytes": self.total_bytes,
            "copy_kind": self.copy_kind,
            "set_aside_at": self.set_aside_at,
            "protected": self.protected_reason is not None,
            "protected_reason": self.protected_reason,
        }


@dataclass(frozen=True, slots=True)
class InterruptedStagePlan:
    """The preview: what a confirmed clear removes, where to, and what it keeps."""

    root: Path
    destination: ClearDestination
    requested_destination: str
    folders: tuple[InterruptedStageFolder, ...]

    @property
    def clearable(self) -> tuple[InterruptedStageFolder, ...]:
        return tuple(folder for folder in self.folders if folder.protected_reason is None)

    @property
    def protected(self) -> tuple[InterruptedStageFolder, ...]:
        return tuple(folder for folder in self.folders if folder.protected_reason is not None)

    @property
    def plan_id(self) -> str:
        binding = {
            "root": str(self.root),
            "destination": self.destination,
            "folders": [
                [
                    folder.operation_id,
                    [
                        [file.relative_path, file.size, file.modified_ns, file.device, file.inode]
                        for file in folder.files
                    ],
                ]
                for folder in self.clearable
            ],
        }
        text = json.dumps(binding, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def document(self) -> dict[str, Any]:
        clearable = self.clearable
        return {
            "folder": str(self.root),
            "exists": self.root.is_dir(),
            "destination": self.destination,
            "requested_destination": self.requested_destination,
            "network_recycle_bin": network_recycle_bin(self.root),
            "folders": [folder.document() for folder in self.folders],
            "frees": {
                "folders": len(clearable),
                "files": sum(len(folder.files) for folder in clearable),
                "bytes": sum(folder.total_bytes for folder in clearable),
            },
            "protected_count": len(self.protected),
            "preview_id": self.plan_id,
            "confirmation_id": self.plan_id,
        }


def interrupted_stage_root(backup_root: Path) -> Path:
    return backup_root / INTERRUPTED_STAGE_FOLDER


def build_interrupted_stage_plan(
    backup_root: Path,
    session_factory: SessionFactory,
    *,
    destination: str = "recycle_bin",
    operation_ids: Sequence[str] | None = None,
) -> InterruptedStagePlan:
    """Read-only: the operation folders below ``interrupted-stage`` and which are protected."""

    if destination not in DESTINATIONS:
        raise BackupRetentionError(
            "Interrupted-stage copies can only go to the Recycle Bin.",
            reason="invalid_arguments",
        )
    root = interrupted_stage_root(backup_root)
    resolved = resolve_destination(root, "recycle_bin")
    wanted = None if operation_ids is None else set(operation_ids)
    if wanted is not None and (
        len(wanted) != len(operation_ids or ())
        or not all(_is_owned_operation_path(root, root / value) for value in wanted)
    ):
        raise BackupRetentionError("The folder scope is invalid.", reason="invalid_arguments")
    if not root.exists():
        if wanted:
            raise BackupRetentionError("A folder in the scope is missing.", reason="plan_changed")
        return InterruptedStagePlan(root, resolved, destination, ())
    _reject_link_or_reparse(root)
    candidates = sorted(
        (
            child
            for child in root.iterdir()
            if (wanted is None or child.name in wanted) and _is_owned_operation_path(root, child)
        ),
        key=lambda child: child.name,
    )
    states = _journal_states(session_factory, [child.name for child in candidates])
    folders: list[InterruptedStageFolder] = []
    for child in candidates:
        if not child.is_dir():
            continue
        files = _scan_operation_directory(child)
        receipt = _receipt(child)
        state = states.get(child.name)
        protected = (
            None
            if state is None or state in CLOSED_EVENTS
            else (
                "its operation still needs recovery attention"
                if state == "RECOVERY_REQUIRED"
                else f"its operation is still open ({state})"
            )
        )
        folders.append(
            InterruptedStageFolder(
                operation_id=child.name,
                path=child,
                files=files,
                copy_kind=_text(receipt.get("copy_kind")),
                set_aside_at=_text(_mapping(receipt.get("disposal")).get("set_aside_at")),
                protected_reason=protected,
            )
        )
    if wanted is not None and {folder.operation_id for folder in folders} != wanted:
        raise BackupRetentionError("A folder in the scope is missing.", reason="plan_changed")
    return InterruptedStagePlan(root, resolved, destination, tuple(folders))


def clear_interrupted_stage(
    plan: InterruptedStagePlan,
    *,
    progress_callback: Callable[[int, int, str], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Clear the plan's unprotected folders while every file is unchanged (``plan_changed``
    otherwise; nothing removed). Returns what was cleared and what was left."""

    entries = tuple(
        BackupRetentionEntry(
            operation_id=folder.operation_id,
            path=folder.path,
            last_event_at=datetime.now(UTC),
            files=folder.files,
        )
        for folder in plan.clearable
    )
    if not entries:
        return _result(plan, cleared=(), left=())
    rescanned = _revalidate_entries(plan.root, entries)
    if plan.destination != "recycle_bin":
        raise BackupRetentionError(
            "Interrupted-stage copies can only go to the Recycle Bin.", reason="invalid_arguments"
        )
    if progress_callback is None and is_cancelled is None:
        handled = _recycle_revalidated_entries(plan.root, rescanned)
    else:
        handled = []
        if progress_callback is not None:
            progress_callback(0, len(entries), "")
        for entry, _ in rescanned:
            if is_cancelled is not None and is_cancelled():
                break
            try:
                current = _revalidate_entries(plan.root, (entry,))
                handled.extend(_recycle_revalidated_entries(plan.root, current))
            except BackupRetentionError as exc:
                if not handled:
                    raise
                raise BackupRetentionError(
                    f"The cleanup stopped after moving {len(handled)} folders to the Recycle "
                    "Bin. Review a fresh preview of the remaining copies.",
                    reason=exc.reason,
                    next_steps=exc.next_steps,
                ) from exc
            if progress_callback is not None:
                progress_callback(len(handled), len(entries), entry.operation_id)
    done = set(handled)
    cleared = tuple(entry for entry in entries if entry.path in done)
    left = tuple(entry for entry in entries if entry.path not in done)
    return _result(plan, cleared=cleared, left=left)


def _result(
    plan: InterruptedStagePlan,
    *,
    cleared: tuple[BackupRetentionEntry, ...],
    left: tuple[BackupRetentionEntry, ...],
) -> dict[str, Any]:
    return {
        "folder": str(plan.root),
        "destination": plan.destination,
        "cleared_count": len(cleared),
        "file_count": sum(entry.file_count for entry in cleared),
        "total_bytes": sum(entry.total_bytes for entry in cleared),
        "cleared": [entry.operation_id for entry in cleared],
        "left_count": len(left),
        "protected_count": len(plan.protected),
    }


def _journal_states(session_factory: SessionFactory, operation_ids: list[str]) -> dict[str, str]:
    """Each operation's latest file or cover journal event (absent: in neither journal)."""

    latest: dict[str, tuple[int, str]] = {}
    if not operation_ids:
        return {}
    with session_factory() as session:
        for model in (FileTransactionEventModel, ArtworkTransactionEventModel):
            for start in range(0, len(operation_ids), 500):
                chunk = operation_ids[start : start + 500]
                rows = session.execute(
                    select(model.operation_id, model.event_index, model.event_type).where(
                        model.operation_id.in_(chunk)
                    )
                ).all()
                for operation_id, index, event_type in rows:
                    key = str(operation_id)
                    if key not in latest or int(index) > latest[key][0]:
                        latest[key] = (int(index), str(event_type))
    return {key: value[1] for key, value in latest.items()}


def _receipt(folder: Path) -> Mapping[str, Any]:
    try:
        return read_receipt(folder)[1] or {}
    except (OSError, ValueError):
        return {}


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, dict) else {}


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


__all__ = [
    "CLOSED_EVENTS",
    "DESTINATIONS",
    "InterruptedStageFolder",
    "InterruptedStagePlan",
    "build_interrupted_stage_plan",
    "clear_interrupted_stage",
    "interrupted_stage_root",
]
