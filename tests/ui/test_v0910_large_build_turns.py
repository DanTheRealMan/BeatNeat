"""Keep a burst of progress and a large frozen selection out of the next window turn."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.ui.test_v08xl_duplicates_refresh import FakeService, _drive, _group
from tests.ui.test_v08xl_duplicates_refresh import window as window
from tests.ui.test_v0834b_background_light import _tools

from beatneat.application.library_processing import LibraryProcessingResult
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.main_window import MainWindow


def test_comparison_progress_keeps_stage_boundaries_without_queueing_every_chunk(
    window: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = FakeService.audit_duplicate_copies
    seen = []
    stages = ("Finding possible copies.", "Counting groups.")

    def compare(service: FakeService, **options: Any) -> dict[str, Any]:
        for stage in stages:
            for done in range(0, 310_001, 1000):
                options["progress"](done, 310_000, stage)
        return original(service, **options)

    monkeypatch.setattr(FakeService, "audit_duplicate_copies", compare)
    window.duplicates_controller.preparation_progressed.connect(
        lambda done, total, stage: seen.append((done, total, stage))
    )
    _drive(window, qtbot, [_group()])
    for stage in stages:
        steps = [done for done, total, text in seen if text == stage and total == 310_000]
        assert (steps[0], steps[-1]) == (0, 310_000)
        assert len(steps) < 310


def test_opening_tags_prepares_the_empty_page_before_the_artist_names_click(
    qtbot: Any, tmp_path: Path
) -> None:
    tools = _tools(qtbot, create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    try:
        tools.show()
        tags = tools.groups["covers"]
        assert tags.open
        tags.header.click()
        assert not tags.open
        assert not tools.run_page_built
        tags.header.click()
        assert tags.open
        qtbot.waitUntil(lambda: tools.run_page_built, timeout=1000)
        assert tools.pages.currentWidget() is tools.list_page
        assert tools.run_page.adapter is None
        tools.open_tool("artist_names")
        assert tools.run_page.adapter.key == "artist_names"
    finally:
        tools.shutdown()


def test_identify_reuses_the_exact_immutable_scope_until_another_batch_joins(
    window: MainWindow,
) -> None:
    controller = window.library_processing_controller
    tracks = frozenset({Path("one.mp3").absolute()})
    controller._library_processing_paths = tracks
    assert controller.owned_background_batch_paths() is tracks
    assert controller.owned_library_processing_paths() is tracks
    pending, other = Path("two.mp3").absolute(), Path("three.mp3").absolute()
    window._pending_library_processing_batches.append((pending,))
    window.full_auto_controller._full_auto_paths = frozenset({other})
    assert controller.owned_library_processing_paths() == tracks | {pending}
    assert controller.owned_background_batch_paths() == tracks | {pending, other}


def test_identify_releases_a_large_scope_over_several_turns(window, qtbot):
    import weakref

    class Song:
        pass

    controller = window.library_processing_controller
    controller._library_processing_paths = frozenset(Song() for _ in range(20_000))
    alive = weakref.WeakSet(controller._library_processing_paths)
    controller._on_library_processing_thread_finished()
    assert not controller.owned_library_processing_paths()
    assert len(alive) > 0
    following = frozenset({Path("next.mp3").absolute()})
    controller._library_processing_paths = following
    qtbot.waitUntil(lambda: len(alive) == 0)
    assert controller.owned_library_processing_paths() is following


def test_identify_cancel_refreshes_both_lists_off_the_window_thread(window, monkeypatch):
    controller = window.library_processing_controller
    controller._library_processing_path_count = 310_000
    controller.job._cancel_requested = True
    reads = []
    monkeypatch.setattr(
        window.inventory_model, "_request_background_reload", lambda: reads.append("library")
    )
    monkeypatch.setattr(
        window.review_queue_controller,
        "_request_review_queue_read",
        lambda *, supersede: reads.append(("review", supersede)),
    )
    controller._on_library_processing_finished(
        LibraryProcessingResult(310_000, 1, 1, 1, 0, 1, 0, 0, True)
    )
    assert reads == ["library", ("review", True)]
    # The table's completion signal must not synchronously recount the same library.
    page = window.library_page
    page._library_seen = False
    monkeypatch.setattr(page, "_read_complete_total", lambda *_: pytest.fail("inline recount"))
    page.refresh_inventory_filter_count()
    assert page._total_deferred


def test_identify_cancel_clears_the_checkpoint_once(window, monkeypatch):
    controller = window.library_processing_controller
    cleared = []
    monkeypatch.setattr(
        controller, "_clear_library_processing_checkpoint", lambda: cleared.append(1)
    )
    controller.job._cancel_requested = True
    controller._on_library_processing_finished(
        LibraryProcessingResult(2, 0, 0, 0, 0, 0, 0, 0, True)
    )
    controller._on_library_processing_thread_finished()
    assert cleared == [1]
