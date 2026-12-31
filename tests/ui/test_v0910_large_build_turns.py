"""Keep a burst of progress and a large frozen selection out of the next window turn."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.ui.test_v08xl_duplicates_refresh import FakeService, _drive, _group
from tests.ui.test_v08xl_duplicates_refresh import window as window
from tests.ui.test_v0834b_background_light import _tools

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
        tags = tools.groups["tags"]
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
