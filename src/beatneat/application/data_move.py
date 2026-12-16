"""Preview and perform the desktop's two-way, offline data folder rename.

These calls run before a starter binds a library. No server operation, saved
preference or interrupted run can perform a move. The folder itself decides
which name is active. A return moves the very same folder, including later work.
"""

from __future__ import annotations

import ctypes
import errno
import json
import os
import shutil
import sqlite3
import stat
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from sqlite3 import SQLITE_BUSY, SQLITE_LOCKED
from uuid import uuid4

from beatneat import data_folders as folders
from beatneat.application.data_cutover import _schema_head
from beatneat.application.data_cutover_state import sync_directory
from beatneat.application.duplicate_recycle import is_network_path
from beatneat.application.folder_startup import SERVER_STOP_STEPS
from beatneat.application.upgrade_reservation import API_SERVER_KIND, MCP_SERVER_KIND
from beatneat.db import sqlite_library
from beatneat.db.engine import register_sqlite_validation_functions
from beatneat.db.sqlite_uri import sqlite_file_uri
from beatneat.db.writer_lease import LeaseHolder, live_holder_record
from beatneat.file_locations import DataFolderStartupError as MoveError
from beatneat.file_locations import _verify_open
from beatneat.installation_guard import check_installation_admission
from beatneat.installer.mood_models import publish_directory

_DATABASE = "inventory.sqlite3"
_IDENTITY = ".beatneat-library.json"
_PENDING = (
    "pending-database-restore.json",
    "pending-database-compaction.json",
    "server-restart-pending.json",
)
_UNSAFE = "This drive can't rename the folder safely, so BeatNeat leaves it where it is."
_CHANGED = "The library or one of its folders changed. Open BeatNeat again to check both places."
_BUSY = "Another program has this library open. Close it, then start BeatNeat again."

type Progress = Callable[[str, int, int | None], None]
type Cancelled = Callable[[], bool]
type FileStamp = tuple[int, int, int, int]


class TemporaryMoveError(MoveError):
    """A retryable refusal. Ask again only if the user requests it."""


class DeferMove(MoveError):
    """Something else needs this start. Keep the question for a later desktop."""


@dataclass(frozen=True, slots=True)
class MovePlan:
    old: Path
    new: Path
    back: bool
    songs: int
    identifier: str
    revision: str
    database: FileStamp
    source_id: tuple[int, int]
    parent_ids: tuple[tuple[int, int], tuple[int, int]]
    marker: FileStamp | None
    protection: FileStamp | None
    last_backup: str

    @property
    def source(self) -> Path:
        return self.new if self.back else self.old

    @property
    def destination(self) -> Path:
        return self.old if self.back else self.new

    @property
    def summary(self) -> str:
        from beatneat.application.data_move_start import summary

        return summary(self.source, self.destination, back=self.back)


def _busy(holder: LeaseHolder | None) -> TemporaryMoveError:
    if holder is None:
        return TemporaryMoveError(_BUSY)
    if holder.kind == API_SERVER_KIND:
        return TemporaryMoveError(
            "The automation server has the library open. Choose “Try again at the next start” "
            "to open the desktop now. Then stop the server before you reopen BeatNeat.\n\n"
            f"{SERVER_STOP_STEPS}"
        )
    if holder.kind == MCP_SERVER_KIND:
        return TemporaryMoveError(
            "An AI app has the library open. Close that app and start BeatNeat again."
        )
    if holder.kind == "desktop app":
        return TemporaryMoveError("Close the other BeatNeat window, then open BeatNeat again.")
    return TemporaryMoveError(_BUSY)


def _drive_full(error: BaseException) -> bool:
    """Follow the explicit causes from folder probes, staging and SQLite backup."""
    cause: BaseException | None = error
    seen: set[int] = set()
    while cause is not None and id(cause) not in seen:
        seen.add(id(cause))
        if isinstance(cause, OSError) and (
            cause.errno in {errno.ENOSPC, getattr(errno, "EDQUOT", -1)}
            or getattr(cause, "winerror", None) in {39, 112}
        ):
            return True
        if isinstance(cause, sqlite_library.error_types()):
            code = getattr(cause, "sqlite_errorcode", None)
            if isinstance(code, int) and code & 0xFF == sqlite3.SQLITE_FULL:
                return True
            if code is None and str(cause).casefold() == "database or disk is full":
                return True
        cause = cause.__cause__
    return False


def _space_status(folder: Path, free: int | None = None) -> str:
    """After a failed write the free space can differ from the earlier estimate."""
    try:
        if free is None:
            free = shutil.disk_usage(folder).free
        reading = f"{free:,} bytes available now."
    except OSError:
        reading = "BeatNeat couldn't check how much space is available."
    return f"Too little space on the drive for {folder}. {reading}"


