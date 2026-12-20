"""0.8.34 (part SA): Review's filter box and the window's job checks.

* T-08: each key in Review's filter box filtered every loaded row and sorted them again
  (120-180 ms per key on an 81,000-proposal production queue). The desktop application now
  filters once typing pauses; a query that only grows narrows the last filter's rows; a filter
  of the same rows takes its order from the kept sort of every row.
* Part RA's leftovers: ``window_controllers`` searched the window's children (``findChildren``)
  about 150 times per queue arrival, through ``_has_active_job``; ``_REVIEW_ROWS_PER_CHUNK`` was
  unused.

Everything here is synthetic.
"""

from __future__ import annotations

import random
from dataclasses import replace
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Qt

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.review_repository import ReviewQueueItem
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.review_queue_index import CELL_KEYS, CELL_TEXTS, review_cells
from beatneat.ui.review_queue_model import ReviewQueueModel
from beatneat.ui.window_controller import WindowController


def _item(folder: Path, index: int) -> ReviewQueueItem:
    item = ReviewQueueItem(
        inventory_record_id=index + 1,
        path=str(folder / f"Artist {index % 7}" / f"track-{index:05d}.mp3"),
        current_title=None,
        current_artist=None,
        current_album=None,
        current_album_artist=None,
        current_track_number=None,
        current_track_total=None,
        current_disc_number=None,
        current_disc_total=None,
        top_candidate_id=f"candidate-{index}",
        proposed_title=f"Title {index % 13}",
        proposed_artist=f"Artist {index % 7}",
        proposed_album="Album",
        confidence_score=(index % 10) / 10,
        candidate_count=1,
        review_state="required" if index % 3 else "approved",
        provider="Synthetic",
        reason="Synthetic evidence",
        candidate_status="proposed" if index % 3 else "selected",
    )
    return replace(item)


def _window(qtbot: Any, tmp_path: Path, rows: int = 300) -> MainWindow:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    # 0.8.58: every state, so the whole synthetic queue (approved rows too) is filtered.
    window = MainWindow(factory, user_settings=UserSettings(review_start_state="all"))
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_queue_controller.show_review_queue(
        [_item(tmp_path, index) for index in range(rows)]
    )
    return window


def _shown_files(window: MainWindow) -> list[str]:
    model = window.review_page.review_model
    return [str(model.item(row, 0).text()) for row in range(model.rowCount())]


def _expected(window: MainWindow, query: str) -> list[str]:
    """What a scan of every row shows for ``query`` (the files, in the table's order)."""

    terms = query.casefold().split()
    index = window.review_queue_controller._index
    assert index is not None
    sources = [
        source
        for source in range(len(index.items))
        if all(term in index.search_texts[source] for term in terms)
    ]
    model = window.review_page.review_model
    header = window.review_page.review_header
    column = header.sortIndicatorSection()
    descending = header.sortIndicatorOrder() == Qt.SortOrder.DescendingOrder
    if window.review_page.review_table.isSortingEnabled():
        sources = sorted(
            sources, key=lambda s: model.cells[s][CELL_KEYS][column], reverse=descending
        )
    return [index.cells[source][CELL_TEXTS][0] for source in sources]


# --- T-08 ---------------------------------------------------------------------------------------


def test_the_desktop_filters_review_once_typing_pauses(qtbot: Any, tmp_path: Path) -> None:
    window = _window(qtbot, tmp_path)
    controller = window.review_queue_controller
    applied: list[str] = []
    original = controller._apply_review_filter

    def counted() -> None:
        applied.append(window.review_page.review_search_box.text())
        original()

    controller._review_filter_typing.timeout.disconnect()
    controller._review_filter_typing.timeout.connect(counted)
    window._defer_startup_work = True
    try:
        box = window.review_page.review_search_box
        for text in ("t", "tr", "tra", "trac", "track-0001"):
            box.setText(text)
        assert applied == []  # nothing filtered while typing
        qtbot.waitUntil(lambda: applied == ["track-0001"], timeout=5_000)
    finally:
        window._defer_startup_work = False
    assert _shown_files(window) == _expected(window, "track-0001")


def test_a_growing_query_narrows_and_shows_the_same_rows_as_a_full_scan(
    qtbot: Any, tmp_path: Path
) -> None:
    window = _window(qtbot, tmp_path)
    box = window.review_page.review_search_box
    for query in ("a", "ar", "artist", "artist 3", "artist 3 title 1", "artist 3 title", "rtist"):
        box.setText(query)
        assert _shown_files(window) == _expected(window, query), query
    # A state chip, then a query within it, then the chip again: never stale rows.
    window.review_queue_controller.set_review_state_filter("decide")
    box.setText("title 1")
    decided = set(_shown_files(window))
    assert decided and decided <= set(_expected(window, "title 1"))
    window.review_queue_controller.set_review_state_filter("all")
    assert _shown_files(window) == _expected(window, "title 1")
    box.setText("")
    assert len(_shown_files(window)) == 300


def test_a_filter_of_the_same_rows_sorts_as_a_stable_sort_of_its_rows(qtbot: Any) -> None:
    generator = random.Random(834)
    texts = [f"{generator.choice('ABCDE')}{generator.randint(0, 3)}" for _ in range(400)]
    cells = [
        review_cells((f"file-{n:03d}", text, "", "", "", "", "", ""), None)
        for n, text in enumerate(texts)
    ]
    model = ReviewQueueModel()
    token = object()
    for order in (Qt.SortOrder.AscendingOrder, Qt.SortOrder.DescendingOrder):
        for rows in (list(range(400)), sorted(generator.sample(range(400), 37)), [5]):
            model.reset_rows(rows, cells, cells_source=token)
            model.sort(1, order)
            expected = sorted(
                rows,
                key=lambda source: cells[source][CELL_KEYS][1],
                reverse=order == Qt.SortOrder.DescendingOrder,
            )
            assert model.rows == expected
    # A live State text changes a row's keys: the kept orders are dropped with it.
    model.reset_rows(list(range(400)), cells, cells_source=token)
    model.sort(6, Qt.SortOrder.DescendingOrder)  # kept: every State text is equal
    model.sort(6, Qt.SortOrder.AscendingOrder)
    row = model.row_of_source(399)
    assert row is not None
    model.set_state_text(row, "ZZZ")
    model.sort(6, Qt.SortOrder.DescendingOrder)
    assert model.rows[0] == 399


# --- Part RA's leftovers ------------------------------------------------------------------------


def test_job_checks_do_not_search_the_window_for_its_controllers(
    qtbot: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    window = _window(qtbot, tmp_path, rows=3)
    searched = window.findChildren(
        WindowController, options=Qt.FindChildOption.FindDirectChildrenOnly
    )
    assert set(window.window_controllers()) == set(searched)
    calls: list[object] = []
    original = QObject.findChildren

    def counted(self: QObject, *args: Any, **kwargs: Any) -> Any:
        if args and args[0] is WindowController:
            calls.append(args)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(MainWindow, "findChildren", counted)
    assert window._has_active_job() is False
    window.library_actions_controller.update_library_actions()
    assert calls == []
    assert not hasattr(MainWindow, "_REVIEW_ROWS_PER_CHUNK")
