"""0.9.10: Space plays and stops the selected song, and never lands on a button that removes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from tests.ui.test_v0747_desktop_playback import FakeOperations, _window

from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace


@pytest.fixture
def playing(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> tuple[MainWindow, FakeOperations]:
    operations = FakeOperations()
    window, _songs = _window(qtbot, monkeypatch, tmp_path, operations)
    window.resize(1480, 860)
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    window.library_workspace.show_library_view("tracks")
    window.activateWindow()
    page = window.library_page
    page.inventory_table.selectRow(0)
    page.inventory_table.setFocus()
    qtbot.waitUntil(lambda: QApplication.focusWidget() is page.inventory_table)
    return window, operations


def test_space_stops_a_song_and_the_focus_stays_in_the_list(
    qtbot: Any, playing: tuple[MainWindow, FakeOperations]
) -> None:
    window, operations = playing
    page = window.library_page
    table, stop = page.inventory_table, page.stop_playback_button
    qtbot.keyClick(table, Qt.Key.Key_Space)
    qtbot.waitUntil(stop.isEnabled, timeout=30_000)
    qtbot.keyClick(table, Qt.Key.Key_Space)
    qtbot.waitUntil(lambda: not stop.isEnabled())
    assert (len(operations.played), operations.stops) == (1, 1)
    assert QApplication.focusWidget() is table


def test_after_stop_the_focus_is_where_playing_was_started(
    qtbot: Any, playing: tuple[MainWindow, FakeOperations]
) -> None:
    window, operations = playing
    page = window.library_page
    table, stop = page.inventory_table, page.stop_playback_button
    # Started in the list, stopped with the button: back to the list.
    qtbot.keyClick(table, Qt.Key.Key_Space)
    qtbot.waitUntil(stop.isEnabled, timeout=30_000)
    stop.setFocus()
    qtbot.keyClick(stop, Qt.Key.Key_Space)
    qtbot.waitUntil(lambda: not stop.isEnabled())
    assert QApplication.focusWidget() is table
    # Started with the button: Space stops it, and the focus is on Play again, or in the list
    # when the bar had no room for Play beside Stop. Space plays there too.
    page.play_track_button.setFocus()
    qtbot.keyClick(page.play_track_button, Qt.Key.Key_Space)
    qtbot.waitUntil(stop.isEnabled, timeout=30_000)
    focused = QApplication.focusWidget()
    assert focused is stop
    qtbot.keyClick(focused, Qt.Key.Key_Space)
    qtbot.waitUntil(lambda: not stop.isEnabled())
    assert QApplication.focusWidget() in (page.play_track_button, table)
    assert (len(operations.played), operations.stops) == (2, 2)


def test_a_song_that_ends_by_itself_leaves_the_focus_off_the_remove_button(
    qtbot: Any, playing: tuple[MainWindow, FakeOperations]
) -> None:
    window, _operations = playing
    page = window.library_page
    page.stop_playback_button.setEnabled(False)
    window.library_workspace.set_playing(True)
    page.stop_playback_button.setFocus()
    window.library_workspace.set_playing(False)
    assert QApplication.focusWidget() is page.inventory_table
