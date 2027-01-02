"""Library uses the window's width.

The track list fills the window at every width (its last visible column takes what the others
leave; a window too narrow for the columns scrolls them), Details keeps its own column beside it,
the stretched width is never saved as the user's, and the Albums grid and list fill the width the
same way. A synthetic database only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QApplication
from tests.albums_fixtures import seed_tracks

from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.ui.list_layout_store import layout_store
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace


@pytest.fixture
def session_factory(tmp_path: Path) -> SessionFactory:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    seed_tracks(factory, tmp_path / "Music")
    return factory


def _window(qtbot: Any, session_factory: SessionFactory, width: int) -> MainWindow:
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.resize(width, 900)
    window.show()
    qtbot.waitExposed(window)
    return window


def _settle(qtbot: Any, ms: int = 60) -> None:
    QApplication.processEvents()
    qtbot.wait(ms)


def _last_visible_column(window: MainWindow) -> int:
    header = window.library_page.inventory_table.horizontalHeader()
    return next(
        header.logicalIndex(visual)
        for visual in range(header.count() - 1, -1, -1)
        if not header.isSectionHidden(header.logicalIndex(visual))
    )


# -- Library -----------------------------------------------------------------------------------


@pytest.mark.parametrize("width", [1920, 2560])
def test_the_track_list_fills_the_window_width(
    qtbot: Any, session_factory: SessionFactory, width: int
) -> None:
    window = _window(qtbot, session_factory, width)
    try:
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        window.library_workspace.show_library_view("tracks")
        window.library_workspace.track_details_toggle.setChecked(False)
        _settle(qtbot)
        table = window.library_page.inventory_table
        header = table.horizontalHeader()
        # The columns reach the table's right edge: no empty band after the last one.
        assert abs(header.length() - table.viewport().width()) <= 2
        # The table spans the Library's content (the window's width less the menu).
        panel = window.library_workspace.inventory_panel
        assert table.width() >= panel.width() - 60
    finally:
        window.close()


def test_with_details_open_the_list_fills_the_rest(
    qtbot: Any, session_factory: SessionFactory
) -> None:
    window = _window(qtbot, session_factory, 2560)
    try:
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        window.library_workspace.show_library_view("tracks")
        # 0.8.60: the details pane starts open (a setting); close it to measure the full list.
        window.library_workspace.track_details_toggle.setChecked(False)
        _settle(qtbot)
        table = window.library_page.inventory_table
        closed_width = table.width()
        window.library_workspace.track_details_toggle.setChecked(True)
        _settle(qtbot)
        details = window.library_workspace.track_details
        assert details.isVisible()
        # Details takes its own column beside the table, which fills the rest.
        assert details.geometry().left() >= table.geometry().right()
        assert table.width() < closed_width
        assert abs(table.horizontalHeader().length() - table.viewport().width()) <= 2
    finally:
        window.close()


def test_a_narrow_window_scrolls_the_columns_instead_of_leaving_a_gap(
    qtbot: Any, session_factory: SessionFactory
) -> None:
    window = _window(qtbot, session_factory, 1280)
    try:
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        window.library_workspace.show_library_view("tracks")
        _settle(qtbot)
        table = window.library_page.inventory_table
        assert table.horizontalHeader().length() >= table.viewport().width() - 2
    finally:
        window.close()


def test_the_stretched_width_is_not_saved_as_the_users(
    qtbot: Any, session_factory: SessionFactory
) -> None:
    window = _window(qtbot, session_factory, 2560)
    try:
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        window.library_workspace.show_library_view("tracks")
        _settle(qtbot)
        window.resize(1920, 900)
        _settle(qtbot, 400)
        folder = _last_visible_column(window)
        stretched = window.library_page.inventory_table.columnWidth(folder)
        from beatneat.ui.table_widgets import table_column_ids

        columns = table_column_ids(window.inventory_model)
        saved = layout_store(session_factory).list_layout(
            session_factory, "library-tracks", columns
        )
        assert saved is None or saved.widths.get(columns[folder]) != stretched
    finally:
        window.close()


def test_the_albums_grid_and_list_fill_the_width(
    qtbot: Any, session_factory: SessionFactory
) -> None:
    window = _window(qtbot, session_factory, 1920)
    try:
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        window.library_workspace.albums_view_button.click()
        controller = window.albums_controller
        qtbot.waitUntil(
            lambda: controller.index is not None and not controller.reading, timeout=20_000
        )
        controller.set_filter("all")
        _settle(qtbot)
        grid = window.albums_view.grid
        cell = grid.gridSize().width()
        tile = grid.tile_delegate.geometry(grid.font()).size.width()
        columns = grid.viewport().width() // cell
        # The cells share the whole row: what is left over is less than one column's rounding.
        assert cell >= tile
        assert grid.viewport().width() - columns * cell < columns
        # Each item is its whole cell (the tile painted centred in it).
        assert grid.visualRect(grid.model().index(0, 0)).width() == cell
        for size in ("small", "large"):
            controller.set_tile_size(size)
            _settle(qtbot)
            cell = grid.gridSize().width()
            columns = grid.viewport().width() // cell
            assert grid.viewport().width() - columns * cell < columns, size
        controller.set_layout("list")
        table = window.albums_view.table
        assert abs(table.horizontalHeader().length() - table.viewport().width()) <= 2
        _settle(qtbot)
        assert abs(table.horizontalHeader().length() - table.viewport().width()) <= 2
    finally:
        window.close()
