"""Audio-quality analysis of library files (0.7.88 part B): ``library.audio_quality.analyze`` and
``library.audio_quality.missing``.

The detailed duplicate-quality model (``domain/audio_quality``) ranks copies by their profiles.
Header facts are cheap, but the decoded measurements (spectral cutoff, clipping, loudness,
dynamic range, dropouts, decoder errors, the FLAC MD5) need a read of the file over the network
share and an ffmpeg decode: about a second a file. They are measured once and cached
(``audio_quality_profiles``, migration 0073), keyed by the file's path, size and modification
time, so a changed file is analysed again and an unchanged one never.

* ``library.audio_quality.analyze`` analyses the named files now (Library files, or any audio
  file such as a removed copy waiting in managed recovery) and stores their profiles; ``reanalyze``
  ignores a current cached profile, ``decode`` false reads only the headers. It is a research
  operation (it reads files and writes the cache, never media).
* ``library.audio_quality.missing`` analyses every file of a scope that lacks a current profile:
  ``duplicate_candidates`` (default: the files of the duplicates audit's look-alike clusters, the
  files a duplicates ranking can compare), ``library`` (every current Library file) or
  ``past_removals`` (the copies past duplicate removals moved to managed recovery, analysed
  read-only where they sit, and the copies kept in their favour), optionally only the named
  ``paths`` or the files below ``roots``, leaving out ``duplicate_copies_analysis_skip_folders``
  (``skip_folders`` per call), at most ``limit``; ``include_failed`` retries files whose analysis
  failed; ``count_only`` counts. Like ``library.fingerprint.missing`` (0.7.87) the run itself is
  in no lane: each chunk of :data:`CHUNK` files is admitted to the research lane as a
  ``library.audio_quality.analyze`` of exactly its paths (0.7.90 part B: a cache-only research
  operation, ``lanes.CACHE_ONLY_OPERATIONS``, so it runs beside any media write, a tranche job
  included, while ``research_lane_concurrent`` is on; with it off a chunk waits for the write
  lane, cancellably), ``duplicate_copies_analysis_workers`` files
  are analysed at once, each in a worker process of the run's own (the measurements are pure
  Python: threads would share one core), and as an operation run (``operations.runs.submit``) it
  reports its position, stops between files and resumes by selecting again.

A file is only read: ffmpeg decodes it to memory and nothing is written next to it. A file that
changes while it is analysed is not stored (0.7.90 part B: its size, modification time or file
id, so a write promoted over it in the meantime is noticed).
"""

from __future__ import annotations

import logging
import os
import time
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from functools import partial
from pathlib import Path, PureWindowsPath
from types import TracebackType
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import select

from beatneat import platform_paths
from beatneat.application.audio_quality import (
    AnalysisSettings,
    profile_documents,
    quality_settings,
)
from beatneat.application.gui_yield import pause_for_gui
from beatneat.application.home_overview import plural
from beatneat.application.parallel_work import WORKER_LOST, ordered_map, read_slot
from beatneat.audio.formats import SUPPORTED_MEDIA_SUFFIXES
from beatneat.audio.quality_analysis import (
    AnalysisCancelled,
    analyse_detached,
    analyse_file,
    changed_while_read,
    file_state,
    resolve_ffmpeg,
)
from beatneat.automation.fingerprint_runs import skip_folder_entries, skipped_by_folder
from beatneat.automation.lanes import LaneUnavailableError
from beatneat.db.audio_quality_repository import (
    AudioQualityStore,
    ProfileEntry,
    profile_key,
)
from beatneat.db.inventory_scope import library_files
from beatneat.db.inventory_selection import InventorySelection, SelectionCancelled
from beatneat.db.models import DuplicateRecoveryEventModel, InventoryRecordModel
from beatneat.db.repositories import normalize_path
from beatneat.domain.audio_quality import ANALYSIS_VERSION, QualityProfile

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

