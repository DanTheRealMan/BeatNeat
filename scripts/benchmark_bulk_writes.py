r"""Count and model the I/O of one confirmed bulk metadata write (0.7.57).

Measured read-only on a library on a NAS share: ``library.release_ids.repair.execute`` and
``library.credits.repair.execute`` spent 4-7 s per MP3 on the NAS share for small tag-only
changes. On a share the cost is the number of round trips (opens, attribute queries, flushes,
renames) and of full-file transfers, not CPU. This benchmark writes synthetic MP3s through the
real transaction (``IsolatedMetadataWriter``: Review decisions, execution snapshots, source
identities, the bulk Apply with backup, staged copy, verification, promotion, projection and the
database-history backup release) with every file-system call counted per phase, and models the
share's time from those counts with per-operation costs measured on the production share
(read-only) and calibrated against the production journal.

    uv run python scripts/benchmark_bulk_writes.py --files 16 --output result.json
    uv run python scripts/benchmark_bulk_writes.py --media-root \\127.0.0.1\C$\...\bench

``--media-root`` puts the media and backup folders elsewhere (a loopback SMB path exercises the
SMB client's semantics); the database stays local as in production. ``--journal-events`` first
fills the journal with that many committed file transactions (the per-file lookups' cost grows
with the journal). Synthetic files only; the folders are created new and removed afterwards
unless ``--keep``.
"""

from __future__ import annotations

import argparse
import builtins
import contextlib
import io
import json
import ntpath
import os
import shutil
import sys
import tempfile
import threading
import time
import uuid
from collections import Counter, defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from typing import Any, cast

# The parallel read lanes of 0.7.57 (``application.batch_reads.PLAN_READ_WORKERS``).
PARALLEL_LANES = 8
# Per-operation costs of a production NAS share (SMB over gigabit), measured read-only
# while production wrote: open (CreateFile) 9.2-9.7 ms, an attribute
# query (stat/lstat) 1.4 ms, fstat on an open handle 0.6 ms, a directory listing 6.5 ms, a cold
# sequential read 100 MB/s, a re-read the client still caches 1 GB/s. The write-side costs
# (write rate, server-side copy, flush, rename, create/remove) cannot be measured read-only;
# they are calibrated so that the model reproduces the production journal's per-phase times of
# v0.7.56 within about 20 % (CHANGELOG.md, 0.7.57).
SHARE_COSTS: dict[str, float] = {
    "open_ms": 9.5,
    "stat_ms": 1.4,
    "fstat_ms": 0.6,
    "listdir_ms": 6.5,
    "realpath_ms": 0.9,
    "cold_read_mb_s": 100.0,
    "warm_read_mb_s": 1000.0,
    "write_mb_s": 25.0,
    "server_copy_mb_s": 40.0,
    "fsync_ms": 60.0,
    "rename_ms": 12.0,
    "unlink_ms": 10.0,
    "mkdir_ms": 10.0,
    "rmdir_ms": 10.0,
    "utime_ms": 2.0,
}


@dataclass(slots=True)
class PhaseCounts:
    seconds: float = 0.0
    ops: Counter[str] = field(default_factory=Counter)
    bytes_cold: int = 0
    bytes_warm: int = 0
    bytes_written: int = 0
    bytes_server_copied: int = 0

    def modeled_share_seconds(self, costs: dict[str, float]) -> float:
        total = 0.0
        for name, count in self.ops.items():
            key = f"{name}_ms"
            if key in costs:
                total += count * costs[key] / 1000.0
        total += self.bytes_cold / (costs["cold_read_mb_s"] * 1e6)
        total += self.bytes_warm / (costs["warm_read_mb_s"] * 1e6)
        total += self.bytes_written / (costs["write_mb_s"] * 1e6)
        total += self.bytes_server_copied / (costs["server_copy_mb_s"] * 1e6)
        return total


