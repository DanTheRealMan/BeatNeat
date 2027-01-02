"""0.9.10: Library and Review keep their names and words readable in narrow and low windows.

Before, Title, Artist and Album had about five letters each beside the details, a widened details
pane left only the covers in the list, and a low window laid the folder buttons over each other.
"""

from __future__ import annotations

from collections.abc import Iterator
from itertools import combinations
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QCoreApplication, QPoint, QRect
from PySide6.QtGui import QColor, QFontInfo, QFontMetricsF
from PySide6.QtWidgets import QAbstractButton, QApplication, QLabel, QWidget
from tests.albums_fixtures import seed_tracks
from tests.ui.test_v0858_review_workbench import _library, _window
from tests.ui.test_v099a_tool_width import _cut

from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.ui import review_messages as words
from beatneat.ui.design_system import ConfidenceBarDelegate
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.inventory_table_model import (
    INVENTORY_ALBUM_COLUMN,
    INVENTORY_ARTIST_COLUMN,
    INVENTORY_FORMAT_COLUMN,
    INVENTORY_TITLE_COLUMN,
)
from beatneat.ui.library_workspace import EMPTY_DETAILS_WIDTH, TRACK_LIST_WIDTH
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.review_queue_index import CHANGES_COLUMN, CONFIDENCE_COLUMN
from beatneat.ui.review_queue_model import _HEADERS
from beatneat.ui.review_workspace import RAIL_PAGE_WIDTH
from beatneat.ui.style_bars import StyleBars
from beatneat.ui.table_fit import fitter_for, show_column
from beatneat.ui.theme import stylesheet_for_theme
from beatneat.ui.wrapping_row import WrappingRowLayout


@pytest.fixture
def factory(tmp_path: Path) -> SessionFactory:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    seed_tracks(factory, tmp_path / "Music")
    return factory


@pytest.fixture(autouse=True)
def styled() -> None:
    application = QApplication.instance()
    assert isinstance(application, QApplication)
    register_bundled_fonts()
    application.setStyleSheet(stylesheet_for_theme("midnight", "medium"))


@pytest.fixture
def library(qtbot: Any, factory: SessionFactory) -> Iterator[MainWindow]:
    window = MainWindow(factory)
    qtbot.addWidget(window)
    window.resize(1480, 860)
    window.show()
    qtbot.waitExposed(window)
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    window.library_workspace.show_library_view("tracks")
    _settle(qtbot)
    yield window
    window.close()


def _settle(qtbot: Any, ms: int = 120) -> None:
    QApplication.processEvents()
    QCoreApplication.sendPostedEvents()
    qtbot.wait(ms)


def _letters(window: MainWindow, column: int) -> float:
    table = window.library_page.inventory_table
    return table.columnWidth(column) / table.fontMetrics().averageCharWidth()


NAMES = (INVENTORY_TITLE_COLUMN, INVENTORY_ARTIST_COLUMN, INVENTORY_ALBUM_COLUMN)


def test_names_are_readable_beside_the_open_details(qtbot: Any, library: MainWindow) -> None:
    page = library.library_workspace
    # Without a track the pane is narrow, so the list has its room.
    library.library_page.inventory_table.clearSelection()
    qtbot.waitUntil(lambda: page.track_details.empty)
    _settle(qtbot)
    assert page.track_details.isVisible()
    assert page.track_details.width() == EMPTY_DETAILS_WIDTH
    assert min(_letters(library, column) for column in NAMES) >= 12
    library.library_page.inventory_table.selectRow(0)
    qtbot.waitUntil(lambda: not page.track_details.empty)
    _settle(qtbot)
    assert page.track_details.width() > EMPTY_DETAILS_WIDTH
    assert min(_letters(library, column) for column in NAMES) >= 12


def test_a_widened_details_pane_leaves_the_list_its_least_width(
    qtbot: Any, library: MainWindow
) -> None:
    page = library.library_workspace
    page.resize(page.size())
    library.library_page.inventory_table.selectRow(0)
    _settle(qtbot)
    splitter = page.table_splitter
    total = splitter.width()
    splitter.setSizes((total - 420, 420))
    splitter.splitterMoved.emit(total - 420, 1)
    chosen = page.track_details.width()
    assert chosen > 400
    # The window gets narrow: the pane gives way first, down to its least width.
    library.resize(1150, 800)
    _settle(qtbot)
    assert page.inventory_table.width() >= TRACK_LIST_WIDTH
    assert _letters(library, INVENTORY_TITLE_COLUMN) >= 8
    # The width set by hand is back when there is room for it.
    library.resize(1480, 860)
    _settle(qtbot)
    assert page.track_details.width() == chosen


