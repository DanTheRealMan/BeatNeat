"""Browsing is independent of scan ticks and never reuses a song's row number."""

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QAction, QColor, QPainter, QPixmap
from PySide6.QtWidgets import QPushButton, QStyleOptionViewItem
from sqlalchemy import update

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository, RootRepository
from beatneat.domain.scope import ScanRoot
from beatneat.ui import library_workspace
from beatneat.ui.appearance import appearance_stylesheet
from beatneat.ui.genres_time_style import theme_tokens_for
from beatneat.ui.library_workspace import (
    INVENTORY_COVER_COLUMN,
    INVENTORY_STATE_COLUMN,
    INVENTORY_TITLE_COLUMN,
    INVENTORY_YEAR_COLUMN,
)
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace


@pytest.fixture
def library(qtbot, tmp_path):
    factory = create_session_factory(create_database(tmp_path / "songs.sqlite3"))
    with factory.begin() as session:
        for folder in ("Bay", "Bay Two"):
            root = tmp_path / folder
            RootRepository(session).upsert_root(ScanRoot(root, recursive=True), available=True)
            for title in ("Lantern", "Pier"):
                path = root / "Tides" / (title + ".mp3")
                InventoryRepository(session).upsert_discovered_file(
                    path=path, size_bytes=123, modified_time_ns=4, status="ok"
                )
                session.execute(
                    update(InventoryRecordModel)
                    .where(InventoryRecordModel.path == str(path))
                    .values(
                        title=title,
                        artist="East Wind",
                        album="Tides",
                        year=2009,
                        metadata_state="read",
                        artwork_count=0,
                        review_state="required" if title == "Pier" else "not_ready",
                    )
                )
    window = MainWindow(factory)
    qtbot.addWidget(window)
    window.resize(1440, 900)
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    window.show()
    yield window
    window.close()


