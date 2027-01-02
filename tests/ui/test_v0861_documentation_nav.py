"""0.8.61: a Documentation item in the left-hand menu, directly below Settings.

The left-hand menu places Documentation under Settings.
The row opens the full guide (the documentation workspace) through the navigation controller, so
Back and Forward, the collapsed menu, keyboard and screen readers treat it like every other row.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QShortcut
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QListWidget, QPushButton, QWidget

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.documentation_rendering import ICON_DIRECTORY
from beatneat.ui.help_topics import EVERYWHERE_KEYS
from beatneat.ui.main_window import MainWindow
from beatneat.ui.menu_list import MENU_NAME_ROLE
from beatneat.ui.navigation_map import (
    COUNT_NOUNS,
    NAV_ENTRIES,
    SHORTCUT_WORKSPACES,
    Workspace,
    shortcut_hint,
)

# The smallest pointer target the design system allows (24 x 24 px).
_TARGET = 24
# The frame every navigation icon draws (design system v6's rail icons).
_ICON_FRAME = '<rect x="3" y="3" width="42" height="42" rx="10" fill="url(#a)'


@pytest.fixture
def window(qtbot: Any, tmp_path: Path) -> MainWindow:
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    window.resize(1440, 900)
    window.show()
    qtbot.waitExposed(window)
    return window


def _rail(window: MainWindow) -> QListWidget:
    navigation = window.findChild(QListWidget, "navigationRail")
    assert navigation is not None
    return navigation


def _click_row(navigation: QListWidget, row: int) -> None:
    rect = navigation.visualItemRect(navigation.item(row))
    QTest.mouseClick(
        navigation.viewport(),
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
        rect.center(),
    )
    QApplication.processEvents()


def test_the_map_places_documentation_directly_below_settings() -> None:
    visible = [entry for entry in NAV_ENTRIES if not entry.hidden]
    assert [entry.workspace for entry in visible[-2:]] == [
        Workspace.SETTINGS,
        Workspace.DOCUMENTATION,
    ]
    entry = visible[-1]
    assert (entry.label, entry.object_name) == ("Documentation", "documentationNavItem")
    # The same packaged icon set as every other row (design system v6's navigation icons).
    assert entry.icon == "documentation"
    assert (ICON_DIRECTORY / "documentation.svg").is_file()
    for other in visible:
        icon = (ICON_DIRECTORY / f"{other.icon}.svg").read_text(encoding="utf-8")
        # One tile: the 48 px view and the rounded dark frame.
        assert 'viewBox="0 0 48 48"' in icon, other.icon
        assert _ICON_FRAME in icon, other.icon
        assert 'stop-color="#172633"' in icon and 'stop-color="#070c12"' in icon, other.icon
    # A rail row and its page share one index; it is the last of the keys Ctrl+1 onwards open.
    assert SHORTCUT_WORKSPACES[-1] == Workspace.DOCUMENTATION
    assert shortcut_hint() == "Switch workspaces with Ctrl+1 through Ctrl+9."
    assert entry.tooltip and "rule" not in entry.tooltip.casefold()


def test_the_row_shows_below_settings_named_for_screen_readers(window: MainWindow) -> None:
    navigation = _rail(window)
    item = navigation.item(Workspace.DOCUMENTATION)

    assert navigation.count() == Workspace.DOCUMENTATION + 1
    assert item.text() == "Documentation"
    assert not item.isHidden() and not item.icon().isNull()
    settings_rect = navigation.visualItemRect(navigation.item(Workspace.SETTINGS))
    rect = navigation.visualItemRect(item)
    assert rect.top() >= settings_rect.bottom()
    assert rect.left() == settings_rect.left()
    assert item.data(Qt.ItemDataRole.AccessibleTextRole) == "Documentation"
    description = item.data(Qt.ItemDataRole.AccessibleDescriptionRole)
    assert isinstance(description, str) and description == item.toolTip()
    assert "full guide" in description
    overlay = window.findChild(QWidget, "documentationNavItem")
    assert overlay is not None and overlay.accessibleName() == "Documentation"
    # No count chip: there is nothing to do in the guide.
    assert Workspace.DOCUMENTATION not in COUNT_NOUNS
    assert not window.navigation_rail.overlays[Workspace.DOCUMENTATION].chip.isVisible()
    # A target at least 24 x 24 px, as wide as the other rows.
    assert rect.height() >= _TARGET and rect.width() >= _TARGET
    assert rect.size() == settings_rect.size()
    # The guide is built on first open, not at start-up (the row alone builds nothing).
    assert not window.documentation_workspace.started


def test_a_click_opens_the_guide_and_back_and_forward_follow_it(
    qtbot: Any, window: MainWindow
) -> None:
    navigation = _rail(window)
    navigation.setCurrentRow(Workspace.LIBRARY)

    _click_row(navigation, Workspace.DOCUMENTATION)

    assert window.workspace_stack.currentWidget() is window.documentation_workspace
    assert window.current_workspace() == Workspace.DOCUMENTATION
    assert navigation.currentRow() == Workspace.DOCUMENTATION
    qtbot.waitUntil(lambda: window.documentation_workspace.started, timeout=10_000)
    # Opened without a part, the guide shows from its overview.
    current = window.documentation_workspace.contents.currentItem()
    assert current is not None and current.data(0, Qt.ItemDataRole.UserRole) == "overview"
    # Back and Forward (the navigation controller's history) include it.
    controller = window.navigation_controller
    controller.navigate_workspace_back()
    assert window.current_workspace() == Workspace.LIBRARY
    assert navigation.currentRow() == Workspace.LIBRARY
    controller.navigate_workspace_forward()
    assert window.current_workspace() == Workspace.DOCUMENTATION
    assert navigation.currentRow() == Workspace.DOCUMENTATION


def test_help_and_links_open_the_guide_on_its_row_and_it_stays_where_it_was_left(
    qtbot: Any, window: MainWindow
) -> None:
    navigation = _rail(window)
    window.show_documentation("library")
    assert navigation.currentRow() == Workspace.DOCUMENTATION
    navigation.setCurrentRow(Workspace.HOME)
    assert window.current_workspace() == Workspace.HOME

    _click_row(navigation, Workspace.DOCUMENTATION)

    assert window.current_workspace() == Workspace.DOCUMENTATION
    current = window.documentation_workspace.contents.currentItem()
    assert current is not None and current.data(0, Qt.ItemDataRole.UserRole) == "library"
    # A link opened while the guide shows opens its part (the row stays marked).
    window.show_documentation("settings")
    assert navigation.currentRow() == Workspace.DOCUMENTATION
    current = window.documentation_workspace.contents.currentItem()
    assert current is not None and current.data(0, Qt.ItemDataRole.UserRole) == "settings"


def test_the_keyboard_reaches_it_with_the_arrow_keys_and_ctrl_9(window: MainWindow) -> None:
    navigation = _rail(window)
    navigation.setCurrentRow(Workspace.SETTINGS)
    navigation.setFocus(Qt.FocusReason.TabFocusReason)
    QApplication.processEvents()

    QTest.keyClick(navigation, Qt.Key.Key_Down)

    assert navigation.currentRow() == Workspace.DOCUMENTATION
    assert window.current_workspace() == Workspace.DOCUMENTATION
    QTest.keyClick(navigation, Qt.Key.Key_Up)
    assert window.current_workspace() == Workspace.SETTINGS
    # Ctrl+9 from anywhere, and Help's Keys everywhere names it.
    navigation.setCurrentRow(Workspace.HOME)
    shortcut = next(
        shortcut
        for shortcut in window.findChildren(QShortcut)
        if shortcut.key().toString() == "Ctrl+9"
    )
    shortcut.activated.emit()
    assert window.current_workspace() == Workspace.DOCUMENTATION
    assert any(spec.text == "Ctrl+9" and spec.action == "Documentation" for spec in EVERYWHERE_KEYS)


def test_the_narrow_menu_keeps_its_name_and_its_picture(
    window: MainWindow,
) -> None:
    navigation = _rail(window)
    collapse = window.findChild(QPushButton, "navigationCollapseButton")
    assert collapse is not None
    window.main_menu.set_choice("wide")
    collapse.click()
    QApplication.processEvents()
    item = navigation.item(Workspace.DOCUMENTATION)

    # 0.9.13: the narrow menu has the (short) names below the pictures.
    assert window.main_menu.narrow
    assert item.text() == "Documentation" and item.data(MENU_NAME_ROLE) == "Docs"
    assert item.toolTip().startswith("Documentation\n")
    assert item.data(Qt.ItemDataRole.AccessibleTextRole) == "Documentation"
    assert not item.icon().isNull()
    sizes = window.main_menu.list.sizes  # 22 pixels at Medium text
    assert navigation.iconSize() == QSize(sizes.icon, sizes.icon)
    rect = navigation.visualItemRect(item)
    assert rect.height() >= _TARGET and rect.width() >= _TARGET
    settings_rect = navigation.visualItemRect(navigation.item(Workspace.SETTINGS))
    assert rect.top() >= settings_rect.bottom()
    assert navigation.viewport().rect().contains(rect)
    _click_row(navigation, Workspace.DOCUMENTATION)
    assert window.current_workspace() == Workspace.DOCUMENTATION

    collapse.click()
    QApplication.processEvents()
    assert item.data(MENU_NAME_ROLE) == "Documentation"
    assert not item.toolTip().startswith("Documentation\n")
