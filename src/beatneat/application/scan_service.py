"""Read-only scan service for scoped supported-media inventory."""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, is_dataclass, replace
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any, Literal, Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from beatneat.application.audio_integrity import AUDIT_VERSION, zero_length_audit_document
from beatneat.application.batch_reads import ordered_reads
from beatneat.application.cover_fact_reader import facts_from_inspection
from beatneat.application.gui_yield import pause_for_gui
from beatneat.application.library_coverage import record_completed_scan
from beatneat.application.metadata_mutation import MetadataMutationError, capture_file_identity
from beatneat.application.parallel_work import (
    file_read_processes,
    ordered_map,
    read_lanes,
    read_slot,
)
from beatneat.application.playlist_audio_facts import inspect_with_playlist_tags
from beatneat.application.volume_reachability import (
    unreachable_failure,
    volume_answers_cached,
    volume_root,
)
from beatneat.audio.id3_reader import InspectionResult
from beatneat.audio.media import inspect_media
from beatneat.audio.unsupported_audio import sniff_unsupported
from beatneat.db.cover_facts_repository import store_scanned_in_session
from beatneat.db.engine import SessionFactory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.recent_file_changes import (
    FormatExportProofs,
    format_export_journal_tip,
    format_export_proofs,
    pending_write_proofs,
)
from beatneat.db.repositories import (
    InventoryRecord,
    InventoryRepository,
    RootRepository,
    ScanJobRepository,
    ScannedFile,
    normalize_path,
)
from beatneat.db.unsupported_media_repository import UnsupportedMediaRepository
from beatneat.domain.cover_facts import CoverFacts
from beatneat.domain.library import channel_count_current, metadata_inspection_current
from beatneat.domain.scope import OperationScope, ScanRoot
from beatneat.domain.transient_errors import is_transient_message
from beatneat.filesystem.discovery import discover_media_entries

_LOGGER = logging.getLogger(__name__)


class CancellationToken(Protocol):
    """Minimal cancellation protocol shared by CLI/UI callers."""

    def is_cancelled(self) -> bool:
        """Return whether the current scan should stop at the next safe point."""


@dataclass(frozen=True, slots=True)
class ScanProgress:
    """Progress event emitted after a file has been persisted."""

    files_seen: int
    current_path: Path | None
    message: str
    phase: Literal["reading", "missing", "playlists"] = "reading"
    step_done: int = 0
    step_total: int | None = None


@dataclass(frozen=True, slots=True)
class ScanResult:
    """Summary of a completed or cancelled read-only scan."""

    files_seen: int
    errors: int
    job_id: str
    cancelled: bool = False
    reconciled_unavailable: int = 0
    # 0.7.98 part B: the audio files of formats BeatNeat does not read the scan
    # listed (``scan_unsupported_audio``), how many of them are empty, and the 0-byte Library
    # files it recorded a ``zero_length`` audit for (``zero_length_audio_report``).
    unsupported_audio: int = 0
    unsupported_zero_length: int = 0
    zero_length_recorded: int = 0
    # 0.8.14: the files whose cover facts the inspection recorded
    # (``cover_facts_at_scan``).
    cover_facts_recorded: int = 0
    unavailable_roots: int = 0


type Inspector = Callable[[Path], object]
type ProgressCallback = Callable[[ScanProgress], None]


ROOT_UNAVAILABLE = "Root unavailable during read-only scan."
DEFAULT_BATCH_SIZE = 1000
DEFAULT_PROGRESS_EVERY = 1000
# 0.8.35 (part QD): the files a scan with lanes or worker processes prepares ahead of the one it
# persists (their stats, unchanged checks and inspections). 0.8.36 (part RC): every scan, one
# inventory query per block for the stored sizes and dates.
READ_AHEAD = 256
# 0.8.36 (part RC): a file whose listed modification time is this recent (or this far in the
# future) is asked about again: a folder listing can lag a write that is still going on.
LISTED_RECENT_NS = 60 * 1_000_000_000
# 0.8.36 (part RC): while only unchanged files pass, the scan's progress is committed at most
# this often (a commit waits for the disk); a write is committed as before.
PROGRESS_COMMIT_SECONDS = 2.0
# 0.8.37 (part SC): the inspected files a scan records together (one query for their stored rows
# and one flush; written one by one each took about 3 ms of the ORM's own work). Every commit
# records the files before it first, so a commit holds exactly what it held before.
SCAN_WRITE_BATCH = 128
_UNCHANGED_STATUSES = frozenset({"ok", "no_id3", "no_tags"})
# What the unchanged check reads of a stored row: its size, modification time, status,
# inspection version, playing time, bit rate and channels.
type _Stored = tuple[int, int, str, int | None, float | None, int | None, str, int | None]


@dataclass(frozen=True, slots=True)
class _Prepared:
    """One discovered file, ready for the scan's loop: its stat (or why there is none), whether
    the inventory already holds it unchanged, and its inspection (the inspector's result, or
    its exception raised)."""

    path: Path
    stat: os.stat_result | None
    stat_error: OSError | None
    unchanged: bool
    inspection: Callable[[], object]
    # The cover facts a worker process already worked out from the inspection
    # (:data:`COVER_FACTS_HERE`: work them out here; :data:`COVER_FACTS_FAILED`: they failed).
    cover_facts: object = None
    # 0.8.36 (part RC): the file's normalized path (worked out once).
    key: str = ""
    verified_export: bool = False
    matched: InventoryRecord | None = None
    same_frames: bool = False


@dataclass(frozen=True, slots=True)
class _PendingWrite:
    """One inspected file waiting to be recorded (0.8.37, part SC): its row's values, the cover
    facts to store after it (None: none) and whether it gets the zero-length audit."""

    scanned: ScannedFile
    cover_facts: CoverFacts | None
    zero_length: bool


def _matches_export(
    path: Path, key: str, attributes: os.stat_result, proofs: FormatExportProofs
) -> bool:
    digests = {
        digest
        for modified, digest in proofs.get((key, attributes.st_size), ())
        if modified is None or modified == attributes.st_mtime_ns
    }
    if not digests:
        return False
    try:
        identity = capture_file_identity(path)
    except (OSError, MetadataMutationError):
        return False
    return (
        identity.size_bytes == attributes.st_size
        and identity.modified_time_ns == attributes.st_mtime_ns
        and identity.sha256_hex in digests
    )


