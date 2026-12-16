"""Review publishes a prepared post-write refresh on the desktop."""

from __future__ import annotations

import threading
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import QItemSelectionModel, Qt
from tests.ui.test_v0833a_responsive_review import _Reads, _window
from tests.ui.test_v0836ra_review_at_scale import _desktop, _queue

import beatneat.ui.review_queue_controller as queue_module
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.ui_state_repository import ReviewKeysHintRepository
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.review_queue_index import CELL_KEYS


def test_post_write_refresh_prepares_cell_differences_off_the_gui_thread(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, reads = _desktop(qtbot, tmp_path, monkeypatch, 1_500)
    controller = window.review_queue_controller
    page = window.review_page
    model = page.review_model
    table = page.review_table
    target = window._review_items[7]
    assert controller.select_review_path(Path(target.path))
    unchanged = window._review_items[8]
    unchanged_row = model.row_of_source(8)
    assert unchanged_row is not None
    model.set_state_text(unchanged_row, "Exact State from the detail pane")
    selection_before = controller.review_selection_snapshot()
    table.sortByColumn(6, Qt.SortOrder.DescendingOrder)

    updated = replace(target, review_state="approved", candidate_status="selected")
    reads.items = [updated if item.path == target.path else item for item in reads.items]
    monkeypatch.setattr(
        queue_module,
        "read_queue_rows",
        lambda *_args, **_kwargs: SimpleNamespace(rows=(updated,), gone=()),
    )
    threads: list[threading.Thread] = []
    real_diff = queue_module._differing_columns

    def record_diff(*args: Any, **kwargs: Any) -> frozenset[int]:
        threads.append(threading.current_thread())
        return real_diff(*args, **kwargs)

    monkeypatch.setattr(queue_module, "_differing_columns", record_diff)
    applied: list[str] = []
    controller.reload_review_queue(
        defer_selection_render=True,
        changed_paths=(Path(target.path),),
        then=lambda: applied.append(
            controller.review_item_at_row(table.selectionModel().currentIndex().row()).review_state
        ),
    )
    assert controller.review_refresh_holds()
    qtbot.waitUntil(lambda: bool(applied), timeout=30_000)

    assert applied == ["approved"]
    assert not controller.review_refresh_holds()
    assert controller.review_selection_snapshot() == selection_before
    kept_row = model.row_of_source(8)
    assert kept_row is not None
    assert model.item(kept_row, 6).text() == "Exact State from the detail pane"
    assert controller.review_item_at_row(kept_row) == unchanged
    displayed = [model.cells[source][CELL_KEYS][6] for source in model.rows]
    assert displayed == sorted(displayed, reverse=True)
    assert threads and threading.main_thread() not in threads


def test_post_write_refresh_preserves_a_newer_review_selection(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, _reads = _desktop(qtbot, tmp_path, monkeypatch, 1_500)
    controller = window.review_queue_controller
    page = window.review_page
    first, second = window._review_items[7:9]
    assert controller.select_review_path(Path(first.path))
    entered, proceed = threading.Event(), threading.Event()
    real_diff = queue_module._differing_columns

    def gated(*args: Any, **kwargs: Any) -> frozenset[int]:
        entered.set()
        if threading.current_thread() is not threading.main_thread():
            assert proceed.wait(10)
        return real_diff(*args, **kwargs)

    updated = replace(first, proposed_title="Newly written proposal")
    monkeypatch.setattr(queue_module, "_differing_columns", gated)
    monkeypatch.setattr(
        queue_module,
        "read_queue_rows",
        lambda *_args, **_kwargs: SimpleNamespace(rows=(updated,), gone=()),
    )
    applied: list[bool] = []
    try:
        controller.reload_review_queue(
            defer_selection_render=True,
            changed_paths=(Path(first.path),),
            then=lambda: applied.append(True),
        )
        qtbot.waitUntil(entered.is_set, timeout=10_000)
        row = page.review_model.row_of_source(8)
        assert row is not None
        page.review_table.selectionModel().setCurrentIndex(
            page.review_model.index(row, 0),
            QItemSelectionModel.SelectionFlag.ClearAndSelect
            | QItemSelectionModel.SelectionFlag.Rows,
        )
        assert controller.review_refresh_holds()
    finally:
        proceed.set()
    qtbot.waitUntil(lambda: not controller.review_refresh_holds(), timeout=30_000)

    assert controller.review_selection_snapshot() == (frozenset({second.path}), second.path)
    assert not applied


def test_newer_full_refresh_supersedes_an_older_patch(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, reads = _desktop(qtbot, tmp_path, monkeypatch, 1_500)
    controller = window.review_queue_controller
    target = window._review_items[7]
    stale = replace(target, proposed_title="First write")
    current = replace(target, proposed_title="Second write")
    patch_started, finish_patch = threading.Event(), threading.Event()
    full_started, finish_full = threading.Event(), threading.Event()

    def read_patch(*_args: Any, **_kwargs: Any) -> object:
        patch_started.set()
        assert finish_patch.wait(15)
        return SimpleNamespace(rows=(stale,), gone=())

    def read_full(*_args: Any, **_kwargs: Any) -> object:
        full_started.set()
        assert finish_full.wait(15)
        return [current if item.path == target.path else item for item in reads.items]

    monkeypatch.setattr(queue_module, "read_queue_rows", read_patch)
    monkeypatch.setattr(queue_module.IdentificationReviewRepository, "list_full_queue", read_full)
    try:
        controller.reload_review_queue(changed_paths=(Path(target.path),))
        qtbot.waitUntil(patch_started.is_set, timeout=10_000)
        controller.reload_review_queue()
        qtbot.waitUntil(full_started.is_set, timeout=10_000)
        finish_patch.set()
        qtbot.waitUntil(lambda: not controller._review_rows_runner.busy, timeout=10_000)

        assert controller.review_refresh_holds()
        assert controller.review_items_at((Path(target.path),))[Path(target.path)] == target
    finally:
        finish_patch.set()
        finish_full.set()

    qtbot.waitUntil(lambda: not controller.review_refresh_holds(), timeout=30_000)
    assert controller.review_items_at((Path(target.path),))[Path(target.path)] == current


def test_background_review_reload_reuses_a_current_queue_until_the_database_changes(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy import text

    window, reads = _desktop(qtbot, tmp_path, monkeypatch, 1_500)
    controller = window.review_queue_controller
    model = window.review_page.review_model
    initial_rows = window._review_items
    initial_read_count = len(reads.queue_threads)

    def reload() -> None:
        done: list[bool] = []
        controller.reload_review_queue(then=lambda: done.append(True), after_write=False)
        qtbot.waitUntil(lambda: bool(done), timeout=30_000)

    reload()

    assert len(reads.queue_threads) == initial_read_count
    assert window._review_items is initial_rows
    assert model.rowCount() == len(initial_rows)

    # Another connection commits a change. The fake projects it on the next queue read.
    target = initial_rows[0]
    updated = replace(target, proposed_title="Changed by another client")
    reads.items = [updated if item.path == target.path else item for item in reads.items]
    with window._session_factory() as observer, window._session_factory() as writer:
        observer.execute(text("SELECT 1"))
        writer.execute(text("CREATE TABLE test_review_external_change (id INTEGER PRIMARY KEY)"))
        writer.commit()

    reload()

    assert len(reads.queue_threads) == initial_read_count + 1
    assert window._review_items[0] == updated
    assert model.rowCount() == len(initial_rows)


def test_first_review_open_reuses_startup_rows_and_saves_the_shortcut_hint(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = _queue(tmp_path, 1_500)
    reads = _Reads(rows).install(monkeypatch)
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(
        factory, user_settings=UserSettings(review_start_state="all"), defer_startup_work=True
    )
    qtbot.addWidget(window)
    window.resize(1366, 768)
    window.show()
    controller = window.review_queue_controller

    def hint_saved() -> bool:
        with factory() as session:
            return ReviewKeysHintRepository(session).seen()

    assert window.workspace_stack.currentIndex() == Workspace.HOME
    qtbot.waitUntil(controller.first_load_settled.is_set, timeout=15_000)
    assert len(reads.queue_threads) == 1
    assert not hint_saved()

    window.navigation.setCurrentRow(Workspace.REVIEW)
    qtbot.waitUntil(
        lambda: (
            not controller._review_queue_runner.busy
            and controller._review_draw_request is None
            and hint_saved()
        ),
        timeout=15_000,
    )
    assert window.job_surface_controller.review_keys_line.isVisible()
    assert len(reads.queue_threads) == 1


def test_first_review_open_joins_the_startup_rows_while_they_are_being_drawn(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = _queue(tmp_path, 1_500)
    reads = _Reads(rows).install(monkeypatch)
    drawing, finish = threading.Event(), threading.Event()
    prepare = queue_module._prepare_review_draw

    def gated_draw(index, *args, **kwargs):
        if len(index.items) == len(rows):
            drawing.set()
            assert finish.wait(20)
        return prepare(index, *args, **kwargs)

    monkeypatch.setattr(queue_module, "_prepare_review_draw", gated_draw)
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(
        factory, user_settings=UserSettings(review_start_state="all"), defer_startup_work=True
    )
    qtbot.addWidget(window)
    window.resize(1366, 768)
    window.show()
    controller = window.review_queue_controller

    try:
        assert window.workspace_stack.currentIndex() == Workspace.HOME
        qtbot.waitUntil(drawing.is_set, timeout=15_000)
        assert not controller._review_queue_runner.busy
        assert len(reads.queue_threads) == 1

        window.navigation.setCurrentRow(Workspace.REVIEW)
        assert not controller._review_queue_runner.busy
    finally:
        finish.set()

    qtbot.waitUntil(lambda: len(window._review_items) == len(rows), timeout=15_000)
    assert len(reads.queue_threads) == 1


def test_opening_review_rows_appear_while_the_complete_read_is_running(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = _queue(tmp_path, 80)
    _Reads(rows).install(monkeypatch)
    entered, finish = threading.Event(), threading.Event()

    def full_queue(*_args: Any, **_kwargs: Any) -> object:
        entered.set()
        assert finish.wait(20)
        return rows

    monkeypatch.setattr(queue_module.IdentificationReviewRepository, "list_full_queue", full_queue)
    monkeypatch.setattr(
        queue_module.IdentificationReviewRepository,
        "list_opening_queue",
        lambda *_args, **_kwargs: rows[:24],
        raising=False,
    )

    window = _window(qtbot, tmp_path)
    controller = window.review_queue_controller
    page = window.review_page
    try:
        qtbot.waitUntil(entered.is_set, timeout=10_000)
        qtbot.waitUntil(lambda: page.review_model.rowCount() == 24, timeout=10_000)
        assert "Loading the full queue" in page.review_filter_count.text()
        assert controller.review_refresh_holds()
        assert controller._review_queue_runner.busy
    finally:
        finish.set()
    qtbot.waitUntil(lambda: page.review_model.rowCount() == len(rows), timeout=20_000)
    assert not controller.review_refresh_holds()
    assert "Loading the full queue" not in page.review_filter_count.text()