def _move_space(old: Path, new: Path, *, back: bool) -> str:
    # Each arrival holds two 32-byte IDs. Other notes may already exist on a retry.
    # A rename has no second database, and directory allocation depends on the drive.
    size = 64 + (32 if back else len(_marker(old, "0" * 32)) + len(folders.move_notice(new)))
    action = "Move back" if back else "The move"
    return (
        f"{_space_status((new if back else old).parent)} "
        f"{action} needs up to {size:,} bytes for its notes, plus room for the file system "
        "to rename the folder. Free some space on that drive."
    )


def _present(path: Path) -> bool:
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    return True


def _directory(path: Path) -> tuple[int, int]:
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or path.is_junction():
        raise MoveError(_UNSAFE)
    return info.st_dev, info.st_ino


def _stamp(path: Path) -> FileStamp:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise MoveError(_UNSAFE)
    folders.verify_file_location(path)
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _locations(old: Path, new: Path) -> None:
    root = folders.choice_file(old, new).parent
    if old.name != new.name or old.parent == root or new.parent == root:
        raise MoveError(_UNSAFE)
    if (
        sys.platform not in {"win32", "linux", "darwin"}
        or (sys.platform == "linux" and not hasattr(ctypes.CDLL(None), "renameat2"))
        or (sys.platform == "darwin" and not hasattr(ctypes.CDLL(None), "renamex_np"))
    ):
        raise MoveError(_UNSAFE)
    for name in (old, new):
        if is_network_path(name) or is_network_path(name.parent.resolve()):
            raise MoveError(_UNSAFE)
        for parent in name.parents:
            if parent == root:
                break
            if _present(parent):
                _directory(parent)


@contextmanager
def _guard(old: Path, new: Path) -> Iterator[None]:
    try:
        _locations(old, new)
        check_installation_admission()
        with ExitStack() as stack:
            try:
                stack.enter_context(folders._library_lock(old, new, exclusive=True))
            except MoveError as exc:
                cause = exc.__cause__
                if (
                    not isinstance(cause, BlockingIOError)
                    and getattr(cause, "winerror", None) != 33
                ):
                    raise
                for root in (old, new):
                    if root.is_dir() and not root.is_symlink() and not root.is_junction():
                        database = root / _DATABASE
                        if _present(database):
                            _stamp(database)
                            if holder := live_holder_record(database):
                                raise _busy(holder) from exc
                raise _busy(None) from exc
            yield
    except (MoveError, OSError, ValueError) as exc:
        if _drive_full(exc):
            raise TemporaryMoveError(_move_space(old, new, back=new.is_dir())) from exc
        if isinstance(exc, MoveError):
            raise
        raise MoveError(_UNSAFE) from exc


def _facts(root: Path) -> tuple[str, str, int, FileStamp]:
    """Only a clean, current, idle library can move. Never unlink a SQLite file."""
    database = root / _DATABASE
    before = _stamp(database)
    sidecars = [root / (_DATABASE + suffix) for suffix in ("-wal", "-shm", "-journal")]
    if any(_present(path) for path in sidecars):
        raise TemporaryMoveError(
            "The library did not close cleanly. Open it, close every BeatNeat program "
            "normally, then try again."
        )
    head = _schema_head()
    try:
        uri = sqlite_file_uri(database, mode="rw")
        with closing(sqlite_library.connect(uri, uri=True, timeout=0.1)) as db:
            # The Review spelling indexes need the same deterministic functions
            # as every normal connection. No migration or user SQL runs here.
            register_sqlite_validation_functions(db)
            db.execute("PRAGMA locking_mode=EXCLUSIVE")
            db.execute("BEGIN EXCLUSIVE")
            db.execute("PRAGMA query_only=ON")
            if db.execute("SELECT version_num FROM alembic_version").fetchall() != [(head,)]:
                raise DeferMove("Finish updating BeatNeat, then open it again before moving.")
            if db.execute(
                "SELECT 1 FROM app_settings WHERE key='ui-first-start-v1' AND value='waiting'"
            ).fetchone():
                raise DeferMove("Finish the first start's guide before moving your library.")
            if db.execute(
                "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='writer_leases'"
            ).fetchone():
                from beatneat.db.writer_lease import (
                    _LEASE_HOLDER_SQL,
                    _live_lease_record,
                    _utc_now,
                )

                if holder := _live_lease_record(
                    db.execute(_LEASE_HOLDER_SQL).fetchone(), now=_utc_now()
                ):
                    raise _busy(holder)
            row = db.execute(
                "SELECT value FROM app_settings WHERE key='database-identity-v1'"
            ).fetchone()
            document = (
                json.loads(row[0])
                if row and isinstance(row[0], str) and len(row[0]) < 1024
                else None
            )
            identifier = (
                document.get("id")
                if isinstance(document, dict)
                and type(document.get("version")) is int
                and document["version"] == 1
                else None
            )
            if (
                not isinstance(identifier, str)
                or len(identifier) != 32
                or any(c not in "0123456789abcdef" for c in identifier)
            ):
                raise MoveError("BeatNeat could not recognize this library. Leave it where it is.")
            songs = int(db.execute("SELECT count(*) FROM inventory_records").fetchone()[0])
            db.rollback()
    except sqlite_library.error_types() as exc:
        code = getattr(exc, "sqlite_errorcode", None)
        if isinstance(code, int) and code & 0xFF in (SQLITE_BUSY, SQLITE_LOCKED):
            raise _busy(None) from exc
        raise MoveError(
            "BeatNeat could not open your library alone. Close other programs and try again."
        ) from exc
    if before != _stamp(database) or any(_present(path) for path in sidecars):
        raise MoveError(_CHANGED)
    return identifier, head, songs, before


