"""Count work that should be proportional to what a Review selection displays."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QCheckBox, QGridLayout, QLabel, QStyle, QWidget
from tests.ui.test_v08xw_review_why_panel import _library, _select, _window

from beatneat.application.review_warnings import approval_warnings
from beatneat.ui import design_system
from beatneat.ui.review_fields_controller import (
    KEEP_COLUMN,
    NOW_COLUMN,
    PROPOSED_COLUMN,
    ReviewFieldsController,
)
from beatneat.ui.review_queue_index import review_cells
from beatneat.ui.review_queue_model import ReviewQueueModel
from beatneat.ui.table_widgets import SelectionCheckBoxTableView, _SemanticRowBackgroundDelegate
from beatneat.ui.theme import stylesheet_for_theme


def test_hidden_why_body_waits_for_the_latest_proposal(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _window(qtbot, _library(tmp_path))
    workspace = window.review_workspace
    panel = workspace.why_panel
    workspace.set_why_expanded(False)
    built: list[object] = []
    show_steps = panel._show_steps

    def record(steps: Any) -> None:
        built.append(steps)
        show_steps(steps)

    monkeypatch.setattr(panel, "_show_steps", record)
    _select(window, "Afterglow")
    _select(window, "Velvet Road")

    assert panel.shown is not None
    latest = panel.shown.document
    assert "Velvet Road" in panel.text_for_copy()
    assert built == []

    workspace.set_why_expanded(True)
    assert built == [latest.steps]
    assert [row.step for row in panel.step_rows] == list(latest.steps)
    assert panel.check_title.text() == "Listen before approving"
    workspace.set_why_expanded(False)
    workspace.set_why_expanded(True)
    assert built == [latest.steps]


def test_collapsed_why_does_not_update_hidden_meters_or_rich_verdict(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _window(qtbot, _library(tmp_path))
    workspace = window.review_workspace
    panel = workspace.why_panel
    workspace.set_why_expanded(False)
    work: Counter[str] = Counter()
    song_meter = panel.song_meter.set_meter
    set_verdict = panel.verdict.setText

    def count_meter(meter: Any) -> None:
        work["meter"] += 1
        song_meter(meter)

    def count_verdict(text: str) -> None:
        work["verdict"] += 1
        set_verdict(text)

    monkeypatch.setattr(panel.song_meter, "set_meter", count_meter)
    monkeypatch.setattr(panel.verdict, "setText", count_verdict)
    _select(window, "Afterglow")
    _select(window, "Velvet Road")
    assert panel.shown is not None
    assert "Velvet Road" in panel.text_for_copy()
    assert any(figure.text() for figure in panel.compact_figures)
    assert work == {}

    workspace.set_why_expanded(True)
    assert work == {"meter": 1, "verdict": 1}
    assert panel.verdict.accessibleName() == panel.shown.document.verdict_text


def test_an_unchanged_comparison_does_not_repolish_its_labels(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    row = QWidget()
    qtbot.addWidget(row)
    layout = QGridLayout(row)
    current = QLabel("Current")
    proposed = QLabel("Proposed")
    keep = QCheckBox()
    keep.setProperty("allowsKeep", True)
    layout.addWidget(current, 0, NOW_COLUMN)
    layout.addWidget(proposed, 0, PROPOSED_COLUMN)
    layout.addWidget(keep, 0, KEEP_COLUMN)
    calls: list[QLabel] = []

    class Style:
        def unpolish(self, _label: QLabel) -> None:
            pass

        def polish(self, label: QLabel) -> None:
            calls.append(label)

    for label in (current, proposed):
        monkeypatch.setattr(label, "style", Style)

    change = ReviewFieldsController.set_comparison_pair_changed
    change(proposed, changed=True)
    assert calls == [current, proposed]
    calls.clear()
    current.setText("Another current value & its credit")
    proposed.setText("Another proposal")
    change(proposed, changed=True)
    assert calls == []
    assert current.toolTip() == "<qt>Another current value &amp; its credit</qt>"

    change(proposed, changed=True, approved=True)
    assert calls == [proposed]
    assert proposed.property("approved") is True
    calls.clear()
    keep.setChecked(True)
    change(proposed, changed=True, approved=True)
    assert calls == [current, proposed]
    assert current.property("proposalDiff") is False
    assert proposed.property("approved") is None
    assert proposed.property("proposalKept") is True


def test_adjacent_click_paints_only_changed_rows(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _window(qtbot, _library(tmp_path))
    window.resize(1600, 1000)
    window.show()
    window.review_workspace.set_why_expanded(False)
    page = window.review_page
    table = page.review_table
    delegate = table.itemDelegate()
    paint = type(delegate).paint
    painted: Counter[tuple[int, int]] = Counter()
    bodies: list[object] = []
    show_steps = page.review_why_panel._show_steps

    def count_paint(self: Any, painter: Any, option: Any, index: Any) -> None:
        if self is delegate:
            painted[index.row(), index.column()] += 1
        paint(self, painter, option, index)

    def record_body(steps: Any) -> None:
        bodies.append(steps)
        show_steps(steps)

    def click(row: int) -> None:
        index = page.review_model.index(row, table.horizontalHeader().logicalIndex(0))
        point = table.visualRect(index).center()
        assert table.indexAt(point) == index
        QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=point)

    monkeypatch.setattr(type(delegate), "paint", count_paint)
    monkeypatch.setattr(page.review_why_panel, "_show_steps", record_body)
    table.setFocus()
    click(1)
    qtbot.waitUntil(lambda: any(row == 1 for row, _ in painted))
    qtbot.wait(30)
    # A pending window update can coalesce with the next click's dirty rows.
    # Finish setup paints before counting every paint caused by click(2).
    QCoreApplication.sendPostedEvents(window, QEvent.Type.UpdateRequest)
    painted.clear()
    bodies.clear()

    click(2)
    qtbot.waitUntil(lambda: {1, 2}.issubset(row for row, _ in painted))
    assert {row for row, _ in painted} == {1, 2}
    assert sum(painted.values()) <= 2 * page.review_model.columnCount()
    assert window.review_selection_controller.selected_count() == 1
    assert table.currentIndex().row() == 2
    assert page.review_why_panel.shown is not None
    assert bodies == []


@pytest.mark.parametrize("theme", ["midnight", "light"])
def test_select_all_reuses_the_selected_text_layout_with_identical_pixels(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, theme: str
) -> None:
    window = _window(qtbot, _library(tmp_path))
    window.setStyleSheet(stylesheet_for_theme(theme, "medium"))
    window.resize(1920, 1080)
    window.show()
    window.review_workspace.set_why_expanded(False)
    table = window.review_page.review_table
    table.setFocus()
    table.selectAll()
    total = table.model().rowCount()
    assert total > 1
    assert window.review_selection_controller.selected_count() == total
    qtbot.wait(1)
    delegate = table.itemDelegate()
    init_option = type(delegate).initStyleOption
    prepared: Counter[int] = Counter()

    def count_style(self: Any, option: Any, index: Any) -> None:
        if self is delegate and option.state & QStyle.StateFlag.State_Selected:
            prepared[index.column()] += 1
        init_option(self, option, index)

    monkeypatch.setattr(type(delegate), "initStyleOption", count_style)
    selected = table.viewport().grab().toImage()
    assert prepared
    if table.viewport().devicePixelRatioF() == 1.0:
        assert max(prepared.values()) == 1
    else:
        assert max(prepared.values()) > 1

    table.setItemDelegate(_SemanticRowBackgroundDelegate(table))
    assert selected == table.viewport().grab().toImage()


@pytest.mark.parametrize("theme", ["midnight", "light"])
def test_select_all_reuses_repeated_confidence_and_integrity_paint(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, theme: str
) -> None:
    table = SelectionCheckBoxTableView()
    qtbot.addWidget(table)
    table.setStyleSheet(stylesheet_for_theme(theme, "medium"))
    model = ReviewQueueModel(table)
    rows = list(range(32))
    cells = [
        review_cells(
            (
                "File",
                "Artist",
                f"Track {row}",
                "Album",
                "88%",
                "Evidence",
                "Ready",
                "No material anomaly",
                "Tags",
                "Provider",
            ),
            None,
        )
        for row in rows
    ]
    model.reset_rows(rows, cells)
    table.setModel(model)
    table.verticalHeader().setDefaultSectionSize(28)
    for column in range(model.columnCount()):
        table.setColumnHidden(column, column not in {2, 4, 7})
        table.setColumnWidth(column, 220)
    table.resize(730, 680)
    table.show()
    clipped_row_top = 22 * table.rowHeight(0)
    viewport_height = clipped_row_top + 19
    table.resize(table.width(), table.height() + viewport_height - table.viewport().height())
    assert table.viewport().height() == viewport_height
    paints: Counter[str] = Counter()
    paint_badge = design_system.paint_state_badge

    def badge(*args: Any, **kwargs: Any) -> Any:
        paints["integrity"] += 1
        if args[1].top() >= clipped_row_top:
            paints["clipped"] += 1
        return paint_badge(*args, **kwargs)

    def confidence_word(_score: float) -> str:
        paints["confidence"] += 1
        return "Confident"

    design_system.install_review_row_painting(
        table,
        confidence_column=4,
        state_column=6,
        integrity_column=7,
        confidence_word=confidence_word,
    )
    monkeypatch.setattr(design_system, "paint_state_badge", badge)
    table.selectAll()
    native_scale = table.viewport().devicePixelRatioF() == 1.0
    paints.clear()
    selected = table.viewport().grab().toImage()
    if native_scale:
        assert 1 <= paints["confidence"] <= 4
        assert 1 <= paints["integrity"] <= 4
    else:
        assert paints["confidence"] > 4
        assert paints["integrity"] > 4
    assert paints["clipped"] == 1
    table.setItemDelegateForColumn(
        4, design_system.ConfidenceBarDelegate(table, word=confidence_word)
    )
    table.setItemDelegateForColumn(7, design_system.ReviewIntegrityDelegate(table))
    assert selected == table.viewport().grab().toImage()


@pytest.mark.parametrize("by_keyboard", [False, True], ids=["click", "space"])
def test_select_all_finishes_input_before_painting_queue(
    qtbot: Any, tmp_path: Path, by_keyboard: bool
) -> None:
    window = _window(qtbot, _library(tmp_path))
    window.resize(1600, 1000)
    window.show()
    page = window.review_page
    table = page.review_table
    checkbox = page.review_header.checkbox
    observed: list[int] = []

    class QueuePaints(QObject):
        def eventFilter(self, _watched: QObject, event: QEvent) -> bool:
            if event.type() == QEvent.Type.Paint:
                observed.append(window.review_selection_controller.selected_count())
            return False

    paints = QueuePaints(table)
    table.viewport().installEventFilter(paints)
    table.selectRow(1)
    table.setFocus()
    if by_keyboard:
        checkbox.setFocus()
    qtbot.waitUntil(lambda: bool(observed) and observed[-1] == 1)
    observed.clear()

    if by_keyboard:
        QTest.keyClick(checkbox, Qt.Key.Key_Space)
    else:
        QTest.mouseClick(checkbox, Qt.MouseButton.LeftButton, pos=checkbox.rect().center())
    # Tick all leaves the two proposals with warnings for individual review.
    expected = {
        row
        for row in range(page.review_model.rowCount())
        if not approval_warnings(window.review_queue_controller.review_item_at_row(row))
    }
    assert len(expected) == 2
    assert {index.row() for index in table.selectionModel().selectedRows()} == expected
    assert window.review_selection_controller.selected_count() == len(expected)
    assert checkbox.checkState() == Qt.CheckState.PartiallyChecked
    assert checkbox.hasFocus()
    assert observed == []
    qtbot.waitUntil(lambda: bool(observed) and observed[-1] == len(expected))
