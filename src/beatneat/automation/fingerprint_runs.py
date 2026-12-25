"""Fingerprint every Library file not fingerprinted yet (0.7.87): ``library.fingerprint.missing``.

``library.fingerprint`` takes 1-256 named files per call. Fingerprinting a large library once (about
130,000 files never fingerprinted, Audio Books left out) took a ledger script of about 500 calls of
256 paths (about 49 s each, 7 hours), resumed by its own chunk receipts, and its calls were refused
``lane_conflict`` while a tranche wrote (an unbounded write overlaps every research call), so it
waited and retried by hand.

``library.fingerprint.missing`` selects the current Library files whose fingerprint was never
made (``fingerprint_state`` ``not_started``; with ``include_failed`` also ``failed`` and
``blocked``), optionally only the named ``paths`` or the files below ``roots``, leaving out every
file below a folder named in ``fingerprint_skip_folders`` (a folder name such as "Audio Books"
anywhere in the path, or a folder path), at most ``limit`` files. It fingerprints them in chunks
of ``fingerprint_run_chunk_size`` with ``fingerprint_run_workers`` fpcalc processes at once (the
same ``FingerprintService`` as ``library.fingerprint``: a source changed meanwhile is never
fingerprinted as its old bytes).

The run itself is in no lane, so it never holds the write lane for hours: **each chunk** is
admitted to the research lane as a ``library.fingerprint`` of exactly its paths, so a write of
other files runs beside it and a write of the chunk's files waits only for that chunk. A chunk a
running write overlaps (an unbounded tranche overlaps every chunk) waits for the lane and is
retried, cancellably (``lane_waits``, ``lane_wait_seconds``). As an operation run
(``operations.runs.submit``) it reports its position, stops between files (cancel, pause, a
drain) and resumes by selecting again: the files fingerprinted meanwhile are no longer missing.
``count_only`` counts without fingerprinting (read-only).

0.7.97 part A (the stale-fingerprint refresh run): ``deferred_stale`` selects
the rows ``library.deep_research.deferred`` lists because their fingerprint went stale or is
missing (most deferred runs can be such rows), ``va_first`` orders the Various
Artists rows (album artist Various Artists, or a "Various Artists" folder) first; the
fingerprints use ffmpeg's error-tolerant decode when fpcalc stops early
(``fingerprint_decode_fallback``), and the result's ``next_step`` names
``library.deep_research`` with ``complete_deferred`` for the refreshed rows (best once the
MusicBrainz mirror is on).

0.8.x (unreleased; part Y): ``retry_outdated`` (default: ``fingerprint_retry_outdated_failures``
decides; ``automatic`` retries) adds the ``failed`` rows whose failure an older fingerprint engine
made (``FINGERPRINT_ENGINE_VERSION``; every failure before migration 0090), so each is retried
once on the current engine; the result counts them (``outdated_failures``) and the failures it
records carry their kind (``failure_kind``). A failure on the current engine is left alone unless
``include_failed`` asks for it.
"""

from __future__ import annotations

import os
import time
from collections import Counter
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import select

from beatneat.application.fingerprint_service import (
    FINGERPRINT_ENGINE_VERSION,
    FingerprintService,
    configure_decode_fallback,
)
from beatneat.application.home_overview import plural
from beatneat.application.unreadable_files import scan_error_note
from beatneat.audio.fingerprint import ChromaprintAdapter
from beatneat.automation.lanes import LaneUnavailableError
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import normalize_path

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

OPERATION: Final = "library.fingerprint.missing"
MAX_NAMED_PATHS: Final = 200_000
MAX_ROOTS: Final = 256
MAX_LISTED_FAILURES: Final = 200
LANE_WAIT_SECONDS: Final = 30.0
_QUERY_CHUNK: Final = 500
MISSING_STATES: Final = frozenset({"not_started"})
RETRY_STATES: Final = frozenset({"failed", "blocked"})
_UNAVAILABLE: Final = ("unavailable", "error")