def _recording_evidence(
    session: Session, paths: Sequence[Path], stored: Mapping[str, _Stored]
) -> tuple[dict[str, InventoryRecord], dict[str, bytes]]:
    """Load one scan block. Both saved payload checks must match the previous snapshot."""
    import json

    from beatneat.application.file_checks import check_version
    from beatneat.db.file_comparisons import path_key

    records: dict[str, InventoryRecord] = {}
    for row in InventoryRepository(session).get_by_paths(paths):
        if row is None:
            continue
        key = normalize_path(row.path)
        previous = stored.get(key)
        if previous and previous[:2] == (row.size_bytes, row.modified_time_ns):
            records[key] = row
    if not records:
        return {}, {}
    # The left joins probe the two primary keys. Check the binary path key before
    # trusting a Duplicates result, and never fall back from malformed memory.
    rows = session.connection().exec_driver_sql(
        """
        SELECT i.normalized_path, m.check_version, m.result, c.path_key, c.audio_version,
               c.audio_sha256, i.id, i.size_bytes, i.modified_time_ns
        FROM inventory_records AS i
        LEFT JOIN file_check_memory AS m ON m.normalized_path = i.normalized_path
          AND m.check_kind = 'audio_payload' AND m.size_bytes = i.size_bytes
          AND m.modified_time_ns = i.modified_time_ns
        LEFT JOIN file_comparisons AS c ON c.inventory_record_id = i.id
          AND c.size_bytes = i.size_bytes AND c.modified_time_ns = i.modified_time_ns
        WHERE i.normalized_path IN (SELECT value FROM json_each(?))
        """,
        (json.dumps(list(records)),),
    )
    digests: dict[str, bytes] = {}
    for key, version, saved, hashed, audio_version, digest, song, size, modified in rows:
        record = records[key]
        if (record.id, record.size_bytes, record.modified_time_ns) != (song, size, modified):
            continue
        expected = check_version("audio_payload", key)
        if saved and version == expected:
            try:
                digest = bytes.fromhex(json.loads(saved)["digest"])
            except (KeyError, ValueError, TypeError, RecursionError):
                continue
        elif audio_version != expected or hashed != path_key(key):
            continue
        if isinstance(digest, bytes) and len(digest) == 32:
            digests[key] = digest
    return records, digests


def _stat_outcome(path: Path) -> os.stat_result | OSError:
    """``path.stat()``, or its error (a lane's read of the share)."""

    try:
        with read_slot():
            return path.stat()
    except OSError as error:
        return error


def _unchanged_by(stored: _Stored | None, path: Path, size_bytes: int, modified_ns: int) -> bool:
    """Whether the inventory holds ``path`` unchanged at this size and modification time (the
    unchanged check of every scan, over a stored row's facts)."""

    if stored is None:
        return False
    size, modified, status, version, duration, bitrate, _review, channels = stored
    return (
        size == size_bytes
        and modified == modified_ns
        and status in _UNCHANGED_STATUSES
        and metadata_inspection_current(version, path)
        and channel_count_current(version, path, channels)
        # ``_bitrate_derivable``: a row read before 0.7.58 without a bit rate is read again.
        and not (duration is not None and duration > 0 and (bitrate is None or bitrate <= 0))
    )


def _listing_trusted(listed: os.stat_result | None, now_ns: int) -> bool:
    """A folder listing's stat the unchanged check may use instead of asking the file again
    (0.8.36, part RC): one with a modification time older than :data:`LISTED_RECENT_NS`."""

    return listed is not None and abs(now_ns - listed.st_mtime_ns) >= LISTED_RECENT_NS


def _writes_pending(session: Session) -> bool:
    """Whether the session holds a write not yet committed (0.8.36, part RC)."""

    if session.new or session.dirty or session.deleted:
        return True
    try:
        raw = session.connection().connection.dbapi_connection
    except Exception:  # no plain connection to ask: commit as before
        return True
    return bool(getattr(raw, "in_transaction", True))


class _CommitClock:
    """When a scan last committed (0.8.36, part RC)."""

    def __init__(self) -> None:
        self.last = time.monotonic()

    def due(self, session: Session) -> bool:
        """A commit is due: something was written, or progress waited long enough."""

        return time.monotonic() - self.last >= PROGRESS_COMMIT_SECONDS or _writes_pending(session)

    def committed(self) -> None:
        self.last = time.monotonic()


COVER_FACTS_HERE = object()
COVER_FACTS_FAILED = "cover_facts_failed"


def _inspection_outcome(
    inspector: Callable[[Path], object], cover_facts: bool, path: Path
) -> tuple[bool, object, object]:
    """(True, the inspection, its cover facts) or (False, the exception it raised, None):
    worked in a worker process, raised in the scan's loop exactly where the inspection ran
    before. With ``cover_facts`` the facts are worked out here from the picture the inspection
    kept (one decode), and the picture's bytes stay in the worker."""

    try:
        raw = inspector(path)
    except Exception as error:
        return False, error, None
    if not cover_facts:
        return True, raw, COVER_FACTS_HERE
    try:
        facts = facts_from_inspection(raw, ScanService._inspection_mapping(raw))
    except Exception:  # the same outcome as in the loop: no facts stored, the scan goes on
        return True, raw, COVER_FACTS_FAILED
    if getattr(raw, "front_cover", None) is not None and is_dataclass(raw):
        raw = replace(raw, front_cover=None)  # type: ignore[type-var]
    return True, raw, facts


def _outcome_reader(outcome: tuple[bool, object, object]) -> Callable[[], object]:
    def read() -> object:
        ok, value, _facts = outcome
        if not ok:
            raise value if isinstance(value, BaseException) else RuntimeError(str(value))
        return value

    return read


RESUMABLE_JOB_STATUSES = {"queued", "interrupted"}


def _stop_requested(token: object) -> bool:
    """0.8.22: the token asked the scan to stop after its current batch (Stop), not to
    cancel it; such a scan is left ``interrupted`` so Continue resumes it."""

    check = getattr(token, "should_stop_after_current", None)
    return bool(callable(check) and check())


def _hold_while_paused(token: object) -> None:
    """0.8.22: a paused scan waits here, between two committed batches."""

    checkpoint = getattr(token, "checkpoint", None)
    if callable(checkpoint):
        checkpoint()


TERMINAL_JOB_STATUSES = {"completed", "cancelled", "failed"}


def scan_setting_options(settings: Any) -> dict[str, bool]:
    """The keyword arguments the user's settings give a scan (0.7.98 part B): the
    unsupported-audio list (``scan_unsupported_audio``) and the zero-length audit
    (``zero_length_audio_report``); 0.8.14: the cover facts at inspection
    (``cover_facts_at_scan``)."""

    return {
        "list_unsupported_audio": getattr(settings, "scan_unsupported_audio", "list") == "list",
        "zero_length_at_scan": (
            getattr(settings, "zero_length_audio_report", "at_scan") == "at_scan"
        ),
        "cover_facts_at_scan": getattr(settings, "cover_facts_at_scan", "record") == "record",
        "include_hidden_folders": bool(getattr(settings, "scan_hidden_folders", False)),
    }


