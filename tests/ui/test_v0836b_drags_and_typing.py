"""Drags and typing at scale (0.8.36, part RB).

* Help's guide laid its whole built column out again at every width of a drag of the window's
  border (37-72 ms a step at the median on a production copy, up to 201 ms): the
  column keeps its width while the scroll area is resized faster than ``REFLOW_PAUSE_MS`` apart
  and is laid out again once the drag pauses, the piece at the top of the view kept in place. A
  scroll bar showing or hiding (a part opening) never holds it.
* Review's queue read built the Damaged Sources rows without pausing for a busy GUI thread (10 s
  of a drag's frames waited for the interpreter lock).
* The Albums view filtered, counted and showed every album at each key of its search box
  (0.7-1.1 s for a query typed on a production copy): the desktop filters once typing pauses.

Everything here is synthetic.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QPoint
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QApplication, QLabel, QWidget

from beatneat.ui.documentation_rendering import CodeBlockWidget, CodeText, CollapsibleWidget
from beatneat.ui.documentation_workspace import DocumentationWorkspace


def _settle(qtbot: Any, ms: int) -> None:
    deadline = time.monotonic() + ms / 1000
    while time.monotonic() < deadline:
        QApplication.processEvents()
        qtbot.wait(10)


def test_the_guide_column_keeps_its_width_while_a_border_is_dragged(
    qtbot: Any, monkeypatch: Any
) -> None:
    workspace = DocumentationWorkspace()
    qtbot.addWidget(workspace)
    workspace.resize(1200, 800)
    workspace.show()
    qtbot.waitExposed(workspace)
    qtbot.waitUntil(lambda: workspace.started, timeout=20_000)
    _settle(qtbot, int(DocumentationWorkspace.SHOWN_SETTLE_SECONDS * 1000) + 600)
    column = workspace._content
    view = workspace.content_scroll.viewport()
    below = view.width() - 20
    assert below - 4 * 40 > column.minimumSizeHint().width()
    workspace.resize(workspace.width() - (view.width() - below), 800)
    _settle(qtbot, DocumentationWorkspace.REFLOW_PAUSE_MS + 400)
    start = column.width()
    assert start == view.width()

    # The first width change also keeps the live column intact.
    outer = workspace.width()
    for width in (outer - 40, outer - 80, outer - 120, outer - 160):
        workspace.resize(width, 800)
        QApplication.processEvents()
        assert column.width() == start
    assert view.width() < start
    assert workspace._column_held()
    live_layout = column.layout()
    assert live_layout is not None and not live_layout.isEnabled()
    # A filler queued before the drag must also skip measuring and building the guide.
    measured: list[bool] = []
    with monkeypatch.context() as patch:
        patch.setattr(workspace, "_learn", lambda: measured.append(True))
        workspace._fill_view()
    assert not measured
    # Native layout requests can arrive from earlier content work while the drag is held.
    real_height = column.heightForWidth
    height_queries: list[int] = []

    def height_for_width(width: int) -> int:
        height_queries.append(width)
        return real_height(width)

    with monkeypatch.context() as patch:
        patch.setattr(column, "heightForWidth", height_for_width)
        QCoreApplication.sendEvent(column, QEvent(QEvent.Type.LayoutRequest))
        workspace._fit_column()
    assert not height_queries

    # Once the drag pauses, the column takes the view's width.
    qtbot.waitUntil(lambda: workspace._content.width() == view.width(), timeout=5_000)
    assert not workspace._column_held()
    if workspace._content is column:
        assert live_layout.isEnabled()


def test_reflow_uses_latest_worker_plan_and_only_rebuilds_the_reading_neighborhood(
    qtbot: Any, monkeypatch: Any
) -> None:
    from threading import Event, get_ident

    from beatneat.ui import documentation_workspace as module

    workspace = DocumentationWorkspace()
    qtbot.addWidget(workspace)
    workspace.resize(1366, 800)
    workspace.show()
    # Simulate the reader traversing enough of the guide to make a whole-column reflow costly.
    for section in ("plex", "maintenance", "overview"):
        workspace.open_section(section)
    qtbot.waitUntil(lambda: workspace.is_built("overview"))
    workspace._shown_at -= DocumentationWorkspace.SHOWN_SETTLE_SECONDS
    previous_column = workspace._content
    previous_width = previous_column.width()
    assert workspace.is_built("plex") and workspace.is_built("maintenance")

    gui = get_ident()
    started = Event()
    resume = Event()
    calls: list[tuple[int, int]] = []
    calculate = module.reflow_lines

    def measure(sections: Any, pieces: Any, prose: int, full: int) -> Any:
        calls.append((get_ident(), full))
        if len(calls) == 1:
            started.set()
            assert resume.wait(5)
        return calculate(sections, pieces, prose, full)

    monkeypatch.setattr(module, "reflow_lines", measure, raising=False)
    try:
        workspace.resize(1700, 800)
        qtbot.waitUntil(started.is_set, timeout=5_000)
        assert workspace._content is previous_column and previous_column.width() == previous_width
        workspace.hide()
        workspace.resize(2100, 800)
        workspace.show()
        workspace.open_section("overview")
        assert workspace._content is previous_column
    finally:
        resume.set()

    def latest_layout_has_settled() -> bool:
        return (
            workspace._content is not previous_column
            and not workspace._column_held()
            and workspace._content.width() == workspace.content_scroll.viewport().width()
            and workspace.is_built("overview")
        )

    qtbot.waitUntil(latest_layout_has_settled, timeout=5_000)
    assert len(calls) == 2
    assert all(thread != gui for thread, _width in calls)
    assert calls[1][1] > calls[0][1]
    assert not workspace.is_built("plex") and not workspace.is_built("maintenance")
    assert workspace.content_scroll.verticalScrollBar().value() < 20


def test_the_latest_contents_jump_wins_while_the_guide_width_is_held(qtbot: Any) -> None:
    workspace = DocumentationWorkspace()
    qtbot.addWidget(workspace)
    workspace.resize(1366, 800)
    workspace.show()
    workspace.open_section("overview")
    workspace._shown_at -= DocumentationWorkspace.SHOWN_SETTLE_SECONDS

    workspace.resize(1800, 800)
    assert workspace._column_held()
    workspace.open_section("plex")
    workspace.open_section("maintenance")

    def target_is_at_the_top() -> bool:
        widget = workspace._section_widgets.get("maintenance")
        if widget is None or workspace._column_held():
            return False
        bar = workspace.content_scroll.verticalScrollBar()
        offset = widget.mapTo(workspace._content, QPoint()).y() - bar.value()
        return 0 <= offset <= 12

    qtbot.waitUntil(target_is_at_the_top)


@pytest.mark.parametrize("case", ["prose", "code", "offscreen-code", "disclosure"])
def test_large_guide_reflow_restores_text_selection_and_reading_position(
    qtbot: Any, qtlog: Any, case: str
) -> None:
    code = case in {"code", "offscreen-code"}
    anchor = "settings-details/appearance/documentation_width"
    destination = "ai-and-cli-examples/setup" if code else "overview"
    if case == "disclosure":
        destination = anchor
    workspace = DocumentationWorkspace()
    qtbot.addWidget(workspace)
    workspace.resize(1366, 800)
    workspace.show()
    qtbot.waitExposed(workspace)
    workspace.activateWindow()
    qtbot.waitUntil(workspace.isActiveWindow)
    for section in ("plex", "maintenance", destination):
        workspace.open_section(section)
    previous = workspace._content
    bar = workspace.content_scroll.verticalScrollBar()

    def reading_view_ready() -> bool:
        return not workspace._filler.isActive() and all(
            not group._filler.isActive() for group in previous.findChildren(CollapsibleWidget)
        )

    if code:
        qtbot.waitUntil(lambda: bool(previous.findChildren(CodeBlockWidget)))
        code_block = previous.findChildren(CodeBlockWidget)[0]
        text = code_block.text_view
        text.setFocus()
        cursor = text.textCursor()
        cursor.setPosition(24)
        cursor.setPosition(4, QTextCursor.MoveMode.KeepAnchor)
        text.setTextCursor(cursor)
        selected = cursor.selectedText()
    else:
        if case == "disclosure":
            text = workspace._collapsibles["settings-details/appearance"].reveal(anchor)
            workspace._release_held()
        else:
            text = workspace._section_widgets["overview"].findChild(QLabel, "documentationSummary")
        assert isinstance(text, QLabel)
        text.setFocus()
        text.setSelection(4, 20)
        selected = text.selectedText()
    assert QApplication.focusWidget() is text
    assert selected
    assert workspace._has_large_built_content()
    if case in {"prose", "offscreen-code"}:
        reading_block = workspace._section_widgets["overview"]
    elif case == "code":
        reading_block = code_block
    else:
        reading_block = text
    workspace._settle_layout()
    bar.setValue(reading_block.mapTo(previous, QPoint()).y() + 12)
    qtbot.waitUntil(reading_view_ready, timeout=10_000)
    workspace._settle_layout()
    top = reading_block.mapTo(previous, QPoint()).y()
    bar.setValue(top + 12)
    assert bar.value() == top + 12

    with qtbot.waitSignal(workspace.reflow_finished, timeout=10_000):
        if case == "disclosure":
            workspace.set_width_mode("full")
        else:
            workspace.resize(1920, 800)

    assert workspace._content is not previous
    restored = QApplication.focusWidget()
    assert restored is not None and workspace._content.isAncestorOf(restored)
    if code:
        assert isinstance(restored, CodeText)
        assert restored.textCursor().selectedText() == selected
        assert restored.textCursor().position() == 4
    else:
        assert isinstance(restored, QLabel)
        assert restored.selectedText() == selected
        assert restored.selectionStart() == 4
    if case in {"prose", "offscreen-code"}:
        new_reading_block = workspace._section_widgets["overview"]
    elif case == "code":
        new_reading_block = restored.parentWidget()
        assert isinstance(new_reading_block, CodeBlockWidget)
    else:
        new_reading_block = restored
    assert bar.value() - new_reading_block.mapTo(workspace._content, QPoint()).y() == 12
    assert all(
        "parent must be in parent hierarchy" not in record.message for record in qtlog.records
    )


def test_a_small_guide_fills_the_reflowed_view_one_block_per_turn(
    qtbot: Any, monkeypatch: Any
) -> None:
    workspace = DocumentationWorkspace()
    qtbot.addWidget(workspace)
    workspace.resize(1366, 800)
    workspace.show()
    workspace.open_section("overview")
    workspace._shown_at -= DocumentationWorkspace.SHOWN_SETTLE_SECONDS
    assert not workspace._has_large_built_content()

    budgets: list[float] = []
    monkeypatch.setattr(workspace, "_piece_needed", lambda: None if budgets else (0, 0))
    monkeypatch.setattr(workspace, "_build_batch", lambda _piece, budget: budgets.append(budget))
    workspace.resize(1700, 800)
    qtbot.waitUntil(lambda: len(budgets) == 1)
    assert budgets == [0.0]


def test_a_failed_reflow_plan_releases_the_column_and_uses_the_target_width(
    qtbot: Any, monkeypatch: Any
) -> None:
    from beatneat.ui import documentation_workspace as module

    workspace = DocumentationWorkspace()
    qtbot.addWidget(workspace)
    workspace.resize(1366, 800)
    workspace.show()
    workspace.open_section("overview")
    workspace._shown_at -= DocumentationWorkspace.SHOWN_SETTLE_SECONDS

    def failed_plan(*_args: object) -> None:
        raise RuntimeError("Synthetic layout worker failure")

    monkeypatch.setattr(module, "reflow_lines", failed_plan)
    workspace.resize(1700, 800)
    qtbot.waitUntil(
        lambda: (
            not workspace._column_held()
            and workspace._content.width() == workspace.content_scroll.viewport().width()
        )
    )


def test_a_scroll_bar_showing_or_hiding_never_holds_the_column(qtbot: Any) -> None:
    workspace = DocumentationWorkspace()
    qtbot.addWidget(workspace)
    workspace.resize(1200, 800)
    workspace.show()
    qtbot.waitUntil(lambda: workspace.started, timeout=20_000)
    _settle(qtbot, int(DocumentationWorkspace.SHOWN_SETTLE_SECONDS * 1000) + 600)
    # Only the view changes (as the scroll bar does): the area is not resized, nothing is held.
    view = workspace.content_scroll.viewport()
    for width in (view.width() - 17, view.width() + 17):
        view.resize(width, view.height())
        QApplication.processEvents()
        assert workspace._content.held_width is None


def test_the_damaged_sources_rows_pause_between_items() -> None:
    from beatneat.ui.review_queue_controller import damaged_source_rows

    pauses: list[int] = []
    rows = damaged_source_rows([], [object()] * 0, yield_gil=lambda: pauses.append(1))
    assert rows == [] and pauses == []

    class _Item:
        damaged_source = False
        path = str(Path("x.mp3"))

    damaged_source_rows([], [_Item()] * 25, yield_gil=lambda: pauses.append(1))  # type: ignore[list-item]
    assert len(pauses) == 25


def test_the_desktop_filters_albums_once_typing_pauses(qtbot: Any, tmp_path: Path) -> None:
    from dataclasses import replace

    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.ui import albums_controller as module
    from beatneat.ui.albums_controller import AlbumsController, AlbumsHost
    from beatneat.ui.albums_view import AlbumsView

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    host_widget = QWidget()
    qtbot.addWidget(host_widget)
    view = AlbumsView(host_widget)
    host = AlbumsHost(session_factory=lambda: factory, settings=lambda: None)
    controller = AlbumsController(view, host, host_widget)
    renders: list[str] = []
    real_render = controller._render

    def render() -> None:
        renders.append(controller.text)
        real_render()

    controller._render = render  # type: ignore[method-assign]
    # Tests and embedders: each key filters at once, as before.
    view.search_box.setText("a")
    assert renders == ["a"]
    # The desktop application: once typing pauses.
    controller.host = replace(host, save_in_background=lambda: True)
    renders.clear()
    for text in ("ab", "abb", "abba"):
        view.search_box.setText(text)
    assert renders == []
    qtbot.waitUntil(lambda: renders == ["abba"], timeout=module.TYPING_PAUSE_MS * 20)
    controller.shutdown()


def test_a_paint_reads_each_rows_tone_once_from_a_row_uniform_model(qtbot: Any) -> None:
    """The shared table's delegate read the tone twice per cell (the Library's model computes
    it each time); a model whose rows have one tone in every column is read once per row per
    paint, with the same look as before.

    0.8.36 merge: part RD's delegate paints a row from its background (``BackgroundRole``: the
    rows are neutral, the selection comes from the tokens) and no longer reads the pipeline
    tone, so part RB's per-row read applies to the background the delegate reads: the
    delegate's own reads drop from one per cell to one per row (Qt's own style-option reads are
    the same in both paints), and the two paints are pixel for pixel the same."""

    from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
    from PySide6.QtGui import QColor

    from beatneat.ui.table_widgets import (
        PIPELINE_ROW_TONE_ROLE,
        ROW_UNIFORM_TONES,
        SelectionCheckBoxTableView,
    )

    rows, columns = 6, 5

    class _Rows(QAbstractTableModel):
        def __init__(self) -> None:
            super().__init__()
            self.background_reads = 0
            self.tone_reads = 0

        def rowCount(self, parent: Any = None) -> int:
            return 0 if parent is not None and parent.isValid() else rows

        def columnCount(self, parent: Any = None) -> int:
            return 0 if parent is not None and parent.isValid() else columns

        def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
            if role == PIPELINE_ROW_TONE_ROLE:
                self.tone_reads += 1
                return "attention" if index.row() % 2 else None
            if role == Qt.ItemDataRole.BackgroundRole:
                self.background_reads += 1
                return QColor(200, 120, 40, 60) if index.row() % 2 else None
            return (
                f"{index.row()}:{index.column()}" if role == Qt.ItemDataRole.DisplayRole else None
            )

    def paint(uniform: bool) -> tuple[int, int, Any]:
        model = _Rows()
        setattr(model, ROW_UNIFORM_TONES, uniform)
        table = SelectionCheckBoxTableView()
        qtbot.addWidget(table)
        table.setModel(model)
        table.resize(700, 400)
        table.show()
        qtbot.waitExposed(table)
        QApplication.processEvents()
        model.background_reads = 0
        model.tone_reads = 0
        image = table.grab().toImage()
        return model.background_reads, model.tone_reads, image

    per_cell, cell_tones, cell_image = paint(False)
    per_row, row_tones, row_image = paint(True)
    assert cell_tones == row_tones == 0  # the delegate paints from the background
    assert per_cell - per_row >= rows * columns - rows
    assert cell_image == row_image