def test_details_wait_for_a_wider_window_when_there_is_no_room(
    qtbot: Any, library: MainWindow
) -> None:
    page = library.library_workspace
    page.table_splitter.setFixedWidth(300)  # until the page lays itself out again
    assert page.track_details.isHidden() and page.track_details_toggle.isChecked()
    assert not page.track_details_toggle.isEnabled()
    assert "wider" in page.track_details_toggle.toolTip()
    page.table_splitter.setMinimumWidth(0)
    page.table_splitter.setMaximumWidth(16_777_215)
    _settle(qtbot)
    assert page.track_details.isVisible() and page.track_details_toggle.isEnabled()


def test_a_column_chosen_in_the_menu_stays_in_a_narrow_window(
    qtbot: Any, library: MainWindow
) -> None:
    table = library.library_page.inventory_table
    library.resize(1080, 728)
    _settle(qtbot)
    assert table.isColumnHidden(INVENTORY_FORMAT_COLUMN)
    show_column(table, INVENTORY_FORMAT_COLUMN, True)
    _settle(qtbot)
    assert not table.isColumnHidden(INVENTORY_FORMAT_COLUMN)
    library.resize(1100, 728)
    _settle(qtbot)
    assert not table.isColumnHidden(INVENTORY_FORMAT_COLUMN)


def _overlaps(root: QWidget) -> list[tuple[str, str]]:
    shown = [
        (widget, QRect(widget.mapTo(root, QPoint(0, 0)), widget.size()))
        for widget in root.findChildren(QWidget)
        if widget.isVisible() and isinstance(widget, QAbstractButton | QLabel)
    ]
    return [
        (first.objectName(), second.objectName())
        for (first, area), (second, other) in combinations(shown, 2)
        if area.intersects(other)
        and not first.isAncestorOf(second)
        and not second.isAncestorOf(first)
    ]


def _cut_words(page: QWidget, window: QWidget) -> list[str]:
    """What ``_cut`` finds, without the buttons that have a picture and no words."""

    found = [entry.split(": ", 1)[1].partition(" ") for entry in _cut(page, window)]
    return [f"{name} {text}" for name, _space, text in found if text.strip()]


@pytest.mark.parametrize("size", [(1366, 728), (1280, 860), (1080, 728)])
def test_library_cuts_no_words_and_lays_nothing_over_another(
    qtbot: Any, library: MainWindow, size: tuple[int, int]
) -> None:
    library.resize(*size)
    _settle(qtbot)
    page = library.library_workspace
    assert _overlaps(page.rail_scroll.widget()) == []
    assert _cut_words(page, library) == []
    library.library_page.inventory_table.selectRow(0)
    _settle(qtbot)
    assert _overlaps(page.track_details) == []
    assert _cut_words(page, library) == []


@pytest.mark.parametrize("size", [(1366, 728), (1080, 728), (1440, 900)])
def test_review_cuts_no_words(qtbot: Any, tmp_path: Path, size: tuple[int, int]) -> None:
    factory, _paths = _library(tmp_path)
    window = _window(qtbot, factory)
    window.resize(*size)
    window.review_page.review_table.selectRow(0)
    _settle(qtbot)
    workspace = window.review_workspace
    assert _cut_words(workspace, window) == []
    assert workspace.proposal_scroll.horizontalScrollBar().maximum() == 0
    needed = workspace.proposal_content.minimumSizeHint().width()
    assert workspace.proposal_scroll.viewport().width() >= needed
    window.close()


def test_the_file_name_looks_like_the_other_values(qtbot: Any, tmp_path: Path) -> None:
    factory, _paths = _library(tmp_path)
    window = _window(qtbot, factory)
    window.review_page.review_table.selectRow(0)
    _settle(qtbot)
    name, title = (
        QFontInfo(value.font())
        for value in (
            window.review_page.review_filename_value,
            window.review_page.current_title_value,
        )
    )
    assert (name.family(), name.pixelSize(), name.weight()) == (
        title.family(),
        title.pixelSize(),
        title.weight(),
    )
    window.close()


