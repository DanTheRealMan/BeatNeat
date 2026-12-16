"""Offer a separate, complete backup. A folder rename never needs to read every file."""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Iterator
from contextlib import ExitStack, closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

from beatneat import platform_paths
from beatneat.application.data_cutover import _verify_cover_references
from beatneat.application.data_cutover_copy import DataFile, _copy_file, ancillary_files
from beatneat.application.data_cutover_state import CutoverBlocked, sync_directory
from beatneat.application.data_move import (
    _DATABASE,
    TemporaryMoveError,
    _cancel,
    _directory,
    _drive_full,
    _guard,
    _move_space,
    _plan,
    _present,
    _space_status,
    _stamp,
    _write,
)
from beatneat.application.database_maintenance import (
    DatabaseMaintenanceError,
    DatabaseMaintenanceService,
)
from beatneat.application.duplicate_recycle import is_network_path
from beatneat.application.plays_location import expected_plays_bytes, require_idle
from beatneat.db import sqlite_library
from beatneat.db.plex_plays import STORE_NAME, verified_plays_copy
from beatneat.db.sqlite_uri import sqlite_file_uri
from beatneat.file_locations import DataFolderStartupError as MoveError
from beatneat.file_locations import ensure_folder_location
from beatneat.installer.mood_models import publish_directory

if TYPE_CHECKING:
    from beatneat.application.data_move import Cancelled, MovePlan, Progress

COPY_MARKER_BYTES = 64
_EXTRA_STATE = frozenset(
    {
        STORE_NAME,
        "library-deep-checkup-state.json",
        "media-server-history-copy-state.json",
        "media-server-retry-state.json",
        "plex-split-albums.json",
        "genre-repair",
        "backup-compare",
    }
)


def latest(source: Path, identifier: str) -> str:
    """Show when a complete backup finished. No dependency on a backup drive at start."""
    try:
        path = max(source.glob(".beatneat-complete-*.json"), default=None)
        if path is not None and _stamp(path)[2] <= 512:
            data = json.loads(path.read_bytes())
            if isinstance(data, dict) and data.get("id") == identifier:
                when = datetime.fromisoformat(data["completed"])
                if when.tzinfo and when <= datetime.now(UTC):
                    return when.astimezone().strftime("%Y-%m-%d %H:%M")
    except (MoveError, OSError, ValueError, TypeError, KeyError):
        pass
    return ""


def _files(plan: MovePlan) -> list[DataFile]:
    plays = plan.source / STORE_NAME
    try:
        require_idle(plays)
    except MoveError as exc:
        raise TemporaryMoveError(str(exc)) from exc
    if _present(plays):
        _stamp(plays)  # Only a single regular file can match this name.
    files = ancillary_files(plan.source, additional=_EXTRA_STATE)
    for item in files:
        _stamp(plan.source / item.relative)
    return files


def _copy_size(plan: MovePlan, other_bytes: int) -> int:
    return plan.database[2] + other_bytes + COPY_MARKER_BYTES


def estimate(plan: MovePlan) -> int:
    """Count backup bytes only after the desktop user chooses Back up first."""
    with _guard(plan.old, plan.new):
        if _plan(plan.old, plan.new) != plan:
            raise MoveError("Your library changed. Reopen BeatNeat before backing up.")
        total = _copy_size(plan, sum(item.size for item in _files(plan)))
        if plan.marker is None:
            legacy, _ = platform_paths.platform_data_families()
            if legacy.data_dir == plan.source:
                total += expected_plays_bytes(legacy)
        return total


def _target(plan: MovePlan, parent: Path) -> Path:
    if (
        not parent.is_absolute()
        or parent.resolve(strict=True) != parent
        or is_network_path(parent)
        or any(parent.is_relative_to(root.resolve()) for root in (plan.old, plan.new))
    ):
        raise MoveError("Choose a local backup folder outside both library folders.")
    _directory(parent)
    ensure_folder_location(parent)
    return parent


def _backup_space(parent: Path, size: int, free: int | None = None) -> TemporaryMoveError:
    return TemporaryMoveError(
        f"{_space_status(parent, free)} The backup needs about {size:,} bytes for its files. "
        "Allow extra room for the file system and small notes on the library drive. "
        "Nothing was moved. Free some space or choose another backup drive."
    )


@contextmanager
def library_note_space(source: Path, size: int) -> Iterator[None]:
    """A copy can have plenty of room while the library drive can't record it."""
    try:
        yield
    except (MoveError, OSError) as exc:
        if not _drive_full(exc):
            raise
        raise TemporaryMoveError(
            f"{_space_status(source)} BeatNeat needs {size:,} bytes for a backup note, "
            "plus room for the file system. Nothing was moved. Free space on the library drive."
        ) from None