class IoMeter:
    """Count file-system calls on share paths, per phase and per thread.

    Calls on the writer's thread are attributed to its current phase; calls on other threads
    (the bounded parallel reads of 0.7.57) to ``parallel/<phase>``, whose modeled time is divided
    by the number of lanes in the report.
    """

    def __init__(self, share_roots: Sequence[Path]) -> None:
        # Both spellings of each root: resolve() expands 8.3 short names (C:\PROGRA~1).
        self._roots = tuple(
            {
                os.path.normcase(form)
                for root in share_roots
                for form in (os.path.abspath(str(root)), os.path.realpath(str(root)))
            }
        )
        self.phases: dict[str, PhaseCounts] = defaultdict(PhaseCounts)
        self._local = threading.local()
        self._lock = threading.RLock()
        # Bytes of each file the SMB client is assumed to hold: what this run wrote, and a file
        # once read in full (re-reads were 10x faster than cold reads on the share).
        self._read_so_far: dict[str, int] = {}
        self._sizes: dict[str, int] = {}
        self._warm: set[str] = set()
        self._fds: dict[int, str] = {}
        self._patches: list[tuple[Any, str, Any]] = []
        self._thread = threading.get_ident()
        self._writer_phase = "other"
        self._stack()  # the writer's thread starts in "other"

    # -- phases ------------------------------------------------------------------------------

    def _stack(self) -> list[tuple[str, float]]:
        stack = getattr(self._local, "stack", None)
        if stack is None:
            root = "other" if threading.get_ident() == self._thread else "parallel"
            stack = [(root, time.perf_counter())]
            self._local.stack = stack
        return cast(list[tuple[str, float]], stack)

    def _top(self) -> str:
        stack = self._stack()
        if threading.get_ident() == self._thread:
            return stack[-1][0]
        # A worker thread's reads belong to the phase the writer's thread waits in.
        inner = "/".join(name for name, _started in stack[1:])
        outer = f"parallel/{self._writer_phase}"
        return f"{outer}/{inner.rsplit('/', 1)[-1]}" if inner else outer

    @contextlib.contextmanager
    def phase(self, name: str) -> Iterator[None]:
        stack = self._stack()
        now = time.perf_counter()
        parent, started = stack[-1]
        with self._lock:
            self.phases[parent].seconds += now - started
        full = name if parent in {"other", "parallel"} else f"{parent}/{name}"
        writer = threading.get_ident() == self._thread
        stack.append((full, now))
        if writer:
            self._writer_phase = full
        try:
            yield
        finally:
            end = time.perf_counter()
            _name, began = stack.pop()
            with self._lock:
                if writer:
                    self.phases[full].seconds += end - began
            stack[-1] = (stack[-1][0], end)
            if writer:
                self._writer_phase = stack[-1][0]

    def forget(self) -> None:
        """A new file's write starts: the client no longer caches files read minutes ago."""

        with self._lock:
            self._warm.clear()
            self._read_so_far.clear()

    def wrap_forgetting(self, owner: Any, attribute: str) -> None:
        original = getattr(owner, attribute)
        meter = self

        def wrapper(*args: Any, **kwargs: Any) -> Any:
            meter.forget()
            return original(*args, **kwargs)

        self._patch(owner, attribute, wrapper)

    def wrap_phase(self, owner: Any, attribute: str, name: str) -> None:
        original = getattr(owner, attribute)
        meter = self

        def wrapper(*args: Any, **kwargs: Any) -> Any:
            with meter.phase(name):
                return original(*args, **kwargs)

        self._patch(owner, attribute, wrapper)

    # -- accounting --------------------------------------------------------------------------

    def _key(self, path: object) -> str | None:
        if isinstance(path, int):
            return self._fds.get(path)
        try:
            text = os.fspath(cast(Any, path))
        except TypeError:
            return None
        if isinstance(text, bytes):
            text = os.fsdecode(text)
        key = os.path.normcase(os.path.abspath(text))
        return key if any(key.startswith(root) for root in self._roots) else None

    def _count(self, name: str, key: str | None, amount: int = 1) -> None:
        if key is None:
            return
        with self._lock:
            self.phases[self._top()].ops[name] += amount

    def _read(self, key: str | None, size: int) -> None:
        if key is None or size <= 0:
            return
        with self._lock:
            self._read_locked(key, size)

    def _read_locked(self, key: str, size: int) -> None:
        counts = self.phases[self._top()]
        if key in self._warm:
            counts.bytes_warm += size
            return
        so_far = self._read_so_far.get(key, 0)
        cold = max(0, min(size, self._sizes.get(key, 0) - so_far))
        counts.bytes_cold += cold
        counts.bytes_warm += size - cold
        self._read_so_far[key] = so_far + size
        if self._read_so_far[key] >= self._sizes.get(key, 0):
            self._warm.add(key)

    def _opened(self, key: str, descriptor: int | None) -> None:
        if descriptor is not None:
            self._fds[descriptor] = key
        if key not in self._sizes:
            with contextlib.suppress(OSError):
                self._sizes[key] = self._original_stat(key).st_size

    def _write(self, key: str | None, size: int) -> None:
        if key is None or size <= 0:
            return
        with self._lock:
            self.phases[self._top()].bytes_written += size
            self._warm.add(key)

    def _finished_read(self, key: str | None) -> None:
        del key

    # -- patching ----------------------------------------------------------------------------

    def _patch(self, owner: Any, attribute: str, value: Any) -> None:
        self._patches.append((owner, attribute, getattr(owner, attribute)))
        setattr(owner, attribute, value)

    def __enter__(self) -> IoMeter:
        meter = self
        self._original_stat = os.stat
        original_open = io.open

        def metered_open(file: Any, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
            stream = original_open(file, mode, *args, **kwargs)
            key = meter._key(file)
            if key is None:
                return stream
            if not isinstance(file, int):
                meter._count("open", key)
            if "w" in mode or "x" in mode:
                meter._warm.add(key)
            with contextlib.suppress(OSError, ValueError, AttributeError):
                meter._opened(key, stream.fileno())
            return _MeteredFile(stream, meter, key)

        self._patch(builtins, "open", metered_open)
        self._patch(io, "open", metered_open)

        def counted(owner: Any, name: str, label: str, path_argument: int = 0) -> None:
            original = getattr(owner, name)

            def wrapper(*args: Any, **kwargs: Any) -> Any:
                if len(args) > path_argument:
                    meter._count(label, meter._key(args[path_argument]))
                return original(*args, **kwargs)

            self._patch(owner, name, wrapper)

        original_os_open = os.open

        def metered_os_open(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
            descriptor = original_os_open(path, flags, *args, **kwargs)
            key = meter._key(path)
            if key is not None:
                meter._opened(key, descriptor)
                meter._count("open", key)
            return descriptor

        self._patch(os, "open", metered_os_open)
        original_close = os.close

        def metered_close(descriptor: int) -> None:
            meter._fds.pop(descriptor, None)
            original_close(descriptor)

        self._patch(os, "close", metered_close)
        for name in ("stat", "lstat"):
            counted(os, name, "stat")
        counted(os, "fstat", "fstat")
        counted(os, "fsync", "fsync")
        for name in ("replace", "rename", "link"):
            original_move = getattr(os, name)

            def metered_move(
                source: Any, destination: Any, *args: Any, _o: Any = original_move, **kwargs: Any
            ) -> Any:
                source_key = meter._key(source)
                destination_key = meter._key(destination)
                meter._count("rename", source_key or destination_key)
                result = _o(source, destination, *args, **kwargs)
                if source_key in meter._warm and destination_key is not None:
                    meter._warm.add(destination_key)
                return result

            self._patch(os, name, metered_move)
        for name in ("unlink", "remove"):
            counted(os, name, "unlink")
        counted(os, "mkdir", "mkdir")
        counted(os, "rmdir", "rmdir")
        counted(os, "utime", "utime")
        counted(os, "listdir", "listdir")
        counted(os, "scandir", "listdir")
        if os.name == "nt":
            # Windows only: realpath's final-path query and shutil's CopyFile2 copy.
            counted(ntpath, "_getfinalpathname", "realpath")
            import _winapi

            original_copy = _winapi.CopyFile2

            def metered_copy(source: str, destination: str, *args: Any) -> Any:
                source_key = meter._key(source)
                destination_key = meter._key(destination)
                result = original_copy(source, destination, *args)
                if source_key is not None and destination_key is not None:
                    # Both on the share: SMB copies server-side (no transfer over the network).
                    meter._count("server_copy", source_key)
                    meter._count("open", source_key, 2)
                    with contextlib.suppress(OSError):
                        size = meter._original_stat(destination).st_size
                        meter.phases[meter._top()].bytes_server_copied += size
                    meter._warm.add(destination_key)
                elif destination_key is not None or source_key is not None:
                    meter._count("open", destination_key or source_key)
                return result

            self._patch(_winapi, "CopyFile2", metered_copy)
        original_read = os.read

        def metered_read(descriptor: int, size: int) -> bytes:
            data = original_read(descriptor, size)
            meter._read(meter._fds.get(descriptor), len(data))
            return data

        self._patch(os, "read", metered_read)
        original_write = os.write

        def metered_write(descriptor: int, data: Any) -> int:
            written = original_write(descriptor, data)
            meter._write(meter._fds.get(descriptor), written)
            return written

        self._patch(os, "write", metered_write)
        return self

    def __exit__(self, *exc: object) -> None:
        for owner, attribute, value in reversed(self._patches):
            setattr(owner, attribute, value)
        self._patches.clear()
        stack = self._stack()
        now = time.perf_counter()
        self.phases[stack[0][0]].seconds += now - stack[0][1]
        stack[0] = (stack[0][0], now)


class _MeteredFile:
    """A file object that reports the bytes it reads and writes to its meter."""

    def __init__(self, stream: Any, meter: IoMeter, key: str) -> None:
        self._stream = stream
        self._meter = meter
        self._key = key
        self._read_bytes = 0

    def read(self, *args: Any) -> Any:
        data = self._stream.read(*args)
        self._meter._read(self._key, len(data or b""))
        return data

    def read1(self, *args: Any) -> Any:
        data = self._stream.read1(*args)
        self._meter._read(self._key, len(data or b""))
        return data

    def readinto(self, buffer: Any) -> Any:
        count = self._stream.readinto(buffer)
        self._meter._read(self._key, count or 0)
        return count

    def readline(self, *args: Any) -> Any:
        data = self._stream.readline(*args)
        self._meter._read(self._key, len(data or b""))
        return data

    def write(self, data: Any) -> Any:
        count = self._stream.write(data)
        self._meter._write(self._key, count if isinstance(count, int) else len(data))
        return count

    def close(self) -> None:
        self._meter._finished_read(self._key)
        self._stream.close()

    def __iter__(self) -> Iterator[Any]:
        return iter(self.readline, b"")

    def __enter__(self) -> _MeteredFile:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._stream, name)


# -- synthetic library ----------------------------------------------------------------------


def _synthetic_mp3(path: Path, *, size_bytes: int, index: int) -> None:
    from mutagen.id3 import (
        APIC,
        COMM,
        ID3,
        TALB,
        TCON,
        TIPL,
        TIT2,
        TPE1,
        TPE2,
        TPOS,
        TRCK,
        TXXX,
        TYER,
        UFID,
    )

    from beatneat.audio.synthetic_media import mpeg_frames

    frame = mpeg_frames(layer=3, frames=1, kbps=192)
    factory = cast(Any, ID3)
    tags = factory()
    add = tags.add
    add(cast(Any, TIT2)(encoding=1, text=[f"Benchmark Song {index}"]))
    add(cast(Any, TPE1)(encoding=1, text=["Benchmark Artist"]))
    add(cast(Any, TPE2)(encoding=1, text=["Benchmark Artist"]))
    add(cast(Any, TALB)(encoding=1, text=["Benchmark Album"]))
    add(cast(Any, TRCK)(encoding=1, text=[f"{index + 1}/20"]))
    add(cast(Any, TPOS)(encoding=1, text=["1/1"]))
    add(cast(Any, TYER)(encoding=1, text=["1987"]))
    add(cast(Any, TCON)(encoding=1, text=["Rock"]))
    add(cast(Any, COMM)(encoding=1, lang="eng", desc="", text=["Benchmark comment"]))
    add(cast(Any, TIPL)(encoding=1, people=[["producer", "A Producer"], ["engineer", "B"]]))
    for description, value in (
        ("MusicBrainz Album Id", str(uuid.uuid4())),
        ("MusicBrainz Release Group Id", str(uuid.uuid4())),
        ("MusicBrainz Artist Id", str(uuid.uuid4())),
        ("MusicBrainz Album Artist Id", str(uuid.uuid4())),
    ):
        add(cast(Any, TXXX)(encoding=1, desc=description, text=[value]))
    add(cast(Any, UFID)(owner="http://musicbrainz.org", data=str(uuid.uuid4()).encode()))
    cover = b"\xff\xd8\xff\xe0" + bytes(range(256)) * 240  # ~60 KB of "JPEG"
    add(cast(Any, APIC)(encoding=0, mime="image/jpeg", type=3, desc="", data=cover))
    tags.save(path, v2_version=3)
    tag_size = path.stat().st_size
    count = max(1, (size_bytes - tag_size - 128) // len(frame))
    with path.open("ab") as stream:
        stream.write(frame * count)
        trailer = bytearray(b"TAG" + b"\x00" * 125)
        trailer[3:33] = f"Benchmark Song {index}".encode().ljust(30, b"\x00")
        trailer[97:125] = b"Ripped by a benchmark".ljust(28, b"\x00")
        trailer[126] = index + 1
        trailer[127] = 17
        stream.write(bytes(trailer))


@dataclass(frozen=True, slots=True)
class _Plan:
    path: Path
    size_bytes: int
    modified_time_ns: int
    library_root: Path
    values: Any
    target_relative: PureWindowsPath

    def document(self) -> dict[str, Any]:
        return {"path": str(self.path)}


def _fill_journal(engine: Any, events: int) -> None:
    """Fill the benchmark's own journal with ``events`` committed-looking file Apply events.

    A production journal held over 200,000 file events with about 700 MB of payloads (about
    3.3 KB each); the per-file decision lookups scale with them. The filler rows are inserted in
    one transaction with the journal's insert triggers and CHECK constraints suspended (this
    database only, a scratch copy), then the triggers are recreated exactly.
    """

    if events <= 0:
        return
    from sqlalchemy import text

    source = {"path": r"D:\Music\Filler.mp3", "size_bytes": 1, "modified_time_ns": 1}
    template = {
        "source": r"D:\Music\Filler.mp3",
        "target": r"D:\Music\Filler.mp3",
        "backup": r"D:\Recovery\Filler.mp3",
        "staged": r"D:\Music\.Filler.stage.mp3",
        "before": {**source, "sha256_hex": "0" * 64},
    }
    rows = []
    for _number in range(events):
        manifest = {"decision_id": str(uuid.uuid4()), "padding": "x" * 2800}
        payload = {**template, "manifest_document": json.dumps(manifest, sort_keys=True)}
        rows.append({"operation_id": uuid.uuid4().hex, "payload": json.dumps(payload)})
    with engine.begin() as connection:
        triggers = connection.execute(
            text(
                "SELECT name, sql FROM sqlite_master WHERE type = 'trigger' "
                "AND tbl_name = 'file_transaction_events'"
            )
        ).all()
        for name, _sql in triggers:
            connection.exec_driver_sql(f'DROP TRIGGER "{name}"')
        connection.exec_driver_sql("PRAGMA ignore_check_constraints = ON")
        connection.execute(
            text(
                "INSERT INTO file_transaction_events (operation_id, event_index, "
                "parent_operation_id, transaction_kind, event_type, payload_document, "
                "occurred_at) VALUES (:operation_id, 1, NULL, 'file_apply', "
                "'INTENT_RECORDED', :payload, '2026-01-01 00:00:00')"
            ),
            rows,
        )
        connection.exec_driver_sql("PRAGMA ignore_check_constraints = OFF")
        for _name, sql in triggers:
            connection.exec_driver_sql(sql)


def run(
    *,
    files: int,
    size_mb: float,
    work_root: Path,
    media_root: Path,
    journal_events: int = 0,
) -> dict[str, Any]:
    """Write ``files`` synthetic MP3s through the real bulk transaction; return the counts."""

    from beatneat.application.scan_service import ScanService
    from beatneat.application.write_readiness import write_refusal
    from beatneat.audio.id3_writer import ManagedID3Values
    from beatneat.audio.media import inspect_media
    from beatneat.audio.release_identity import read_musicbrainz_identifiers
    from beatneat.automation.isolated_writes import IsolatedMetadataWriter, no_move_scope
    from beatneat.automation.service import AutomationService
    from beatneat.config import AppPaths, UserSettings
    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.db.release_identity_repository import (
        RELEASE_IDS_CANDIDATE_PREFIX,
        record_release_ids_decision,
    )
    from beatneat.db.settings_repository import UserSettingsRepository
    from beatneat.domain.release_identity import MusicBrainzTags
    from beatneat.domain.scope import OperationScope, ScanRoot

    library = media_root / "Music"
    from beatneat.application.recovery_root_names import RecoveryRootName

    backups = media_root / RecoveryRootName.LEGACY
    library.mkdir(parents=True)
    backups.mkdir(parents=True)
    paths = []
    for index in range(files):
        album = library / "Benchmark Artist" / f"Album {index % 4}"
        album.mkdir(parents=True, exist_ok=True)
        path = album / f"{index + 1:02d} Benchmark Song {index}.mp3"
        _synthetic_mp3(path, size_bytes=int(size_mb * 1_000_000), index=index)
        paths.append(path)
    app_paths = AppPaths.from_base(work_root / "app")
    for directory in (app_paths.data_dir, app_paths.cache_dir, app_paths.log_dir):
        directory.mkdir(parents=True, exist_ok=True)
    engine = create_database(app_paths.database_path)
    try:
        factory = create_session_factory(engine)
        settings = UserSettings(
            backup_directory=str(backups),
            backup_strategy="database_history",
            path_update_mode="keep_current",
        )
        with factory.begin() as session:
            UserSettingsRepository(session).save(settings)
        ScanService(factory, inspector=inspect_media).scan(
            OperationScope(roots=(ScanRoot(library, recursive=True),))
        )
        _fill_journal(engine, journal_events)
    finally:
        engine.dispose()

    service = AutomationService.open(app_paths)
    meter = IoMeter([media_root])
    try:
        import beatneat.application.bulk_metadata_mutation as bulk_module
        import beatneat.application.metadata_mutation as mutation_module
        import beatneat.automation.isolated_writes as isolated_module
        from beatneat.application.file_projection import FileProjectionService
        from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
        from beatneat.db.file_transaction_repository import FileTransactionEventStore

        started = time.perf_counter()
        with meter:
            for owner, attribute, name in (
                (isolated_module, "capture_source_identity", "prepare_identity"),
                (isolated_module, "build_collision_safe_mutation_manifest", "prepare_manifest"),
                (
                    FileTransactionEventStore,
                    "latest_blocking_apply_for_decision",
                    "decision_lookup",
                ),
                (mutation_module, "_identity_from_open_handle", "source_hash"),
                (FileTransactionEventStore, "require_apply_authority", "journal"),
                (FileTransactionEventStore, "append", "journal"),
                (BulkFileTransactionEventStore, "append", "journal"),
                (mutation_module, "_create_or_reuse_verified_backup", "backup"),
                (mutation_module.MetadataMutationExecutor, "_tag_before_state", "before_state"),
                (mutation_module, "stage_id3_copy", "stage"),
                (mutation_module, "_fsync_file", "fsync"),
                (mutation_module, "_identity", "hash"),
                (mutation_module, "_replace_current_path_with_retry", "replace"),
                (mutation_module, "_apply_case_only_rename", "case_rename"),
                (mutation_module, "_assert_no_reparse_components", "reparse_check"),
                (FileProjectionService, "project", "projection"),
                (isolated_module, "release_committed_backup", "release_backup"),
            ):
                meter.wrap_phase(owner, attribute, name)
            meter.wrap_forgetting(mutation_module.MetadataMutationExecutor, "apply")
            del bulk_module

            def plan_one(path: Path) -> _Plan:
                # The repair previews' per-file steps (release-ids ``_plan_file``).
                stat = path.stat()
                inspection = inspect_media(path)
                read_musicbrainz_identifiers(path)
                path.stat()
                metadata = inspection.metadata
                values = ManagedID3Values(
                    title=metadata.title or "",
                    artist="; ".join(metadata.artists),
                    album_artist=metadata.album_artist,
                    album=metadata.album,
                    track_number=metadata.track_number,
                    track_total=metadata.track_total,
                    disc_number=metadata.disc_number,
                    disc_total=metadata.disc_total,
                    date=metadata.date,
                    genre=metadata.genre,
                    composer=None,
                    producer=None,
                    publisher=None,
                    musicbrainz=MusicBrainzTags(album_id=(str(uuid.uuid4()),)),
                )
                refusal = write_refusal(path, values=values, rehearse=True)
                if refusal is not None:
                    raise RuntimeError(f"benchmark file refused: {refusal.document(path)}")
                return _Plan(
                    path=path,
                    size_bytes=stat.st_size,
                    modified_time_ns=stat.st_mtime_ns,
                    library_root=library,
                    values=values,
                    target_relative=PureWindowsPath(*path.relative_to(library).parts),
                )

            with meter.phase("plan"):
                try:  # 0.7.57 plans read in bounded parallel lanes; earlier builds serially
                    from beatneat.application.batch_reads import ordered_reads
                except ImportError:
                    plans = [plan_one(path) for path in paths]
                else:
                    plans = list(ordered_reads(plan_one, paths))

            def record(
                session: Any, plan: Any, batch_id: str, decision_id: str, candidate_id: str
            ) -> None:
                record_release_ids_decision(
                    session,
                    path=plan.path,
                    values=plan.values,
                    batch_id=batch_id,
                    decision_id=decision_id,
                    candidate_id=candidate_id,
                )

            writer = IsolatedMetadataWriter(
                service,
                candidate_prefix=RELEASE_IDS_CANDIDATE_PREFIX,
                record_decision=record,
                move_scope=no_move_scope,
            )
            write_started = time.perf_counter()
            outcome = writer.write_isolating(plans, backups, service._settings(), None)
            write_seconds = time.perf_counter() - write_started
        elapsed = time.perf_counter() - started
    finally:
        service.close()
    written = len(outcome.written["files"])
    if written != files or outcome.failed_files:
        raise RuntimeError(f"benchmark write incomplete: {outcome.failure_details()}")
    return _report(meter, files=files, size_mb=size_mb, elapsed=elapsed, write=write_seconds)


def _report(
    meter: IoMeter, *, files: int, size_mb: float, elapsed: float, write: float
) -> dict[str, Any]:
    size = size_mb * 1_000_000
    phases: dict[str, Any] = {}
    totals = PhaseCounts()
    write_phases = PhaseCounts()
    modeled_total = modeled_write = 0.0
    lanes = min(PARALLEL_LANES, files)
    for name in sorted(meter.phases):
        counts = meter.phases[name]
        planning = name.startswith(("plan", "parallel/plan"))
        # Reads on worker threads overlap: their share time is divided among the lanes.
        modeled = counts.modeled_share_seconds(SHARE_COSTS) / (
            lanes if name.startswith("parallel") else 1
        )
        modeled_total += modeled
        modeled_write += 0.0 if planning else modeled
        for target in (totals,) + (() if planning else (write_phases,)):
            target.seconds += counts.seconds
            target.ops.update(counts.ops)
            target.bytes_cold += counts.bytes_cold
            target.bytes_warm += counts.bytes_warm
            target.bytes_written += counts.bytes_written
            target.bytes_server_copied += counts.bytes_server_copied
        phases[name] = _per_file(counts, files, size, modeled=modeled)
    return {
        "files": files,
        "size_mb": size_mb,
        "elapsed_seconds": round(elapsed, 3),
        "write_seconds": round(write, 3),
        "share_costs": SHARE_COSTS,
        "per_file": {
            "phases": phases,
            "write_total": _per_file(write_phases, files, size, modeled=modeled_write),
            "total": _per_file(totals, files, size, modeled=modeled_total),
        },
    }


def _per_file(counts: PhaseCounts, files: int, size: float, *, modeled: float) -> dict[str, Any]:
    return {
        "local_seconds": round(counts.seconds / files, 4),
        "modeled_share_seconds": round(modeled / files, 4),
        "ops": {name: round(value / files, 2) for name, value in sorted(counts.ops.items())},
        "full_file_reads_cold": round(counts.bytes_cold / files / size, 2),
        "full_file_reads_warm": round(counts.bytes_warm / files / size, 2),
        "full_file_writes": round(counts.bytes_written / files / size, 2),
        "full_file_server_copies": round(counts.bytes_server_copied / files / size, 2),
    }


def _arguments(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--files", type=int, default=16)
    parser.add_argument("--size-mb", type=float, default=5.5)
    parser.add_argument("--media-root", type=Path, default=None)
    parser.add_argument("--journal-events", type=int, default=0)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--keep", action="store_true")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    arguments = _arguments(argv)
    if not 2 <= arguments.files <= 256:
        raise SystemExit("--files takes 2-256 (one bulk write).")
    work = Path(tempfile.mkdtemp(prefix="mp3-cleaner-bench-"))
    run_id = uuid.uuid4().hex[:8]
    media_root = (arguments.media_root or work) / f"bench-media-{run_id}"
    try:
        result = run(
            files=arguments.files,
            size_mb=arguments.size_mb,
            work_root=work,
            media_root=media_root,
            journal_events=arguments.journal_events,
        )
    finally:
        if not arguments.keep:
            shutil.rmtree(media_root, ignore_errors=True)
            shutil.rmtree(work, ignore_errors=True)
    text = json.dumps(result, indent=2)
    if arguments.output is not None:
        arguments.output.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