def test_a_chart_keeps_its_last_row_whole_when_the_style_brings_a_larger_font(qtbot: Any) -> None:
    bars = StyleBars()
    qtbot.addWidget(bars)
    kinds = ("Tags", "Covers", "Genres", "Names and folders", "Removals")
    bars.set_rows([(kind, 4, QColor("blue")) for kind in kinds])
    before = bars.height()
    font = bars.font()
    font.setPixelSize(30)
    bars.setFont(font)
    assert bars.height() >= len(kinds) * (QFontMetricsF(font).height() + 12) > before


def test_reviews_filters_leave_their_room_to_the_list_in_a_narrow_page(
    qtbot: Any, tmp_path: Path
) -> None:
    factory, _paths = _library(tmp_path)
    window = _window(qtbot, factory)
    workspace = window.review_workspace
    assert workspace.filters_rail.isVisible()
    workspace.setMaximumWidth(RAIL_PAGE_WIDTH - 20)  # as with Help open at 1080 px
    _settle(qtbot)
    assert not workspace.filters_rail.isVisible()
    workspace.setMaximumWidth(16_777_215)
    _settle(qtbot)
    assert workspace.filters_rail.isVisible()
    window.close()


def test_confidence_drops_its_word_where_only_title_is_left(qtbot: Any, tmp_path: Path) -> None:
    factory, _paths = _library(tmp_path)
    window = _window(qtbot, factory)
    table = window.review_page.review_table
    fitter = fitter_for(table)
    assert fitter is not None
    fitter.apply(available=900)
    whole = table.columnWidth(CONFIDENCE_COLUMN)
    fitter.apply(available=300)  # as with Help open at 1480 px
    title = _HEADERS.index(words.FIELD_TITLE)
    shown = [at for at in range(len(_HEADERS)) if not table.isColumnHidden(at)]
    # The compact Changes column now fits alongside the title and short score.
    assert shown == [title, CONFIDENCE_COLUMN, CHANGES_COLUMN]
    assert sum(table.columnWidth(at) for at in shown) == 300
    assert table.columnWidth(title) > table.columnWidth(CONFIDENCE_COLUMN)
    word = ConfidenceBarDelegate.word_width(table.fontMetrics())
    assert table.columnWidth(CONFIDENCE_COLUMN) <= whole - word
    fitter.apply(available=270)
    shown = [at for at in range(len(_HEADERS)) if not table.isColumnHidden(at)]
    assert shown == [title, CONFIDENCE_COLUMN]
    assert table.columnWidth(CONFIDENCE_COLUMN) <= whole - word
    assert table.columnWidth(title) > table.columnWidth(CONFIDENCE_COLUMN)
    fitter.apply(available=900)
    assert table.columnWidth(CONFIDENCE_COLUMN) == whole
    window.close()


class _Box(QWidget):
    def __init__(self, width: int, least: int) -> None:
        super().__init__()
        self.setMinimumSize(least, 20)
        self.resize(width, 20)
        self._width = width

    def sizeHint(self) -> Any:
        return super().sizeHint().expandedTo(self.minimumSize()).__class__(self._width, 20)


def test_a_row_shrinks_before_it_wraps_and_moves_the_chosen_part_down(qtbot: Any) -> None:
    host = QWidget()
    qtbot.addWidget(host)
    row = WrappingRowLayout(host)
    row.setContentsMargins(0, 0, 0, 0)
    title, counts, button = _Box(120, 120), _Box(200, 80), _Box(100, 100)
    for box in (title, counts, button):
        row.addWidget(box)
    host.show()
    row.let_shrink(counts)

    def lay(width: int) -> list[int]:
        host.resize(width, 200)
        row.activate()
        QApplication.processEvents()
        return [box.y() for box in (title, counts, button)]

    assert len(set(lay(500))) == 1 and counts.width() == 200
    assert len(set(lay(360))) == 1 and 80 <= counts.width() < 200  # narrower, on one line
    row.let_move_down(counts)
    title_line, counts_line, button_line = lay(280)
    assert title_line == button_line < counts_line