class ScanService:
    """Coordinate scoped discovery, read-only inspection, and batched DB upserts."""

    def __init__(
        self,
        session_factory: SessionFactory,
        *,
        inspector: Inspector,
        batch_size: int = DEFAULT_BATCH_SIZE,
        progress_every: int = DEFAULT_PROGRESS_EVERY,
        list_unsupported_audio: bool = True,
        zero_length_at_scan: bool = True,
        cover_facts_at_scan: bool = False,
        include_hidden_folders: bool = False,
        processes: int = 1,
        read_lanes: int = 1,
        playlist_index_full_listing_days: int | None = None,
        playlist_index_check_after_scan: bool = False,
        recording_settings: Any = None,
        report_finishing: bool = False,
    ) -> None:
        """0.7.98 part B: ``list_unsupported_audio`` (``scan_unsupported_audio`` =
        ``list``) records the audio files of formats BeatNeat does not read in
        ``unsupported_media_files``; ``zero_length_at_scan`` (``zero_length_audio_report`` =
        ``at_scan``) records a ``zero_length`` integrity audit for every 0-byte Library file, so
        it is a damaged source at once (otherwise empty FLACs sat as inventory errors).

        0.8.14: ``cover_facts_at_scan`` (``cover_facts_at_scan`` = ``record``) records
        the cover facts of each inspected file from the tag the inspection loaded anyway: an
        ID3 front cover's (one decode for its difference hash), or "no picture" for a file
        without one; nothing more is read (``inspect_media`` keeps the front cover).

        0.8.35 (part QD): ``processes`` worker processes inspect the changed files and
        ``read_lanes`` threads read the files' stats ahead of the loop (``_prepared``); 1 and 1,
        the defaults, read one file at a time as before. ``for_settings`` takes them from
        ``worker_processes`` and ``nas_read_lanes``.

        0.8.61 (part playlist-index): ``playlist_index_full_listing_days`` (None: off) makes a
        completed scan of whole folders list every library folder for the playlist index when
        the index is empty or its full listing is older than that many days
        (``application/playlist_index.py``), so the next rename Apply does not.

        0.8.64: ``playlist_index_check_after_scan`` (Check for new playlists other than Before
        each Apply) makes it check every folder after each completed scan, due or not, as a
        background check (``application/playlist_check.py``)."""

        if batch_size < 1:
            raise ValueError("batch_size must be at least 1.")
        if progress_every < 1:
            raise ValueError("progress_every must be at least 1.")
        self._session_factory = session_factory
        self._inspector = inspector
        self._recording_settings = recording_settings
        self._batch_size = batch_size
        self._progress_every = progress_every
        self._list_unsupported_audio = list_unsupported_audio
        self._zero_length_at_scan = zero_length_at_scan
        self._cover_facts_at_scan = cover_facts_at_scan
        self._include_hidden_folders = include_hidden_folders
        self._processes = max(1, int(processes))
        self._read_lanes = max(1, int(read_lanes))
        self._playlist_index_days = playlist_index_full_listing_days
        self._playlist_check_after_scan = playlist_index_check_after_scan
        self._report_finishing = report_finishing

    @classmethod
    def for_settings(
        cls,
        session_factory: SessionFactory,
        settings: Any,
        *,
        inspector: Inspector,
        **options: Any,
    ) -> ScanService:
        """A scan that follows the user's settings (0.7.98 part B: the unsupported-audio list
        and the zero-length audit; the batch size unless given)."""

        options.setdefault(
            "batch_size", int(getattr(settings, "scan_batch_size", DEFAULT_BATCH_SIZE))
        )
        # 0.8.35 (part QD): worker processes and the share's read lanes (machine-local).
        options.setdefault("processes", file_read_processes(settings))
        options.setdefault("read_lanes", read_lanes(settings))
        # 0.8.61 (part playlist-index): a due full listing of the playlist index after a scan.
        if getattr(settings, "playlist_files_follow_changes", False) and getattr(
            settings, "playlist_index_enabled", False
        ):
            options.setdefault(
                "playlist_index_full_listing_days",
                int(getattr(settings, "playlist_index_full_listing_days", 7)),
            )
            # 0.8.64: outside Before each Apply, every completed scan checks the whole library.
            options.setdefault(
                "playlist_index_check_after_scan",
                getattr(settings, "playlist_index_check_mode", "background") != "each_apply",
            )
        return cls(
            session_factory,
            inspector=inspector,
            recording_settings=settings,
            **scan_setting_options(settings),
            **options,
        )

    def scan(
        self,
        scope: OperationScope,
        *,
        after_write: bool = False,
        progress_callback: ProgressCallback | None = None,
        cancellation_token: CancellationToken | None = None,
    ) -> ScanResult:
        """Scan a scope without mutating source files.

        Database writes are committed in bounded batches. That keeps restart behavior
        predictable and prevents a large library scan from holding one huge transaction.
        """
        with self._session_factory() as session:
            jobs = ScanJobRepository(session)
            job = jobs.create_queued(scope, after_write=after_write)
            claimed = jobs.claim_running(job.id)
            if claimed is None:
                raise RuntimeError("Newly queued scan job could not be claimed.")
            session.commit()

        try:
            return self._execute_job(
                scope,
                job_id=job.id,
                progress_callback=progress_callback,
                cancellation_token=cancellation_token,
            )
        except Exception as exc:
            self._mark_job_failed_safely(job.id, str(exc))
            raise

    def resume(
        self,
        job_id: str,
        *,
        progress_callback: ProgressCallback | None = None,
        cancellation_token: CancellationToken | None = None,
    ) -> ScanResult:
        """Resume a queued or interrupted durable job from its frozen scope snapshot."""
        with self._session_factory() as session:
            job = ScanJobRepository(session).get(job_id)
            if job is None:
                raise ValueError(f"Unknown scan job: {job_id}")
            if job.status in TERMINAL_JOB_STATUSES:
                raise ValueError(
                    f"Cannot resume terminal scan job {job_id} with status '{job.status}'."
                )
            if job.status not in RESUMABLE_JOB_STATUSES:
                raise ValueError(
                    f"Cannot resume scan job {job_id} with status '{job.status}'; "
                    "expected queued or interrupted."
                )
        try:
            scope = _operation_scope_from_snapshot(job.scope_snapshot)
        except Exception as exc:
            self._mark_job_failed_safely(job_id, str(exc))
            raise

        with self._session_factory() as session:
            claimed = ScanJobRepository(session).claim_running(job_id)
            if claimed is None:
                session.rollback()
                raise ValueError(
                    f"Cannot resume scan job {job_id}; another executor already claimed it."
                )
            session.commit()

        try:
            return self._execute_job(
                scope,
                job_id=job_id,
                progress_callback=progress_callback,
                cancellation_token=cancellation_token,
                initial_files_seen=claimed.files_seen,
                initial_files_completed=claimed.files_completed,
                initial_errors=claimed.error_count,
                initial_last_error=claimed.last_error,
            )
        except Exception as exc:
            self._mark_job_failed_safely(job_id, str(exc))
            raise

    def _recover_before_scan(
        self,
        scope: OperationScope,
        token: CancellationToken | None = None,
        *,
        only: frozenset[str] | None = None,
    ) -> frozenset[str]:
        """Project verified writes before comparing their new size and time to inventory.

        Returns the changes that could not be recorded: the scan reads their songs itself, then
        looks at ``only`` these once more, because the Library now shows what they hold."""
        from beatneat.application.artwork_projection import ArtworkProjectionService
        from beatneat.application.file_projection import FileProjectionService

        selected = set(scope.selected_files)

        def includes(value: object) -> bool:
            if not isinstance(value, str):
                return False
            path = Path(value)
            return path in selected or any(
                path.parent == root.path or (root.recursive and path.is_relative_to(root.path))
                for root in scope.roots
            )

        # These services verify the current bytes against the receipt. A different
        # file still goes through ordinary outside-change detection.
        refused: frozenset[str] = frozenset()
        for service in (FileProjectionService, ArtworkProjectionService):
            try:
                summary = service(session_factory=self._session_factory).recover_pending(
                    includes=includes,
                    cancelled=token.is_cancelled if token is not None else None,
                    only=only,
                )
                refused |= summary.refused
            except Exception:
                _LOGGER.exception("Scan recovery failed for %s", service.__name__)
        return refused

    def _execute_job(
        self,
        scope: OperationScope,
        *,
        job_id: str,
        progress_callback: ProgressCallback | None,
        cancellation_token: CancellationToken | None,
        initial_files_seen: int = 0,
        initial_files_completed: int = 0,
        initial_errors: int = 0,
        initial_last_error: str | None = None,
    ) -> ScanResult:
        refused: frozenset[str] = frozenset()
        if cancellation_token is None or not cancellation_token.is_cancelled():
            refused = self._recover_before_scan(scope, cancellation_token) or refused
        files_seen = initial_files_seen
        errors = initial_errors
        files_completed = initial_files_completed
        files_since_commit = 0
        last_progress_emitted = -1
        last_file_error = initial_last_error
        seen_normalized_paths: set[str] = set()
        # 0.7.98 part B: the unsupported audio files and the 0-byte files seen.
        unsupported_seen: set[str] = set()
        unsupported_empty = 0
        zero_length_recorded = 0
        cover_facts_recorded = 0
        clock = _CommitClock()
        pending: list[_PendingWrite] = []

        with self._session_factory() as session:
            roots = RootRepository(session)
            inventory = InventoryRepository(session)
            jobs = ScanJobRepository(session)

            def record_pending() -> None:
                """0.8.37 (part SC): record the inspected files waiting (their rows in one
                batch, then each one's cover facts and zero-length audit, in order)."""

                nonlocal cover_facts_recorded, zero_length_recorded
                if not pending:
                    return
                batch = list(pending)
                pending.clear()
                inventory.record_scanned_files([entry.scanned for entry in batch])
                for entry in batch:
                    scanned = entry.scanned
                    if entry.cover_facts is not None:
                        cover_facts_recorded += self._store_cover_facts(
                            session,
                            scanned.path,
                            scanned.size_bytes,
                            scanned.modified_time_ns,
                            entry.cover_facts,
                        )
                    if entry.zero_length:
                        zero_length_recorded += self._record_zero_length(
                            inventory, scanned.path, scanned.modified_time_ns
                        )

            jobs.update_progress(
                job_id,
                files_seen=files_seen,
                files_completed=files_completed,
                error_count=errors,
            )
            unavailable_roots = 0
            for root in scope.roots:
                if root.path.is_dir():
                    roots.upsert_root(root, available=True)
                    roots.mark_scan_started(root)
                else:
                    unavailable_roots += 1
                    roots.upsert_root(
                        root,
                        available=False,
                        error_message=ROOT_UNAVAILABLE,
                    )
            session.commit()
            session.expunge_all()

            def finish_cancelled() -> ScanResult:
                record_pending()
                self._commit_progress(
                    session,
                    jobs,
                    job_id,
                    files_seen=files_seen,
                    files_completed=files_completed,
                    errors=errors,
                    last_error=last_file_error,
                    clock=clock,
                )
                self._emit_final_progress(
                    progress_callback,
                    files_seen=files_seen,
                    current_path=None,
                    last_progress_emitted=last_progress_emitted,
                )
                self._finish_job(
                    session,
                    jobs,
                    roots,
                    scope,
                    job_id=job_id,
                    # 0.8.22: Stop (a stop after the current batch) leaves the scan
                    # resumable for Continue; a cancel (closing the window) ends it.
                    status="interrupted" if _stop_requested(cancellation_token) else "cancelled",
                    files_seen=files_seen,
                    files_completed=files_completed,
                    errors=errors,
                    last_error=last_file_error,
                )
                return ScanResult(
                    files_seen=files_seen,
                    errors=errors,
                    job_id=job_id,
                    cancelled=True,
                )

            unsupported = UnsupportedMediaRepository(session)

            def list_unsupported(path: Path) -> None:
                nonlocal unsupported_empty
                key = normalize_path(path)
                if key in unsupported_seen:
                    return
                try:
                    found = path.stat()
                except OSError:
                    return
                unsupported_seen.add(key)
                content = "empty" if found.st_size == 0 else sniff_unsupported(path)
                if found.st_size == 0:
                    unsupported_empty += 1
                unsupported.upsert(
                    path=path,
                    size_bytes=found.st_size,
                    modified_time_ns=found.st_mtime_ns,
                    content=content,
                    scan_job_id=job_id,
                )

            # 0.8.36 (part RC): each file with its folder listing's stat (Windows), the listings
            # read ahead in ``read_lanes`` threads.
            discovered = discover_media_entries(
                scope,
                cancellation_token=cancellation_token,
                on_unsupported=list_unsupported if self._list_unsupported_audio else None,
                listing_lanes=self._read_lanes,
                include_hidden_folders=self._include_hidden_folders,
            )
            # 0.8.35 (part QD): each file's stat, unchanged check and inspection, prepared in
            # order (ahead, in thread lanes and worker processes, for a scan with them).
            for prepared in self._prepared(
                discovered, session, before_block=record_pending, refused=refused
            ):
                path = prepared.path
                if cancellation_token is not None and cancellation_token.is_cancelled():
                    return finish_cancelled()

                files_seen += 1
                seen_normalized_paths.add(prepared.key or normalize_path(path))
                if prepared.stat is None:
                    exc = prepared.stat_error or OSError(f"Could not read {path}")
                    last_file_error = str(exc)
                    errors += 1
                    if not unreachable_failure(path, exc):
                        # 0.7.93: a file whose volume does not answer
                        # (a NAS outage) keeps its row; only a real read failure is recorded.
                        record_pending()
                        self._persist_file_error(inventory, path, 0, 0, str(exc))
                    files_completed += 1
                    files_since_commit = self._file_recorded(
                        session,
                        jobs,
                        job_id,
                        files_since_commit=files_since_commit,
                        files_seen=files_seen,
                        files_completed=files_completed,
                        errors=errors,
                        last_error=last_file_error,
                        clock=clock,
                        before_commit=record_pending,
                    )
                    last_progress_emitted = self._emit_throttled_progress(
                        session,
                        jobs,
                        job_id,
                        clock,
                        progress_callback,
                        files_since_commit=files_since_commit,
                        files_seen=files_seen,
                        files_completed=files_completed,
                        errors=errors,
                        last_error=last_file_error,
                        current_path=path,
                        last_progress_emitted=last_progress_emitted,
                        before_commit=record_pending,
                    )
                    if last_progress_emitted == files_seen:
                        files_since_commit = 0
                    continue

                stat = prepared.stat
                if prepared.unchanged:
                    files_completed += 1
                    files_since_commit = self._file_recorded(
                        session,
                        jobs,
                        job_id,
                        files_since_commit=files_since_commit,
                        files_seen=files_seen,
                        files_completed=files_completed,
                        errors=errors,
                        last_error=last_file_error,
                        clock=clock,
                        before_commit=record_pending,
                    )
                    last_progress_emitted = self._emit_throttled_progress(
                        session,
                        jobs,
                        job_id,
                        clock,
                        progress_callback,
                        files_since_commit=files_since_commit,
                        files_seen=files_seen,
                        files_completed=files_completed,
                        errors=errors,
                        last_error=last_file_error,
                        current_path=path,
                        last_progress_emitted=last_progress_emitted,
                        before_commit=record_pending,
                    )
                    if last_progress_emitted == files_seen:
                        files_since_commit = 0
                    continue

                try:
                    raw = prepared.inspection()
                    inspected = self._inspection_mapping(raw)
                    if _unreachable_inspection(path, inspected):
                        # 0.7.93: read during an outage: the row keeps
                        # what it said; the next scan reads the file again.
                        last_file_error = str(inspected.get("error_message"))
                        errors += 1
                    else:
                        # 0.8.37 (part SC): the row's values and cover facts are worked out
                        # here (a value that cannot be read fails this file, as before) and
                        # recorded with the next batch (``record_pending``), before any commit.
                        pending.append(
                            _PendingWrite(
                                ScannedFile(
                                    path,
                                    stat.st_size,
                                    stat.st_mtime_ns,
                                    self._inspected_fields(inspected),
                                    raw.custom_tag_values
                                    if (
                                        isinstance(raw, InspectionResult)
                                        and raw.custom_tag_identity
                                        == (stat.st_size, stat.st_mtime_ns)
                                    )
                                    else None,
                                    verified_export=prepared.verified_export,
                                    matched=prepared.matched,
                                    same_frames=prepared.same_frames,
                                ),
                                self._cover_facts_of(raw, inspected, prepared.cover_facts)
                                if self._cover_facts_at_scan
                                else None,
                                stat.st_size == 0 and self._zero_length_at_scan,
                            )
                        )
                except Exception as exc:
                    last_file_error = str(exc)
                    errors += 1
                    if not unreachable_failure(path, exc):
                        record_pending()
                        self._persist_discovered(
                            inventory,
                            path,
                            stat.st_size,
                            stat.st_mtime_ns,
                            verified_export=prepared.verified_export,
                        )
                        self._persist_file_error(
                            inventory, path, stat.st_size, stat.st_mtime_ns, str(exc)
                        )
                        if stat.st_size == 0 and self._zero_length_at_scan:
                            zero_length_recorded += self._record_zero_length(
                                inventory, path, stat.st_mtime_ns
                            )
                if len(pending) >= SCAN_WRITE_BATCH:
                    record_pending()
                files_completed += 1
                files_since_commit = self._file_recorded(
                    session,
                    jobs,
                    job_id,
                    files_since_commit=files_since_commit,
                    files_seen=files_seen,
                    files_completed=files_completed,
                    errors=errors,
                    last_error=last_file_error,
                    clock=clock,
                    before_commit=record_pending,
                )
                last_progress_emitted = self._emit_throttled_progress(
                    session,
                    jobs,
                    job_id,
                    clock,
                    progress_callback,
                    files_since_commit=files_since_commit,
                    files_seen=files_seen,
                    files_completed=files_completed,
                    errors=errors,
                    last_error=last_file_error,
                    current_path=path,
                    last_progress_emitted=last_progress_emitted,
                    before_commit=record_pending,
                )
                if last_progress_emitted == files_seen:
                    files_since_commit = 0
                    # 0.8.22: every batch is committed here, so a Pause holds here (no
                    # write transaction is open while the scan waits).
                    _hold_while_paused(cancellation_token)

            if cancellation_token is not None and cancellation_token.is_cancelled():
                return finish_cancelled()

            record_pending()
            if files_since_commit:
                self._commit_progress(
                    session,
                    jobs,
                    job_id,
                    files_seen=files_seen,
                    files_completed=files_completed,
                    errors=errors,
                    last_error=last_file_error,
                    clock=clock,
                )
            last_progress_emitted = self._emit_final_progress(
                progress_callback,
                files_seen=files_seen,
                current_path=None,
                last_progress_emitted=last_progress_emitted,
            )
            missing: Callable[[int], None] | None = None
            if self._report_finishing and progress_callback is not None and scope.roots:
                from sqlalchemy import func

                from beatneat.db.models import InventoryRecordModel

                def report_missing(done: int, total: int | None) -> None:
                    if progress_callback is not None:
                        progress_callback(
                            ScanProgress(files_seen, None, "", "missing", done, total)
                        )

                report_missing(0, None)
                size = session.scalar(select(func.count()).select_from(InventoryRecordModel))
                report_missing(0, size)

                def record_count(done: int) -> None:
                    report_missing(done, size)

                missing = record_count
            reconciled_unavailable = inventory.reconcile_completed_scan_scope(
                progress=missing,
                scope=scope,
                seen_normalized_paths=seen_normalized_paths,
            )
            if self._list_unsupported_audio:
                # 0.7.98 part B: what a completed root scan no longer found.
                unsupported.mark_gone(roots=scope.roots, seen=unsupported_seen)
            # Activity must reflect availability at scan time even after a drive returns.
            # Keep any file error and keep folder failures out of the file error count.
            if unavailable_roots:
                last_file_error = f"{ROOT_UNAVAILABLE} {last_file_error or ''}".rstrip()
            self._finish_job(
                session,
                jobs,
                roots,
                scope,
                job_id=job_id,
                status="completed",
                files_seen=files_seen,
                files_completed=files_completed,
                errors=errors,
                last_error=last_file_error,
            )

        if refused:
            self._recover_before_scan(scope, cancellation_token, only=refused)
        if self._playlist_index_days is not None and not scope.selected_files:
            self._refresh_playlist_index(
                progress_callback, cancellation_token, files_seen=files_seen
            )
        return ScanResult(
            files_seen=files_seen,
            errors=errors,
            job_id=job_id,
            reconciled_unavailable=reconciled_unavailable,
            unavailable_roots=unavailable_roots,
            unsupported_audio=len(unsupported_seen),
            unsupported_zero_length=unsupported_empty,
            zero_length_recorded=zero_length_recorded,
            cover_facts_recorded=cover_facts_recorded,
        )

    def _refresh_playlist_index(
        self,
        progress_callback: ProgressCallback | None,
        cancellation_token: CancellationToken | None,
        *,
        files_seen: int,
    ) -> None:
        """0.8.61: list every library folder for the playlist index when that is due, after the
        scan (best effort: a failure leaves the listing to the next search)."""

        from beatneat.application.playlist_index import playlist_index_for, progress_words

        days = self._playlist_index_days or 7
        if self._report_finishing and progress_callback is not None:
            progress_callback(ScanProgress(files_seen, None, "", "playlists"))
        index = playlist_index_for(self._session_factory)
        if not self._playlist_check_after_scan and not index.full_listing_due(days):
            return
        with self._session_factory() as session:
            roots = [
                ScanRoot(root.path.absolute(), root.recursive)
                for root in RootRepository(session).list_roots()
                if root.available
            ]
        if not roots:
            return

        def report(done: int, total: int | None) -> None:
            if progress_callback is not None:
                progress_callback(
                    ScanProgress(
                        files_seen=files_seen,
                        current_path=None,
                        phase="playlists",
                        step_done=done,
                        step_total=total,
                        message=f"Updating the playlist index · {progress_words(done, total)}",
                    )
                )

        try:
            index.refresh(
                roots,
                full_listing_days=days,
                lanes=self._read_lanes,
                cancelled=None if cancellation_token is None else cancellation_token.is_cancelled,
                paused=getattr(cancellation_token, "is_pause_requested", None),
                progress=report,
                background=self._playlist_check_after_scan,
            )
        except Exception as exc:
            _LOGGER.info("The playlist index was not updated after the scan: %s", exc)

    def _file_recorded(
        self,
        session: Session,
        jobs: ScanJobRepository,
        job_id: str,
        *,
        files_since_commit: int,
        files_seen: int,
        files_completed: int,
        errors: int,
        last_error: str | None,
        clock: _CommitClock | None = None,
        before_commit: Callable[[], None] | None = None,
    ) -> int:
        """Count one recorded file; commit a full batch.

        0.8.36 (part RC): the job's progress is written with each commit, not with each file
        (every committed value is the same), and a batch of only unchanged files is committed
        once :data:`PROGRESS_COMMIT_SECONDS` passed (a commit waits for the disk). 0.8.37 (part
        SC): ``before_commit`` records the files waiting first."""

        files_since_commit += 1
        if before_commit is not None and files_since_commit >= self._batch_size:
            before_commit()
        if files_since_commit >= self._batch_size and (clock is None or clock.due(session)):
            self._commit_progress(
                session,
                jobs,
                job_id,
                files_seen=files_seen,
                files_completed=files_completed,
                errors=errors,
                last_error=last_error,
                clock=clock,
            )
            return 0
        return files_since_commit

    @staticmethod
    def _commit_progress(
        session: Session,
        jobs: ScanJobRepository,
        job_id: str,
        *,
        files_seen: int,
        files_completed: int,
        errors: int,
        last_error: str | None,
        clock: _CommitClock | None = None,
    ) -> int:
        jobs.update_progress(
            job_id,
            files_seen=files_seen,
            files_completed=files_completed,
            error_count=errors,
            last_error=last_error,
        )
        ScanService._commit_batch(session)
        if clock is not None:
            clock.committed()
        return 0

    @staticmethod
    def _commit_batch(session: Session) -> None:
        session.commit()
        session.expunge_all()

    def _emit_throttled_progress(
        self,
        session: Session,
        jobs: ScanJobRepository,
        job_id: str,
        clock: _CommitClock,
        progress_callback: ProgressCallback | None,
        *,
        files_since_commit: int,
        files_seen: int,
        files_completed: int,
        errors: int,
        last_error: str | None,
        current_path: Path,
        last_progress_emitted: int,
        before_commit: Callable[[], None] | None = None,
    ) -> int:
        if progress_callback is None or files_seen % self._progress_every != 0:
            return last_progress_emitted
        # 0.8.37 (part SC): the files waiting are recorded first (the progress names files the
        # database then holds, and a commit below holds them).
        if before_commit is not None:
            before_commit()
        # 0.8.36 (part RC): committed when something was written (what the progress names is
        # then in the database) or progress waited long enough; no write transaction stays open.
        if files_since_commit and clock.due(session):
            self._commit_progress(
                session,
                jobs,
                job_id,
                files_seen=files_seen,
                files_completed=files_completed,
                errors=errors,
                last_error=last_error,
                clock=clock,
            )
        progress_callback(
            ScanProgress(files_seen=files_seen, current_path=current_path, message="Scanned")
        )
        return files_seen

    @staticmethod
    def _emit_final_progress(
        progress_callback: ProgressCallback | None,
        *,
        files_seen: int,
        current_path: Path | None,
        last_progress_emitted: int,
    ) -> int:
        if progress_callback is None or files_seen == last_progress_emitted:
            return last_progress_emitted
        progress_callback(
            ScanProgress(files_seen=files_seen, current_path=current_path, message="Scan finished")
        )
        return files_seen

    @staticmethod
    def _finish_job(
        session: Session,
        jobs: ScanJobRepository,
        roots: RootRepository,
        scope: OperationScope,
        *,
        job_id: str,
        status: Literal["completed", "cancelled", "failed", "interrupted"],
        files_seen: int,
        files_completed: int,
        errors: int,
        last_error: str | None,
    ) -> None:
        for root in scope.roots:
            if root.path.is_dir():
                roots.mark_scan_finished(root, available=True)
        if status == "completed":
            # 0.7.88 (part A): the roots this scan walked whole, and the scan rules it walked by
            # (application/library_coverage.py: a rule change makes them need a rescan).
            record_completed_scan(session, scope, job_id=job_id)
        jobs.update_progress(
            job_id,
            files_seen=files_seen,
            files_completed=files_completed,
            error_count=errors,
            last_error=last_error,
        )
        jobs.finish(job_id, status=status, last_error=last_error)
        session.commit()
        session.expunge_all()

    def _mark_job_failed_safely(self, job_id: str, message: str) -> None:
        try:
            with self._session_factory() as session:
                jobs = ScanJobRepository(session)
                job = jobs.get(job_id)
                if job is None or job.status in TERMINAL_JOB_STATUSES:
                    return
                jobs.finish(job_id, status="failed", last_error=message)
                session.commit()
        except Exception as mark_exc:
            mark_exc.add_note(f"Failed to persist failure status for scan job {job_id}.")

    @staticmethod
    def _is_unchanged(
        inventory: InventoryRepository, path: Path, size_bytes: int, modified_time_ns: int
    ) -> bool:
        existing = inventory.get_by_path(path)
        return (
            existing is not None
            and existing.size_bytes == size_bytes
            and existing.modified_time_ns == modified_time_ns
            and existing.status in _UNCHANGED_STATUSES
            and metadata_inspection_current(existing.metadata_inspection_version, path)
            and channel_count_current(existing.metadata_inspection_version, path, existing.channels)
            and not _bitrate_derivable(existing)
        )

    def _stored_identities(self, session: Session, keys: Sequence[str]) -> dict[str, _Stored]:
        """The stored facts of the unchanged check for these normalized paths, in one query
        (0.8.36, part RC: a query per file and a whole row object each cost about 1 ms a file
        of an unchanged library)."""

        if not keys:
            return {}
        query = select(
            InventoryRecordModel.normalized_path,
            InventoryRecordModel.size_bytes,
            InventoryRecordModel.modified_time_ns,
            InventoryRecordModel.status,
            InventoryRecordModel.metadata_inspection_version,
            InventoryRecordModel.duration_seconds,
            InventoryRecordModel.bitrate,
            InventoryRecordModel.review_state,
            InventoryRecordModel.channels,
        ).where(InventoryRecordModel.normalized_path.in_(list(keys)))
        return {
            str(key): (size, modified, status, version, duration, bitrate, review, channels)
            for (
                key,
                size,
                modified,
                status,
                version,
                duration,
                bitrate,
                review,
                channels,
            ) in session.execute(query)
        }

    @staticmethod
    def _record_zero_length(
        inventory: InventoryRepository, path: Path, modified_time_ns: int
    ) -> int:
        """0.7.98 part B: a 0-byte Library file's ``zero_length`` audit (1 when
        recorded)."""

        record = inventory.get_by_path(path)
        if record is None:
            return 0
        state, summary, findings = zero_length_audit_document()
        saved = inventory.save_audio_integrity_if_current(
            inventory_record_id=record.id,
            expected_size_bytes=0,
            expected_modified_time_ns=modified_time_ns,
            state=state,
            summary=summary,
            findings_document=findings,
            audit_version=AUDIT_VERSION,
            checked_at=datetime.now(UTC),
        )
        return 1 if saved else 0

    def _inspect(self, path: Path) -> object:
        """The inspection of one file; with ``cover_facts_at_scan`` the media inspector keeps
        the front cover its tag held (a custom inspector is called as given)."""

        if self._inspector is inspect_media:
            return inspect_with_playlist_tags(path, keep_front_cover=self._cover_facts_at_scan)
        return self._inspector(path)

    def _prepared(
        self,
        discovered: Iterable[tuple[Path, os.stat_result | None]],
        session: Session,
        *,
        before_block: Callable[[], None] | None = None,
        refused: frozenset[str] = frozenset(),
    ) -> Iterator[_Prepared]:
        """Each discovered file with its stat, whether it is unchanged and its inspection, in
        the discovery's order.

        0.8.35 (part QD): :data:`READ_AHEAD` files at a time: their stats in ``read_lanes``
        threads (a stat is a round trip to the share), the unchanged checks in order (this
        session), and the changed files' inspections in ``processes`` worker processes (the tag
        parse is Python: one core however many threads run it), at most ``processes`` files of
        the share read at once. The scan persists each file in order exactly as before; only
        the reads come earlier.

        0.8.36 (part RC): every scan works in blocks (one inventory query per block for the
        stored sizes and dates), and a file whose folder listing already gives its size and
        modification time (Windows), unchanged and not written in the last minute, is not
        asked again: an unchanged library needs no round trip per file.

        0.8.37 (part SC): ``before_block`` (the scan's files waiting to be recorded) runs before
        each block's stored rows are read, so a block sees every earlier file recorded, as when
        each file was written at once."""

        proofs: FormatExportProofs = {}
        journal_tip: int | None = None

        def load_exports() -> FormatExportProofs:
            nonlocal proofs, journal_tip
            tip = format_export_journal_tip(session)
            if tip != journal_tip:
                proofs = format_export_proofs(session)
                journal_tip = tip
            return proofs

        block: list[tuple[Path, os.stat_result | None]] = []
        for entry in discovered:
            block.append(entry)
            if len(block) >= READ_AHEAD:
                if before_block is not None:
                    before_block()
                yield from self._prepare_block(block, session, load_exports, refused)
                block = []
        if block:
            if before_block is not None:
                before_block()
            yield from self._prepare_block(block, session, load_exports, refused)

    def _stats(self, paths: Sequence[Path]) -> list[os.stat_result | OSError]:
        if self._read_lanes > 1 and len(paths) > 1:
            return list(
                ordered_reads(
                    _stat_outcome, paths, workers=self._read_lanes, thread_name_prefix="scan"
                )
            )
        return [_stat_outcome(path) for path in paths]

    def _prepare_block(
        self,
        entries: Sequence[tuple[Path, os.stat_result | None]],
        session: Session,
        load_exports: Callable[[], FormatExportProofs],
        refused: frozenset[str] = frozenset(),
    ) -> Iterator[_Prepared]:
        block = [path for path, _listed in entries]
        keys = [normalize_path(path) for path in block]
        stored = self._stored_identities(session, keys)
        now_ns = time.time_ns()
        stats: list[os.stat_result | OSError | None] = [None] * len(block)
        unchanged = [False] * len(block)
        ask: list[int] = []
        for index, (path, listed) in enumerate(entries):
            if (
                listed is not None
                and _listing_trusted(listed, now_ns)
                and _unchanged_by(stored.get(keys[index]), path, listed.st_size, listed.st_mtime_ns)
            ):
                stats[index] = listed
                unchanged[index] = True
            else:
                ask.append(index)
        for index, asked in zip(ask, self._stats([block[index] for index in ask]), strict=True):
            stats[index] = asked
            unchanged[index] = isinstance(asked, os.stat_result) and _unchanged_by(
                stored.get(keys[index]), block[index], asked.st_size, asked.st_mtime_ns
            )
        # The initial recovery pass may have run before this write started. Leave
        # only its exact published bytes to projection, which opens and inspects
        # the song again before updating the library and consuming the approval. A change that
        # pass could not record (``refused``) protects nothing.
        if not all(unchanged):
            try:
                with self._session_factory() as reader:
                    pending = pending_write_proofs(reader, refused=refused)
            except Exception:
                _LOGGER.exception("Scan recovery could not check pending writes.")
                pending = {}
            if pending:
                for index, found in enumerate(stats):
                    if not unchanged[index] and isinstance(found, os.stat_result):
                        unchanged[index] = _matches_export(
                            block[index], keys[index], found, pending
                        )
        changed = [
            path
            for path, found, same in zip(block, stats, unchanged, strict=True)
            if isinstance(found, os.stat_result) and not same
        ]
        recheck = [
            path
            for path, key, found in zip(block, keys, stats, strict=True)
            if isinstance(found, os.stat_result)
            and (previous := stored.get(key)) is not None
            and previous[2] != "unavailable"
            and previous[:2] not in {(0, 0), (found.st_size, found.st_mtime_ns)}
        ]
        records: dict[str, InventoryRecord] = {}
        digests: dict[str, bytes] = {}
        if recheck:
            with self._session_factory() as reader:
                records, digests = _recording_evidence(reader, recheck, stored)
        inspector = self._detached_inspector()
        processes = self._processes if inspector is not None else 1
        outcomes = ordered_map(
            partial(
                _inspection_outcome,
                inspector or self._inspect,
                inspector is not None and self._cover_facts_at_scan,
            ),
            changed,
            processes=processes,
            window=processes,
            shared_reads=True,
            chunk_size=1,
            minimum_items=2,
            pause=pause_for_gui,
            on_worker_loss=lambda _path, reason: (False, OSError(reason), None),
        )
        export_proofs: FormatExportProofs | None = None
        try:
            for path, key, found, same in zip(block, keys, stats, unchanged, strict=True):
                if not isinstance(found, os.stat_result):
                    error = found if isinstance(found, OSError) else None
                    yield _Prepared(path, None, error, False, lambda: None, key=key)
                elif same:
                    yield _Prepared(path, found, None, True, lambda: None, key=key)
                else:
                    outcome = next(outcomes)
                    previous = stored.get(key)
                    changed_snapshot = (
                        previous is not None
                        and previous[2] != "unavailable"
                        and previous[:2] not in {(0, 0), (found.st_size, found.st_mtime_ns)}
                    )
                    if changed_snapshot and export_proofs is None:
                        export_proofs = load_exports()
                    matched = None
                    same_frames = False
                    if changed_snapshot and previous and outcome[0]:
                        from beatneat.application.review_recording import scan_matches_recording

                        row, digest = records.get(key), digests.get(key)
                        if row and digest is not None:
                            from beatneat.audio.media import media_audio_payload_digest

                            try:
                                fresh = media_audio_payload_digest(path)
                                current = path.stat()
                                if (
                                    fresh == digest
                                    and (current.st_size, current.st_mtime_ns)
                                    == (found.st_size, found.st_mtime_ns)
                                    and (row.size_bytes, row.modified_time_ns) == previous[:2]
                                ):
                                    matched = row
                                    same_frames = True
                            except (OSError, ValueError, RuntimeError):
                                pass
                        elif (
                            row
                            and previous[6] != "not_ready"
                            and self._recording_settings is not None
                            and scan_matches_recording(
                                self._recording_settings, row, found.st_size, found.st_mtime_ns
                            )
                        ):
                            matched = row
                    yield _Prepared(
                        path,
                        found,
                        None,
                        False,
                        _outcome_reader(outcome),
                        cover_facts=outcome[2],
                        matched=matched,
                        same_frames=same_frames,
                        key=key,
                        verified_export=(
                            changed_snapshot
                            and export_proofs is not None
                            and _matches_export(path, key, found, export_proofs)
                        ),
                    )
        finally:
            outcomes.close()

    def _detached_inspector(self) -> Callable[[Path], object] | None:
        """The inspector a worker process can run (the media inspector), else None."""

        if self._inspector is not inspect_media:
            return None
        return partial(inspect_with_playlist_tags, keep_front_cover=self._cover_facts_at_scan)

    @staticmethod
    def _cover_facts_of(
        raw: object, inspected: Mapping[str, Any], worked_out: object = None
    ) -> CoverFacts | None:
        """0.8.14: the cover facts the inspection held (None: nothing to store). A picture that
        does not decode is still a fact; this never stops the scan.

        0.8.35 (part QD): ``worked_out`` holds the facts a worker process already worked out
        (``COVER_FACTS_FAILED`` when that failed); None or ``COVER_FACTS_HERE``: work them out.
        0.8.37 (part SC): stored with the file's batch (``_store_cover_facts``)."""

        if worked_out == COVER_FACTS_FAILED:
            return None
        if isinstance(worked_out, CoverFacts):
            return worked_out
        try:
            return facts_from_inspection(raw, inspected)
        except Exception:  # an odd picture never stops a scan; the read job reads it later
            return None

    @staticmethod
    def _store_cover_facts(
        session: Session, path: Path, size_bytes: int, modified_time_ns: int, facts: CoverFacts
    ) -> int:
        return store_scanned_in_session(
            session,
            normalized_path=normalize_path(path),
            size_bytes=size_bytes,
            modified_time_ns=modified_time_ns,
            facts=facts,
        )

    @staticmethod
    def _persist_discovered(
        inventory: InventoryRepository,
        path: Path,
        size_bytes: int,
        modified_time_ns: int,
        *,
        verified_export: bool,
    ) -> None:
        inventory.upsert_discovered_file(
            path=path,
            size_bytes=size_bytes,
            modified_time_ns=modified_time_ns,
            status="pending",
            observed_by_scan=not verified_export,
        )

    @staticmethod
    def _persist_file_error(
        inventory: InventoryRepository,
        path: Path,
        size_bytes: int,
        modified_time_ns: int,
        message: str,
    ) -> None:
        inventory.upsert_discovered_file(
            path=path,
            size_bytes=size_bytes,
            modified_time_ns=modified_time_ns,
            status="pending",
        )
        inventory.mark_inspected(
            path=path,
            status="error",
            error_message=message,
            title=None,
            artist=None,
            album=None,
            album_artist=None,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            year=None,
            date=None,
            genre=None,
            artwork_count=0,
            duration_seconds=None,
            bitrate=None,
            sample_rate=None,
            channels=None,
        )

    @staticmethod
    def _inspected_fields(inspected: Mapping[str, Any]) -> dict[str, Any]:
        """``mark_inspected``'s keyword arguments for an inspection (0.8.37, part SC)."""

        return dict(
            status=str(inspected.get("status", "ok")),
            error_message=_optional_str(inspected.get("error_message")),
            title=_optional_str(inspected.get("title")),
            artist=_optional_str(inspected.get("artist")),
            album=_optional_str(inspected.get("album")),
            album_artist=_optional_str(inspected.get("album_artist")),
            track_number=_optional_int(inspected.get("track_number")),
            track_total=_optional_int(inspected.get("track_total")),
            disc_number=_optional_int(inspected.get("disc_number")),
            disc_total=_optional_int(inspected.get("disc_total")),
            year=_optional_int(inspected.get("year")),
            date=_optional_str(inspected.get("date")),
            genre=_optional_str(inspected.get("genre")),
            composer=_optional_str(inspected.get("composer")),
            producer=_optional_str(inspected.get("producer")),
            publisher=_optional_str(inspected.get("publisher")),
            artwork_count=int(inspected.get("artwork_count", 0) or 0),
            duration_seconds=_optional_float(inspected.get("duration_seconds")),
            header_duration_seconds=_optional_float(inspected.get("header_duration_seconds")),
            bitrate=_optional_int(inspected.get("bitrate")),
            sample_rate=_optional_int(inspected.get("sample_rate")),
            channels=_optional_int(inspected.get("channels")),
            genres=_genres(inspected.get("genres")),
            playlist_audio_fields=inspected.get("playlist_audio_fields"),
        )

    @staticmethod
    def _inspection_mapping(value: object) -> Mapping[str, Any]:
        if isinstance(value, Mapping):
            return value
        to_dict = getattr(value, "to_record", None)
        if callable(to_dict):
            mapped = to_dict()
            if isinstance(mapped, Mapping):
                return mapped
        raise TypeError("Inspector must return a mapping or an object with to_record().")


