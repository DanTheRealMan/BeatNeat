"""Name the job that holds a Review action back (0.8.65, no silent refusals).

A control that waits for another job says which one ("Available when the cover search
finishes."), never only "Wait for the active task to finish." The jobs are the window's
conflicting jobs (``MainWindow._CONFLICTING_JOBS``), looked up as ``_has_active_job`` looks them
up, and the reads of research, library processing and Full Auto on the track itself.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any, Final

_NAMES: Final[dict[str, str]] = {
    "scan": "the scan",
    "fingerprint": "fingerprinting",
    "identification": "research",
    "audio_integrity": "the audio check",
    "library_processing": "library processing",
    "full_auto": "Full Auto",
    "full_auto_end": "Full Auto",
    "exact_duplicate": "the duplicate search",
    "duplicate_recycle": "the duplicate removal",
    "library_delete": "the Library delete",
    "auto_deduplicate": "the automatic duplicate removal",
    "artwork_preflight": "the cover write",
    "artwork_mutation": "the cover write",
    "file_preflight": "the Apply",
    "file_mutation": "the Apply",
    "filename_preflight": "the Rename",
    "filename_mutation": "the Rename",
    "maintenance": "the database maintenance",
    "plex_sync": "the Plex step",
}
UNKNOWN: Final = "Available when the current job finishes."


def _reader(window: Any, paths: Iterable[Path]) -> str | None:
    """The job reading one of ``paths`` now (research, library processing or Full Auto)."""

    wanted = {path.absolute() for path in paths}
    if not wanted:
        return None
    if window._identification_thread is not None:
        current = window.identification_controller._identification_current_path
        reading = set(window._identification_active_paths)
        if current is not None:
            reading.add(current.absolute())
        if wanted & reading:
            return "research"
    if window._library_processing_thread is not None:
        current = window.library_processing_controller._library_processing_current_path
        reading = set(window._library_processing_active_paths)
        if current is not None:
            reading.add(current.absolute())
        if wanted & reading:
            return "library processing"
    full_auto = window.full_auto_controller
    current = full_auto._full_auto_current_path
    if full_auto.job.thread is not None and current is not None and current.absolute() in wanted:
        return "Full Auto"
    return None


def blocking_job_name(
    window: Any, paths: Iterable[Path] = (), *, ignored: Iterable[str] = ()
) -> str | None:
    """The plain name of the job that holds an action on ``paths`` back, or None."""

    reader = _reader(window, paths)
    if reader is not None:
        return reader
    duplicates = getattr(window, "duplicates_controller", None)
    if duplicates is not None and duplicates.write_running():
        return "the duplicate removal"
    skip = set(ignored)
    threads: dict[str, Any] = {}
    for job in window.controller_jobs():
        threads.setdefault(job.key, job.thread)
    for key in window._CONFLICTING_JOBS:
        if key in skip:
            continue
        thread = threads[key] if key in threads else getattr(window, f"_{key}_thread", None)
        if thread is None:
            continue
        if key == "cover_art":
            discovery = getattr(window, "_cover_art_operation", None) == "discovery"
            return "the cover search" if discovery else "the cover download"
        return _NAMES.get(key, "the current job")
    return None


def blocking_job_reason(
    window: Any, paths: Iterable[Path] = (), *, ignored: Iterable[str] = ()
) -> str:
    """ "Available when <job> finishes." for the job that holds the action back."""

    paths = tuple(paths)
    reader = _reader(window, paths)
    if reader is not None:
        return f"Available when {reader} finishes reading this track."
    name = blocking_job_name(window, (), ignored=ignored)
    return UNKNOWN if name is None else f"Available when {name} finishes."


__all__ = ["UNKNOWN", "blocking_job_name", "blocking_job_reason"]
