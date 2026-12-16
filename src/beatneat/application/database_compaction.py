"""Make the database file smaller at the next start: one lossless, verified swap (0.8.36, part LM).

Until 0.8.36 a smaller database took three copies: ``maintenance.database.compact`` wrote a
compacted copy while the application ran, ``maintenance.database.restore`` copied it into the
restore staging folder, and the next start made a rescue backup of the current file (a full
copy, then an integrity check) before it swapped the staged copy in. The drive holding the
database needed room for the staged copy and for the rescue copy of the larger file (production
on 2026-11-20: 11.45 GB + 21.2 GB, and about 12 minutes at the start), and anything written
between the compaction and the restart (a run's progress, a Review decision, the writer lease's
heartbeat) was not in the copy, so the swap lost it.

A scheduled compaction does all of it at the next start instead, before the process opens the
database, under the restore's rule (:mod:`application.startup_restore`: never while another live
process holds the writer lease):

1. **Nobody else has the file open.** A connection takes SQLite's exclusive lock (``PRAGMA
   locking_mode=EXCLUSIVE`` and ``BEGIN EXCLUSIVE``): it fails while any other connection, of any
   process, has the database open, and then the compaction waits for a later start. The lock is
   held until the swap, so nothing can write meanwhile: the copy has everything.
2. **Free space.** The database's drive needs the used pages plus a margin, once (the smaller
   copy); refused before anything is written otherwise.
3. **The copy.** ``PRAGMA wal_checkpoint(TRUNCATE)`` (the current file then holds every commit),
   each table's row count and the schema revision, then ``VACUUM INTO`` a temporary file beside
   the database.
4. **The check.** ``PRAGMA quick_check`` of the copy (its pages and b-trees), the same schema
   revision and the same row count in every table; any difference removes the copy and keeps the
   database as it is.
5. **The swap.** The current file is renamed ``inventory-before-compaction-<time>.sqlite3``
   (kept, unchanged, for a rollback: rename it back while BeatNeat is closed), and the copy is
   renamed into the database's place. If that fails, the current file is renamed back. After it,
   a connection must get the exclusive lock of the kept file too (on Linux a process that opened
   the database in the instant between the two renames would hold the old file); otherwise the
   swap is undone.

The kept file is the previous database exactly as it was (no copy is made of it); delete it, or
park it on another drive, once the smaller database works. Plans are small JSON files in the
data folder (``pending-database-compaction.json``); a restore scheduled for the same start is
applied first, and the compaction then makes the restored database smaller.

Why at a start and not in the running server: the copy has to be taken while nothing writes and
the file renamed while nothing has it open; a server would have to stop every thread and
connection that touches the database (operation runs, monitors, the writer lease), and a
desktop beside it would have to close as well, which is a restart in all but name. In place of a
rename, SQLite's backup API could overwrite the live file while it stays open, but it writes the
whole database through the write-ahead log (as large again as the database) and leaves no
previous file to roll back to.
"""

from __future__ import annotations

import json
import os
import shutil
import time
from collections.abc import Callable
from contextlib import closing, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final
from uuid import uuid4

from beatneat.db import sqlite_library
from beatneat.db.engine import register_sqlite_validation_functions
from beatneat.db.sqlite_uri import sqlite_file_uri

PLAN_NAME: Final = "pending-database-compaction.json"
KEPT_PREFIX: Final = "inventory-before-compaction-"
# The smaller copy needs at most the used pages; the margin covers SQLite's own overhead.
FREE_SPACE_FACTOR: Final = 1.05
FREE_SPACE_MARGIN_BYTES: Final = 256 * 1024 * 1024
# How long the exclusive lock waits for another connection to close (seconds).
LOCK_TIMEOUT_SECONDS: Final = 2.0


class DatabaseCompactionError(RuntimeError):
    """The compaction could not be done safely; the database was kept as it was.

    ``retry_later``: the plan stays for a later start (another process had the file open, or the
    drive lacked space); otherwise the plan is removed (the copy failed its check)."""

    def __init__(self, message: str, *, retry_later: bool = False) -> None:
        super().__init__(message)
        self.retry_later = retry_later


