"""0.9.10: the arrow keys go on after E twice, and U takes a skip back."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from tests.ui.test_v0858_review_workbench import _library, _window


def test_down_goes_on_after_the_evidence_was_opened_and_closed(qtbot: Any, tmp_path: Path) -> None:
    factory, _paths = _library(tmp_path)
    window = _window(qtbot, factory)
    window.activateWindow()
    table, workspace = window.review_page.review_table, window.review_workspace
    table.selectRow(0)
    table.setFocus()
    qtbot.waitUntil(lambda: QApplication.focusWidget() is table)
    qtbot.keyClick(table, Qt.Key.Key_E)
    qtbot.waitUntil(lambda: workspace.evidence_visible)
    focused = QApplication.focusWidget()
    assert focused is not None
    qtbot.keyClick(focused, Qt.Key.Key_E)
    qtbot.waitUntil(lambda: not workspace.evidence_visible)
    focused = QApplication.focusWidget()
    assert focused is table
    qtbot.keyClick(focused, Qt.Key.Key_Down)
    assert table.currentIndex().row() == 1


def test_the_list_has_the_keyboard_when_apply_goes_away(qtbot: Any, tmp_path: Path) -> None:
    factory, _paths = _library(tmp_path)
    window = _window(qtbot, factory)
    table, bar = window.review_page.review_table, window.review_workspace.apply_bar
    bar.set_pending(3)
    for button, change in (
        (bar.apply_button, {"approved": 3, "held_reason": "A write is running."}),
        (bar.apply_button, {"approved": 0}),
        (bar.show_button, {"approved": 0}),
    ):
        bar.set_pending(3)
        button.setFocus()
        assert window.focusWidget() is button
        bar.set_pending(**change)  # type: ignore[arg-type]
        assert window.focusWidget() is table


def test_skip_follows_the_song_through_rename(qtbot: Any, tmp_path: Path) -> None:
    from dataclasses import replace

    from beatneat.ui.review_queue_controller import _review_dynamic
    from beatneat.ui.review_queue_index import build_review_queue_index

    factory, _paths = _library(tmp_path)
    window = _window(qtbot, factory)
    controller = window.review_queue_controller
    first, second = controller.review_queue_index().items[:2]
    controller.mark_skipped([Path(first.path)])
    moved = build_review_queue_index(
        [replace(first, path=second.path), replace(second, path=first.path)],
        settings=window._user_settings,
        roots=(),
    )
    assert _review_dynamic(moved, controller._review_filter_spec(), None).skipped == 1


def test_u_takes_back_the_last_skip(qtbot: Any, tmp_path: Path) -> None:
    factory, _paths = _library(tmp_path)
    window = _window(qtbot, factory)
    window.activateWindow()
    page = window.review_page
    table, skipped = page.review_table, window.review_workspace.state_segment.buttons["skipped"]
    model = page.review_model
    table.setFocus()
    row = table.currentIndex().row()
    title = str(model.item(row, 2).text())  # type: ignore[union-attr]
    qtbot.keyClick(table, Qt.Key.Key_S)
    qtbot.waitUntil(lambda: skipped.text() == "Skipped 1")
    assert table.currentIndex().row() == row
    assert model.rowCount() == 4
    assert str(model.item(row, 2).text()) != title  # type: ignore[union-attr]
    qtbot.keyClick(table, Qt.Key.Key_U)
    qtbot.waitUntil(lambda: skipped.text() != "Skipped 1")
    qtbot.waitUntil(
        lambda: str(model.item(table.currentIndex().row(), 2).text()) == title  # type: ignore[union-attr]
    )
    assert page.review_model.rowCount() == 5