def _marker(folder: Path, identifier: str) -> bytes:
    return json.dumps(
        {"schema": 1, "former_family": "legacy", "version": folder.name, "id": identifier},
        sort_keys=True,
    ).encode()


def _plan(old: Path, new: Path) -> MovePlan:
    from beatneat.application.data_move_backup import latest

    _locations(old, new)
    if _present(folders.choice_file(old, new)):
        raise MoveError("There is a saved choice between two libraries. Keep the folders separate.")
    back = _present(new)
    source = new if back else old
    source_id = _directory(source)
    protection = None
    if back:
        protection = _stamp(old)
        if not folders.exact_notice(old, new):
            raise MoveError("The file protecting the old folder changed. Leave it in place.")
    if any(_present(source / name) for name in _PENDING):
        raise TemporaryMoveError(
            "Finish the pending work first, close BeatNeat, then open it again."
        )
    folders.ensure_folder_location(new.parent)
    parents = _directory(old.parent), _directory(new.parent)
    if parents[0][0] != parents[1][0] or source_id[0] != parents[0][0] or parents[0] == parents[1]:
        raise MoveError(_UNSAFE)
    folders.ensure_folder_location(source)
    identifier, revision, songs, stamp = _facts(source)
    identity = source / _IDENTITY
    marker = None
    if back or _present(identity):
        marker = _stamp(identity)
        if marker[2] > 4096 or identity.read_bytes() != _marker(source, identifier):
            raise MoveError(
                "BeatNeat could not match this folder to your library. Leave it where it is."
            )
    return MovePlan(
        old,
        new,
        back,
        songs,
        identifier,
        revision,
        stamp,
        source_id,
        parents,
        marker,
        protection,
        latest(source, identifier),
    )


def preview(old: Path, new: Path) -> MovePlan:
    """For a requested move only. No library query runs on an ordinary launch."""
    with _guard(old, new):
        return _plan(old, new)


def _write(path: Path, payload: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as stream:
        _verify_open(fd, path)
        stream.write(payload)
        stream.flush()
        os.fsync(fd)
    sync_directory(path.parent)


def _publish_proof(path: Path, payload: bytes) -> None:
    """An interrupted first write must not leave a partial identity at the final name."""
    if not _present(path):
        folders._publish_choice(path, payload)
        sync_directory(path.parent)
    if _stamp(path)[2] != len(payload) or path.read_bytes() != payload:
        raise MoveError(_CHANGED)


def _exchange_available() -> bool:
    return sys.platform == "linux" and hasattr(ctypes.CDLL(None), "renameat2")


def _exchange(old: Path, new: Path) -> None:
    """Swap the two exact entries with a single Linux renameat2 operation."""
    rename = ctypes.CDLL(None, use_errno=True).renameat2
    if rename(-100, os.fsencode(old), -100, os.fsencode(new), 2):
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))


def _remove_owned(path: Path, new: Path, stamp: FileStamp) -> None:
    if _stamp(path) != stamp or not folders.exact_notice(path, new):
        raise MoveError(_CHANGED)
    path.unlink()


def _check_source(plan: MovePlan) -> None:
    """Recheck after a retry or an optional backup, before touching either name."""
    old, new = plan.old, plan.new
    _locations(old, new)
    check_installation_admission()
    if (
        (_directory(old.parent), _directory(new.parent)) != plan.parent_ids
        or _directory(plan.source) != plan.source_id
        or _stamp(plan.source / _DATABASE) != plan.database
        or _present(folders.choice_file(old, new))
        or any(_present(plan.source / name) for name in _PENDING)
        or any(_present(plan.source / (_DATABASE + ext)) for ext in ("-wal", "-shm", "-journal"))
        or (plan.back and (_stamp(old) != plan.protection or not folders.exact_notice(old, new)))
        or (not plan.back and _present(new))
    ):
        raise MoveError(_CHANGED)
    identity = plan.source / _IDENTITY
    if _stamp(identity)[2] > 4096 or identity.read_bytes() != _marker(plan.source, plan.identifier):
        raise MoveError(_CHANGED)