@dataclass(frozen=True, slots=True)
class PendingCompaction:
    """A compaction scheduled for the next start."""

    scheduled_at: str
    file_bytes: int
    used_bytes: int

    def document(self) -> dict[str, Any]:
        return {
            "scheduled": True,
            "scheduled_at": self.scheduled_at,
            "file_bytes": self.file_bytes,
            "expected_bytes": self.used_bytes,
            "required_free_bytes": required_free_bytes(self.used_bytes),
            "applies": (
                "at the next start of the desktop or an automation server (automation api / "
                "mcp) while no other BeatNeat process has the database open, or with "
                "`beatneat automation restore-apply` while none runs"
            ),
        }


@dataclass(frozen=True, slots=True)
class CompactionReceipt:
    """What a compaction at the start did."""

    before_bytes: int
    after_bytes: int
    kept_as: Path
    schema_revision: str
    tables: int
    rows: int
    seconds: float
    copy_seconds: float
    check_seconds: float

    def document(self) -> dict[str, Any]:
        return {
            "before_bytes": self.before_bytes,
            "after_bytes": self.after_bytes,
            "kept_as": str(self.kept_as),
            "schema_revision": self.schema_revision,
            "tables": self.tables,
            "rows": self.rows,
            "seconds": round(self.seconds, 1),
            "copy_seconds": round(self.copy_seconds, 1),
            "check_seconds": round(self.check_seconds, 1),
        }


def required_free_bytes(used_bytes: int) -> int:
    """The free space the database's drive needs for the smaller copy."""

    return int(used_bytes * FREE_SPACE_FACTOR) + FREE_SPACE_MARGIN_BYTES


def _file_size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


