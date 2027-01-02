"""Verified SQLite backup and restart-bound restore scheduling."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import sys
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from io import BufferedRandom, BufferedReader
from pathlib import Path
from typing import Literal
from uuid import uuid4

from filelock import FileLock, Timeout

from beatneat.application.diagnostics import inspect_application_database
from beatneat.application.filesystem_safety import discard_created_file, discard_partial_copy
from beatneat.application.write_space import drive_full, space_status
from beatneat.data_folders import permission_note
from beatneat.db import sqlite_library
from beatneat.db.engine import register_sqlite_validation_functions, resolved_database_path
from beatneat.db.sqlite_uri import sqlite_file_uri
from beatneat.filesystem.no_replace import move_posix

_PLAN_NAME = "pending-database-restore.json"
_STAGING_DIRECTORY = "database-restore-staging"
_RESTORE_LOCK = "database-restore-plan.lock"
_STAGED_RESTORE_NAME = re.compile(r"restore-[0-9a-f]{32}\.sqlite3")
_BACKUP_RECEIPTS = "database-backup-receipts"
_COPY_BATCH_PAGES = 256
_LIVE_DATABASE_LOCK_SECONDS = 5.0

type BackupProgress = Callable[[Literal["copying", "verifying"], int, int | None], None]


class DatabaseMaintenanceError(RuntimeError):
    """A database copy or restore could not be proven safe."""


class DatabaseBackupCancelled(DatabaseMaintenanceError):
    """The copy was discarded before it was published."""


class DatabaseRestoreCancelled(DatabaseMaintenanceError):
    """The restore copy was discarded before the plan was published."""


@dataclass(frozen=True, slots=True)
class BackupDestination:
    required_bytes: int
    available_bytes: int
    same_volume: bool
    target_exists: bool


@dataclass(frozen=True, slots=True)
class DatabaseBackupReceipt:
    path: Path
    size_bytes: int
    sha256: str
    schema_revision: str


@dataclass(frozen=True, slots=True)
class DatabaseBackupRecord:
    completed_at: datetime
    size_bytes: int
    schema_revision: str


def latest_database_backup(data_dir: Path) -> DatabaseBackupRecord | None:
    """The last published backup recorded here. Receipts hold no backup path."""

    folder = data_dir / _BACKUP_RECEIPTS
    if folder.is_symlink():
        return None
    try:
        newest = max(folder.glob("backup-*.json"), default=None)
        if newest is None or newest.is_symlink():
            return None
        facts = newest.stat()
        if not stat.S_ISREG(facts.st_mode) or facts.st_size > 4096:
            return None
        document = json.loads(newest.read_text(encoding="utf-8"))
        if not isinstance(document, dict) or document.get("schema") != 1:
            return None
        completed = datetime.fromisoformat(document["completed_at"])
        size = document["size_bytes"]
        revision = document["schema_revision"]
        if completed.tzinfo is None or type(size) is not int or size <= 0:
            return None
        if not isinstance(revision, str) or not revision:
            return None
        return DatabaseBackupRecord(completed, size, revision)
    except (OSError, KeyError, TypeError, ValueError):
        return None


def _record_backup(data_dir: Path, receipt: DatabaseBackupReceipt) -> None:
    folder = data_dir / _BACKUP_RECEIPTS
    if folder.is_symlink():
        return
    folder.mkdir(parents=True, exist_ok=True)
    completed = datetime.now(UTC)
    stamp = completed.strftime("%Y%m%dT%H%M%S%fZ")
    _atomic_json_write(
        folder / f"backup-{stamp}-{uuid4().hex}.json",
        {
            "schema": 1,
            "completed_at": completed.isoformat(),
            "size_bytes": receipt.size_bytes,
            "schema_revision": receipt.schema_revision,
        },
    )


@dataclass(frozen=True, slots=True)
class PendingRestore:
    staged_path: Path
    size_bytes: int
    sha256: str
    schema_revision: str


@dataclass(frozen=True, slots=True)
class UnusedRestoreCopy:
    path: Path
    size_bytes: int
    mtime_ns: int
    device: int
    inode: int


@dataclass(frozen=True, slots=True)
class DatabaseRestoreReceipt:
    restored_sha256: str
    schema_revision: str
    rescue_backup: Path | None


class DatabaseMaintenanceService:
    """Copy committed SQLite state and apply restores only before the app opens the DB."""

    def __init__(self, database_path: Path, data_dir: Path) -> None:
        self.database_path = resolved_database_path(database_path)
        self.data_dir = data_dir.resolve()
        self.pending_plan_path = self.data_dir / _PLAN_NAME
        self.staging_dir = self.data_dir / _STAGING_DIRECTORY

    def check_backup_destination(self, destination: Path) -> BackupDestination:
        """Measure a proposed destination without creating directories or copying pages."""

        target = self._backup_target(destination)
        try:
            parent = next((parent for parent in target.parents if parent.is_dir()), None)
            if parent is None:
                raise DatabaseMaintenanceError("The backup destination has no available folder.")
            return BackupDestination(
                required_bytes=self.backup_source_bytes(),
                available_bytes=shutil.disk_usage(parent).free,
                same_volume=self.database_path.stat().st_dev == parent.stat().st_dev,
                target_exists=target.exists(),
            )
        except sqlite_library.error_types(OSError) as exc:
            raise DatabaseMaintenanceError("Could not check the backup destination.") from exc

    def backup_source_bytes(self) -> int:
        """Space needed for one backup including committed pages still in the WAL."""
        with closing(
            sqlite_library.connect(sqlite_file_uri(self.database_path, mode="ro"), uri=True)
        ) as connection:
            pages = int(connection.execute("PRAGMA page_count").fetchone()[0])
            page_size = int(connection.execute("PRAGMA page_size").fetchone()[0])
        return max(pages * page_size, self.database_path.stat().st_size)

    def _backup_target(self, destination: Path) -> Path:
        if not self.database_path.is_file():
            raise DatabaseMaintenanceError("The application database is not initialized.")
        if destination.is_symlink():
            raise DatabaseMaintenanceError("The backup destination is a symbolic link.")
        target = destination.resolve()
        if target == self.database_path:
            raise DatabaseMaintenanceError(
                "The backup destination must differ from the live database."
            )
        return target

    def create_backup(
        self,
        destination: Path,
        *,
        replace: bool = False,
        progress: BackupProgress | None = None,
        cancelled: Callable[[], bool] | None = None,
    ) -> DatabaseBackupReceipt:
        target = self._backup_target(destination)
        if target.exists() and not replace:
            raise DatabaseMaintenanceError("The backup destination already exists.")
        _check_cancelled(cancelled)
        temporary = target.with_name(f".{target.name}.{uuid4().hex}.tmp")
        created = None
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            created = reserve_database_copy(temporary)
            _sqlite_backup(self.database_path, temporary, progress=progress, cancelled=cancelled)
            receipt = _validate_database(temporary, progress=progress, cancelled=cancelled)
            _check_cancelled(cancelled)
            require_created_copy(temporary, created)
            if target.is_symlink():
                raise DatabaseMaintenanceError("The backup destination is a symbolic link.")
            if replace:
                os.replace(temporary, target)
            else:
                publish_new_file(temporary, target)
            published = DatabaseBackupReceipt(
                path=target,
                size_bytes=receipt.size_bytes,
                sha256=receipt.sha256,
                schema_revision=receipt.schema_revision,
            )
            # A receipt is advisory. The published, verified backup stays successful if its
            # local receipt directory cannot be written.
            with suppress(OSError):
                _record_backup(self.data_dir, published)
            return published
        except FileExistsError as exc:
            raise DatabaseMaintenanceError(
                "The backup destination appeared while the backup was written; nothing was "
                "replaced."
            ) from exc
        except sqlite_library.error_types(OSError) as exc:
            if drive_full(exc):
                needed = None
                with suppress(*sqlite_library.error_types(OSError)):
                    needed = self.backup_source_bytes()
                raise DatabaseMaintenanceError(
                    space_status(target.parent, needed, backup=True)
                ) from exc
            raise DatabaseMaintenanceError(
                "Database backup could not be completed safely."
            ) from exc
        finally:
            if created is not None:
                discard_created_file(temporary, created)

    def schedule_restore(
        self,
        source: Path,
        *,
        progress: BackupProgress | None = None,
        cancelled: Callable[[], bool] | None = None,
    ) -> PendingRestore:
        with self._restore_guard():
            return self._schedule_restore(source, progress=progress, cancelled=cancelled)

    def _schedule_restore(
        self,
        source: Path,
        *,
        progress: BackupProgress | None = None,
        cancelled: Callable[[], bool] | None = None,
    ) -> PendingRestore:
        if source.is_symlink():
            raise DatabaseMaintenanceError("The restore source is a symbolic link.")
        source_path = source.resolve(strict=True)
        if source_path == self.database_path:
            raise DatabaseMaintenanceError("Select a backup rather than the live database.")
        _require_regular_file(source_path)
        staged_path = self.staging_dir / f"restore-{uuid4().hex}.sqlite3"
        try:
            _check_cancelled(cancelled)
            self._check_restore_space(source_path.stat().st_size)
            validated = _validate_database(source_path, progress=progress, cancelled=cancelled)
            self._check_restore_space(validated.size_bytes)
            self.staging_dir.mkdir(parents=True, exist_ok=True)
            _copy_verified(
                source_path, staged_path, validated.sha256, progress=progress, cancelled=cancelled
            )
            previous = None
            with suppress(DatabaseMaintenanceError):
                previous = self.pending_restore()
            try:
                _check_cancelled(cancelled)
                pending = PendingRestore(
                    staged_path, validated.size_bytes, validated.sha256, validated.schema_revision
                )
                _atomic_json_write(
                    self.pending_plan_path,
                    {
                        "schema_version": 1,
                        "staged_name": staged_path.name,
                        "size_bytes": pending.size_bytes,
                        "sha256": pending.sha256,
                        "database_schema_revision": pending.schema_revision,
                        "scheduled_at": datetime.now(UTC).isoformat(),
                    },
                )
            except BaseException:
                staged_path.unlink(missing_ok=True)
                raise
        except DatabaseBackupCancelled as exc:
            raise DatabaseRestoreCancelled(
                "Database restore cancelled. The partial copy was removed."
            ) from exc
        if previous is not None and previous.staged_path != pending.staged_path:
            self._discard_superseded_stage(previous)
        return pending

    def _discard_superseded_stage(self, previous: PendingRestore) -> None:
        # A failed cleanup leaves the old copy available for confirmed recycling in Settings.
        with suppress(OSError):
            if self.staging_dir.resolve() != self.staging_dir:
                return
            copy = self._unused_copy(previous.staged_path)
            if (
                copy is not None
                and copy.size_bytes == previous.size_bytes
                and _sha256(copy.path, size=copy.size_bytes) == previous.sha256
                and self._unused_copy(copy.path) == copy
            ):
                copy.path.unlink()

    @contextmanager
    def _restore_guard(self) -> Iterator[None]:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        lock_path = self.data_dir / _RESTORE_LOCK
        with suppress(FileNotFoundError):
            facts = lock_path.lstat()
            if not stat.S_ISREG(facts.st_mode) or facts.st_nlink != 1:
                raise DatabaseMaintenanceError("The database restore lock is redirected.")
        try:
            with FileLock(lock_path, timeout=2):
                yield
        except Timeout as error:
            raise DatabaseMaintenanceError(
                "Wait for the other database restore action to finish."
            ) from error

    def _unused_copy(self, path: Path) -> UnusedRestoreCopy | None:
        if path.parent != self.staging_dir or not _STAGED_RESTORE_NAME.fullmatch(path.name):
            return None
        facts = path.lstat()
        if (
            not stat.S_ISREG(facts.st_mode)
            or getattr(facts, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or facts.st_nlink != 1
        ):
            return None
        return UnusedRestoreCopy(path, facts.st_size, facts.st_mtime_ns, facts.st_dev, facts.st_ino)

    def unused_restore_copies(self) -> tuple[UnusedRestoreCopy, ...]:
        """Identify application staging files that no current restore plan names."""
        if not self.staging_dir.exists():
            return ()
        with self._restore_guard():
            if self.staging_dir.resolve() != self.staging_dir:
                raise DatabaseMaintenanceError("The database restore staging folder is redirected.")
            active = self.pending_restore()
            copies: list[UnusedRestoreCopy] = []
            for path in sorted(self.staging_dir.glob("restore-*.sqlite3")):
                if active is not None and path == active.staged_path:
                    continue
                with suppress(FileNotFoundError):
                    if copy := self._unused_copy(path):
                        copies.append(copy)
            return tuple(copies)

    def recycle_unused_restore_copies(
        self, copies: tuple[UnusedRestoreCopy, ...], recycle: Callable[[Path], None]
    ) -> int:
        """Recycle only the confirmed, unchanged staging files, never a pending restore."""
        recycled = 0
        with self._restore_guard():
            if self.staging_dir.resolve() != self.staging_dir:
                raise DatabaseMaintenanceError("The database restore staging folder is redirected.")
            active = self.pending_restore()
            for copy in copies:
                if active is not None and copy.path == active.staged_path:
                    continue
                with suppress(FileNotFoundError):
                    if self._unused_copy(copy.path) == copy:
                        recycle(copy.path)
                        recycled += 1
        return recycled

    def _check_restore_space(self, staged_bytes: int) -> None:
        if self.staging_dir.resolve() != self.staging_dir:
            raise DatabaseMaintenanceError("The database restore staging folder is redirected.")
        try:
            folder = next(path for path in (self.data_dir, *self.data_dir.parents) if path.is_dir())
            rescue_bytes = self.backup_source_bytes() if self.database_path.exists() else 0
            required = staged_bytes + rescue_bytes
            free = shutil.disk_usage(folder).free
            if self.staging_dir.is_dir() and self.staging_dir.stat().st_dev != folder.stat().st_dev:
                if shutil.disk_usage(self.staging_dir).free < staged_bytes:
                    raise DatabaseMaintenanceError("The restore staging disk lacks space.")
                required = rescue_bytes
        except sqlite_library.error_types(OSError, StopIteration) as exc:
            raise DatabaseMaintenanceError("Could not check disk space for the restore.") from exc
        if free < required:
            location = " The data folder is on C:." if folder.drive.upper() == "C:" else ""
            raise DatabaseMaintenanceError(
                "The application data disk needs space for the staged restore and the rescue "
                f"backup made at the next launch. It needs {required:,} bytes free and has "
                f"{free:,} bytes free.{location}"
            )

    def cancel_pending_restore(self) -> bool:
        with self._restore_guard():
            return self._cancel_pending_restore()

    def _cancel_pending_restore(self) -> bool:
        pending = self.pending_restore()
        if pending is None:
            return False
        pending.staged_path.unlink(missing_ok=True)
        self.pending_plan_path.unlink(missing_ok=True)
        return True

    def pending_restore(self) -> PendingRestore | None:
        if not self.pending_plan_path.exists():
            return None
        if self.pending_plan_path.is_symlink():
            raise DatabaseMaintenanceError("The pending restore plan is a symbolic link.")
        try:
            document = json.loads(self.pending_plan_path.read_text(encoding="utf-8"))
            staged_name = document["staged_name"]
            size_bytes = document["size_bytes"]
            digest = document["sha256"]
            revision = document["database_schema_revision"]
        except (KeyError, OSError, TypeError, ValueError) as exc:
            raise DatabaseMaintenanceError("The pending restore plan is invalid.") from exc
        if (
            document.get("schema_version") != 1
            or not isinstance(staged_name, str)
            or Path(staged_name).name != staged_name
            or not isinstance(size_bytes, int)
            or isinstance(size_bytes, bool)
            or size_bytes < 1
            or not isinstance(digest, str)
            or len(digest) != 64
            or not isinstance(revision, str)
        ):
            raise DatabaseMaintenanceError("The pending restore plan is invalid.")
        raw_staged = self.staging_dir / staged_name
        if raw_staged.is_symlink() or self.staging_dir.resolve() != self.staging_dir:
            raise DatabaseMaintenanceError("The pending restore path is redirected.")
        staged = raw_staged.resolve()
        if staged.parent != self.staging_dir.resolve():
            raise DatabaseMaintenanceError("The pending restore escaped its staging directory.")
        return PendingRestore(staged, size_bytes, digest, revision)

    def apply_pending_restore(self) -> DatabaseRestoreReceipt | None:
        if not self.pending_plan_path.exists():
            return None
        with self._restore_guard():
            return self._apply_pending_restore()

    def _apply_pending_restore(self) -> DatabaseRestoreReceipt | None:
        pending = self.pending_restore()
        if pending is None:
            return None
        if not pending.staged_path.exists() and self._already_in_place(pending):
            # The process stopped between the replacement and this line the last time.
            rescue_made = self._rescue_copy_of_this_plan()
            self.pending_plan_path.unlink(missing_ok=True)
            return DatabaseRestoreReceipt(
                restored_sha256=pending.sha256,
                schema_revision=pending.schema_revision,
                rescue_backup=rescue_made,
            )
        _require_regular_file(pending.staged_path)
        validated = _validate_database(pending.staged_path)
        if (
            validated.size_bytes != pending.size_bytes
            or validated.sha256 != pending.sha256
            or validated.schema_revision != pending.schema_revision
        ):
            raise DatabaseMaintenanceError("The staged restore changed after it was approved.")
        self.data_dir.mkdir(parents=True, exist_ok=True)
        rescue: Path | None = None
        if self.database_path.exists():
            rescue = self.data_dir / (
                "inventory-before-restore-"
                + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
                + ".sqlite3"
            )
            # Merged first: a program that has the database open refuses the restore within
            # seconds, before the rescue copy of a large database is made. Merged and compared
            # again afterwards: making that copy takes minutes, and what another program commits
            # meanwhile is in neither the copy nor the restored database.
            _merge_write_ahead_log(self.database_path)
            merged = _file_state(self.database_path)
            rescue_receipt = self.create_backup(rescue)
            if rescue_receipt.size_bytes < 1:
                raise DatabaseMaintenanceError("The pre-restore rescue backup is invalid.")
            _merge_write_ahead_log(self.database_path)
            if _file_state(self.database_path) != merged:
                raise DatabaseMaintenanceError(
                    "Another program changed the current database while its rescue copy was made. "
                    "The restore is tried again at the next start."
                )
        else:
            for sidecar in _sidecars(self.database_path):  # of no database: kept, out of the way
                if sidecar.exists():
                    sidecar.replace(
                        sidecar.with_name(sidecar.name.replace(self.database_path.name, "database"))
                    )
        try:
            permission_note(self.database_path).unlink(missing_ok=True)
        except OSError as exc:
            raise DatabaseMaintenanceError(
                "BeatNeat could not remove its note about permissions beside the database. The "
                "restore is tried again at the next start."
            ) from exc
        os.replace(pending.staged_path, self.database_path)
        self.pending_plan_path.unlink(missing_ok=True)
        return DatabaseRestoreReceipt(
            restored_sha256=validated.sha256,
            schema_revision=validated.schema_revision,
            rescue_backup=rescue,
        )

    def _rescue_copy_of_this_plan(self) -> Path | None:
        """The newest rescue copy made since this restore was scheduled; an older one belongs to
        an earlier restore (this one had no database to keep)."""

        scheduled = self.pending_plan_path.stat().st_mtime_ns
        rescues = sorted(self.data_dir.glob("inventory-before-restore-*.sqlite3"))
        made = [path for path in rescues if path.stat().st_mtime_ns >= scheduled]
        return made[-1] if made else None

    def _already_in_place(self, pending: PendingRestore) -> bool:
        database = self.database_path
        return (
            database.is_file()
            and not database.is_symlink()
            and database.stat().st_size == pending.size_bytes
            and _sha256(database, size=pending.size_bytes) == pending.sha256
        )


def _sidecars(path: Path) -> tuple[Path, Path]:
    return path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm")


def _file_state(path: Path) -> tuple[int, int, int]:
    status = path.stat()
    return status.st_ino, status.st_size, status.st_mtime_ns


def _merge_write_ahead_log(database: Path) -> None:
    """Bring every committed change into the database file itself, so that it stands alone.

    A hard stop can leave the newest commits only in the ``-wal``. Until 0.8.65 a restore renamed
    that file away before it replaced the database: when the replacement was then refused (another
    program had the file open), or the process stopped in between, the database that was "kept"
    had lost them. With the changes merged there is nothing beside the file to lose or to leave
    for the restored one, whatever fails next. The exclusive lock also proves that no other
    process has the database open.
    """

    wal, shm = _sidecars(database)
    try:
        with closing(
            sqlite_library.connect(database, timeout=_LIVE_DATABASE_LOCK_SECONDS)
        ) as connection:
            register_sqlite_validation_functions(connection)
            connection.execute("PRAGMA locking_mode=EXCLUSIVE")
            connection.execute("BEGIN EXCLUSIVE")
            connection.execute("COMMIT")
            merged = connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        if merged is None or int(merged[0]) != 0 or (wal.exists() and wal.stat().st_size):
            raise DatabaseMaintenanceError(
                "The newest changes could not be merged into the current database."
            )
        wal.unlink(missing_ok=True)
        shm.unlink(missing_ok=True)
    except sqlite_library.error_types(OSError) as exc:
        code = getattr(exc, "sqlite_errorcode", None)
        if (
            isinstance(exc, sqlite_library.database_error_types())
            and isinstance(code, int)
            and code & 0xFF in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB)
        ):
            raise DatabaseMaintenanceError(
                "The current database is damaged, so no rescue copy of it can be made."
            ) from exc
        raise DatabaseMaintenanceError(
            "Another program has the current database open, or it cannot be written."
        ) from exc


def reserve_database_copy(path: Path) -> os.stat_result:
    """Record the exclusive creation of an empty SQLite backup or VACUUM INTO target."""
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        return os.fstat(descriptor)
    finally:
        os.close(descriptor)


def require_created_copy(path: Path, created: os.stat_result) -> None:
    """A failed publication method gives no authority over a successor at the same name."""
    if (
        not stat.S_ISREG(created.st_mode)
        or not created.st_ino
        or not os.path.samestat(created, path.lstat())
    ):
        raise OSError(errno.EIO, "The staged copy changed", path)


def publish_new_file(temporary: Path, target: Path) -> None:
    """Give a finished ``temporary`` file the name ``target`` without replacing anything (0.7.83).

    A hard link publishes it atomically and fails when the name is taken. A filesystem without
    hard links (an SMB share, FAT) refused that before 0.7.83, so a database copy written to a
    network folder was validated and then deleted. Try a native no-replace rename there. On a
    mount without either operation, write and verify through one exclusively created handle.
    ``temporary`` is gone afterwards unless an error is raised.

    0.8.67: the copies of an Undo and of a put-back use it too, outside Windows.
    """

    staged = temporary.lstat()
    require_created_copy(temporary, staged)
    try:
        os.link(temporary, target)
        linked = True
    except FileExistsError:
        raise
    except OSError:
        linked = False
    if linked:
        discard_created_file(temporary, staged)
    else:
        # Outside the handler: when this fails too, its own reason is the one a person reads.
        _publish_without_hard_link(temporary, target, staged)


def _publish_without_hard_link(temporary: Path, target: Path, staged: os.stat_result) -> None:
    require_created_copy(temporary, staged)
    if os.name == "nt":
        # os.rename on Windows refuses an existing target: atomic and never replacing.
        os.rename(temporary, target)
        return
    try:
        move_posix(temporary, target, sys.platform)
        return
    except OSError as error:
        if error.errno not in {
            errno.ENOSYS,
            errno.ENOTSUP,
            errno.EOPNOTSUPP,
            errno.EINVAL,
            errno.EXDEV,
            errno.EPERM,
            errno.EACCES,
        }:
            raise
    _copy_exclusively(temporary, target, staged)


def _copy_exclusively(temporary: Path, target: Path, staged: os.stat_result) -> None:
    """Never close a claim and then replace the name. The claim itself receives the bytes."""
    require_created_copy(temporary, staged)
    read_flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(temporary, read_flags), "rb") as source:
        before = os.fstat(source.fileno())
        if (
            not os.path.samestat(before, staged)
            or not os.path.samestat(before, temporary.lstat())
            or before.st_size != staged.st_size
            or before.st_mtime_ns != staged.st_mtime_ns
        ):
            raise OSError(errno.EIO, "The staged copy changed", temporary)
        flags = os.O_RDWR | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
        descriptor = os.open(target, flags, 0o600)
        with os.fdopen(descriptor, "w+b") as output:
            try:
                created = os.fstat(descriptor)
                if not created.st_ino or not os.path.samestat(created, target.lstat()):
                    raise OSError(errno.EIO, "The new copy could not be identified", target)
                write_verified_copy_bytes(source, output, before, target)
                if not os.path.samestat(before, temporary.lstat()) or not os.path.samestat(
                    created, target.lstat()
                ):
                    raise OSError(errno.EIO, "The new copy failed verification", target)
            except OSError as error:
                removed = False
                with suppress(OSError):
                    removed = discard_partial_copy(target, output)
                if not removed:
                    raise OSError(
                        error.errno,
                        f'{error.strerror or error}. Check the file left at "{target}".',
                        target,
                    ) from error
                raise
    discard_created_file(temporary, before)


def write_verified_copy_bytes(
    source: BufferedReader, output: BufferedRandom, before: os.stat_result, target: Path
) -> os.stat_result:
    """Flush and check both streams. Return the output stamp for checking its directory entry."""
    descriptor = output.fileno()
    shutil.copyfileobj(source, output, length=1024 * 1024)
    output.flush()
    if os.utime in os.supports_fd:
        os.utime(descriptor, ns=(before.st_atime_ns, before.st_mtime_ns))
    os.fsync(descriptor)
    copied = os.fstat(descriptor)
    source.seek(0)
    output.seek(0)
    expected = hashlib.file_digest(source, "sha256").digest()
    found = hashlib.file_digest(output, "sha256").digest()
    after = os.fstat(source.fileno())
    if (
        expected != found
        or before.st_size != copied.st_size
        or before.st_size != os.fstat(descriptor).st_size
        or before.st_size != after.st_size
        or before.st_mtime_ns != after.st_mtime_ns
    ):
        raise OSError(errno.EIO, "The new copy failed verification", target)
    return copied


def _check_cancelled(cancelled: Callable[[], bool] | None) -> None:
    if cancelled is not None and cancelled():
        raise DatabaseBackupCancelled("Database backup cancelled. The partial copy was removed.")


def _sqlite_backup(
    source: Path,
    destination: Path,
    *,
    progress: BackupProgress | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> None:
    source_uri = sqlite_file_uri(source, mode="ro")
    with (
        closing(sqlite_library.connect(source_uri, uri=True)) as source_connection,
        closing(sqlite_library.connect(destination)) as target,
    ):
        register_sqlite_validation_functions(source_connection)
        register_sqlite_validation_functions(target)
        if progress is None and cancelled is None:
            source_connection.backup(target)
        else:

            def copied(_status: int, remaining: int, total: int) -> None:
                _check_cancelled(cancelled)
                if progress is not None and total:
                    progress("copying", (total - remaining) * page_size, total * page_size)
                _check_cancelled(cancelled)

            # Keep one snapshot across all steps. With no read transaction SQLite can restart
            # the copy on every commit by the writer. Release it before checking the copy so
            # checkpoints can reclaim the WAL as soon as the source is no longer needed.
            source_connection.execute("BEGIN")
            try:
                source_connection.execute("SELECT count(*) FROM sqlite_schema").fetchone()
                page_size = int(source_connection.execute("PRAGMA page_size").fetchone()[0])
                pages = int(source_connection.execute("PRAGMA page_count").fetchone()[0])
                if progress is not None:
                    progress("copying", 0, pages * page_size)
                _check_cancelled(cancelled)
                source_connection.backup(target, pages=_COPY_BATCH_PAGES, progress=copied)
            finally:
                source_connection.rollback()
            if progress is not None:
                progress("verifying", 0, None)
            if cancelled is not None:
                target.set_progress_handler(lambda: int(cancelled()), 10_000)
        try:
            result = target.execute("PRAGMA integrity_check").fetchone()
        except sqlite_library.database_error_types():
            _check_cancelled(cancelled)
            raise
        if result != ("ok",):
            raise DatabaseMaintenanceError("SQLite rejected the backup integrity check.")


def _validate_database(
    path: Path,
    *,
    progress: BackupProgress | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> DatabaseBackupReceipt:
    _check_cancelled(cancelled)
    if progress is not None:
        progress("verifying", 0, None)
    diagnostics = inspect_application_database(path, cancelled=cancelled)
    _check_cancelled(cancelled)
    if diagnostics.status != "ok" or diagnostics.schema_revision is None:
        raise DatabaseMaintenanceError(
            "The selected database failed integrity or schema validation."
        )
    size = path.stat().st_size
    return DatabaseBackupReceipt(
        path=path,
        size_bytes=size,
        sha256=_sha256(path, size=size, progress=progress, cancelled=cancelled),
        schema_revision=diagnostics.schema_revision,
    )


def _copy_verified(
    source: Path,
    destination: Path,
    expected_digest: str,
    *,
    progress: BackupProgress | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> None:
    digest = hashlib.sha256()
    done = 0
    total = source.stat().st_size if progress is not None else None
    created = False
    try:
        with source.open("rb") as read_handle, destination.open("xb") as write_handle:
            created = True
            if progress is not None:
                progress("copying", 0, total)
            while chunk := read_handle.read(1024 * 1024):
                _check_cancelled(cancelled)
                digest.update(chunk)
                write_handle.write(chunk)
                done += len(chunk)
                if progress is not None:
                    progress("copying", done, total)
            _check_cancelled(cancelled)
            write_handle.flush()
            os.fsync(write_handle.fileno())
    except BaseException:
        if created:
            destination.unlink(missing_ok=True)
        raise
    if digest.hexdigest() != expected_digest:
        destination.unlink(missing_ok=True)
        raise DatabaseMaintenanceError("The restore copy did not match the selected backup.")


def _require_regular_file(path: Path) -> None:
    identity = path.lstat()
    if stat.S_ISLNK(identity.st_mode) or not stat.S_ISREG(identity.st_mode):
        raise DatabaseMaintenanceError("Database maintenance requires a regular file.")


def _sha256(
    path: Path,
    *,
    size: int,
    progress: BackupProgress | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> str:
    digest = hashlib.sha256()
    done = 0
    if progress is not None:
        progress("verifying", done, size)
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            _check_cancelled(cancelled)
            digest.update(chunk)
            done += len(chunk)
            if progress is not None:
                progress("verifying", done, size)
    return digest.hexdigest()


def _atomic_json_write(path: Path, document: dict[str, object]) -> None:
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        with temporary.open("x", encoding="utf-8", newline="\n") as handle:
            json.dump(document, handle, ensure_ascii=False, sort_keys=True, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
