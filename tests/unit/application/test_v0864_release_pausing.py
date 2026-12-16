"""0.8.64: large temporaries are freed a run at a time, pausing for a busy window.

A function's large locals are freed when it returns, in one stretch of C that holds the
interpreter lock. On the synthetic library (188,753 files) Compare copies' look-alike indexes
took 129-171 ms to free, the driver's rows 40-50 ms and ``sort_pausing``'s keyed copies 47 ms,
the window waiting throughout. ``gui_yield.release_pausing`` empties them first,
``RELEASE_RUN_ITEMS`` items at a time with a pause between runs (a counter here).
"""

from __future__ import annotations

import gc
import weakref
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from tests.albums_fixtures import SeedTrack, seed_tracks
from tests.unit.application.test_v0864_compare_read_pauses import _library

from beatneat.application import duplicate_copies, gui_yield
from beatneat.db.engine import create_database, create_session_factory


class _Held:
    """An object a weak reference can follow."""


def test_dicts_and_lists_are_emptied_a_run_at_a_time_with_a_pause_between(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pauses: list[int] = []
    monkeypatch.setattr(gui_yield, "pause_for_gui", lambda: pauses.append(1))
    monkeypatch.setattr(gui_yield, "RELEASE_RUN_ITEMS", 3)
    kept = _Held()
    only_here = _Held()
    gone = weakref.ref(only_here)
    by_key: dict[int, object] = {index: _Held() for index in range(9)}
    by_key[9] = kept
    items: list[object] = [only_here, *(_Held() for _ in range(6))]
    del only_here

    gui_yield.release_pausing(by_key, items)

    assert by_key == {} and items == []
    assert len(pauses) == 4 + 3  # ten entries in runs of three, then seven items
    gc.collect()
    assert gone() is None  # freed: nothing else held it
    assert isinstance(kept, _Held)  # still referenced here: kept


def _recording(monkeypatch: pytest.MonkeyPatch, module: Any) -> list[list[int]]:
    """Each call of ``release_pausing`` in ``module``: the sizes of what it was given."""

    calls: list[list[int]] = []
    real: Callable[..., None] = gui_yield.release_pausing

    def recorded(*containers: Any) -> None:
        calls.append([len(container) for container in containers])
        real(*containers)

    monkeypatch.setattr(module, "release_pausing", recorded)
    return calls


def test_a_pausing_sort_frees_its_keyed_copies_with_pauses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _recording(monkeypatch, gui_yield)
    monkeypatch.setattr(gui_yield, "SORT_RUN_ITEMS", 4)
    items = [9, 3, 7, 1, 8, 2, 6, 4, 5, 0]

    gui_yield.sort_pausing(items, key=lambda value: -value)

    assert items == [9, 8, 7, 6, 5, 4, 3, 2, 1, 0]
    # The three runs (4, 4 and 2 keyed items), then the keyed list itself.
    assert calls == [[4, 4, 2, 10]]


def test_the_comparison_frees_its_rows_and_indexes_with_pauses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _recording(monkeypatch, duplicate_copies)
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    tracks = [SeedTrack("Album", "Band", f"Song {index}", track=index) for index in range(1, 7)]
    seed_tracks(factory, tmp_path, tracks)

    rows = duplicate_copies.load_rows(factory)

    assert len(rows) == 6
    # The driver's rows and the recordings (none here) once the rows are made.
    assert calls == [[6, 0]]

    calls.clear()
    library = _library()
    clusters = duplicate_copies.candidate_clusters(library, tolerance=2.0)

    assert len(clusters) == 5
    indexes, built = calls
    # By name and duration, fingerprint, recording, file name, identical audio.
    assert len(indexes) == 5 and indexes[0] == 8 and indexes[3] == len(library)
    # The clusters' lists and the union-find's two arrays.
    assert built == [len(library) - 5, len(library), len(library)]