class DatabaseCompactionService:
    """Schedule, cancel and apply the start-time compaction of one database file."""

    def __init__(
        self,
        database_path: Path,
        data_dir: Path,
        *,
        disk_usage: Callable[[Path], Any] = shutil.disk_usage,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.database_path = Path(os.path.abspath(database_path))
        self.data_dir = Path(os.path.abspath(data_dir))
        self.plan_path = self.data_dir / PLAN_NAME
        self._disk_usage = disk_usage
        self._now = now or (lambda: datetime.now(UTC))

    # ---- the plan ----------------------------------------------------------------------------

    def _used_bytes(self) -> int:
        """The database's used pages (read-only; the write-ahead log's pages not counted)."""

        uri = sqlite_file_uri(self.database_path, mode="ro")
        with closing(sqlite_library.connect(uri, uri=True, timeout=5.0)) as connection:
            page_size = int(connection.execute("PRAGMA page_size").fetchone()[0])
            pages = int(connection.execute("PRAGMA page_count").fetchone()[0])
            free = int(connection.execute("PRAGMA freelist_count").fetchone()[0])
        return (pages - free) * page_size

    def _check_free_space(self, used_bytes: int) -> int:
        required = required_free_bytes(used_bytes)
        free = int(self._disk_usage(self.database_path.parent).free)
        if free < required:
            raise DatabaseCompactionError(
                f"The database's drive has {free:,} bytes free; the smaller copy needs up to "
                f"{required:,} (the database's used pages plus a margin). Free some space on "
                "that drive; nothing was written.",
                retry_later=True,
            )
        return free

    def schedule(self) -> PendingCompaction:
        """Schedule the compaction for the next start, after a free-space check now."""

        if not self.database_path.is_file():
            raise DatabaseCompactionError("The application database is not initialized.")
        used = self._used_bytes()
        self._check_free_space(used)
        pending = PendingCompaction(
            scheduled_at=self._now().isoformat(),
            file_bytes=_file_size(self.database_path),
            used_bytes=used,
        )
        self.data_dir.mkdir(parents=True, exist_ok=True)
        temporary = self.plan_path.with_name(f".{PLAN_NAME}.{uuid4().hex}.tmp")
        try:
            with temporary.open("x", encoding="utf-8", newline="\n") as handle:
                json.dump(
                    {
                        "schema_version": 1,
                        "scheduled_at": pending.scheduled_at,
                        "file_bytes": pending.file_bytes,
                        "used_bytes": pending.used_bytes,
                    },
                    handle,
                    sort_keys=True,
                    indent=2,
                )
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.plan_path)
        finally:
            temporary.unlink(missing_ok=True)
        return pending

    def pending(self) -> PendingCompaction | None:
        """The scheduled compaction (its plan file; never a database read)."""

        if not self.plan_path.exists():
            return None
        if self.plan_path.is_symlink():
            raise DatabaseCompactionError("The pending compaction plan is a symbolic link.")
        try:
            document = json.loads(self.plan_path.read_text(encoding="utf-8"))
            pending = PendingCompaction(
                scheduled_at=str(document["scheduled_at"]),
                file_bytes=int(document["file_bytes"]),
                used_bytes=int(document["used_bytes"]),
            )
        except (KeyError, OSError, TypeError, ValueError) as exc:
            raise DatabaseCompactionError("The pending compaction plan is invalid.") from exc
        if document.get("schema_version") != 1:
            raise DatabaseCompactionError("The pending compaction plan is invalid.")
        return pending

    def cancel(self) -> bool:
        """Remove the plan; whether one was scheduled."""

        if not self.plan_path.exists():
            return False
        self.plan_path.unlink(missing_ok=True)
        return True

    # ---- the compaction at the start ----------------------------------------------------------

    def apply(self) -> CompactionReceipt | None:
        """Compact the database file now (see the module); ``None`` when none is scheduled.

        Call it before this process opens the database. Raises :class:`DatabaseCompactionError`
        with the database kept as it was; the plan is removed unless ``retry_later``."""

        if self.pending() is None:
            return None
        try:
            receipt = self._compact()
        except DatabaseCompactionError as exc:
            if not exc.retry_later:
                self.cancel()
            raise
        except sqlite_library.error_types(OSError) as exc:
            self.cancel()
            raise DatabaseCompactionError(
                f"The smaller copy could not be made ({type(exc).__name__}: {exc}); the database "
                "was kept as it was."
            ) from exc
        self.cancel()
        return receipt

    def _compact(self) -> CompactionReceipt:
        database = self.database_path
        if not database.is_file() or database.is_symlink():
            raise DatabaseCompactionError("The application database is not a regular file.")
        started = time.monotonic()
        stamp = self._now().strftime("%Y%m%dT%H%M%SZ")
        kept = database.with_name(f"{KEPT_PREFIX}{stamp}.sqlite3")
        temporary = database.with_name(f".inventory-compacting-{uuid4().hex}.tmp")
        if kept.exists():
            raise DatabaseCompactionError(f"{kept.name} exists already.", retry_later=True)
        before_bytes = _file_size(database)
        lock = _exclusive_connection(database)
        swapped = False
        try:
            checkpoint = lock.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            if checkpoint is None or int(checkpoint[0]) != 0:
                raise DatabaseCompactionError(
                    "The write-ahead log could not be merged into the database.",
                    retry_later=True,
                )
            used = _used_bytes_of(lock)
            self._check_free_space(used)
            revision, counts = _facts(lock)
            copy_started = time.monotonic()
            lock.execute("VACUUM INTO ?", (str(temporary),))
            copy_seconds = time.monotonic() - copy_started
            check_started = time.monotonic()
            _verify_copy(temporary, revision, counts)
            check_seconds = time.monotonic() - check_started
            lock.close()
            _swap(database, temporary, kept)
            swapped = True
        finally:
            with suppress(*sqlite_library.error_types()):
                lock.close()
            if not swapped:
                _remove_with_sidecars(temporary)
        if not _nobody_has_open(kept):
            _undo_swap(database, kept)
            raise DatabaseCompactionError(
                "Another process opened the database during the swap; the swap was undone and "
                "the database is as it was.",
                retry_later=True,
            )
        return CompactionReceipt(
            before_bytes=before_bytes,
            after_bytes=_file_size(database),
            kept_as=kept,
            schema_revision=revision,
            tables=len(counts),
            rows=sum(counts.values()),
            seconds=time.monotonic() - started,
            copy_seconds=copy_seconds,
            check_seconds=check_seconds,
        )


def _exclusive_connection(database: Path) -> Any:
    """A connection holding SQLite's exclusive lock of ``database`` (see the module, step 1)."""

    connection = sqlite_library.connect(database, timeout=LOCK_TIMEOUT_SECONDS)
    try:
        register_sqlite_validation_functions(connection)
        connection.execute("PRAGMA locking_mode=EXCLUSIVE")
        connection.execute("BEGIN EXCLUSIVE")
        connection.execute("COMMIT")
    except sqlite_library.error_types() as exc:
        connection.close()
        raise DatabaseCompactionError(
            "Another process has the database open, so it cannot be made smaller now; it is "
            "made smaller at a start while no other BeatNeat process runs.",
            retry_later=True,
        ) from exc
    return connection


def _nobody_has_open(path: Path) -> bool:
    try:
        _exclusive_connection(path).close()
    except DatabaseCompactionError:
        return False
    return True


