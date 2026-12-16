"""Copy a fenced database and verify the data needed by Review and Undo."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import socket
import stat
from collections.abc import Callable, Iterator, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from beatneat.application.data_cutover_state import CutoverBlocked, SnapshotProof
from beatneat.application.database_maintenance import (
    DatabaseBackupCancelled,
    DatabaseMaintenanceError,
    _sha256,
    _sqlite_backup,
)
from beatneat.application.duplicate_recycle import is_network_path
from beatneat.db import sqlite_library
from beatneat.db.engine import register_sqlite_validation_functions
from beatneat.db.sqlite_uri import sqlite_file_uri
from beatneat.process_alive import process_is_running

type Progress = Callable[[str, int, int | None], None]
type Cancelled = Callable[[], bool]
_JOURNAL_TABLES = frozenset(
    {"app_settings", "inventory_records", "mutation_journal", "operation_runs", "review_decisions"}
)
_DURABLE_FILES = frozenset(
    {
        "accuracy-report-state.json",
        "intake-check-state.json",
        "list-layouts.json",
        "manifest-check-state.json",
        "overnight-measure-state.json",
        "sqlite-update-state.json",
        sqlite_library.BOOTSTRAP_FILE_NAME,
        "update-check-state.json",
    }
)
_DURABLE_DIRECTORIES = frozenset(
    {"database-backup-receipts", "manifests", "plugins", "reports", "reviewed-covers"}
)
_CHUNK_BYTES = 1024 * 1024
_HEX_DIGEST = re.compile(r"[0-9a-f]{64}")


class CutoverCancelled(CutoverBlocked):
    """The user cancelled while the original data was still the authority."""


def check_cancelled(cancelled: Cancelled | None) -> None:
    if cancelled is not None and cancelled():
        raise CutoverCancelled("The data folder move was cancelled.")


def _regular_file(path: Path) -> os.stat_result:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or path.is_junction():
        raise CutoverBlocked(f"The data folder move needs an ordinary file: {path}.")
    return info


def _facts(connection: Any, database: Path) -> SnapshotProof:
    revisions = connection.execute("SELECT version_num FROM alembic_version").fetchall()
    if len(revisions) != 1 or not isinstance(revisions[0][0], str):
        raise CutoverBlocked(f"The database needs one known schema revision: {database}.")
    tables = connection.execute(
        "SELECT name FROM sqlite_schema WHERE type='table' ORDER BY name"
    ).fetchall()
    counts = {}
    for (table,) in tables:
        if not re.fullmatch(r"[a-z][a-z0-9_]*", table):
            continue
        if table in _JOURNAL_TABLES or table.endswith(("_events", "_journal")):
            counts[table] = int(
                connection.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]  # nosec B608
            )
    pages = int(connection.execute("PRAGMA page_count").fetchone()[0])
    page_size = int(connection.execute("PRAGMA page_size").fetchone()[0])
    return SnapshotProof(revisions[0][0], counts, pages * page_size)


@contextmanager
def reserve_source(database: Path, *, verify_integrity: bool = False) -> Iterator[SnapshotProof]:
    """Fence SQLite writes without changing rows or relying on a stale lease."""
    if is_network_path(database):
        raise CutoverBlocked(f"The database needs a local writer fence before moving: {database}.")
    try:
        _regular_file(database)
        uri = sqlite_file_uri(database, mode="rw")
        connection = sqlite_library.connect(uri, uri=True, timeout=0.5)
    except sqlite_library.error_types(OSError, ValueError) as exc:
        raise CutoverBlocked(f"Could not open the original database: {database}.") from exc
    with closing(connection):
        try:
            connection.execute("BEGIN IMMEDIATE")
            lease_table = connection.execute(
                "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='writer_leases'"
            ).fetchone()
            if lease_table:
                holder = connection.execute(
                    "SELECT holder, kind, process_id FROM writer_leases WHERE id = 1"
                ).fetchone()
                if holder is not None:
                    identity, kind, pid = holder
                    local = str(identity).split(":", 1)[0].casefold() == (
                        socket.gethostname().casefold()
                    )
                    if not local or not pid or process_is_running(int(pid)):
                        raise CutoverBlocked(
                            f"{kind} still holds the original writer lease (process {pid}). "
                            "Close it normally before moving the data folder."
                        )
            if verify_integrity:
                register_sqlite_validation_functions(connection)
                if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)] or (
                    connection.execute("PRAGMA foreign_key_check").fetchone() is not None
                ):
                    raise CutoverBlocked(
                        f"The original database did not verify for rollback: {database}."
                    )
            proof = _facts(connection, database)
        except sqlite_library.error_types(OSError, ValueError) as exc:
            raise CutoverBlocked(
                f"Could not reserve or read the original database: {database}. "
                "Close running writers or check the disk, then try again."
            ) from exc
        try:
            yield proof
        finally:
            connection.rollback()


def check_counts(expected: SnapshotProof, actual: SnapshotProof) -> None:
    if any(
        actual.journal_counts.get(table) != count
        for table, count in expected.journal_counts.items()
    ):
        raise CutoverBlocked(
            "The staged database does not have the original journal and data counts."
        )


def inspect_snapshot(
    path: Path,
    *,
    check_integrity: bool = True,
    progress: Progress | None = None,
    cancelled: Cancelled | None = None,
) -> SnapshotProof:
    """Validate a stable, closed copy. No user database is opened by this function."""
    check_cancelled(cancelled)
    info = _regular_file(path)
    if progress is not None:
        progress("verifying", 0, info.st_size)
    uri = sqlite_file_uri(path, mode="ro")
    try:
        with closing(sqlite_library.connect(uri, uri=True)) as connection:
            register_sqlite_validation_functions(connection)
            if cancelled is not None:
                connection.set_progress_handler(lambda: int(cancelled()), 10_000)
            if check_integrity and connection.execute("PRAGMA integrity_check").fetchall() != [
                ("ok",)
            ]:
                raise CutoverBlocked(f"SQLite rejected the integrity check of {path}.")
            if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise CutoverBlocked(f"The staged database has a foreign-key error: {path}.")
            proof = _facts(connection, path)
        digest = _sha256(path, size=info.st_size, progress=progress, cancelled=cancelled)
    except DatabaseBackupCancelled as exc:
        raise CutoverCancelled("The data folder move was cancelled.") from exc
    except sqlite_library.error_types(OSError, ValueError) as exc:
        check_cancelled(cancelled)
        raise CutoverBlocked(f"Could not verify the staged database: {path}.") from exc
    return SnapshotProof(proof.revision, proof.journal_counts, info.st_size, digest)


def copy_database(
    source: Path,
    target: Path,
    original: SnapshotProof,
    *,
    progress: Progress | None = None,
    cancelled: Cancelled | None = None,
) -> SnapshotProof:
    """Use the SQLite backup pass once on the original. Verify the staged bytes separately."""
    check_cancelled(cancelled)
    try:
        descriptor = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError as exc:
        raise CutoverBlocked(f"The staged database already exists: {target}.") from exc
    os.close(descriptor)
    confirmed = 0

    def copied(phase: str, done: int, total: int | None) -> None:
        nonlocal confirmed
        if phase == "copying":
            confirmed = done
        if progress is not None:
            progress(phase, done, total)

    try:
        try:
            _sqlite_backup(source, target, progress=copied, cancelled=cancelled)
        except DatabaseBackupCancelled as exc:
            raise CutoverCancelled("The data folder move was cancelled.") from exc
        except sqlite_library.error_types(DatabaseMaintenanceError, OSError) as exc:
            raise CutoverBlocked(
                f"Could not copy or verify the original database {source}. "
                f"Last confirmed copy position: {confirmed:,} bytes."
            ) from exc
        proof = inspect_snapshot(
            target, check_integrity=False, progress=progress, cancelled=cancelled
        )
        if original.revision != proof.revision:
            raise CutoverBlocked("The staged database does not have the original schema revision.")
        check_counts(original, proof)
        with target.open("r+b") as handle:
            os.fsync(handle.fileno())
        return proof
    except BaseException:
        target.unlink(missing_ok=True)
        raise


@dataclass(frozen=True, slots=True)
class DataFile:
    relative: Path
    size: int
    modified_ns: int
    device: int
    inode: int

    @classmethod
    def from_stat(cls, relative: Path, info: os.stat_result) -> DataFile:
        return cls(relative, info.st_size, info.st_mtime_ns, info.st_dev, info.st_ino)


def ancillary_files(root: Path, *, additional: frozenset[str] = frozenset()) -> list[DataFile]:
    """Enumerate recognized durable files. Live configuration, logs and backups stay in place."""
    files: list[DataFile] = []
    pending = list(root.iterdir())
    while pending:
        path = pending.pop()
        relative = path.relative_to(root)
        top = relative.parts[0]
        if top not in _DURABLE_FILES | _DURABLE_DIRECTORIES | additional:
            continue
        if (
            relative.parts[:2] == ("plugins", "host")
            or path.suffix in {".lock", ".tmp"}
            or path.name.startswith(".env")
        ):
            continue
        info = path.lstat()
        if stat.S_ISDIR(info.st_mode) and not path.is_junction():
            pending.extend(path.iterdir())
        else:
            files.append(DataFile.from_stat(relative, _regular_file(path)))
    names: dict[str, str] = {}
    for item in files:
        for path in (item.relative, *item.relative.parents):
            name = path.as_posix()
            if names.setdefault(name.casefold(), name) != name:
                raise CutoverBlocked("The original data files contain a name collision.")
    return sorted(files, key=lambda file: file.relative.as_posix())


def _copy_file(root: Path, stage: Path, item: DataFile, cancelled: Cancelled | None) -> str:
    source, target = root / item.relative, stage / item.relative
    wanted = item.relative
    if DataFile.from_stat(wanted, _regular_file(source)) != item:
        raise CutoverBlocked(f"The original data file changed: {source}.")
    target.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
    digest = hashlib.sha256()
    offset = 0
    with source.open("rb") as reader, target.open("xb") as writer:
        if DataFile.from_stat(wanted, os.fstat(reader.fileno())) != item:
            raise CutoverBlocked(f"The original data file changed while opening it: {source}.")
        while True:
            check_cancelled(cancelled)
            try:
                block = reader.read(_CHUNK_BYTES)
            except OSError as exc:
                raise CutoverBlocked(f"Could not read {source} at byte offset {offset:,}.") from exc
            if not block:
                break
            try:
                writer.write(block)
            except OSError as exc:
                raise CutoverBlocked(
                    f"Could not write {target} at byte offset {offset:,}."
                ) from exc
            offset += len(block)
            digest.update(block)
        writer.flush()
        os.fsync(writer.fileno())
        if offset != item.size or DataFile.from_stat(wanted, os.fstat(reader.fileno())) != item:
            raise CutoverBlocked(f"The original data file changed during copying: {source}.")
    with target.open("rb") as verified:
        if hashlib.file_digest(verified, "sha256").digest() != digest.digest():
            raise CutoverBlocked(f"The staged data file did not verify: {target}.")
    if wanted.parts[:2] == ("reviewed-covers", "objects") and (
        _HEX_DIGEST.fullmatch(wanted.name) is None or wanted.name != digest.hexdigest()
    ):
        raise CutoverBlocked(f"The reviewed cover does not match its stored digest: {source}.")
    return digest.hexdigest()


def copy_ancillary(
    root: Path,
    stage: Path,
    files: Sequence[DataFile],
    *,
    cancelled: Cancelled | None,
) -> dict[str, str]:
    return {item.relative.as_posix(): _copy_file(root, stage, item, cancelled) for item in files}


def preflight(
    destination_parent: Path, database_bytes: int, extra_bytes: int, progress: Progress | None
) -> None:
    # One snapshot plus headroom for migration/WAL. The old tree remains allocated.
    allowance = max(64 * 1024 * 1024, database_bytes // 4)
    required = database_bytes + extra_bytes + allowance
    available = shutil.disk_usage(destination_parent).free
    if progress is not None:
        progress("space", required, available)
    if required > available:
        raise CutoverBlocked(
            f"The data folder move needs {required:,} free bytes, including migration space. "
            f"{available:,} bytes are available. The original data folder is kept in place."
        )
