"""0.8.65, no silent refusals: a control that waits names the job it waits for."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from beatneat.ui.blocking_job import UNKNOWN, blocking_job_reason

_KEYS = ("identification", "library_processing", "cover_art", "file_mutation", "plex_sync")


def _window(**threads: Any) -> Any:
    idle = SimpleNamespace(thread=None)
    return SimpleNamespace(
        _CONFLICTING_JOBS=_KEYS,
        _identification_thread=threads.pop("identification", None),
        _identification_active_paths=threads.pop("reading", frozenset()),
        identification_controller=SimpleNamespace(_identification_current_path=None),
        _library_processing_thread=None,
        _library_processing_active_paths=frozenset(),
        library_processing_controller=SimpleNamespace(_library_processing_current_path=None),
        full_auto_controller=SimpleNamespace(job=idle, _full_auto_current_path=None),
        duplicates_controller=SimpleNamespace(write_running=lambda: False),
        _cover_art_operation=threads.pop("operation", None),
        controller_jobs=lambda: [
            SimpleNamespace(key=key, thread=thread) for key, thread in threads.items()
        ],
    )


def test_each_job_is_named() -> None:
    assert blocking_job_reason(_window(file_mutation=object())) == (
        "Available when the Apply finishes."
    )
    assert blocking_job_reason(_window(cover_art=object(), operation="discovery")) == (
        "Available when the cover search finishes."
    )
    assert (
        blocking_job_reason(_window(plex_sync=object())) == "Available when the Plex step finishes."
    )


def test_a_job_the_action_runs_beside_is_not_named() -> None:
    window = _window(identification=object())

    assert blocking_job_reason(window, ignored=("identification",)) == UNKNOWN


def test_research_reading_the_track_is_named_first() -> None:
    song = Path("Invented Song.mp3")
    window = _window(identification=object(), reading=frozenset({song.absolute()}))

    assert blocking_job_reason(window, (song,), ignored=("identification",)) == (
        "Available when research finishes reading this track."
    )
