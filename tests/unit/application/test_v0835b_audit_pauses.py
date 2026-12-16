"""0.8.35 (part QB): the Tools audits pause for a busy window between rows.

The artist-name audit's model build and the release-ID, credits and comment-frame audits read
the library and the write journal in loops with no pause point, decoded compressed payloads row
by row inside single SQL statements and sorted 100,000-item lists with Python keys; beside them a
20 ms paint of the window took 0.7-1.4 s on production. Each loop now asks
``gui_yield.pause_for_gui`` (a counter here), the document SQL function pauses on a thread that
reads under ``gui_yield.sql_functions_pause``, and long sorts compute their keys with pauses
(``gui_yield.sort_pausing``). Results are unchanged.
"""

from __future__ import annotations

import gc
import threading
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

import pytest

from beatneat.application import gui_yield
from beatneat.application.artist_names import (
    LibraryRow,
    LibrarySpellings,
    build_model,
    read_alias_graph,
    read_library_spellings,
    read_research_evidence,
)
from beatneat.db import compressed_text


@pytest.fixture
def pauses(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    asked: list[str] = []
    monkeypatch.setattr(
        gui_yield, "pause_for_gui", lambda: asked.append(threading.current_thread().name)
    )
    yield asked
    gui_yield.stop_tracking()


def _library(count: int) -> LibrarySpellings:
    rows = [
        LibraryRow(
            record_id=index,
            path=f"C:\\music\\{index}.mp3",
            artist=("The Band" if index % 2 else "the band") if index % 3 else "Other Act",
            album_artist=None,
            run_id=None,
        )
        for index in range(count)
    ]
    counts: dict[str, Counter[str]] = {"artist": Counter(), "album_artist": Counter()}
    by_value: dict[tuple[str, str], list[int]] = {}
    for index, row in enumerate(rows):
        assert row.artist is not None
        counts["artist"][row.artist] += 1
        by_value.setdefault(("artist", row.artist), []).append(index)
    return LibrarySpellings(rows=rows, counts=counts, rows_by_value=by_value)  # type: ignore[arg-type]


def test_the_model_build_pauses_for_every_spelling_and_identity(pauses: list[str]) -> None:
    library = _library(60)
    model = build_model(library=library)
    assert len(pauses) >= len(model.identities) + sum(map(len, library.counts.values()))

    pauses.clear()
    again = build_model(library=library)
    # The same model with or without pauses.
    assert {key: item.document() for key, item in model.identities.items()} == {
        key: item.document() for key, item in again.identities.items()
    }


def test_the_library_research_and_alias_reads_pause_per_row(
    pauses: list[str], tmp_path: Path
) -> None:
    from beatneat.application.uat_seed import seed_synthetic_uat
    from beatneat.automation.service import AutomationService

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0835b-pauses")
    service = AutomationService.open(seeded.app_paths)
    try:
        library = read_library_spellings(service.session_factory, intake_folders=())
        assert library.rows
        assert len(pauses) >= len(library.rows)
        pauses.clear()
        read_research_evidence(service.session_factory, library.rows)
        assert len(pauses) >= len(library.rows)  # every row is looked at once
        pauses.clear()
        read_alias_graph(service.session_factory)
    finally:
        service.close()


def test_sort_pausing_sorts_as_list_sort_and_pauses_per_item(
    pauses: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(gui_yield, "SORT_RUN_ITEMS", 7)  # many runs to merge
    items = [(index * 7919) % 101 for index in range(101)] + [5, 5]
    tagged = [(value, position) for position, value in enumerate(items)]
    expected = sorted(tagged, key=lambda pair: pair[0] // 10)
    gui_yield.sort_pausing(tagged, lambda pair: pair[0] // 10)
    assert tagged == expected  # stable: equal keys keep their order across runs
    assert len(pauses) >= 2 * len(items)  # a pause per key and per merged item

    plain = [f"id-{(index * 37) % 50:02d}" for index in range(50)]
    gui_yield.sort_pausing(plain)
    assert plain == sorted(plain)


def test_the_document_function_pauses_only_inside_a_paused_read(pauses: list[str]) -> None:
    packed = compressed_text.encode("{" + '"a": "' + "b" * 2000 + '"}', enabled=True)
    assert isinstance(packed, bytes)
    gui_yield.track(threading.get_ident() + 1)  # a GUI thread other than this one

    compressed_text.sql_document(packed)
    assert pauses == []  # an ordinary read (or a write) never waits in the function
    with gui_yield.sql_functions_pause():
        assert compressed_text.sql_document(packed) == compressed_text.decode(packed)
        compressed_text.sql_document("plain text")
    assert len(pauses) == 2
    compressed_text.sql_document(packed)
    assert len(pauses) == 2

    @gui_yield.pausing_sql_reads
    def reader() -> object:
        return compressed_text.sql_document(packed)

    reader()
    assert len(pauses) == 3

    gui_yield.stop_tracking()
    with gui_yield.sql_functions_pause():
        compressed_text.sql_document(packed)
    assert len(pauses) == 3  # outside the desktop nothing is tracked


def test_a_long_lived_build_restores_collection_thresholds_even_on_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from beatneat.ui import gui_thread_priority

    collected: list[int] = []
    monkeypatch.setattr(gui_thread_priority.gc, "collect", collected.append)
    monkeypatch.setattr(gui_thread_priority, "_TUNED", [True])
    before = gc.get_threshold()
    with pytest.raises(RuntimeError), gui_thread_priority.long_lived_build():
        assert gc.get_threshold()[2] > before[2]
        raise RuntimeError("stopped")
    assert gc.get_threshold() == before
    assert collected == [1]

    monkeypatch.setattr(gui_thread_priority, "_TUNED", [False])  # tests and servers: nothing
    with gui_thread_priority.long_lived_build():
        assert gc.get_threshold() == before
    assert collected == [1]