def _used_bytes_of(connection: Any) -> int:
    page_size = int(connection.execute("PRAGMA page_size").fetchone()[0])
    pages = int(connection.execute("PRAGMA page_count").fetchone()[0])
    free = int(connection.execute("PRAGMA freelist_count").fetchone()[0])
    return (pages - free) * page_size


def _facts(connection: Any) -> tuple[str, dict[str, int]]:
    """The schema revision and every table's row count."""

    revision = connection.execute("SELECT version_num FROM alembic_version").fetchall()
    if len(revision) != 1 or not isinstance(revision[0][0], str):
        raise DatabaseCompactionError("The database has no schema revision.")
    tables = [
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' "
            "ORDER BY name"
        )
    ]
    counts = {
        table: int(connection.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0])  # nosec B608 # names from sqlite_master
        for table in tables
    }
    return revision[0][0], counts


def _verify_copy(copy: Path, revision: str, counts: dict[str, int]) -> None:
    """The copy's quick_check, revision and row counts, or an error.

    ``VACUUM INTO`` copies every value as it is, so the check is of the copy's structure (its
    pages and b-trees: a read-only ``quick_check``, which leaves the CHECK constraints the values
    already passed when they were written; read-write it evaluates them all, about 9 minutes on
    production's 11.45 GB instead of seconds) and of its contents (the same rows in every
    table)."""

    uri = sqlite_file_uri(copy, mode="ro")
    with closing(sqlite_library.connect(uri, uri=True)) as connection:
        register_sqlite_validation_functions(connection)
        rows = [str(row[0]) for row in connection.execute("PRAGMA quick_check")]
        if rows != ["ok"]:
            raise DatabaseCompactionError(
                f"The smaller copy failed its check ({'; '.join(rows[:3])}); the database was "
                "kept as it was."
            )
        copied_revision, copied_counts = _facts(connection)
    with closing(sqlite_library.connect(copy)) as connection:
        connection.execute("PRAGMA journal_mode=WAL")
    if copied_revision != revision or copied_counts != counts:
        differing = sorted(
            table
            for table in set(counts) | set(copied_counts)
            if counts.get(table) != copied_counts.get(table)
        )
        raise DatabaseCompactionError(
            "The smaller copy does not hold the same rows "
            f"({', '.join(differing[:5]) or 'schema revision'}); the database was kept as it was."
        )


def _sidecars(path: Path) -> tuple[Path, Path]:
    return path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm")


def _remove_with_sidecars(path: Path) -> None:
    for candidate in (path, *_sidecars(path)):
        candidate.unlink(missing_ok=True)


def _swap(database: Path, copy: Path, kept: Path) -> None:
    """Rename the database to ``kept`` and the copy into its place.

    No connection is open (the exclusive lock proved it, and the merge emptied the write-ahead
    log), so the database's sidecars hold nothing: an empty log and a shared-memory index that
    SQLite rebuilds. They are removed, so the copy never meets the old file's log."""

    wal, shm = _sidecars(database)
    if wal.exists() and wal.stat().st_size:
        raise DatabaseCompactionError(
            "The database's write-ahead log was not empty after the merge.", retry_later=True
        )
    try:
        os.rename(database, kept)
    except OSError as exc:
        # Windows refuses the rename while another process has the file open.
        raise DatabaseCompactionError(
            f"The database file could not be renamed ({exc}); it was kept as it was.",
            retry_later=True,
        ) from exc
    try:
        wal.unlink(missing_ok=True)
        shm.unlink(missing_ok=True)
        os.rename(copy, database)
    except OSError:
        _undo_swap(database, kept)
        raise


def _undo_swap(database: Path, kept: Path) -> None:
    """Put the kept file back in the database's place (the smaller copy is removed)."""

    if database.exists():
        _remove_with_sidecars(database)
    for sidecar, target in zip(_sidecars(kept), _sidecars(database), strict=True):
        if sidecar.exists():
            os.rename(sidecar, target)
    os.rename(kept, database)


def pending_compaction_document(database_path: Path, data_dir: Path) -> dict[str, Any]:
    """The compaction scheduled now (its plan file; no database read)."""

    try:
        pending = DatabaseCompactionService(database_path, data_dir).pending()
    except DatabaseCompactionError as exc:
        return {"scheduled": True, "valid": False, "error": str(exc)}
    if pending is None:
        return {"scheduled": False}
    return {**pending.document(), "valid": True}
