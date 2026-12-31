"""0.9.10: Ctrl+K goes to the search of the Tools list from every page."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.help_topics import EVERYWHERE_KEYS, FIND_TOOL_KEYS
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace


@pytest.fixture
def window(qtbot: Any, tmp_path: Path) -> Iterator[MainWindow]:
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    window.activateWindow()
    yield window
    window.close()


def _press(qtbot: Any, place: QWidget) -> None:
    place.setFocus(Qt.FocusReason.OtherFocusReason)
    QApplication.processEvents()
    qtbot.keyClick(place, Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier)
    QApplication.processEvents()


def test_ctrl_k_reaches_the_tool_search_from_every_page(qtbot: Any, window: MainWindow) -> None:
    places = {
        Workspace.HOME: lambda: window.navigation,
        Workspace.LIBRARY: lambda: window.library_page.inventory_table,
        Workspace.REVIEW: lambda: window.review_page.review_search_box,
        Workspace.ACTIVITY: lambda: window.navigation,
    }
    for workspace, place in places.items():
        window.navigation.setCurrentRow(workspace)
        _press(qtbot, place())
        tools = window.tools_workspace
        assert window.current_workspace() == Workspace.TOOLS, workspace
        assert tools.pages.currentWidget() is tools.list_page
        assert QApplication.focusWidget() is tools.list_page.finder, workspace


def test_ctrl_k_leaves_an_open_tool_for_the_list(qtbot: Any, window: MainWindow) -> None:
    window.navigation.setCurrentRow(Workspace.TOOLS)
    tools = window.tools_workspace
    tools.show_checkup()
    assert tools.pages.currentIndex() != 0

    _press(qtbot, window.navigation)

    assert tools.pages.currentWidget() is tools.list_page
    assert QApplication.focusWidget() is tools.list_page.finder


def test_help_names_the_key_among_the_keys_everywhere() -> None:
    assert FIND_TOOL_KEYS in [hint.keys for hint in EVERYWHERE_KEYS]
