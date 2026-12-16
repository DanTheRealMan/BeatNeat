"""0.8.59 integration: Alt+Left and Alt+Right inside Help walk Help's own history.

The Help card added its own Alt+Left and Alt+Right shortcuts beside the window's (which walk the
visited workspaces). Two shortcuts for one key are ambiguous in Qt, so neither acted. The
window's shortcuts now walk Help's history while the focus is in Help, and the workspaces
otherwise.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QShortcut
from PySide6.QtWidgets import QApplication

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace


def test_alt_arrows_walk_help_in_help_and_the_workspaces_elsewhere(
    qtbot: Any, tmp_path: Path
) -> None:
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    window.resize(1400, 900)
    window.show()
    qtbot.waitExposed(window)
    window.activateWindow()
    keys = [
        shortcut.key().toString()
        for shortcut in window.findChildren(QShortcut)
        if shortcut.key().toString() in {"Alt+Left", "Alt+Right"}
    ]
    assert sorted(keys) == ["Alt+Left", "Alt+Right"]  # one of each: never ambiguous

    panel = window.help_panel
    window.navigation_controller.show_legend()
    panel.show_topic("review")
    assert panel.topic_id == "review"
    panel.back_button.setFocus()
    qtbot.waitUntil(lambda: QApplication.focusWidget() is panel.back_button, timeout=3000)
    focused = QApplication.focusWidget()
    qtbot.keyClick(focused, Qt.Key.Key_Left, Qt.KeyboardModifier.AltModifier)
    qtbot.waitUntil(lambda: panel.topic_id == "state-badges", timeout=3000)
    assert window.current_workspace() == Workspace.HOME
    focused = QApplication.focusWidget()
    assert focused is not None and panel.isAncestorOf(focused)
    qtbot.keyClick(focused, Qt.Key.Key_Right, Qt.KeyboardModifier.AltModifier)
    qtbot.waitUntil(lambda: panel.topic_id == "review", timeout=3000)

    # Outside Help they walk the visited workspaces, as before (0.8.61: Forward goes only
    # where Back left, as in a browser).
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    window.navigation.setFocus()
    qtbot.waitUntil(lambda: QApplication.focusWidget() is window.navigation, timeout=3000)
    qtbot.keyClick(window.navigation, Qt.Key.Key_Left, Qt.KeyboardModifier.AltModifier)
    assert window.current_workspace() == Workspace.HOME
    qtbot.keyClick(window.navigation, Qt.Key.Key_Right, Qt.KeyboardModifier.AltModifier)
    assert window.current_workspace() == Workspace.LIBRARY
    assert panel.topic_id != "state-badges"