def test_review_shortcut_stays_beside_identify_for_pending_songs(library, qtbot):
    library.setStyleSheet(appearance_stylesheet("light", "medium"))
    view = library.library_workspace
    row = next(i for i in range(4) if library.inventory_model.record_at(i).title == "Pier")
    view.inventory_table.selectRow(row)
    qtbot.waitUntil(view.show_in_review_button.isEnabled)
    view.selection_actions._relayout()
    assert view.show_in_review_button.isVisible()
    assert view.identify_button.property("kind") == "primary"
    assert not view.identify_button.isEnabled()  # No fingerprint or provider.
    image = view.identify_button.grab().toImage()
    palette = theme_tokens_for("light")
    assert image.pixelColor(7, 7) == QColor(palette["accent_bg"])
    assert image.pixelColor(0, image.height() // 2) == QColor(palette["accent"])
    library.resize(1080, 800)
    qtbot.waitUntil(lambda: library.width() == 1080)
    view.selection_actions._relayout()
    assert view.show_in_review_button.isVisible()
    assert view.identify_button.isVisible()
    view.inventory_table.clearSelection()
    assert not view.show_in_review_button.isEnabled()


def test_filters_squeeze_before_moving_the_view_buttons(library, qtbot):
    library.setStyleSheet(appearance_stylesheet("light", "medium"))
    view = library.library_workspace
    view.inventory_filter_count.setText("15 of 22 tracks")
    columns = view.findChild(QPushButton, "libraryColumnsButton")
    search = view.inventory_search_box
    qtbot.waitUntil(
        lambda: (
            columns.isVisible()
            and search.isVisible()
            and abs(columns.mapTo(library, QPoint()).y() - search.mapTo(library, QPoint()).y()) <= 2
        )
    )
    assert search.width() >= 180
    assert view.track_details_toggle.geometry().right() < columns.x()
    library.resize(1080, 800)
    genre = view.inventory_genre_filter
    # Leave room on both sides for padding, the focus border and the text cursor.
    assert (
        genre.minimumWidth() >= genre.fontMetrics().horizontalAdvance(genre.placeholderText()) + 18
    )


def test_track_art_has_clearance_and_compact_states_keep_the_font(library, monkeypatch):
    library.setStyleSheet(appearance_stylesheet("light", "medium"))
    table = library.library_workspace.inventory_table
    cover = QPixmap(52, 52)
    colour = QColor("#ff00aa")
    cover.fill(colour)
    library.inventory_model.set_cover_provider(lambda _record: cover)
    boxes = []
    paint = library_workspace.paint_state_badge

    def measure(painter, box, *args, **kwargs):
        boxes.append(box.height())
        return paint(painter, box, *args, **kwargs)

    monkeypatch.setattr(library_workspace, "paint_state_badge", measure)
    table.scrollTo(library.inventory_model.index(0, INVENTORY_COVER_COLUMN))
    image = table.viewport().grab().toImage()
    x = (
        table.columnViewportPosition(INVENTORY_COVER_COLUMN)
        + table.columnWidth(INVENTORY_COVER_COLUMN) // 2
    )
    height = table.rowHeight(0)
    pixels = [y for y in range(height) if image.pixelColor(x, y) == colour]
    assert pixels and min(pixels) >= 1 and max(pixels) <= height - 3
    assert abs(min(pixels) - (height - 2 - max(pixels))) <= 1
    # The initial fit can leave State beyond the right edge of the viewport.
    cell = QPixmap(150, height - 1)
    option = QStyleOptionViewItem()
    option.initFrom(table)
    option.widget = table
    option.rect = cell.rect()
    delegate = library_workspace.LibraryTrackStateDelegate(table)
    painter = QPainter(cell)
    try:
        delegate.paint(painter, option, library.inventory_model.index(0, INVENTORY_STATE_COLUMN))
    finally:
        painter.end()
    assert boxes and min(boxes) >= height - 3


def test_track_grid_and_explicit_year_survive_narrowing(library, qtbot):
    library.setStyleSheet(appearance_stylesheet("light", "medium"))
    view = library.library_workspace
    table = view.inventory_table
    menu = view.column_menu()
    year = menu.findChild(QAction, f"libraryColumnAction{INVENTORY_YEAR_COLUMN}")
    assert year.isEnabled() and "Year" in year.text()
    year.setChecked(False)
    year.setChecked(True)
    library.resize(1080, 800)
    qtbot.waitUntil(lambda: not table.isColumnHidden(INVENTORY_YEAR_COLUMN))
    image = table.viewport().grab().toImage()
    for row in range(3):
        bottom = table.rowViewportPosition(row) + table.rowHeight(row) - 1
        x = table.columnViewportPosition(INVENTORY_TITLE_COLUMN) + 4
        line = image.pixelColor(x, bottom)
        assert line != image.pixelColor(x, bottom - 2)
        assert line != image.pixelColor(x, bottom + 2)


def test_folder_does_not_touch_the_scan_or_retarget_a_song(library, tmp_path, qtbot):
    view = library.library_workspace
    actions = library.library_actions_controller
    model = library.inventory_model
    view.scope_view.selectRow(0)
    scan = library._operation_scope_from_selection()
    roots = library.scan_controller.roots_from_model()
    view.inventory_table.selectRow(0)
    saved = actions.tag_editor_track_source()
    first = saved()
    other = next(root.path for root in roots if root.path != first[0][1].parent.parent)
    view.folder_buttons[other].click()
    qtbot.waitUntil(lambda: model.total_rows == 2)
    assert {model.record_at(i).path.parent.parent for i in range(2)} == {other}
    assert actions.inventory_selection_count() == 0
    assert not view.tag_editor_button.isEnabled()
    assert not view.track_details.fields
    assert library._operation_scope_from_selection() == scan
    assert library.scan_controller.roots_from_model() == roots
    assert not view.remove_button.isVisible()
    assert "scan" in view.remove_button.text().lower()
    qtbot.waitUntil(lambda: view.folder_buttons[other].count.text() == "2")
    qtbot.waitUntil(lambda: view.all_folders.count.text() == "4")
    view._folder_options()
    include = view.folder_options.menu().actions()[0]
    include.trigger()
    qtbot.waitUntil(lambda: model.total_rows == 0)
    assert library._operation_scope_from_selection() == scan
    assert library.scan_controller.roots_from_model() == roots
    view._folder_options()
    view.folder_options.menu().actions()[0].trigger()
    qtbot.waitUntil(lambda: model.total_rows == 2)
    view.inventory_table.selectRow(0)
    for reload_rows in (
        lambda: model.sort(INVENTORY_TITLE_COLUMN, Qt.DescendingOrder),
        model.reload,
    ):
        reload_rows()
        qtbot.waitUntil(lambda: not model.reloading)
        assert saved() == first
        assert model.total_rows == 2
        if actions.inventory_selection_count():
            assert actions.selected_inventory_paths() == (view.track_details.file_path,)
        else:
            assert not view.track_details.fields
        view.inventory_table.selectRow(0)
    view.all_folders.click()
    qtbot.waitUntil(lambda: model.total_rows == 4)
    assert library._operation_scope_from_selection() == scan


def test_details_follow_only_the_checked_song(library, monkeypatch):
    view = library.library_workspace
    pane = view.track_details
    copied = []
    monkeypatch.setattr(pane, "copy_path_text", copied.append)
    for row in (0, 2):
        view.inventory_table.clearSelection()
        view.inventory_table.selectRow(row)
        record = library.inventory_model.record_at(row)
        assert pane.track_heading.text() == record.title
        assert pane.track_subtitle.text() == record.artist
        assert pane.album.text() == "Tides · 2009"
        assert pane.cover.width() == 88
        assert pane.file_name.text() == record.filename
        assert "Tides" in pane.parent_folder.text()
        assert pane.full_path.isHidden() and pane._grid_host.isHidden()
        assert pane.needs.isVisible()
        assert not any(
            pane.findChild(QPushButton, "libraryDetails" + name)
            for name in ("Edit", "Play", "Review", "Research")
        )
        pane.copy_path.click()
        assert copied[-1] == str(record.path)
        pane.expand_path.click()
        assert pane.full_path.isVisible()
        pane.all_details.click()
        assert pane._grid_host.isVisible()
    view.inventory_table.clearSelection()
    assert pane.file_path is None and not pane.file_block.isVisible()
    pane.copy_path.click()
    assert len(copied) == 2


def test_open_fix_menu_expires_when_selection_changes(library, monkeypatch):
    view = library.library_workspace
    table = view.inventory_table
    table.selectRow(0)
    page = library.library_page
    menu = page._need_menu(0)
    table.clearSelection()
    table.selectRow(1)
    called = []
    monkeypatch.setattr(page, "_run_need_fix", lambda *args: called.append(args))
    menu.actions()[0].trigger()
    assert called == []
    assert view.track_details.file_path == library.inventory_model.record_at(1).path