def _unreachable_inspection(path: Path, inspected: Mapping[str, Any]) -> bool:
    """0.7.93: an inspection that failed because the file's volume did not answer (a transient
    network error, or the volume gone), not because the file is unreadable."""

    if str(inspected.get("status") or "") != "error":
        return False
    message = str(inspected.get("error_message") or "")
    return is_transient_message(message) or not volume_answers_cached(volume_root(path))


def _genres(value: object) -> tuple[str, ...] | None:
    """0.8.36 part LM: an inspection's genres (None when the mapping has none: an older reader)."""

    if not isinstance(value, list | tuple):
        return None
    return tuple(str(item) for item in value if isinstance(item, str) and item)


def _optional_str(value: object) -> str | None:
    return None if value is None else str(value)


def _optional_int(value: object) -> int | None:
    if value is None:
        return None
    if isinstance(value, str | bytes | bytearray | int):
        return int(value)
    raise TypeError(f"Expected integer-compatible value, got {type(value).__name__}")


def _optional_float(value: object) -> float | None:
    if value is None:
        return None
    if isinstance(value, str | bytes | bytearray | int | float):
        return float(value)
    raise TypeError(f"Expected float-compatible value, got {type(value).__name__}")


def _operation_scope_from_snapshot(snapshot: object) -> OperationScope:
    if not isinstance(snapshot, Mapping):
        raise TypeError("Scan job scope snapshot must be an object.")
    roots_value = snapshot.get("roots")
    selected_files_value = snapshot.get("selected_files", [])
    if not isinstance(roots_value, list):
        raise ValueError("Scan job scope snapshot must contain a roots list.")
    if not isinstance(selected_files_value, list):
        raise ValueError("Scan job scope snapshot selected_files must be a list.")

    roots: list[ScanRoot] = []
    for item in roots_value:
        if not isinstance(item, dict):
            raise ValueError("Scan job scope root entries must be objects.")
        path_value = item.get("path")
        recursive_value = item.get("recursive")
        if (
            not isinstance(path_value, str)
            or not path_value.strip()
            or not isinstance(recursive_value, bool)
        ):
            raise ValueError("Scan job scope root path and recursive values must be valid.")
        roots.append(ScanRoot(Path(path_value), recursive=recursive_value))

    selected_files: list[Path] = []
    for item in selected_files_value:
        if not isinstance(item, str) or not item.strip():
            raise ValueError("Scan job selected file entries must be paths.")
        selected_files.append(Path(item))

    return OperationScope(roots=tuple(roots), selected_files=tuple(selected_files))


def _bitrate_derivable(record: InventoryRecord) -> bool:
    """A row read before 0.7.58 without a bit rate although its playing time is known.

    The readers now take the rate from the audio itself when a header field is 0 (fragmented
    MP4, a Xing header with no byte count, a WMA without an average), so such a row is read
    again by the next scan even though the file is unchanged. Re-reading an unchanged file
    keeps its identification and review state (``upsert_discovered_file``).
    """

    return (
        record.duration_seconds is not None
        and record.duration_seconds > 0
        and (record.bitrate is None or record.bitrate <= 0)
    )