def skip_folder_entries(values: Sequence[str]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The folder names (matched as any folder of a path, case-insensitive) and folder paths
    (matched as a prefix) of ``fingerprint_skip_folders``."""

    names: list[str] = []
    prefixes: list[str] = []
    for raw in values:
        value = str(raw).strip().rstrip("\\/")
        if not value:
            continue
        if any(separator in value for separator in ("\\", "/")) or ":" in value:
            prefixes.append(normalize_path(Path(value)) + os.sep)
        else:
            names.append(value.casefold())
    return tuple(dict.fromkeys(names)), tuple(dict.fromkeys(prefixes))


def _completion_step(files: Sequence[str]) -> dict[str, Any] | None:
    """0.7.97 part A (P3-10): after the refresh, A1's completion pass over the rows
    (``library.deep_research`` takes 256 paths a call; ``library.deep_research.deferred`` pages
    the rest)."""

    if not files:
        return None
    return {
        "operation": "library.deep_research",
        "arguments": {"paths": list(files[:256]), "complete_deferred": True},
        "note": (
            "Run the Deep Research completion pass on the refreshed rows. The "
            "deferred-research list shows rows still waiting. Each pass can take up to "
            "256 selected files, and works best with the MusicBrainz mirror available."
        ),
    }


def skipped_by_folder(path: str, names: Sequence[str], prefixes: Sequence[str]) -> bool:
    """Whether ``path`` is below a skipped folder (a folder name or a folder path)."""

    if prefixes:
        normalized = normalize_path(Path(path))
        if any(normalized.startswith(prefix) for prefix in prefixes):
            return True
    if names:
        folders = {part.casefold() for part in PureWindowsPath(path).parent.parts}
        if folders & set(names):
            return True
    return False


class MissingFingerprints:
    """``library.fingerprint.missing`` over one service (see the module)."""

    def __init__(self, service: AutomationService) -> None:
        self._service = service

    def _select(
        self,
        *,
        paths: Sequence[Path] | None,
        roots: Sequence[Path] | None,
        states: frozenset[str],
        names: Sequence[str],
        prefixes: Sequence[str],
        limit: int | None,
        retry_outdated: bool = False,
    ) -> tuple[list[str], int, int, int, int]:
        """Select files, counting exclusions, unknown files and fingerprint and scan failures."""

        factory = self._service.session_factory
        columns = (
            InventoryRecordModel.path,
            InventoryRecordModel.normalized_path,
            InventoryRecordModel.fingerprint_state,
            InventoryRecordModel.status,
            InventoryRecordModel.fingerprint_engine_version,
        )
        rows: list[tuple[str, str, str, str | None, int | None]] = []
        unknown = 0
        wanted_states = states | ({"failed"} if retry_outdated else frozenset())
        with factory() as session:
            if paths is not None:
                wanted = list(dict.fromkeys(normalize_path(Path(path)) for path in paths))
                found: set[str] = set()
                for start in range(0, len(wanted), _QUERY_CHUNK):
                    chunk = wanted[start : start + _QUERY_CHUNK]
                    for row in session.execute(
                        select(*columns).where(InventoryRecordModel.normalized_path.in_(chunk))
                    ):
                        found.add(str(row.normalized_path))
                        rows.append(
                            (
                                str(row.path),
                                str(row.normalized_path),
                                row.fingerprint_state,
                                row.status,
                                row.fingerprint_engine_version,
                            )
                        )
                unknown = len(set(wanted) - found)
            else:
                query = select(*columns).where(
                    InventoryRecordModel.fingerprint_state.in_(wanted_states)
                    | (InventoryRecordModel.status == "error")
                )
                for row in session.execute(query):
                    rows.append(
                        (
                            str(row.path),
                            str(row.normalized_path),
                            row.fingerprint_state,
                            row.status,
                            row.fingerprint_engine_version,
                        )
                    )
        root_prefixes = [normalize_path(Path(root)).rstrip("\\/") + os.sep for root in roots or ()]
        selected: list[tuple[str, str]] = []
        skipped = 0
        outdated = 0
        scan_errors = 0
        for path, normalized, state, status, engine in rows:
            if root_prefixes and not any(normalized.startswith(root) for root in root_prefixes):
                continue
            if status == "error" and not skipped_by_folder(path, names, prefixes):
                scan_errors += 1
            if (status or "") in _UNAVAILABLE:
                continue
            is_outdated = (
                retry_outdated
                and state == "failed"
                and (engine is None or int(engine) < FINGERPRINT_ENGINE_VERSION)
            )
            if state not in states and not is_outdated:
                continue
            if skipped_by_folder(path, names, prefixes):
                skipped += 1
                continue
            selected.append((normalized, path))
            if is_outdated and state not in states:
                outdated += 1
        selected.sort()
        files = [path for _key, path in selected]
        return (files if limit is None else files[:limit]), skipped, unknown, outdated, scan_errors

    def _deferred_stale_paths(self, is_cancelled: Callable[[], bool] | None) -> list[Path]:
        """0.7.97 part A (P3-10): the rows ``library.deep_research.deferred`` lists
        for a stale or missing fingerprint, every page."""

        from beatneat.automation.research_completion import (
            MISSING_FINGERPRINT,
            STALE_FINGERPRINT,
            deferred_research_audit,
        )

        found: list[Path] = []
        offset = 0
        while True:
            page = deferred_research_audit(
                self._service.session_factory,
                limit=5_000,
                offset=offset,
                is_cancelled=is_cancelled,
            )
            items = list(page.get("items") or [])
            found.extend(
                Path(str(item["path"]))
                for item in items
                if item.get("reason") in {STALE_FINGERPRINT, MISSING_FINGERPRINT}
            )
            offset += len(items)
            if not items or offset >= int(page.get("count") or 0):
                return found

    def _various_first(self, files: list[str]) -> list[str]:
        """0.7.97 part A (P3-10): the Various Artists rows (album artist Various
        Artists, or below a "Various Artists" folder) first, each part in path order."""

        if not files:
            return files
        various: set[str] = set()
        with self._service.session_factory() as session:
            for start in range(0, len(files), _QUERY_CHUNK):
                chunk = [normalize_path(Path(path)) for path in files[start : start + _QUERY_CHUNK]]
                for normalized, album_artist in session.execute(
                    select(
                        InventoryRecordModel.normalized_path, InventoryRecordModel.album_artist
                    ).where(InventoryRecordModel.normalized_path.in_(chunk))
                ):
                    if (album_artist or "").casefold() in {"various artists", "various artist"}:
                        various.add(str(normalized))

        def is_various(path: str) -> bool:
            folders = {part.casefold() for part in PureWindowsPath(path).parent.parts}
            return normalize_path(Path(path)) in various or bool(
                folders & {"various artists", "various artist", "various"}
            )

        return [path for path in files if is_various(path)] + [
            path for path in files if not is_various(path)
        ]

    def run(
        self,
        *,
        paths: Sequence[Path] | None = None,
        roots: Sequence[Path] | None = None,
        skip_folders: Sequence[str] | None = None,
        include_failed: bool = False,
        limit: int | None = None,
        count_only: bool = False,
        deferred_stale: bool = False,
        va_first: bool = False,
        retry_outdated: bool | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        if deferred_stale:
            # 0.7.97 part A (P3-10): the deferred rows' stale fingerprints.
            if paths is not None:
                raise ValueError("deferred_stale selects its own files; give no paths.")
            paths = self._deferred_stale_paths(is_cancelled) or []
            if not paths:
                return {
                    "read_only": count_only,
                    "selected": 0,
                    "deferred_stale": True,
                    "next_step": None,
                }
            paths = paths[:MAX_NAMED_PATHS]
        if paths is not None and not 1 <= len(paths) <= MAX_NAMED_PATHS:
            raise ValueError(f"paths names 1-{MAX_NAMED_PATHS:,} files.")
        if roots is not None and not 1 <= len(roots) <= MAX_ROOTS:
            raise ValueError(f"roots names 1-{MAX_ROOTS} folders.")
        if limit is not None and (isinstance(limit, bool) or not 1 <= int(limit) <= 1_000_000):
            raise ValueError("limit is 1-1,000,000 files.")
        settings = self._service._settings()
        skip = list(settings.fingerprint_skip_folders if skip_folders is None else skip_folders)
        names, prefixes = skip_folder_entries(skip)
        states = MISSING_STATES | (RETRY_STATES if include_failed else frozenset())
        # 0.8.x (unreleased; part Y): the failures of an older engine, once.
        outdated_wanted = (
            retry_outdated
            if retry_outdated is not None
            else getattr(settings, "fingerprint_retry_outdated_failures", "automatic")
            == "automatic"
        )
        started = time.monotonic()
        files, skipped, unknown, outdated, scan_errors = self._select(
            paths=paths,
            roots=roots,
            states=states | (RETRY_STATES if deferred_stale else frozenset()),
            names=names,
            prefixes=prefixes,
            limit=None if limit is None or va_first else int(limit),
            retry_outdated=bool(outdated_wanted),
        )
        if va_first:
            files = self._various_first(files)
            if limit is not None:
                files = files[: int(limit)]
        chunk_size = int(settings.fingerprint_run_chunk_size)
        workers = int(settings.fingerprint_run_workers)
        base: dict[str, Any] = {
            "selected": len(files),
            "states": sorted(states),
            "skipped_by_folder": skipped,
            "skip_folders": skip,
            "not_current_inventory": unknown,
            "scan_errors": scan_errors,
            "scan_error_note": scan_error_note(scan_errors),
            "chunk_size": chunk_size,
            "workers": workers,
            # 0.7.97 part A (P3-10).
            "deferred_stale": deferred_stale,
            "va_first": va_first,
            "decode_fallback": settings.fingerprint_decode_fallback,
            # 0.8.x (unreleased; part Y).
            "retry_outdated": bool(outdated_wanted),
            "outdated_failures": outdated,
            "engine_version": FINGERPRINT_ENGINE_VERSION,
        }
        if count_only:
            return {
                "read_only": True,
                **base,
                "sample": files[:20],
                "next_step": (
                    (
                        "Run fingerprinting on these files to measure them. A tracked run "
                        "lets you monitor progress and continue."
                    )
                    if files
                    else None
                ),
            }
        adapter = ChromaprintAdapter(executable=settings.fingerprint_executable)
        # 0.7.97 part A (P3-4): with the error-tolerant decode as fallback.
        configure_decode_fallback(adapter, settings)
        availability = adapter.availability()
        if not availability.available:
            raise ValueError(
                f"Fingerprinting needs the Chromaprint executable. Check its location in "
                f"Settings. {availability.reason}"
            )
        processor = FingerprintService(self._service.session_factory, adapter)
        outcomes: Counter[str] = Counter()
        failures: list[dict[str, Any]] = []
        done = 0
        lane_waits = 0
        lane_wait_seconds = 0.0
        stop_reason: str | None = None

        def cancelled() -> bool:
            return is_cancelled is not None and is_cancelled()

        def report(message: str) -> None:
            if progress is not None:
                progress(done, len(files), message)

        kinds: Counter[str] = Counter()

        def fingerprint(path: str) -> tuple[str, str, str | None, str | None]:
            if cancelled():
                return path, "not_processed", None, None
            try:
                record = processor.fingerprint_file(Path(path))
            except Exception as error:  # one file's surprise is its outcome, never the run's end
                return path, "error", f"{type(error).__name__}: {error}"[:300], None
            state = str(getattr(record.fingerprint_state, "value", record.fingerprint_state))
            reason = getattr(record, "unresolved_reason", None) or getattr(
                record, "error_message", None
            )
            kind = getattr(record, "fingerprint_failure_kind", None)
            return path, state, None if state == "ready" else (reason or state), kind

        report(f"Fingerprinting {plural(len(files), 'file')} never fingerprinted.")
        for start in range(0, len(files), chunk_size):
            if cancelled():
                stop_reason = "cancelled"
                break
            chunk = files[start : start + chunk_size]
            admitted = self._admit(chunk, cancelled, report)
            lane_waits += admitted[1]
            lane_wait_seconds += admitted[2]
            if admitted[0] is None:
                stop_reason = admitted[3] or "cancelled"
                break
            try:
                with ThreadPoolExecutor(
                    max_workers=max(1, min(workers, len(chunk))),
                    thread_name_prefix="fingerprint-missing",
                ) as executor:
                    for path, state, reason, kind in executor.map(fingerprint, chunk):
                        if state == "not_processed":
                            continue
                        done += 1
                        outcomes[state] += 1
                        if kind:
                            kinds[str(kind)] += 1
                        if reason is not None and len(failures) < MAX_LISTED_FAILURES:
                            failures.append(
                                {
                                    "path": path,
                                    "state": state,
                                    "reason": reason,
                                    **({"failure_kind": kind} if kind else {}),
                                }
                            )
            finally:
                self._service.activity.end(admitted[0])
            report(f"Fingerprinted {done:,} of {plural(len(files), 'file')}.")
            if cancelled():
                stop_reason = "cancelled"
                break
        elapsed = time.monotonic() - started
        return {
            "status": "completed" if stop_reason is None else "stopped",
            "stop_reason": stop_reason,
            "cancelled": stop_reason == "cancelled",
            **base,
            "processed": done,
            "not_processed": len(files) - done,
            "by_state": dict(sorted(outcomes.items())),
            "fingerprinted": outcomes.get("ready", 0),
            # 0.8.x (unreleased; part Y): why the failed files' audio is unreadable.
            "failure_kinds": dict(sorted(kinds.items())),
            "failures": failures,
            "failures_truncated": sum(
                count for state, count in outcomes.items() if state != "ready"
            )
            > len(failures),
            "lane_waits": lane_waits,
            "lane_wait_seconds": round(lane_wait_seconds, 1),
            "elapsed_seconds": round(elapsed, 3),
            "files_per_second": round(done / elapsed, 2) if elapsed > 0 else None,
            "next_step": (
                "Continue fingerprinting to measure the remaining files."
                if done < len(files)
                else _completion_step(files)
                if deferred_stale
                else None
            ),
        }

    def _admit(
        self,
        chunk: Sequence[str],
        cancelled: Callable[[], bool],
        report: Callable[[str], None],
    ) -> tuple[str | None, int, float, str | None]:
        """Admit one chunk to the research lane as a ``library.fingerprint`` of exactly its
        paths, waiting (cancellably) while a write of some of them runs. Returns the activity
        id (None: stopped), the waits, the seconds waited and why it stopped."""

        registry = self._service.activity
        waits = 0
        waited = 0.0
        while True:
            try:
                activity_id = registry.begin(
                    "library.fingerprint",
                    transport=OPERATION,
                    arguments={"paths": list(chunk)},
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