def _cancel(cancelled: Cancelled | None) -> None:
    if cancelled and cancelled():
        raise MoveError("Move cancelled. The library stayed where it was.")


def _switch(plan: MovePlan, progress: Progress | None, cancelled: Cancelled | None) -> None:
    old, new = plan.old, plan.new
    prepared = old.with_name(f".beatneat-move-{uuid4().hex}")
    stamp = plan.protection
    if stamp is None:
        _write(prepared, folders.move_notice(new))
        stamp = _stamp(prepared)
    deadline = time.monotonic() + 60
    exchange = _exchange_available()
    while True:
        _cancel(cancelled)
        _check_source(plan)
        if not plan.back and (_stamp(prepared) != stamp or not folders.exact_notice(prepared, new)):
            raise MoveError(_CHANGED)
        if exchange:
            if not plan.back:
                publish_directory(prepared, new)
            try:
                _exchange(old, new)
            except OSError as exc:
                if not plan.back:
                    publish_directory(new, prepared)
                if exc.errno not in {errno.EINVAL, errno.ENOSYS, errno.ENOTSUP}:
                    raise
                # This filesystem has no exchange. The normal path still requires
                # an atomic no-replace primitive for *each* name.
                exchange = False
                continue
            if plan.back:
                _remove_owned(new, new, stamp)
            break
        try:
            if plan.back:
                publish_directory(old, prepared)
                try:
                    publish_directory(new, old)
                except OSError:
                    publish_directory(prepared, old)
                    raise
                _remove_owned(prepared, new, stamp)
            else:
                publish_directory(old, new)
                publish_directory(prepared, old)
            break
        except PermissionError as exc:
            if _present(new) != plan.back:
                raise MoveError(
                    "The library changed location. Reopen BeatNeat to check both folders."
                ) from exc
            if sys.platform != "win32" or time.monotonic() >= deadline:
                raise _busy(None) from exc
            if progress is not None:
                progress("Windows is still reading the folder", 0, None)
            time.sleep(0.1)
    sync_directory(old.parent)
    sync_directory(new.parent)


def execute(
    plan: MovePlan,
    *,
    backup_parent: Path | None = None,
    cancelled: Cancelled | None = None,
    progress: Progress | None = None,
) -> None:
    """A single reviewed switch. Never copy as a fallback or downgrade a database."""
    from beatneat.application.data_move_start import note_arrival
    from beatneat.application.plays_location import import_legacy_plays
    from beatneat.platform_paths import platform_data_families

    with _guard(plan.old, plan.new):
        _cancel(cancelled)
        if plan != _plan(plan.old, plan.new):
            raise MoveError(_CHANGED)
        # A pending move is offered before startup admits a library. Only the
        # original folder's own cache can belong to it, even after Move back.
        if plan.marker is None:
            legacy, _ = platform_data_families()
            if legacy.data_dir == plan.source:
                import_legacy_plays(legacy, before_move=True)
        if backup_parent is not None:
            from beatneat.application.data_move_backup import create

            create(plan, backup_parent, cancelled=cancelled, progress=progress)
            _cancel(cancelled)
        if plan.marker is None:
            _publish_proof(plan.source / _IDENTITY, _marker(plan.source, plan.identifier))
        if plan.back:
            _publish_proof(plan.source / ".beatneat-moved-back", plan.identifier.encode())
        note_arrival(plan)
        try:
            _switch(plan, progress, cancelled)
            if (
                _directory(plan.destination) != plan.source_id
                or _facts(plan.destination)
                != (plan.identifier, plan.revision, plan.songs, plan.database)
                or (not plan.back and not folders.exact_notice(plan.old, plan.new))
            ):
                raise MoveError(_CHANGED)
        except (MoveError, OSError) as exc:
            # The first rename may already have succeeded. Never claim that the
            # source still holds the library when the drive filled in the gap.
            if plan.destination.is_dir():
                advice = (
                    f"Check your library at {plan.destination}. Leave both places untouched "
                    "and open BeatNeat again to check them."
                )
                if _drive_full(exc):
                    # The rename happened. A retry prompt would offer the opposite move.
                    detail = _move_space(plan.old, plan.new, back=plan.back)
                    raise MoveError(f"{detail} {advice}") from None
                raise MoveError(advice) from exc
            raise
