"""Library selection on return from a tool that reloaded the inventory."""

from dataclasses import replace

import pytest
from PySide6.QtCore import QItemSelectionModel, Qt
from PySide6.QtWidgets import QApplication
from sqlalchemy import text
from tests.ui.test_v0834a_library_selection import _paged_window, _selected

from beatneat.ui import library_actions_controller, review_messages
from beatneat.ui.library_workspace import INVENTORY_SELECT_COLUMN, INVENTORY_TITLE_COLUMN
from beatneat.ui.navigation_map import Workspace


def test_back_after_conversion_and_undo_keeps_only_surviving_songs(qtbot, tmp_path):
    window = _paged_window(qtbot, tmp_path, count=5)
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    library = window.library_page
    library.inventory_search_box.setText("track")
    library.apply_inventory_filters()
    table = library.inventory_table
    table.selectRow(3)
    flags = QItemSelectionModel.SelectionFlag
    table.selectionModel().select(table.model().index(1, 0), flags.Select | flags.Rows)
    chosen = window.library_actions_controller.selected_inventory_paths
    gone, stays = chosen()
    window.tools_wiring.open_format_conversion_from_library()
    page = window.tools_workspace.pages.currentWidget()
    assert page.tracks.scope() == {"paths": [str(gone), str(stays)]}

    # Only the inventory changes here. Exercise both notifications from the real page.
    with window._session_factory.begin() as session:
        session.execute(
            text("UPDATE inventory_records SET status='unavailable' WHERE path=:path"),
            {"path": str(gone)},
        )
    page.wrote.emit()
    assert chosen() == (stays,)
    page.wrote.emit()
    page.header.back_button.click()
    assert window.navigation.currentRow() == Workspace.LIBRARY
    assert library.inventory_search_box.text() == "track"
    assert chosen() == (stays,)
    assert window.inventory_model.record_at(table.currentIndex().row()).path == stays


def test_a_later_page_remembers_ticks_until_a_new_choice(qtbot, tmp_path):
    window = _paged_window(qtbot, tmp_path, count=9, page=4)
    model = window.inventory_model
    table = window.library_page.inventory_table
    model.fetchMore()
    table.selectRow(6)
    chosen = window.library_actions_controller.selected_inventory_paths
    path = model.record_at(6).path
    window.tools_wiring.after_tool_write("lossless")
    window.tools_wiring.after_tool_write("format_conversion")
    model.fetchMore()
    assert chosen() == (path,)
    window.tools_wiring.after_tool_write("lossless")
    table.selectRow(1)
    model.fetchMore()
    assert chosen() == (model.record_at(1).path,)


def _select_every_page(qtbot, tmp_path):
    window = _paged_window(qtbot, tmp_path, count=30, page=10)
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    window.library_page.inventory_header.toggled_all.emit(True)
    qtbot.waitUntil(lambda: not window._inventory_select_all_pending)
    assert window.library_actions_controller.inventory_selection_count() == 30
    return window


@pytest.mark.parametrize("finished", [False, True])
def test_shift_end_after_select_all_does_not_replay_the_old_count(qtbot, tmp_path, finished):
    window = _paged_window(qtbot, tmp_path, count=65, page=20)
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    window.show()
    view = window.library_workspace
    table = view.inventory_table
    table.setCurrentIndex(table.model().index(0, INVENTORY_TITLE_COLUMN))
    qtbot.keyClick(table, Qt.Key_A, Qt.ControlModifier)
    assert window._inventory_select_all_pending
    assert "Preparing selection" in window.status_label.text()
    qtbot.waitUntil(lambda: not window._inventory_select_all_pending)
    assert window.library_actions_controller.inventory_selection_count() == 65
    assert view.selection_count_label.text() == "65 selected"
    details = view.track_details.multiple
    details._count()
    if finished:
        details._activity("")
    qtbot.keyClick(table, Qt.Key_End, Qt.ShiftModifier)
    assert window.library_actions_controller.inventory_selection_count() == 1
    assert view.selection_count_label.text() == "1 selected"
    assert "65" not in window.status_label.text()


def _checked_library(qtbot, tmp_path, *, load_all=False):
    window = _paged_window(qtbot, tmp_path, count=65, page=20)
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    window.show()
    qtbot.waitUntil(window.library_page.inventory_table.isVisible)
    model = window.inventory_model
    if load_all:
        while model.canFetchMore():
            model.fetchMore()
    qtbot.mouseClick(window.library_page.inventory_header.checkbox, Qt.LeftButton)
    qtbot.waitUntil(lambda: not window._inventory_select_all_pending)
    assert model.rowCount() == (65 if load_all else 20)
    assert window.library_actions_controller.inventory_selection_count() == 65
    return window