OPERATION: Final = "library.audio_quality.missing"
ANALYZE: Final = "library.audio_quality.analyze"
SCOPES: Final = ("duplicate_candidates", "library", "past_removals")
MAX_ROOTS: Final = 256
MAX_LISTED_FAILURES: Final = 200
CHUNK: Final = 64
LANE_WAIT_SECONDS: Final = 30.0
AUDIO_SUFFIXES: Final = SUPPORTED_MEDIA_SUFFIXES | {".m4p", ".oga"}
_QUERY_CHUNK: Final = 500
_UNAVAILABLE: Final = ("unavailable", "error")
_LOGGER = logging.getLogger(__name__)

# One analysed file: (path, profile, the size and modification time it was measured on, why it
# is not stored: unavailable, not_processed, changed_during_analysis or an error).
Analysed = tuple[str, QualityProfile | None, tuple[int, int] | None, str | None]


def _stat_identity(path: str) -> tuple[int, int] | None:
    try:
        info = os.stat(path)
    except OSError:
        return None
    return int(info.st_size), int(info.st_mtime_ns)


class AudioQualityRuns:
    """``library.audio_quality.analyze`` and ``.missing`` over one service (see the module)."""

    def __init__(self, service: AutomationService) -> None:
        self._service = service

    def _settings(self) -> AnalysisSettings:
        return AnalysisSettings.from_user_settings(self._service._settings())

    def _store(self) -> AudioQualityStore:
        return AudioQualityStore(self._service.session_factory)

    # -- one file ---------------------------------------------------------------------------

    def _analyse(
        self,
        path: str,
        *,
        ffmpeg: str | None,
        seconds: int,
        decode: bool,
        is_cancelled: Callable[[], bool] | None,
    ) -> tuple[str, QualityProfile | None, tuple[int, int] | None, str | None]:
        """One file: (path, profile, the identity it was measured on, why not stored)."""

        before = file_state(path)
        if before is None:
            return path, None, None, "unavailable"
        try:
            profile = analyse_file(
                Path(path), ffmpeg=ffmpeg, seconds=seconds, decode=decode, is_cancelled=is_cancelled
            )
        except AnalysisCancelled:
            return path, None, None, "not_processed"
        # 0.7.90 (part B): the analysis runs beside media writes; the file id counts too.
        if changed_while_read(before, file_state(path)):
            return path, profile, None, "changed_during_analysis"
        return path, profile, (before[0], before[1]), None

    def _analyser(self, *, workers: int, **options: Any) -> _Analyser:
        return _Analyser(self, workers=workers, **options)

    # -- library.audio_quality.analyze ------------------------------------------------------

    def analyze(
        self,
        paths: Sequence[Path],
        *,
        reanalyze: bool = False,
        decode: bool | None = None,
    ) -> dict[str, Any]:
        if not paths:
            raise ValueError("Choose at least one file.")
        files = list(dict.fromkeys(str(Path(path)) for path in paths))
        unsupported = [
            path for path in files if PureWindowsPath(path).suffix.casefold() not in AUDIO_SUFFIXES
        ]
        if unsupported:
            raise ValueError(f"Not an audio file the tool reads: {unsupported[0]}")
        settings = self._settings()
        user_settings = self._service._settings()
        decoding = settings.enabled if decode is None else bool(decode) and settings.enabled
        ffmpeg = resolve_ffmpeg(settings.ffmpeg_executable) if decoding else None
        store = self._store()
        stored = store.get_many(profile_key(path) for path in files)
        found: dict[str, QualityProfile | None] = {}
        sources: dict[str, str] = {}
        to_store: list[ProfileEntry] = []
        not_stored: dict[str, str] = {}
        started = time.monotonic()
        pending: list[str] = []
        for path in files:
            identity = _stat_identity(path)
            row = stored.get(profile_key(path))
            if (
                not reanalyze
                and identity is not None
                and row is not None
                and row.current_for(*identity)
                and (row.decoded or not decoding or row.status in {"failed", "decoder_missing"})
            ):
                found[path] = row.profile
                sources[path] = "cache"
            else:
                pending.append(path)
        workers = settings.workers if decoding else 1
        with self._analyser(
            workers=min(workers, len(pending)),
            ffmpeg=ffmpeg,
            seconds=settings.seconds,
            decode=decoding,
            is_cancelled=None,
        ) as analyser:
            for path, profile, measured, reason in analyser.run(pending):
                found[path] = profile
                sources[path] = "analysed" if profile is not None else "unavailable"
                if measured is not None and profile is not None:
                    to_store.append(ProfileEntry(path, measured[0], measured[1], profile))
                elif reason is not None:
                    not_stored[path] = reason
        stored_count = store.put_many(to_store)
        results = [(path, found.get(path)) for path in files]
        documents = profile_documents(results, quality_settings(user_settings))
        for document in documents:
            path = str(document["path"])
            document["source"] = sources.get(path)
            if path in not_stored:
                document["not_stored"] = not_stored[path]
        return {
            "profiles": documents,
            "count": len(documents),
            "stored": stored_count,
            "decode": decoding,
            "ffmpeg": None if ffmpeg is None else ffmpeg,
            "decoder_available": ffmpeg is not None or not decoding,
            "analysis_version": ANALYSIS_VERSION,
            "elapsed_seconds": round(time.monotonic() - started, 3),
        }

    # -- library.audio_quality.missing: the selection ---------------------------------------

    def _inventory(
        self,
        *,
        paths: Sequence[Path] | None,
        roots: Sequence[Path] | None,
        names: Sequence[str],
        prefixes: Sequence[str],
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[list[str], int, int]:
        """Current Library files (or exactly ``paths``), below ``roots``, without the skipped
        folders: (paths in path order, skipped by folder, named files not current)."""

        factory = self._service.session_factory
        columns = (
            InventoryRecordModel.path,
            InventoryRecordModel.normalized_path,
            InventoryRecordModel.status,
        )
        root_prefixes = [normalize_path(Path(root)).rstrip("\\/") + os.sep for root in roots or ()]
        selected: list[str] = []
        skipped = 0
        scope = InventorySelection(paths, is_cancelled)
        query = select(*columns)
        with factory() as session:
            if paths is None and not roots:
                query = query.where(*library_files(session))
            for path, normalized, status in scope.rows(session, query):
                if (status or "") in _UNAVAILABLE:
                    continue
                if root_prefixes and not any(normalized.startswith(root) for root in root_prefixes):
                    continue
                if skipped_by_folder(path, names, prefixes):
                    skipped += 1
                    continue
                selected.append(path)
        return selected, skipped, scope.unknown

    def _duplicate_candidates(self, files: Sequence[str]) -> list[str]:
        """The files of ``files`` that belong to a look-alike cluster of the duplicates audit."""

        from beatneat.application.duplicate_copies import candidate_clusters, load_rows

        settings = self._service._settings()
        rows = load_rows(self._service.session_factory)
        clusters = candidate_clusters(
            rows, tolerance=float(settings.duplicate_copies_duration_tolerance_seconds)
        )
        members = {normalize_path(Path(row.path)) for cluster in clusters for row in cluster}
        return [path for path in files if normalize_path(Path(path)) in members]

    def past_removal_files(self) -> tuple[list[str], list[str]]:
        """The removed copies of past duplicate removals still in managed recovery (their
        recovery paths) and the current copies kept in their favour.

        0.8.59: and the proven backup copies of removals no longer in managed recovery
        (:meth:`_past_removal_backups`)."""

        from beatneat.automation.batched_operations import _payload_details

        model = DuplicateRecoveryEventModel
        recoveries: dict[str, str] = {}
        removals: dict[str, dict[str, Any]] = {}
        kept: set[str] = set()
        restored: set[str] = set()
        with self._service.session_factory() as session:
            for operation_id, payload in session.execute(
                select(model.operation_id, model.payload_document).where(
                    model.transaction_kind.in_(("library_delete", "duplicate_remove")),
                    model.event_type == "COMPLETED",
                )
            ):
                details = _payload_details(payload)
                if not details.get("duplicate_run_id"):
                    continue
                removals[str(operation_id)] = details
                if details.get("destination") != "managed_recovery":
                    continue
                recovery = details.get("recovery_path")
                if isinstance(recovery, str) and recovery:
                    recoveries[str(operation_id)] = str(platform_paths.managed_path(Path(recovery)))
                successor = details.get("duplicate_kept_path")
                if isinstance(successor, str) and successor:
                    kept.add(successor)
            for (parent,) in session.execute(
                select(model.payload_document).where(
                    model.transaction_kind == "duplicate_restore",
                    model.event_type == "COMPLETED",
                )
            ):
                found = _payload_details(parent).get("parent_operation_id")
                if isinstance(found, str):
                    restored.add(found)
        removed = sorted(
            path
            for operation_id, path in recoveries.items()
            if operation_id not in restored and os.path.exists(path)
        )
        # 0.8.59: a removed copy no longer in managed recovery is analysed where its proven
        # backup copy sits (the re-audit judges it from there).
        backups = self._past_removal_backups(
            [details for operation_id, details in removals.items() if operation_id not in restored]
        )
        if backups:
            removed = sorted(dict.fromkeys([*removed, *backups]))
            kept.update(
                str(details["duplicate_kept_path"])
                for details in removals.values()
                if isinstance(details.get("duplicate_kept_path"), str)
                and details.get("duplicate_kept_path")
            )
        return removed, sorted(kept, key=str.casefold)

    def _kept_now(self, kept: Sequence[str]) -> list[str]:
        """0.8.59: the copies kept then, each at its path now: a path no current record holds
        is followed through the records' path history (``inventory_path_history``) to the
        record that left it and is still in the Library."""

        from beatneat.db.inventory_path_history import resolve_inventory_path

        keys = {normalize_path(Path(path)): path for path in kept}
        present: set[str] = set()
        ordered = list(keys)
        with self._service.session_factory() as session:
            for start in range(0, len(ordered), _QUERY_CHUNK):
                chunk = ordered[start : start + _QUERY_CHUNK]
                present.update(
                    str(value)
                    for value in session.scalars(
                        select(InventoryRecordModel.normalized_path).where(
                            InventoryRecordModel.normalized_path.in_(chunk),
                            InventoryRecordModel.status.not_in(_UNAVAILABLE),
                        )
                    )
                )
            found = list(kept)
            for key, path in keys.items():
                if key in present:
                    continue
                resolved = resolve_inventory_path(session, Path(path))
                if resolved is not None and resolved.followed:
                    found.append(str(resolved.path))
        return sorted(dict.fromkeys(found), key=str.casefold)

    def _past_removal_backups(self, removals: Sequence[dict[str, Any]]) -> list[str]:
        """0.8.59: the proven backup copies of past removals whose copy is not in managed
        recovery (``duplicate_reaudit_use_backup_copies`` on, the mirror folders of Compare with
        backup copies): their recorded size and SHA-256 match. A removal without a recorded
        SHA-256 contributes its same-size backup copies (the re-audit proves them by their
        fingerprints). Read-only; a hash is remembered by file identity.

        With ``exact_and_originals`` (the default) a removal with no proven backup copy
        contributes its backup original: the first mirror folder's file at its place, which the
        re-audit judges in its stead."""

        from beatneat.application.backup_copies import (
            BackupCopyFinder,
            backup_mirror_roots,
            backup_mode,
        )
        from beatneat.application.duplicate_copies import FileReader
        from beatneat.application.file_checks import FileCheckMemory

        settings = self._service._settings()
        mode = backup_mode(settings)
        if mode == "off":
            return []
        try:
            roots, _origin = backup_mirror_roots(settings)
        except ValueError:
            return []
        if not roots:
            return []
        reader = FileReader(self._service.session_factory)
        gate = getattr(self._service, "derived_writes_allowed", None)
        try:
            may_store = bool(gate()) if callable(gate) else False
        except Exception:
            may_store = False
        checks = FileCheckMemory(self._service.session_factory, may_store=may_store)
        reader.checks = checks

        def hasher(path: str) -> str | None:
            try:
                return reader.hash_file(path, None)[0]
            except (OSError, ValueError):
                return None

        finder = BackupCopyFinder(roots, hasher=hasher)
        found: list[str] = []
        for details in removals:
            path = details.get("path")
            size = details.get("size_bytes")
            if not isinstance(path, str) or not path or os.path.exists(path):
                continue
            recovery = details.get("recovery_path")
            held = (
                _stat_identity(str(platform_paths.managed_path(Path(recovery))))
                if details.get("destination") == "managed_recovery" and isinstance(recovery, str)
                else None
            )
            if held is not None and (not isinstance(size, int) or held[0] == size):
                continue  # still in managed recovery
            sha = details.get("recovery_sha256")
            recorded = size if isinstance(size, int) and not isinstance(size, bool) else None
            hashed = isinstance(sha, str) and len(sha) == 64
            if not hashed and recorded is None and mode != "exact_and_originals":
                continue
            lookup = finder.find(path, size_bytes=recorded, sha256=sha if hashed else None)
            if lookup.copy is not None:
                found.append(lookup.copy.path)
                continue
            if not hashed and recorded is not None:
                found.extend(
                    str(entry["path"])
                    for entry in lookup.checked
                    if entry.get("present") and entry.get("size_bytes") == recorded
                )
            present = lookup.first_present
            if mode == "exact_and_originals" and present is not None:
                # 0.8.59: the backup original the re-audit judges in the removed copy's stead.
                found.append(str(present["path"]))
        checks.flush()
        return list(dict.fromkeys(found))

    def _missing(
        self, files: Sequence[str], *, decoding: bool, include_failed: bool, reanalyze: bool
    ) -> list[str]:
        """The files without a current profile (with decoding on: without decoded facts)."""

        if reanalyze:
            return list(files)
        store = self._store()
        missing: list[str] = []
        for start in range(0, len(files), _QUERY_CHUNK):
            chunk = files[start : start + _QUERY_CHUNK]
            stored = store.get_many(profile_key(path) for path in chunk)
            for path in chunk:
                row = stored.get(profile_key(path))
                identity = _stat_identity(path) if row is not None else None
                if row is None or identity is None or not row.current_for(*identity):
                    missing.append(path)
                    continue
                if row.status == "failed":
                    if include_failed:
                        missing.append(path)
                    continue
                if decoding and not row.decoded:
                    missing.append(path)
        return missing

    # -- library.audio_quality.missing: the run ---------------------------------------------

    def missing(
        self,
        *,
        scope: str = "duplicate_candidates",
        paths: Sequence[Path] | None = None,
        roots: Sequence[Path] | None = None,
        skip_folders: Sequence[str] | None = None,
        include_failed: bool = False,
        reanalyze: bool = False,
        limit: int | None = None,
        count_only: bool = False,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        if scope not in SCOPES:
            raise ValueError(f"scope is one of: {', '.join(SCOPES)}.")
        if paths is not None and not paths:
            raise ValueError("Choose at least one file.")
        if roots is not None and not 1 <= len(roots) <= MAX_ROOTS:
            raise ValueError(f"roots names 1-{MAX_ROOTS} folders.")
        if limit is not None and (isinstance(limit, bool) or int(limit) < 1):
            raise ValueError("Choose a limit of at least one file.")
        settings = self._settings()
        skip = list(settings.skip_folders if skip_folders is None else skip_folders)
        names, prefixes = skip_folder_entries(skip)
        decoding = settings.enabled
        started = time.monotonic()
        kept_count = 0
        unknown = 0
        skipped = 0
        try:
            if scope == "past_removals":
                removed, kept = self.past_removal_files()
                current: list[str] = []
                if kept:
                    # 0.8.59: a copy kept then and renamed since is analysed at its path now (the
                    # re-audit follows it there; the recorded path alone left it never analysed).
                    kept = self._kept_now(kept)
                    current, skipped, _unknown = self._inventory(
                        paths=[Path(path) for path in kept],
                        roots=roots,
                        names=names,
                        prefixes=prefixes,
                    )
                named = None if paths is None else {normalize_path(Path(path)) for path in paths}
                files = [
                    path
                    for path in removed
                    if not skipped_by_folder(path, names, prefixes)
                    and (named is None or normalize_path(Path(path)) in named)
                ]
                if named is not None:
                    current = [path for path in current if normalize_path(Path(path)) in named]
                files += current
                kept_count = len(current)
            else:
                files, skipped, unknown = self._inventory(
                    paths=paths,
                    roots=roots,
                    is_cancelled=is_cancelled,
                    names=names,
                    prefixes=prefixes,
                )
                if scope == "duplicate_candidates":
                    files = self._duplicate_candidates(files)
            in_scope = len(files)
            files = self._missing(
                files, decoding=decoding, include_failed=include_failed, reanalyze=reanalyze
            )
        except SelectionCancelled:
            return {
                "status": "stopped",
                "cancelled": True,
                "stop_reason": "cancelled",
                "selected": 0,
                "processed": 0,
                "next_step": None,
            }
        if limit is not None:
            files = files[: int(limit)]
        base: dict[str, Any] = {
            "scope": scope,
            "in_scope": in_scope,
            "selected": len(files),
            "already_current": in_scope - len(files) if limit is None else None,
            "skipped_by_folder": skipped,
            "skip_folders": skip,
            "not_current_inventory": unknown,
            "kept_copies_in_scope": kept_count if scope == "past_removals" else None,
            "decode": decoding,
            "seconds_per_file": settings.seconds,
            "chunk_size": CHUNK,
            "workers": settings.workers,
            "analysis_version": ANALYSIS_VERSION,
        }
        if count_only:
            return {
                "read_only": True,
                **base,
                "sample": files[:20],
                "next_step": (
                    "Start audio analysis to measure these files as a tracked run."
                    if files
                    else None
                ),
            }
        ffmpeg = resolve_ffmpeg(settings.ffmpeg_executable) if decoding else None
        store = self._store()
        outcomes: Counter[str] = Counter()
        failures: list[dict[str, Any]] = []
        done = 0
        stored_total = 0
        lane_waits = 0
        lane_wait_seconds = 0.0
        stop_reason: str | None = None

        def cancelled() -> bool:
            return is_cancelled is not None and is_cancelled()

        def report(message: str) -> None:
            if progress is not None:
                progress(done, len(files), message)

        report(f"Analysing {plural(len(files), 'file')} without a current audio-quality profile.")
        with self._analyser(
            workers=min(settings.workers if decoding else 1, len(files)),
            ffmpeg=ffmpeg,
            seconds=settings.seconds,
            decode=decoding,
            is_cancelled=is_cancelled,
        ) as analyser:
            for start in range(0, len(files), CHUNK):
                if cancelled():
                    stop_reason = "cancelled"
                    break
                chunk = files[start : start + CHUNK]
                activity_id, waits, waited, why = self._admit(chunk, cancelled, report)
                lane_waits += waits
                lane_wait_seconds += waited
                if activity_id is None:
                    stop_reason = why or "cancelled"
                    break
                entries: list[ProfileEntry] = []
                try:
                    for path, profile, measured, reason in analyser.run(chunk):
                        if reason == "not_processed":
                            continue
                        done += 1
                        status = (
                            profile.status
                            if profile is not None and measured is not None
                            else "failed"
                            if reason == WORKER_LOST
                            else reason or "unavailable"
                        )
                        outcomes[status] += 1
                        if profile is not None and measured is not None:
                            entries.append(ProfileEntry(path, measured[0], measured[1], profile))
                            if profile.status == "failed" and len(failures) < MAX_LISTED_FAILURES:
                                failures.append(
                                    {"path": path, "status": "failed", "reason": profile.error}
                                )
                        elif len(failures) < MAX_LISTED_FAILURES:
                            failures.append({"path": path, "status": status, "reason": reason})
                    stored_total += store.put_many(entries)
                finally:
                    self._service.activity.end(activity_id)
                report(f"Analysed {done:,} of {plural(len(files), 'file')}.")
                if cancelled():
                    stop_reason = "cancelled"
                    break
            worker_processes = analyser.processes
        elapsed = time.monotonic() - started
        return {
            "status": "completed" if stop_reason is None else "stopped",
            "stop_reason": stop_reason,
            "cancelled": stop_reason == "cancelled",
            **base,
            "decoder_available": ffmpeg is not None or not decoding,
            "processed": done,
            "not_processed": len(files) - done,
            "stored": stored_total,
            "by_status": dict(sorted(outcomes.items())),
            "failures": failures,
            "lane_waits": lane_waits,
            "lane_wait_seconds": round(lane_wait_seconds, 1),
            "elapsed_seconds": round(elapsed, 3),
            "seconds_per_file_measured": round(elapsed / done, 3) if done else None,
            "worker_processes": worker_processes,
            "next_step": (
                "Continue the audio analysis to measure the remaining files."
                if done < len(files)
                else None
            ),
        }

    def _admit(
        self,
        chunk: Sequence[str],
        cancelled: Callable[[], bool],
        report: Callable[[str], None],
    ) -> tuple[str | None, int, float, str | None]:
        """Admit one chunk to the research lane as a ``library.audio_quality.analyze`` of exactly
        its paths, waiting (cancellably) while a write of some of them runs."""

        registry = self._service.activity
        waits = 0
        waited = 0.0
        while True:
            try:
                activity_id = registry.begin(
                    ANALYZE, transport=OPERATION, arguments={"paths": list(chunk)}
                )
                return activity_id, waits, waited, None
            except LaneUnavailableError as error:
                waits += 1
                if cancelled():
                    return None, waits, waited, "cancelled"
                names = ", ".join(sorted({str(item.get("operation")) for item in error.conflicts}))
                report(f"Waiting for the write lane ({error.code}: {names}).")
                before = time.monotonic()
                registry.wait_for_change(LANE_WAIT_SECONDS)
                waited += time.monotonic() - before
            except Exception as error:  # the write gate: draining, read-only, recovering
                return None, waits, waited, f"writer_unavailable: {error}"[:300]


class _Analyser:
    """Analyses files one after another in this process (one worker), or side by side in
    ``workers`` worker processes (``duplicate_copies_analysis_workers``): the decoded measurements
    are pure Python and hold the GIL, so threads would run them on one core (measured: 0.53 files
    a second with one thread or three). 0.8.36 (part RC): the processes are the shared pool's
    (``parallel_work``: started once and kept, below-normal priority, ended with the window or
    the server) instead of a pool started and ended for each run; at most ``workers`` files are
    analysed at once. A cancel stops between files: the files not yet taken are not processed
    (an analysis already running in a worker finishes, its result unused). After repeated worker
    losses, private retries give each file its own outcome."""

    def __init__(
        self,
        runs: AudioQualityRuns,
        *,
        workers: int,
        ffmpeg: str | None,
        seconds: int,
        decode: bool,
        is_cancelled: Callable[[], bool] | None,
    ) -> None:
        self._runs = runs
        self._ffmpeg = ffmpeg
        self._seconds = seconds
        self._decode = decode
        self._is_cancelled = is_cancelled
        self.processes = workers if workers > 1 else 0

    def __enter__(self) -> _Analyser:
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        return None

    def _cancelled(self) -> bool:
        return self._is_cancelled is not None and self._is_cancelled()

    def _inline(self, path: str) -> Analysed:
        if self._cancelled():
            return path, None, None, "not_processed"
        try:
            return self._runs._analyse(
                path,
                ffmpeg=self._ffmpeg,
                seconds=self._seconds,
                decode=self._decode,
                is_cancelled=self._is_cancelled,
            )
        except Exception as error:  # one file's surprise is its outcome, never the run's end
            return path, None, None, f"{type(error).__name__}: {error}"[:300]

    def run(self, paths: Sequence[str]) -> Iterator[Analysed]:
        """Each path's outcome, in the order of ``paths``."""

        if self.processes <= 1 or len(paths) < 2:
            for path in paths:
                with read_slot():
                    result = self._inline(path)
                yield result
            return
        outcomes = ordered_map(
            partial(
                analyse_detached, ffmpeg=self._ffmpeg, seconds=self._seconds, decode=self._decode
            ),
            paths,
            processes=self.processes,
            window=self.processes,
            shared_reads=True,
            chunk_size=1,
            minimum_items=2,
            pause=pause_for_gui,
            on_worker_loss=lambda path, reason: (path, None, None, reason),
        )
        try:
            for index, path in enumerate(paths):
                if self._cancelled():
                    for later in paths[index:]:
                        yield later, None, None, "not_processed"
                    return
                _path, document, measured, reason = next(outcomes)
                profile = None if document is None else QualityProfile.from_document(document)
                yield path, profile, measured, reason
        finally:
            outcomes.close()


__all__ = [
    "ANALYZE",
    "AUDIO_SUFFIXES",
    "CHUNK",
    "OPERATION",
    "SCOPES",
    "AudioQualityRuns",
]
