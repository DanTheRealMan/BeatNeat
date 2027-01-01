"""Manual, fail-closed pruning for transaction-owned backup directories.

Two plans remove BeatNeat's own transaction backups, never a library file:

* **Retention** (``build_backup_retention_plan``) in two scopes. ``no_longer_needed`` (the
  default, the safe cleanup): only backups Undo no longer needs, of writes that aborted, rolled
  back or were undone, whose latest event (the write's or its Undo's) is older than the cutoff.
  ``undo_copies`` (opt-in, chosen per run, never automatic): every terminal backup older than the
  cutoff, the Undo copies of committed changes included, so those changes can no longer be
  undone. A transaction that needs recovery, or is still running, is never planned in either.
  Nor is a song of a Bulk Apply or Bulk Undo that has not ended (0.8.67): its own write is
  finished, but putting the group back still needs the original.
* **Clear all** (``BackupRetentionService.preview_clear``): every terminal backup, whatever its
  age (the Undo copies included).

0.8.x (unreleased; part H): a plan is a **page**. The eligible backups are taken oldest first, at
most ``limit`` transactions (``MAX_PLAN_OPERATIONS``, 10,000, is the default and the maximum) and
at most ``MAX_PLAN_FILES`` files, and the plan says how many eligible transactions are left
(``remaining``), so repeated preview and prune calls work through any backlog. A library with
more transactions than the bound used to refuse the whole dry run. Every proof stays: terminal
only, the scope's Undo rule, exact file identities (size, modification time, device, inode)
revalidated before anything is removed, refused when the plan is stale, and no link or reparse
point is ever followed. A refusal is a ``BackupRetentionError`` with a reason code and next
steps (``document()``): the HTTP API answers it as a structured 400, never a 500.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
import time
from collections.abc import Callable, Iterable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path, PureWindowsPath
from typing import Any, Final, Literal
from uuid import uuid4

from sqlalchemy import delete, func, select
from sqlalchemy.orm import aliased

from beatneat.application.duplicate_recycle import is_network_path
from beatneat.application.recovery_capacity import count_recovery_removal
from beatneat.db.engine import SessionFactory
from beatneat.db.models import (
    AppSettingModel,
    ArtworkTransactionEventModel,
    FileTransactionEventModel,
)
from beatneat.db.pending_file_recovery import open_group_members
from beatneat.filesystem import path_identity
from beatneat.writing_authority import changes_files, changing_files


def send2trash(path: object) -> None:
    """Move ``path`` to the Recycle Bin (0.8.64: the library loads on the first use, not at the
    desktop's start)."""

    from send2trash import send2trash as recycle  # type: ignore[import-untyped]

    recycle(path)


_TERMINAL_EVENTS = frozenset(
    {
        "COMMITTED",
        "ABORTED",
        "ROLLED_BACK",
        "RECOVERED_COMMITTED",
        "RECOVERED_NOT_PROMOTED",
        "RECOVERY_REQUIRED",
    }
)
_SUCCESSFUL_EVENTS = frozenset({"COMMITTED", "RECOVERED_COMMITTED"})
# A plan's page: at most this many transactions, and at most this many files in all.
_MAX_OPERATION_COUNT = 10_000
_MAX_FILE_COUNT = 100_000
MAX_PLAN_OPERATIONS: Final = _MAX_OPERATION_COUNT
MAX_PLAN_FILES: Final = _MAX_FILE_COUNT

RetentionScope = Literal["no_longer_needed", "undo_copies"]
RETENTION_SCOPES: Final[tuple[str, ...]] = ("no_longer_needed", "undo_copies")
ClearDestination = Literal["recycle_bin", "permanent"]
# The folder a network share's own recycle bin keeps (QNAP and other NAS systems): a file
# deleted over SMB lands there while the NAS recycle bin is on.
NETWORK_RECYCLE_FOLDERS: Final[tuple[str, ...]] = ("@Recycle", "#recycle", "$RECYCLE.BIN")

# What a refusal's reason means for the person reading it: the next steps it offers.
_NEXT_STEPS: Final[Mapping[str, tuple[str, ...]]] = {
    "backup_folder_unavailable": (
        "Check that the backup folder in Settings > Backups and recovery > Backups and Undo "
        "exists and can be reached (a network share must be connected), then preview again.",
    ),
    "no_backup_folder": (
        (
            "Choose a backup folder in Settings > Backups and recovery > Backups and Undo, "
            "then preview again."
        ),
    ),
    "plan_changed": (
        "Preview again: the new preview lists the backups as they are now, and its "
        "confirmation removes exactly those.",
    ),
    "link_or_reparse_point": (
        "Remove the link or reparse point from the backup folder yourself (BeatNeat never "
        "follows one), then preview again.",
    ),
    "non_regular_file": (
        "Move the device, pipe or other special file out of the backup folder, then preview again.",
    ),
    "invalid_transaction_identity": (
        "Back up the database and check System status before any cleanup. Nothing was removed.",
    ),
    "identity_reused": ("Check System status before any cleanup. Nothing was removed.",),
    "invalid_event_data": ("Check System status before any cleanup. Nothing was removed.",),
    "path_escaped": (
        "Preview again; a plan only ever names folders directly in the backup folder.",
    ),
    "file_bound": (
        "One transaction's backup folder holds more files than a plan can check; move the "
        "extra files out of it, then preview again.",
    ),
    "recycle_bin_unavailable": (
        "Use destination `automatic` or `permanent` for a network backup folder (the share's "
        "own recycle bin may keep what is removed), then preview again.",
    ),
    "recycle_failed": (
        "Nothing was removed. Check that the Recycle Bin is on for the drive and has room, then "
        "preview again, or choose destination `permanent`.",
    ),
    "invalid_arguments": ("Correct the arguments and preview again.",),
}


class BackupRetentionError(RuntimeError, ValueError):
    """Raised when a retention plan cannot be proved safe or has become stale.

    ``reason`` is a stable code and ``next_steps`` the plain sentences that say what to do;
    ``document()`` is the structured refusal the HTTP API, MCP and the CLI report. It is a
    refusal (a ``ValueError``, as every refusal of the automation interfaces) and stays a
    ``RuntimeError`` for the callers that caught it as one before 0.8.x (part H).
    """

    def __init__(
        self,
        message: str,
        *,
        reason: str = "backup_plan_refused",
        next_steps: Iterable[str] | None = None,
    ) -> None:
        super().__init__(message)
        self.reason = reason
        self.next_steps: tuple[str, ...] = (
            tuple(next_steps) if next_steps is not None else _NEXT_STEPS.get(reason, ())
        )

    def document(self) -> dict[str, Any]:
        """The structured refusal: the code, the reason, the plain message and next steps."""

        return {
            "error": "backup_plan_refused",
            "reason": self.reason,
            "message": str(self),
            "next_steps": list(self.next_steps),
        }


@dataclass(frozen=True, slots=True)
class TagCopy:
    """Bind a preview to one stored prefix without exposing any of its tags."""

    operation_id: str
    size: int
    sha256: str
    stored_at: datetime

    @classmethod
    def from_row(cls, row: AppSettingModel) -> TagCopy:
        from beatneat.application.review_tag_history import HISTORY_PREFIX

        data = row.value.encode()
        return cls(
            row.key.removeprefix(HISTORY_PREFIX),
            len(data),
            hashlib.sha256(data).hexdigest(),
            _as_utc(row.updated_at),
        )


@dataclass(frozen=True, slots=True)
class BackupTransactionState:
    """Latest durable state for one Apply or Undo transaction."""

    operation_id: str
    parent_operation_id: str | None
    transaction_kind: str
    event_type: str
    occurred_at: datetime
    backup_operation_directory: Path | None = None
    # 0.8.67: a song of a Bulk Apply or Bulk Undo that has not ended. Its own write did, but the
    # group still needs the original to put the song back.
    in_open_group: bool = False
    history: TagCopy | None = None

    @property
    def interrupted(self) -> bool:
        """Whether a change that has not ended, or the group it is in, still needs the backup."""

        return self.in_open_group or self.event_type not in _TERMINAL_EVENTS


@dataclass(frozen=True, slots=True)
class BackupFileIdentity:
    """Exact filesystem identity captured during the dry run."""

    relative_path: str
    size: int
    modified_ns: int
    device: int
    inode: int


@dataclass(frozen=True, slots=True)
class BackupRetentionEntry:
    """One transaction-owned directory eligible for confirmed pruning."""

    operation_id: str
    path: Path
    last_event_at: datetime
    files: tuple[BackupFileIdentity, ...]
    history: tuple[TagCopy, ...] = ()
    on_disk: bool = True

    @property
    def file_count(self) -> int:
        return len(self.files)

    @property
    def total_bytes(self) -> int:
        return sum(file.size for file in self.files)


@dataclass(frozen=True, slots=True)
class BackupRetentionPlan:
    """Immutable dry-run result requiring explicit confirmation before execution.

    ``entries`` is one page, oldest first. ``remaining`` counts the eligible transactions older
    than the cutoff that the page left for a later one; ``kept_for_undo`` (the
    ``no_longer_needed`` scope) the transactions older than the cutoff whose backups the
    retention keeps because Undo still needs them (the ``undo_copies`` scope can remove them).
    ``kept_for_interrupted`` counts the backups an interrupted change still needs, of any age.
    """

    backup_root: Path
    retention_days: int
    cutoff: datetime
    entries: tuple[BackupRetentionEntry, ...]
    protected_operation_count: int
    scope: RetentionScope = "no_longer_needed"
    limit: int = _MAX_OPERATION_COUNT
    remaining: int = 0
    kept_for_undo: int = 0
    kept_for_interrupted: int = 0
    # 0.8.62: a dry run paused before it checked these directories of its page (oldest first);
    # Continue checks only them (``preview(scanned=...)``).
    unchecked: tuple[Path, ...] = ()
    # A service preview rechecks interrupted batches even when a different worker confirms it.
    # Pure plans built from supplied states have no library. Never serialize a session factory.
    _session_factory: SessionFactory | None = field(
        default=None, repr=False, compare=False, metadata={"serialize": False}
    )

    @property
    def history_bytes(self) -> int:
        return sum(copy.size for entry in self.entries for copy in entry.history)

    @property
    def operation_count(self) -> int:
        return len(self.entries)

    @property
    def file_count(self) -> int:
        return sum(entry.file_count for entry in self.entries)

    @property
    def total_bytes(self) -> int:
        return sum(entry.total_bytes for entry in self.entries)

    @property
    def paused(self) -> bool:
        """The dry run paused part-way: ``unchecked`` directories are left to check."""

        return bool(self.unchecked)


@dataclass(frozen=True, slots=True)
class BackupRetentionResult:
    """Exact amount removed by one confirmed plan."""

    operation_count: int
    file_count: int
    total_bytes: int
    # 0.8.x (unreleased; part H): where the backups went (the Recycle Bin for a local folder).
    destination: ClearDestination = "permanent"
    history_bytes: int = 0


@dataclass(frozen=True, slots=True)
class BackupClearPlan:
    """Exact terminal transaction backups eligible for a user-confirmed clear-all action.

    ``entries`` is one page, oldest first; ``remaining`` counts the eligible directories left.
    """

    backup_root: Path
    entries: tuple[BackupRetentionEntry, ...]
    protected_operation_count: int
    limit: int = _MAX_OPERATION_COUNT
    remaining: int = 0
    # 0.8.67: the protected ones that an interrupted change still needs.
    kept_for_interrupted: int = 0
    # 0.8.62: a preview paused before it checked these directories of its page (oldest first);
    # Continue checks only them (``preview_clear(scanned=..., only=...)``).
    unchecked: tuple[Path, ...] = ()
    _session_factory: SessionFactory | None = field(
        default=None, repr=False, compare=False, metadata={"serialize": False}
    )

    @property
    def history_bytes(self) -> int:
        return sum(copy.size for entry in self.entries for copy in entry.history)

    @property
    def operation_count(self) -> int:
        return len(self.entries)

    @property
    def file_count(self) -> int:
        return sum(entry.file_count for entry in self.entries)

    @property
    def total_bytes(self) -> int:
        return sum(entry.total_bytes for entry in self.entries)

    @property
    def paused(self) -> bool:
        """The preview paused part-way: ``unchecked`` directories are left to check."""

        return bool(self.unchecked)


@dataclass(frozen=True, slots=True)
class BackupClearResult:
    """Exact result of clearing a revalidated backup plan."""

    operation_count: int
    file_count: int
    total_bytes: int
    destination: ClearDestination
    # 0.8.22: Stop ended the clear between two transactions' backups; these were left.
    operations_left: int = 0
    files_left: int = 0
    # 0.8.62: the planned directories left (a Pause keeps them for Continue).
    left_paths: tuple[Path, ...] = ()
    history_bytes: int = 0


@dataclass(frozen=True, slots=True)
class _Candidate:
    """An eligible backup directory before the page is cut (sorted oldest first)."""

    last_event_at: datetime
    path: Path
    operation_id: str
    history: tuple[TagCopy, ...] = ()
    on_disk: bool = True


def kept_for_interrupted_words(count: int) -> str:
    """How many backups stay for an interrupted change, as a preview says it ("" for none)."""

    if not count:
        return ""
    one = count == 1
    return (
        f"{count:,} backup{' stays' if one else 's stay'}, because a change that is not finished "
        f"still needs {'it' if one else 'them'}"
    )


def validate_plan_limit(limit: object) -> int:
    """``limit`` as a page size: 1 to ``MAX_PLAN_OPERATIONS`` transactions."""

    if isinstance(limit, bool) or not isinstance(limit, int):
        raise BackupRetentionError(
            "The plan's limit must be a whole number of transactions.", reason="invalid_arguments"
        )
    if not 1 <= limit <= _MAX_OPERATION_COUNT:
        raise BackupRetentionError(
            f"The plan's limit must be between 1 and {_MAX_OPERATION_COUNT:,} transactions.",
            reason="invalid_arguments",
        )
    return limit


def build_backup_retention_plan(
    *,
    backup_root: Path,
    retention_days: int,
    states: tuple[BackupTransactionState, ...],
    now: datetime | None = None,
    scope: RetentionScope = "no_longer_needed",
    limit: int = _MAX_OPERATION_COUNT,
    should_stop: Callable[[], bool] | None = None,
    progress: Callable[[int, int], None] | None = None,
    scanned: Mapping[str, BackupRetentionEntry] | None = None,
) -> BackupRetentionPlan:
    """Plan one page of old, terminal backups, oldest first (see the module).

    0.8.62 (Pause, Continue and Cancel of the dry run): ``should_stop`` is asked before each
    directory of the page is checked; a Pause there returns the page so far with ``unchecked``.
    ``scanned`` holds the directories a paused dry run already checked (by case-folded path):
    they are not walked again, and the page is planned exactly as an uninterrupted dry run plans
    it (the prune checks every file once more before it removes anything).
    """

    if isinstance(retention_days, bool) or not 1 <= retention_days <= 3650:
        raise ValueError("Backup retention must be between 1 and 3650 days.")
    if scope not in RETENTION_SCOPES:
        raise BackupRetentionError(
            "The cleanup scope must be no_longer_needed or undo_copies.",
            reason="invalid_arguments",
        )
    limit = validate_plan_limit(limit)
    root = backup_root.absolute()
    if not root.is_dir():
        raise BackupRetentionError(
            "The configured backup directory is unavailable.", reason="backup_folder_unavailable"
        )
    _reject_link_or_reparse(root)
    timestamp = _as_utc(now or datetime.now(UTC))
    cutoff = timestamp - timedelta(days=retention_days)
    children_on_disk = _child_directories(root)

    if scope == "undo_copies":
        copies, copies_protected, interrupted = _clear_candidates(
            root, states, children_on_disk, cutoff=cutoff
        )
        copy_entries, copies_remaining, copies_unchecked = _page(
            copies, limit, should_stop=should_stop, progress=progress, scanned=scanned
        )
        return BackupRetentionPlan(
            backup_root=root,
            retention_days=retention_days,
            cutoff=cutoff,
            entries=copy_entries,
            protected_operation_count=copies_protected,
            scope="undo_copies",
            limit=limit,
            remaining=copies_remaining,
            kept_for_interrupted=interrupted,
            unchecked=copies_unchecked,
        )

    by_operation: dict[str, BackupTransactionState] = {}
    for state in states:
        _validate_operation_id(state.operation_id)
        if state.parent_operation_id is not None:
            _validate_operation_id(state.parent_operation_id)
        existing = by_operation.get(state.operation_id)
        if existing is not None and existing.transaction_kind != state.transaction_kind:
            raise BackupRetentionError(
                "A transaction identity was reused across backup kinds.", reason="identity_reused"
            )
        if existing is None or _as_utc(state.occurred_at) >= _as_utc(existing.occurred_at):
            by_operation[state.operation_id] = state

    children: dict[str, list[BackupTransactionState]] = {}
    for state in by_operation.values():
        if state.parent_operation_id is not None:
            children.setdefault(state.parent_operation_id, []).append(state)

    candidates: dict[Path, _Candidate] = {}
    protected_paths: set[Path] = set()
    interrupted_paths: set[Path] = set()
    protected = 0
    kept_for_undo = 0
    aliases: dict[Path, bool] = {}
    for state in sorted(by_operation.values(), key=lambda item: item.operation_id):
        operation_path = (
            _journal_path_under_root(root, state.backup_operation_directory, aliases)
            if state.backup_operation_directory is not None
            else root / state.operation_id
        )
        if (
            state.interrupted
            and operation_path is not None
            and _exists(children_on_disk, operation_path)
        ):
            interrupted_paths.add(operation_path)
        if state.in_open_group:
            protected += 1
            if operation_path is not None:
                protected_paths.add(operation_path)
            continue
        if state.parent_operation_id is not None or not state.transaction_kind.endswith("_apply"):
            if operation_path is not None and (
                state.event_type not in _TERMINAL_EVENTS or state.event_type == "RECOVERY_REQUIRED"
            ):
                protected_paths.add(operation_path)
            continue
        child_states = children.get(state.operation_id, [])
        relevant_time = max(
            (_as_utc(item.occurred_at) for item in (state, *child_states)), default=timestamp
        )
        has_successful_undo = any(
            child.transaction_kind.endswith("_undo") and child.event_type in _SUCCESSFUL_EVENTS
            for child in child_states
        )
        has_unsafe_child = any(child.event_type not in _SUCCESSFUL_EVENTS for child in child_states)
        apply_is_prunable = state.event_type in {
            "ABORTED",
            "ROLLED_BACK",
            "RECOVERED_NOT_PROMOTED",
        } or (
            state.event_type in _SUCCESSFUL_EVENTS and has_successful_undo and not has_unsafe_child
        )
        if not apply_is_prunable or relevant_time >= cutoff:
            protected += 1
            if operation_path is not None:
                protected_paths.add(operation_path)
            if (
                relevant_time < cutoff
                and state.event_type in _SUCCESSFUL_EVENTS
                and not has_successful_undo
                and not has_unsafe_child
                and operation_path is not None
                and _exists(children_on_disk, operation_path)
            ):
                # A committed write never undone: Undo still needs its backup.
                kept_for_undo += 1
            continue
        if operation_path is None:
            protected += 1
            continue
        if not _exists(children_on_disk, operation_path):
            continue
        previous_candidate = candidates.get(operation_path)
        if previous_candidate is None or previous_candidate.last_event_at < relevant_time:
            candidates[operation_path] = _Candidate(
                relevant_time, operation_path, state.operation_id
            )

    # Exact retries can share a legacy manifest directory. Every reference must be eligible.
    eligible = [candidate for path, candidate in candidates.items() if path not in protected_paths]
    protected += len(candidates) - len(eligible)
    entries, remaining, unchecked = _page(
        eligible, limit, should_stop=should_stop, progress=progress, scanned=scanned
    )
    return BackupRetentionPlan(
        backup_root=root,
        retention_days=retention_days,
        cutoff=cutoff,
        entries=entries,
        protected_operation_count=protected,
        scope="no_longer_needed",
        limit=limit,
        remaining=remaining,
        kept_for_undo=kept_for_undo,
        kept_for_interrupted=len(interrupted_paths),
        unchecked=unchecked,
    )


def _child_directories(root: Path) -> dict[str, bool]:
    """The names directly in ``root`` (case-folded) and whether each is a directory.

    One listing of the folder instead of a check per transaction: production's journal names
    175,000 transactions, most of whose backups were cleared long ago, on a network share.
    """

    names: dict[str, bool] = {}
    try:
        with os.scandir(root) as listing:
            for entry in listing:
                try:
                    is_directory = entry.is_dir()
                except OSError:
                    is_directory = False
                names[entry.name.casefold()] = is_directory
    except OSError as exc:
        raise BackupRetentionError(
            "The configured backup directory could not be listed.",
            reason="backup_folder_unavailable",
        ) from exc
    return names


def _exists(children_on_disk: Mapping[str, bool], path: Path) -> bool:
    return path.name.casefold() in children_on_disk


def _clear_candidates(
    root: Path,
    states: Iterable[BackupTransactionState],
    children_on_disk: Mapping[str, bool],
    *,
    cutoff: datetime | None,
) -> tuple[list[_Candidate], int, int]:
    """Every terminal backup directory under ``root`` (older than ``cutoff`` when given).

    A directory is grouped with every transaction that names it (an Apply and its Undo share
    one; legacy manifest-digest directories can hold several). It is eligible only when every
    one of them ended (none needs recovery, and no open group holds it) and, with a cutoff, the
    newest of them is older. Directories nothing names stay protected. Returns the candidates,
    how many directories stay, and how many of those an interrupted change still needs.
    """

    aliases: dict[Path, bool] = {}
    latest: dict[str, tuple[BackupTransactionState, Path]] = {}
    states = tuple(states)
    stored = {
        state.backup_operation_directory.name.casefold()
        for state in states
        if state.history and state.backup_operation_directory
    }
    for state in states:
        _validate_operation_id(state.operation_id)
        if state.backup_operation_directory is None:
            continue
        operation_path = _journal_path_under_root(root, state.backup_operation_directory, aliases)
        # History can be the only copy: the verified temporary directory is
        # normally gone. Group all its events before testing age and recovery.
        if operation_path is None or (
            not _exists(children_on_disk, operation_path)
            and operation_path.name.casefold() not in stored
        ):
            continue
        if earlier := latest.get(state.operation_id):
            previous, _path = earlier
            if previous.transaction_kind != state.transaction_kind:
                raise BackupRetentionError(
                    "A transaction identity was reused across backup kinds.",
                    reason="identity_reused",
                )
            if _as_utc(previous.occurred_at) > _as_utc(state.occurred_at):
                continue
        latest[state.operation_id] = (state, operation_path)
    states_by_path: dict[str, tuple[Path, list[BackupTransactionState]]] = {}
    for operation_id in sorted(latest):
        state, operation_path = latest[operation_id]
        key = operation_path.name.casefold()
        states_by_path.setdefault(key, (operation_path, []))[1].append(state)
    candidates: list[_Candidate] = []
    protected = interrupted = 0
    for _key, (operation_path, path_states) in sorted(states_by_path.items()):
        on_disk = _exists(children_on_disk, operation_path)
        history = tuple(s.history for s in path_states if s.history is not None)
        if not on_disk and not history:
            continue
        if any(
            state.interrupted or state.event_type == "RECOVERY_REQUIRED" for state in path_states
        ):
            protected += 1
            interrupted += any(state.interrupted for state in path_states)
            continue
        newest = max(path_states, key=lambda item: _as_utc(item.occurred_at))
        newest_at = max([_as_utc(newest.occurred_at), *(copy.stored_at for copy in history)])
        if cutoff is not None and newest_at >= cutoff:
            protected += 1
            continue
        candidates.append(
            _Candidate(newest_at, operation_path, newest.operation_id, history, on_disk)
        )
    for name, is_directory in children_on_disk.items():
        if is_directory and name not in states_by_path:
            protected += 1
    return candidates, protected, interrupted


def _page(
    candidates: list[_Candidate],
    limit: int,
    *,
    should_stop: Callable[[], bool] | None = None,
    progress: Callable[[int, int], None] | None = None,
    scanned: Mapping[str, BackupRetentionEntry] | None = None,
) -> tuple[tuple[BackupRetentionEntry, ...], int, tuple[Path, ...]]:
    """The oldest ``limit`` candidates (and at most ``MAX_PLAN_FILES`` files), scanned, how
    many eligible ones are left for a later page, and (0.8.62) the page's directories a Pause
    (``should_stop``, asked before each directory) left unchecked. ``scanned`` holds the
    directories a paused preview already checked (by case-folded path): they are not walked
    again (the clear checks every file once more before it removes anything)."""

    ordered = sorted(candidates, key=lambda item: (item.last_event_at, str(item.path).casefold()))
    page_size = min(limit, len(ordered))
    entries: list[BackupRetentionEntry] = []
    file_total = 0
    for index, candidate in enumerate(ordered):
        if len(entries) >= limit:
            return tuple(entries), len(ordered) - index, ()
        known = None if scanned is None else scanned.get(str(candidate.path).casefold())
        if known is None and should_stop is not None and should_stop():
            end = max(index, page_size)
            unchecked = tuple(item.path for item in ordered[index:end])
            return tuple(entries), len(ordered) - end, unchecked
        files: tuple[BackupFileIdentity, ...] = ()
        if candidate.on_disk:
            files = known.files if known is not None else _scan_operation_directory(candidate.path)
        if entries and file_total + len(files) > _MAX_FILE_COUNT:
            return tuple(entries), len(ordered) - index, ()
        file_total += len(files)
        entries.append(
            BackupRetentionEntry(
                operation_id=candidate.operation_id,
                path=candidate.path,
                last_event_at=candidate.last_event_at,
                files=files,
                history=candidate.history,
                on_disk=candidate.on_disk,
            )
        )
        if progress is not None:
            progress(len(entries), page_size)
    return tuple(entries), 0, ()


def entry_document(entry: BackupRetentionEntry) -> dict[str, Any]:
    """0.8.62: a checked directory as a paused Clear all backups keeps it on disk."""

    return {
        "operation_id": entry.operation_id,
        "path": str(entry.path),
        "last_event_at": _as_utc(entry.last_event_at).isoformat(),
        "files": [
            [file.relative_path, file.size, file.modified_ns, file.device, file.inode]
            for file in entry.files
        ],
    }


def entry_from_document(document: object) -> BackupRetentionEntry | None:
    """A kept checked directory read back (None: not one)."""

    if not isinstance(document, Mapping):
        return None
    try:
        files = tuple(
            BackupFileIdentity(str(name), int(size), int(modified), int(device), int(inode))
            for name, size, modified, device, inode in document["files"]
        )
        return BackupRetentionEntry(
            operation_id=str(document["operation_id"]),
            path=Path(str(document["path"])),
            last_event_at=_as_utc(datetime.fromisoformat(str(document["last_event_at"]))),
            files=files,
        )
    except (KeyError, TypeError, ValueError):
        return None


def network_recycle_bin(root: Path) -> bool | None:
    """Whether a network backup folder's share keeps deleted files in its own recycle bin.

    ``None`` for a local folder (the Windows Recycle Bin applies) or when it cannot be told;
    ``True`` when the share's root holds a recycle folder (``@Recycle`` on a QNAP NAS); ``False``
    when it holds none. A mapped drive is never resolved to its server: its root is the drive.
    """

    if not is_network_path(root):
        return None
    share = _share_root(root)
    if share is None:
        return None
    try:
        return network_recycle_folder(root) is not None
    except OSError:
        return None


def network_recycle_folder(root: Path) -> str | None:
    """The recycle folder found at the root of a network backup folder's share (``@Recycle``),
    or None (a local folder, none found, or the share cannot be read)."""

    if not is_network_path(root):
        return None
    share = _share_root(root)
    if share is None:
        return None
    for name in NETWORK_RECYCLE_FOLDERS:
        try:
            if (share / name).is_dir():
                return name
        except OSError:
            return None
    return None


def _share_root(root: Path) -> Path | None:
    """The root of the network share or the drive that holds ``root`` (the share itself for a
    UNC path, the drive for a mapped drive), without resolving a mapped drive."""

    anchor = PureWindowsPath(str(root)).anchor
    return Path(anchor) if anchor else None


def resolve_destination(root: Path, destination: str) -> ClearDestination:
    """``automatic`` (the Recycle Bin for a local folder, removal for a network one, which the
    Windows Recycle Bin cannot take), ``recycle_bin`` or ``permanent``."""

    if destination == "automatic":
        return "permanent" if is_network_path(root) else "recycle_bin"
    if destination == "recycle_bin":
        if is_network_path(root):
            raise BackupRetentionError(
                "The Windows Recycle Bin is unavailable for this network backup location.",
                reason="recycle_bin_unavailable",
            )
        return "recycle_bin"
    if destination == "permanent":
        return "permanent"
    raise BackupRetentionError(
        "The destination must be automatic, recycle_bin or permanent.",
        reason="invalid_arguments",
    )


class BackupRetentionService:
    """Load transaction state, produce a dry run, and execute only that exact plan."""

    def __init__(self, session_factory: SessionFactory) -> None:
        self._session_factory = session_factory

    def preview(
        self,
        *,
        backup_root: Path,
        retention_days: int,
        now: datetime | None = None,
        scope: RetentionScope = "no_longer_needed",
        limit: int = _MAX_OPERATION_COUNT,
        should_stop: Callable[[], bool] | None = None,
        progress: Callable[[int, int], None] | None = None,
        scanned: Iterable[BackupRetentionEntry] = (),
        include_history: bool = True,
    ) -> BackupRetentionPlan:
        """The retention dry run. 0.8.62: it pauses before the next directory of its page
        (``should_stop``), and a continued one skips the directories it ``scanned``. The
        transactions are read again either way, so a backup that is no longer eligible (a new
        write, a recovery) is left out."""

        known = {str(entry.path.absolute()).casefold(): entry for entry in scanned}
        plan = build_backup_retention_plan(
            backup_root=backup_root,
            retention_days=retention_days,
            states=self._states_with_history()
            if scope == "undo_copies" and include_history
            else self._load_states(),
            now=now,
            scope=scope,
            limit=limit,
            should_stop=should_stop,
            progress=progress,
            scanned=known,
        )
        return replace(plan, _session_factory=self._session_factory)

    def _states_with_history(self) -> tuple[BackupTransactionState, ...]:
        from beatneat.application.review_tag_history import HISTORY_PREFIX

        tags: dict[str, TagCopy] = {}
        with self._session_factory() as session:
            for row in session.scalars(
                select(AppSettingModel)
                .where(AppSettingModel.key.startswith(HISTORY_PREFIX))
                .execution_options(yield_per=16)
            ):
                copy = TagCopy.from_row(row)
                tags[copy.operation_id] = copy
        states = self._load_states()
        if not tags:
            return states
        return tuple(
            replace(state, history=tags[state.operation_id])
            if state.transaction_kind in {"file_apply", "artwork_apply"}
            and state.event_type in _SUCCESSFUL_EVENTS
            and state.operation_id in tags
            else state
            for state in states
        )

    def _load_states(self) -> tuple[BackupTransactionState, ...]:
        """Load only the latest event for each operation, not the complete event journal."""

        in_open_groups = open_group_members(self._session_factory)
        prior_file = aliased(FileTransactionEventModel)
        latest_file_sequence = (
            select(func.max(prior_file.sequence))
            .where(prior_file.operation_id == FileTransactionEventModel.operation_id)
            .correlate(FileTransactionEventModel)
            .scalar_subquery()
        )
        prior_artwork = aliased(ArtworkTransactionEventModel)
        latest_artwork_sequence = (
            select(func.max(prior_artwork.sequence))
            .where(prior_artwork.operation_id == ArtworkTransactionEventModel.operation_id)
            .correlate(ArtworkTransactionEventModel)
            .scalar_subquery()
        )
        states: list[BackupTransactionState] = []
        with self._session_factory() as session:
            file_models = tuple(
                session.scalars(
                    select(FileTransactionEventModel)
                    .where(FileTransactionEventModel.sequence == latest_file_sequence)
                    .order_by(FileTransactionEventModel.sequence.asc())
                )
            )
            artwork_models = tuple(
                session.scalars(
                    select(ArtworkTransactionEventModel)
                    .where(ArtworkTransactionEventModel.sequence == latest_artwork_sequence)
                    .order_by(ArtworkTransactionEventModel.sequence.asc())
                )
            )
        models: tuple[FileTransactionEventModel | ArtworkTransactionEventModel, ...] = (
            *file_models,
            *artwork_models,
        )
        for model in models:
            try:
                payload = json.loads(model.payload_document)
            except (TypeError, json.JSONDecodeError) as exc:
                raise BackupRetentionError(
                    "A transaction event contains invalid backup data.",
                    reason="invalid_event_data",
                ) from exc
            backup_key = "backup" if model.transaction_kind.startswith("file_") else "backup_path"
            backup_value = payload.get(backup_key) if isinstance(payload, dict) else None
            operation_directory = (
                Path(backup_value).absolute().parent if isinstance(backup_value, str) else None
            )
            states.append(
                BackupTransactionState(
                    operation_id=model.operation_id,
                    parent_operation_id=model.parent_operation_id,
                    transaction_kind=model.transaction_kind,
                    event_type=model.event_type,
                    occurred_at=_as_utc(model.occurred_at),
                    backup_operation_directory=operation_directory,
                    in_open_group=model.operation_id in in_open_groups,
                )
            )
        return tuple(states)

    def preview_clear(
        self,
        *,
        backup_root: Path,
        limit: int = _MAX_OPERATION_COUNT,
        should_stop: Callable[[], bool] | None = None,
        progress: Callable[[int, int], None] | None = None,
        only: Iterable[Path] | None = None,
        scanned: Iterable[BackupRetentionEntry] = (),
        include_history: bool = True,
    ) -> BackupClearPlan:
        """Plan one page (oldest first) of every terminal, non-recovery-required backup.

        0.8.62 (Pause, Continue and Cancel of Clear all backups): ``should_stop`` is asked
        before each directory of the page is checked; a Pause there returns the page so far
        with ``unchecked``. ``only`` keeps the plan to those directories (a paused preview's
        page, or a paused clear's directories left); ``scanned`` are directories a paused
        preview already checked. The transactions are read again either way: a backup that is
        no longer eligible (a new Undo, a recovery) is left out.
        """

        limit = validate_plan_limit(limit)
        root = backup_root.absolute()
        if not root.is_dir():
            raise BackupRetentionError(
                "The configured backup directory is unavailable.",
                reason="backup_folder_unavailable",
            )
        _reject_link_or_reparse(root)
        states = self._states_with_history() if include_history else self._load_states()
        candidates, protected, interrupted = _clear_candidates(
            root, states, _child_directories(root), cutoff=None
        )
        if only is not None:
            wanted = {str(path.absolute()).casefold() for path in only}
            candidates = [item for item in candidates if str(item.path).casefold() in wanted]
        known = {str(entry.path.absolute()).casefold(): entry for entry in scanned}
        entries, remaining, unchecked = _page(
            candidates, limit, should_stop=should_stop, progress=progress, scanned=known
        )
        return BackupClearPlan(
            backup_root=root,
            entries=entries,
            protected_operation_count=protected,
            limit=limit,
            remaining=remaining,
            kept_for_interrupted=interrupted,
            unchecked=unchecked,
            _session_factory=self._session_factory,
        )

    @staticmethod
    def execute(
        plan: BackupRetentionPlan,
        *,
        destination: ClearDestination = "permanent",
        progress_callback: Callable[[int, int, str], None] | None = None,
    ) -> BackupRetentionResult:
        """Revalidate the complete dry run before removing any exact planned file.

        ``destination`` ``permanent`` removes the exact files and the emptied directories (a
        network share's own recycle bin may keep them); ``recycle_bin`` moves the planned
        directories to the Windows Recycle Bin together (a local folder only).
        """

        if destination not in {"recycle_bin", "permanent"}:
            raise ValueError("Unknown backup-prune destination.")
        started = time.time()
        try:
            rescanned = _revalidate_entries(plan.backup_root, plan.entries)
        except BackupRetentionError as exc:
            if exc.reason != "plan_changed":
                raise
            raise BackupRetentionError(
                "A backup changed since the dry run; nothing was removed. Review a new dry run.",
                reason="plan_changed",
            ) from exc
        if not rescanned:
            # Nothing planned: nothing is staged, sent to the Recycle Bin or removed.
            return BackupRetentionResult(0, 0, 0, destination)
        _check_open_groups(plan)
        _check_history(plan, destination)
        completed = 0

        def report(entry: BackupRetentionEntry, increment: int) -> None:
            nonlocal completed
            completed += increment
            if progress_callback is not None:
                progress_callback(completed, plan.file_count, str(entry.path))

        if destination == "recycle_bin":
            _recycle_revalidated_entries(plan.backup_root, rescanned, progress_callback=report)
        else:
            _delete_revalidated_entries(rescanned, progress_callback=report)
            _delete_history(plan, plan.entries)
        # 0.9.7: the stored recovery figures count what left the folder.
        count_recovery_removal(
            plan.backup_root, plan.file_count, plan.total_bytes, started_wall=started
        )
        return BackupRetentionResult(
            operation_count=plan.operation_count,
            file_count=plan.file_count,
            total_bytes=plan.total_bytes,
            history_bytes=plan.history_bytes,
            destination=destination,
        )

    @staticmethod
    def execute_clear(
        plan: BackupClearPlan,
        *,
        destination: ClearDestination,
        progress_callback: Callable[[int, int, str], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> BackupClearResult:
        """Clear an unchanged exact plan and report cumulative file progress.

        0.8.22: ``is_cancelled`` is asked before each transaction's backups; a Stop ends
        there, the backups already handled are cleared as usual (sent to the Recycle Bin
        together, or deleted), and the result counts what was left (a new preview clears it).
        """

        if destination not in {"recycle_bin", "permanent"}:
            raise ValueError("Unknown backup-clear destination.")
        started = time.time()
        rescanned = _revalidate_entries(plan.backup_root, plan.entries)
        if not rescanned:
            return BackupClearResult(0, 0, 0, destination)
        _check_open_groups(plan)
        _check_history(plan, destination)
        completed_files = 0

        def report(entry: BackupRetentionEntry, increment: int) -> None:
            nonlocal completed_files
            completed_files += increment
            if progress_callback is not None:
                progress_callback(completed_files, plan.file_count, str(entry.path))

        if destination == "recycle_bin":
            handled = _recycle_revalidated_entries(
                plan.backup_root, rescanned, progress_callback=report, is_cancelled=is_cancelled
            )
        else:
            handled = _delete_revalidated_entries(
                rescanned, progress_callback=report, is_cancelled=is_cancelled
            )
        done = {path for path in handled}
        cleared = [entry for entry, _current in rescanned if entry.path in done]
        left = [entry for entry, _current in rescanned if entry.path not in done]
        _delete_history(plan, cleared)
        # 0.9.7: the stored recovery figures count what left the folder.
        count_recovery_removal(
            plan.backup_root,
            sum(entry.file_count for entry in cleared),
            sum(entry.total_bytes for entry in cleared),
            started_wall=started,
        )
        if not left:
            return BackupClearResult(
                operation_count=plan.operation_count,
                file_count=plan.file_count,
                total_bytes=plan.total_bytes,
                history_bytes=plan.history_bytes,
                destination=destination,
            )
        return BackupClearResult(
            operation_count=len(cleared),
            history_bytes=sum(copy.size for entry in cleared for copy in entry.history),
            file_count=sum(entry.file_count for entry in cleared),
            total_bytes=sum(entry.total_bytes for entry in cleared),
            destination=destination,
            operations_left=len(left),
            files_left=sum(entry.file_count for entry in left),
            left_paths=tuple(entry.path for entry in left),
        )


def _check_history(
    plan: BackupClearPlan | BackupRetentionPlan, destination: ClearDestination
) -> None:
    """Rebind even a folderless prefix to its current journal group and age."""
    planned = [entry for entry in plan.entries if entry.history]
    if not planned:
        return
    if destination != "permanent":
        raise BackupRetentionError(
            "Old tags in the database cannot go to the Recycle Bin. Preview permanent removal.",
            reason="invalid_arguments",
        )
    if plan._session_factory is None or (
        isinstance(plan, BackupRetentionPlan) and plan.scope != "undo_copies"
    ):
        raise BackupRetentionError("Review the Undo backups again.", reason="plan_changed")
    states = BackupRetentionService(plan._session_factory)._states_with_history()
    current, _, _ = _clear_candidates(
        plan.backup_root,
        states,
        _child_directories(plan.backup_root),
        cutoff=plan.cutoff if isinstance(plan, BackupRetentionPlan) else None,
    )
    eligible = {item.path: item for item in current}
    for entry in planned:
        if eligible.get(entry.path) != _Candidate(
            entry.last_event_at, entry.path, entry.operation_id, entry.history, entry.on_disk
        ):
            raise BackupRetentionError(
                "The Undo history changed. Review the backups again.", reason="plan_changed"
            )


def _delete_history(
    plan: BackupClearPlan | BackupRetentionPlan, cleared: Iterable[BackupRetentionEntry]
) -> None:
    """Only after these exact backups were cleared. A stopped page keeps the rest."""
    from beatneat.application.review_tag_history import HISTORY_PREFIX

    copies = [copy for entry in cleared for copy in entry.history]
    if not copies or plan._session_factory is None:
        return
    with plan._session_factory.begin() as session:
        for copy in copies:
            key = HISTORY_PREFIX + copy.operation_id
            row = session.get(AppSettingModel, key)
            if (
                row is None
                or TagCopy.from_row(row) != copy
                or not session.scalar(
                    delete(AppSettingModel)
                    .where(
                        AppSettingModel.key == key,
                        AppSettingModel.value == row.value,
                        AppSettingModel.updated_at == row.updated_at,
                    )
                    .returning(AppSettingModel.key)
                )
            ):
                raise BackupRetentionError(
                    "Old tags changed and were kept. Review the backups again.",
                    reason="plan_changed",
                )


def _check_open_groups(plan: BackupClearPlan | BackupRetentionPlan) -> None:
    """An Undo can start after preview without changing a single backup file.

    Check after the file walk, before removing anything. Only read the intents of members
    that an unfinished batch needs, including batches whose marks can be undone. The newest
    operation in a shared backup directory need not be the member that needs it.
    """

    factory = plan._session_factory
    if factory is None or not (members := open_group_members(factory)):
        return
    model = FileTransactionEventModel
    backups = select(func.json_extract(model.payload_document, "$.backup")).where(
        model.operation_id.in_(members), model.event_index == 1
    )
    planned = {entry.path for entry in plan.entries}
    aliases: dict[Path, bool] = {}
    with factory() as session:
        for backup in session.scalars(backups):
            if not isinstance(backup, str):
                raise BackupRetentionError(
                    "A batch backup could not be verified. Nothing was removed.",
                    reason="invalid_event_data",
                )
            folder = _journal_path_under_root(plan.backup_root, Path(backup).parent, aliases)
            if folder in planned:
                raise BackupRetentionError(
                    "An unfinished batch now needs a backup in this preview. Nothing was removed.",
                    reason="plan_changed",
                )


def _revalidate_entries(
    backup_root: Path,
    entries: tuple[BackupRetentionEntry, ...],
) -> list[tuple[BackupRetentionEntry, tuple[BackupFileIdentity, ...]]]:
    _reject_link_or_reparse(backup_root)
    rescanned: list[tuple[BackupRetentionEntry, tuple[BackupFileIdentity, ...]]] = []
    for entry in entries:
        if not _is_owned_operation_path(backup_root, entry.path):
            raise BackupRetentionError(
                "A planned backup path escaped the configured root.", reason="path_escaped"
            )
        if entry.on_disk:
            current = _scan_operation_directory(entry.path)
        else:
            try:
                entry.path.lstat()
            except FileNotFoundError:
                if entry.history and not entry.files:
                    rescanned.append((entry, ()))
                    continue
            raise BackupRetentionError(
                "A backup folder changed. Review the backups again.", reason="plan_changed"
            )
        rescanned.append((entry, current))
    if any(current != entry.files for entry, current in rescanned):
        raise BackupRetentionError(
            "A backup changed since the preview; nothing was removed. Review a new preview.",
            reason="plan_changed",
        )
    return rescanned


@changes_files
def _recycle_revalidated_entries(
    backup_root: Path,
    rescanned: list[tuple[BackupRetentionEntry, tuple[BackupFileIdentity, ...]]],
    *,
    progress_callback: Callable[[BackupRetentionEntry, int], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> list[Path]:
    """Move the revalidated directories into one staging folder and send it to the Recycle Bin;
    on a failure every moved directory goes back and nothing is removed."""

    if is_network_path(backup_root):
        raise BackupRetentionError(
            "The Windows Recycle Bin is unavailable for this network backup location.",
            reason="recycle_bin_unavailable",
        )
    staging = backup_root / f".beatneat-clear-{uuid4().hex}"
    staging.mkdir(exist_ok=False)
    moved: list[BackupRetentionEntry] = []
    try:
        for entry, _current in rescanned:
            if is_cancelled is not None and is_cancelled():
                break
            entry.path.replace(staging / entry.path.name)
            moved.append(entry)
            if progress_callback is not None:
                progress_callback(entry, entry.file_count)
        if not moved:
            # Stopped before the first: no empty folder goes to the Recycle Bin.
            staging.rmdir()
            return []
        send2trash(str(staging))
    except Exception as exc:
        for entry in reversed(moved):
            staged = staging / entry.path.name
            if staged.exists() and not entry.path.exists():
                with suppress(OSError):
                    staged.replace(entry.path)
        with suppress(OSError):
            staging.rmdir()
        raise BackupRetentionError(
            "Windows could not move the reviewed backups to the Recycle Bin.",
            reason="recycle_failed",
        ) from exc
    return [entry.path for entry in moved]


def _delete_revalidated_entries(
    rescanned: list[tuple[BackupRetentionEntry, tuple[BackupFileIdentity, ...]]],
    *,
    progress_callback: Callable[[BackupRetentionEntry, int], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> list[Path]:
    handled: list[Path] = []
    for entry, _current in rescanned:
        if is_cancelled is not None and is_cancelled():
            break
        handled.append(entry.path)
        if not entry.on_disk:
            continue
        removed = 0
        with changing_files():
            for file in entry.files:
                (entry.path / Path(file.relative_path)).unlink()
                removed += 1
                if progress_callback is not None and removed % 25 == 0:
                    progress_callback(entry, 25)
            directories = [path for path, _dirs, _files in os.walk(entry.path, topdown=False)]
            for directory in directories:
                Path(directory).rmdir()
        remainder = removed % 25
        if progress_callback is not None and remainder:
            progress_callback(entry, remainder)
    return handled


def _scan_operation_directory(path: Path) -> tuple[BackupFileIdentity, ...]:
    _reject_link_or_reparse(path)
    files: list[BackupFileIdentity] = []
    for directory, names, filenames in os.walk(path, topdown=True, followlinks=False):
        directory_path = Path(directory)
        _reject_link_or_reparse(directory_path)
        for name in names:
            _reject_link_or_reparse(directory_path / name)
        for filename in filenames:
            file_path = directory_path / filename
            info = _reject_link_or_reparse(file_path)
            if not stat.S_ISREG(info.st_mode):
                raise BackupRetentionError(
                    "A backup contains a non-regular file.", reason="non_regular_file"
                )
            files.append(
                BackupFileIdentity(
                    relative_path=file_path.relative_to(path).as_posix(),
                    size=info.st_size,
                    modified_ns=info.st_mtime_ns,
                    device=info.st_dev,
                    inode=info.st_ino,
                )
            )
            if len(files) > _MAX_FILE_COUNT:
                raise BackupRetentionError(
                    "The retention dry run exceeded its file safety bound.", reason="file_bound"
                )
    files.sort(key=lambda item: item.relative_path.casefold())
    return tuple(files)


def _reject_link_or_reparse(path: Path) -> os.stat_result:
    try:
        info = path.lstat()
    except OSError as exc:
        raise BackupRetentionError(
            f"Backup path is unavailable: {path.name}", reason="backup_folder_unavailable"
        ) from exc
    attributes = getattr(info, "st_file_attributes", 0)
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    if stat.S_ISLNK(info.st_mode) or bool(attributes & reparse_flag):
        raise BackupRetentionError(
            "A backup contains a link or reparse point; nothing was removed.",
            reason="link_or_reparse_point",
        )
    return info


def _validate_operation_id(value: str) -> None:
    if len(value) != 32 or any(character not in "0123456789abcdef" for character in value):
        raise BackupRetentionError(
            "A backup transaction identity is invalid.", reason="invalid_transaction_identity"
        )


def _is_owned_operation_path(root: Path, path: Path) -> bool:
    """Accept current operation IDs and legacy manifest-digest directories under one root."""

    if path.parent != root or path.name in {"", ".", ".."}:
        return False
    return len(path.name) in {32, 64} and all(
        character in "0123456789abcdef" for character in path.name
    )


def _journal_path_under_root(root: Path, path: Path, aliases: dict[Path, bool]) -> Path | None:
    """Match an older journal path before placing it under the exact root of the cleanup plan."""

    path = path.absolute()
    recorded_root = path.parent
    if ".." in path.parts or not _is_owned_operation_path(recorded_root, path):
        return None
    if recorded_root == root:
        return path
    if recorded_root not in aliases:
        configured = path_identity.absolute_path_spelling(root)
        shares = (
            path_identity.mapped_drive_roots()
            if configured.anchor.casefold() != recorded_root.anchor.casefold()
            else ()
        )
        aliases[recorded_root] = False
        if path_identity.mapped_share_spelling(configured, shares) == (
            path_identity.mapped_share_spelling(recorded_root, shares)
        ):
            try:
                _reject_link_or_reparse(recorded_root)
                aliases[recorded_root] = root.samefile(recorded_root)
            except OSError as exc:
                raise BackupRetentionError(
                    "The recovery folder in an earlier transaction could not be verified.",
                    reason="backup_folder_unavailable",
                ) from exc
    return root / path.name if aliases[recorded_root] else None


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