def _click_track(qtbot, window, row, modifiers=Qt.NoModifier, column=INVENTORY_SELECT_COLUMN):
    table = window.library_page.inventory_table
    index = table.model().index(row, column)
    point = table.visualRect(index).center()
    assert table.viewport().rect().contains(point) and table.indexAt(point) == index
    qtbot.mouseClick(table.viewport(), Qt.LeftButton, modifiers, point)


@pytest.mark.parametrize("load_all", [False, True])
def test_one_box_keeps_every_other_song_through_conversion_and_back(qtbot, tmp_path, load_all):
    window = _checked_library(qtbot, tmp_path, load_all=load_all)
    actions = window.library_actions_controller
    before = actions.selected_inventory_paths()
    chosen = before[:1] + before[2:]
    _click_track(qtbot, window, 1)
    assert actions.inventory_selection_count() == 64
    assert window.library_workspace.selection_count_label.text() == "64 selected"
    assert window.track_menu_controller.library_menu().count == 64
    assert tuple(path for _, path in actions.selected_tag_editor_tracks()) == chosen
    window.tools_wiring.open_format_conversion_from_library()
    page = window.tools_workspace.pages.currentWidget()
    assert page.tracks.scope() == {"paths": [str(path) for path in chosen]}
    page.wrote.emit()
    page.header.back_button.click()
    qtbot.waitUntil(lambda: not window._inventory_select_all_pending)
    assert window.inventory_model.rowCount() == 20
    assert _selected(window) == [row for row in range(20) if row != 1]
    assert actions.selected_inventory_paths() == chosen
    _click_track(qtbot, window, 1)
    assert actions.selected_inventory_paths() == before
    _click_track(qtbot, window, 2)
    assert actions.selected_inventory_paths() == before[:2] + before[3:]
    _click_track(qtbot, window, 3, column=INVENTORY_TITLE_COLUMN)
    assert actions.selected_inventory_paths() == (before[3],)


def test_space_on_the_focused_box_toggles_only_that_song(qtbot, tmp_path):
    window = _checked_library(qtbot, tmp_path)
    table = window.library_page.inventory_table
    chosen = window.library_actions_controller.selected_inventory_paths
    before = chosen()
    index = window.inventory_model.index(2, INVENTORY_SELECT_COLUMN)
    table.selectionModel().setCurrentIndex(index, QItemSelectionModel.NoUpdate)
    qtbot.keyClick(table, Qt.Key_Space)
    assert chosen() == before[:2] + before[3:]
    qtbot.keyClick(table, Qt.Key_Space)
    assert chosen() == before


def test_shift_box_changes_only_the_range_and_keeps_later_pages(qtbot, tmp_path):
    window = _checked_library(qtbot, tmp_path)
    chosen = window.library_actions_controller.selected_inventory_paths
    before = chosen()
    _click_track(qtbot, window, 1, Qt.ControlModifier)
    _click_track(qtbot, window, 4, Qt.ShiftModifier)
    assert chosen() == before[:1] + before[5:]
    _click_track(qtbot, window, 4)
    _click_track(qtbot, window, 1, Qt.ShiftModifier)
    assert chosen() == before


def test_clicking_the_last_ticked_row_starts_a_new_choice(qtbot, tmp_path):
    window = _checked_library(qtbot, tmp_path)
    chosen = window.library_actions_controller.selected_inventory_paths
    before = chosen()
    _click_track(qtbot, window, 1)
    table = window.library_page.inventory_table
    table.scrollTo(window.inventory_model.index(19, INVENTORY_SELECT_COLUMN))
    _click_track(qtbot, window, 19, Qt.ShiftModifier)
    assert chosen() == before[:1] + before[20:]
    table.scrollToTop()
    _click_track(qtbot, window, 0, column=INVENTORY_TITLE_COLUMN)
    assert chosen() == before[:1]


def test_back_keeps_the_whole_selection_without_loading_the_other_pages(qtbot, tmp_path):
    window = _select_every_page(qtbot, tmp_path)
    actions = window.library_actions_controller
    before = actions.selected_inventory_paths()
    window.tools_wiring.open_format_conversion_from_library()
    page = window.tools_workspace.pages.currentWidget()
    assert page.tracks.scope() == {"paths": [str(path) for path in before]}
    page.wrote.emit()
    page.header.back_button.click()
    qtbot.waitUntil(lambda: not window._inventory_select_all_pending)
    assert window.inventory_model.rowCount() == 10
    assert actions.selected_inventory_paths() == before
    assert window.library_workspace.selection_count_label.text() == "30 selected"
    while window.inventory_model.canFetchMore():
        window.inventory_model.fetchMore()
    assert _selected(window) == list(range(30))
    assert actions.selected_inventory_paths() == before