def create(
    plan: MovePlan,
    parent: Path,
    *,
    cancelled: Cancelled | None,
    progress: Progress | None,
) -> None:
    """Use the normal backup service and verified cover copier under exclusive admission."""
    backup_bytes: int | None = None
    try:
        files = _files(plan)
        other_bytes = sum(item.size for item in files)
        backup_bytes = _copy_size(plan, other_bytes)
        parent = _target(plan, parent)
        free = shutil.disk_usage(parent).free
        if free < backup_bytes:
            raise _backup_space(parent, backup_bytes, free)
        nonce = uuid4().hex
        stage = parent / f".beatneat-incomplete-{nonce}"
        stage.mkdir(mode=0o700)
        folder_id = _directory(stage)

        def check_stage() -> None:
            if _directory(stage) != folder_id or _target(plan, parent) != parent:
                raise MoveError("The backup folder changed. Nothing was moved.")

        ensure_folder_location(stage)
        check_stage()
        from beatneat.application import incomplete_move_backup

        note = incomplete_move_backup.remember(plan, stage, nonce)
        service = DatabaseMaintenanceService(plan.source / _DATABASE, stage)
        # A final *read-only* SQLite close leaves an empty WAL and SHM behind.
        # Hold the writer reservation across the backup and let SQLite itself
        # close them, including on cancellation. Never remove sidecars by name.
        uri = sqlite_file_uri(plan.source / _DATABASE, mode="rw")
        with ExitStack() as stack:
            try:
                db = stack.enter_context(
                    closing(sqlite_library.connect(uri, uri=True, timeout=0.1))
                )
                db.execute("BEGIN IMMEDIATE")
            except sqlite_library.error_types(OSError) as exc:
                if _drive_full(exc):
                    raise TemporaryMoveError(
                        "Backing up needs room for temporary files beside your library. "
                        + _move_space(plan.old, plan.new, back=plan.back)
                    ) from None
                raise
            check_stage()
            saved = service.create_backup(stage / _DATABASE, progress=progress, cancelled=cancelled)
            db.rollback()
        if saved.schema_revision != plan.revision:
            raise MoveError("Your library changed during backup. Nothing was moved.")
        manifest: dict[str, str] = {}
        done = 0
        for item in files:
            _cancel(cancelled)
            if _directory(stage) != folder_id:
                raise MoveError("The backup folder changed. Nothing was moved.")
            source = plan.source / item.relative
            if source.resolve(strict=True) != source or source.stat().st_nlink != 1:
                raise MoveError("A library file changed location. Nothing was moved.")
            manifest[item.relative.as_posix()] = _copy_file(plan.source, stage, item, cancelled)
            if item.relative == Path(STORE_NAME) and not verified_plays_copy(stage / item.relative):
                raise MoveError("BeatNeat couldn't verify the Plex plays in the backup.")
            done += item.size
            if progress:
                progress("Copying covers and saved work", done, other_bytes)
        _cancel(cancelled)
        _verify_cover_references(stage, manifest)
        if (
            _files(plan) != files
            or _directory(stage) != folder_id
            or _target(plan, parent) != parent
        ):
            raise MoveError("Files changed during backup. Nothing was moved.")
        with saved.path.open("r+b") as handle:
            os.fsync(handle.fileno())
        sync_directory(stage)
        now = datetime.now(UTC)
        stamp = now.strftime("%Y%m%dT%H%M%S%fZ")
        check_stage()
        publish_directory(stage, parent / f"BeatNeat-{stamp}-{nonce}")
        sync_directory(parent)
        incomplete_move_backup.forget(note)
        receipt = json.dumps({"id": plan.identifier, "completed": now.isoformat()}).encode()
        with library_note_space(plan.source, len(receipt)):
            _write(plan.source / f".beatneat-complete-{stamp}.json", receipt)
    except sqlite_library.error_types(
        CutoverBlocked, DatabaseMaintenanceError, OSError, MoveError
    ) as exc:
        _cancel(cancelled)
        if backup_bytes is not None and _drive_full(exc):
            # Keep the backup drive's figures when leaving the library move guard.
            raise _backup_space(parent, backup_bytes) from None
        if isinstance(exc, MoveError):
            raise
        raise MoveError(
            "BeatNeat couldn't finish the backup. Nothing was moved. "
            "Check the drive and try again. Leave any incomplete copy separate."
        ) from exc