@pytest.mark.parametrize("omit", [False, True])
def test_select_all_after_loading_every_page_survives_a_shorter_view(
    qtbot, tmp_path, monkeypatch, omit
):
    window = _paged_window(qtbot, tmp_path, count=30, page=10)
    model = window.inventory_model
    while model.canFetchMore():
        model.fetchMore()
    window.library_page.inventory_header.toggled_all.emit(True)
    if omit:
        with monkeypatch.context() as keys:
            keys.setattr(
                QApplication, "keyboardModifiers", staticmethod(lambda: Qt.ControlModifier)
            )
            flags = QItemSelectionModel.SelectionFlag
            window.library_page.inventory_table.selectionModel().select(
                model.index(23, 0), flags.Deselect | flags.Rows
            )
    actions = window.library_actions_controller
    before = actions.selected_inventory_paths()
    assert len(before) == 30 - int(omit)
    window.library_page.reload_after_tool_write()
    qtbot.waitUntil(lambda: not window._inventory_select_all_pending)
    assert model.rowCount() == 10
    assert actions.selected_inventory_paths() == before


def test_background_tool_reloads_keep_the_choice_until_a_new_click(qtbot, tmp_path):
    window = _select_every_page(qtbot, tmp_path)
    actions = window.library_actions_controller
    before = actions.selected_inventory_paths()
    window._defer_startup_work = True
    window.library_page.reload_after_tool_write()
    window.library_page.reload_after_tool_write()
    qtbot.waitUntil(lambda: not window._inventory_select_all_pending)
    assert actions.selected_inventory_paths() == before
    window.library_page.reload_after_tool_write()
    qtbot.waitUntil(lambda: not window.inventory_model.reloading)
    window.library_page.inventory_table.selectRow(4)
    qtbot.waitUntil(lambda: not actions._select_all_runner.busy)
    assert actions.selected_inventory_paths() == (before[4],)


def test_only_the_same_ids_and_paths_survive_two_tool_writes(qtbot, tmp_path, monkeypatch):
    window = _select_every_page(qtbot, tmp_path)
    actions = window.library_actions_controller
    model = window.inventory_model
    table = window.library_page.inventory_table
    with monkeypatch.context() as keys:
        keys.setattr(QApplication, "keyboardModifiers", staticmethod(lambda: Qt.ControlModifier))
        flags = QItemSelectionModel.SelectionFlag
        table.selectionModel().select(model.index(2, 0), flags.Deselect | flags.Rows)
    before = actions.selected_tag_editor_tracks()
    assert len(before) == 29
    with window._session_factory.begin() as session:
        session.execute(
            text("UPDATE inventory_records SET status='unavailable' WHERE id=:id"),
            {"id": before[-1][0]},
        )
        session.execute(
            text(
                "UPDATE inventory_records SET path=path || '.new', "
                "normalized_path=normalized_path || '.new' WHERE id=:id"
            ),
            {"id": before[-2][0]},
        )
        session.execute(
            text("UPDATE inventory_records SET id=100 WHERE id=:id"),
            {"id": before[-3][0]},
        )
    window.tools_wiring.after_tool_write("format_conversion")
    window.tools_wiring.after_tool_write("lossless")
    qtbot.waitUntil(lambda: not window._inventory_select_all_pending)
    assert actions.selected_tag_editor_tracks() == before[:-3]
    while model.canFetchMore():
        model.fetchMore()
    assert tuple(model.record_at(i).path for i in _selected(window)) == tuple(
        path for _, path in before[:-3]
    )


@pytest.mark.parametrize("failure", ["short", "failed"])
def test_an_unproven_reload_clears_every_tick_and_explains_it(
    qtbot, tmp_path, monkeypatch, failure
):
    window = _select_every_page(qtbot, tmp_path)
    read = library_actions_controller.read_filter_selection

    def incomplete(*args, **kwargs):
        if failure == "failed":
            raise ValueError("Missing page")
        rows = read(*args, **kwargs)
        return replace(rows, ids=rows.ids[:-1], paths=rows.paths[:-1])

    monkeypatch.setattr(library_actions_controller, "read_filter_selection", incomplete)
    window.tools_wiring.after_tool_write("format_conversion")
    qtbot.waitUntil(lambda: not window._inventory_select_all_pending)
    assert window.library_actions_controller.selected_inventory_paths() == ()
    assert _selected(window) == []
    assert window.status_label.text() == review_messages.LIBRARY_TRACK_SELECTION_CHANGED()
