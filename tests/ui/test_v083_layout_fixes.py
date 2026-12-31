"""0.8.3: Settings scroll (the groups since the Settings refresh), and the Library actions
overflow into a More menu.

The Settings tabs held their forms directly, with no scroll area. At 1440 x 900 and 150 %
scaling, seven of the eight tabs needed more height than the window gave them (Naming about
9,100 px for 614), so Qt squeezed every row into an overlapping sliver. The Library inventory
header held 25 buttons in one row, each shrunk to about 21 px, so their labels read as fragments.
"""

from __future__ import annotations

from contextlib import suppress
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QFormLayout,
    QLabel,
    QMenu,
    QPushButton,
    QScrollArea,
    QToolButton,
    QWidget,
)

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.action_overflow import ActionOverflowBar
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.settings_layout import GROUP_KEYS


@pytest.fixture
def window(qtbot: Any, tmp_path: Path) -> MainWindow:
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    window.resize(1440, 900)
    window.show()
    qtbot.waitExposed(window)
    return window


def _settle(qtbot: Any) -> None:
    qtbot.wait(50)


def _needed_height(widget: QWidget) -> int:
    """The height ``widget``'s rows need at its width."""

    if widget.hasHeightForWidth():
        return widget.heightForWidth(widget.width())
    return widget.minimumSizeHint().height()


def _page(window: MainWindow, index: int) -> QWidget:
    page = window.settings_workspace.page(index)
    assert page is not None
    return page


def test_every_settings_group_scrolls_and_gives_each_row_its_full_height(
    window: MainWindow, qtbot: Any
) -> None:
    """The Settings refresh: each group page scrolls (its Advanced open, the tallest case)."""

    window.navigation.setCurrentRow(Workspace.SETTINGS)
    workspace = window.settings_workspace
    stack = workspace.group_stack

    assert stack.count() == len(GROUP_KEYS)
    for index, key in enumerate(GROUP_KEYS):
        workspace.open_group(key)
        scroll = stack.widget(index)
        page = _page(window, index)
        for toggle in page.findChildren(QToolButton):
            if toggle.objectName().endswith("AdvancedToggle"):
                toggle.setChecked(True)
        _settle(qtbot)
        assert isinstance(scroll, QScrollArea), key
        assert scroll.widgetResizable()
        assert scroll.widget() is page
        # Tab goes from setting to setting; the scroll area itself is never a stop.
        assert scroll.focusPolicy() == Qt.FocusPolicy.NoFocus
        for form in page.findChildren(QWidget):
            if isinstance(form.layout(), QFormLayout) and form.isVisible():
                # Not squeezed: each section form gets the height its rows need (at its width:
                # 0.8.x unreleased, a row too wide puts its control under its name, and a check
                # box wraps, so the forms' heights follow their widths). A list that a worker fills
                # gets its height one turn later.
                with suppress(qtbot.TimeoutError):
                    qtbot.waitUntil(lambda form=form: form.height() >= _needed_height(form))
                assert form.height() >= _needed_height(form), (key, form.objectName())
        assert page.height() >= _needed_height(page), key

    assert workspace.page(-1) is None
    assert workspace.page(stack.count()) is None


def test_the_naming_write_policy_wraps_instead_of_widening_the_group(window: MainWindow) -> None:
    label = window.findChild(QLabel, "namingWritePolicyNote")
    assert isinstance(label, QLabel)
    assert label.text().startswith("A pattern without folders renames a file where it is.")
    assert label.wordWrap()
    assert window.settings_workspace.group_page("names").isAncestorOf(label)


def _last_named_control(form_widget: QWidget) -> QWidget:
    form = form_widget.layout()
    assert isinstance(form, QFormLayout)
    for row in reversed(range(form.rowCount())):
        item = form.itemAt(row, QFormLayout.ItemRole.FieldRole)
        widget = None if item is None else item.widget()
        if widget is not None and widget.objectName() and not isinstance(widget, QLabel):
            return widget
    raise AssertionError("no named control in the form")


def test_opening_a_setting_scrolls_it_into_view(window: MainWindow, qtbot: Any) -> None:
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    workspace = window.settings_workspace
    albums = GROUP_KEYS.index("albums")
    form = window.findChild(QWidget, "albumsConflictsAdvancedSettings")
    assert form is not None
    control = _last_named_control(form)
    scroll = workspace.group_stack.widget(albums)
    assert isinstance(scroll, QScrollArea)

    workspace.open_setting("albums", control.objectName())
    _settle(qtbot)

    assert workspace.current_group() == "albums"
    assert workspace.advanced_toggle("albums", "conflicts").isChecked()
    assert scroll.verticalScrollBar().value() > 0
    top_left = control.mapTo(scroll.viewport(), control.rect().topLeft())
    assert 0 <= top_left.y() < scroll.viewport().height()


def test_revealing_a_refused_setting_scrolls_it_into_view(window: MainWindow, qtbot: Any) -> None:
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    workspace = window.settings_workspace
    automation = GROUP_KEYS.index("automation")
    form = window.findChild(QWidget, "automationBatchesAdvancedSettings")
    assert form is not None
    control = _last_named_control(form)
    scroll = workspace.group_stack.widget(automation)
    assert isinstance(scroll, QScrollArea)

    assert workspace.reveal(control)
    _settle(qtbot)

    assert workspace.current_group() == "automation"
    assert workspace.advanced_toggle("automation", "batches").isChecked()
    assert scroll.verticalScrollBar().value() > 0
    top_left = control.mapTo(scroll.viewport(), control.rect().topLeft())
    assert 0 <= top_left.y() < scroll.viewport().height()


def _bar(window: MainWindow) -> ActionOverflowBar:
    # 0.8.10: the Library's selection bar replaced the 0.8.3 header row; it is the
    # same overflow bar with a More menu that is always there (test_v08xl_library_refresh.py).
    bar = window.findChild(ActionOverflowBar, "librarySelectionActions")
    assert bar is not None
    return bar


def test_library_actions_keep_their_width_and_the_rest_move_to_more(
    window: MainWindow, qtbot: Any
) -> None:
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    _settle(qtbot)
    bar = _bar(window)

    # Every action is still a real, findable button (tests and shortcuts click them by name).
    for name in ("fingerprintSelectedButton", "exportLibraryButton", "deleteLibraryFilesButton"):
        assert window.findChild(QPushButton, name) is not None
    shown = [widget for _slot, widget in bar._slots if widget.isVisible()]
    assert shown, "no action fits"
    for button in shown:
        assert button.width() >= button.sizeHint().width() - 1, button.objectName()
    assert bar.more_button.isVisible()
    bar.resize(bar.more_button.sizeHint().width() + 40, bar.height())
    bar._relayout()
    assert bar.overflowed
    assert all(not widget.isVisible() and not widget.isHidden() for widget in bar.overflowed)


def _listed(menu: QMenu) -> dict[str, QAction]:
    """The menu's actions by name, with those of its groups (0.9.10)."""
    found: dict[str, QAction] = {}
    for action in menu.actions():
        group = action.menu()
        if group is not None:
            found |= _listed(group)
        elif not action.isSeparator():
            found[action.objectName()] = action
    return found


def test_the_more_menu_mirrors_and_clicks_the_hidden_buttons(
    window: MainWindow, qtbot: Any
) -> None:
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    _settle(qtbot)
    bar = _bar(window)
    bar.more_menu.aboutToShow.emit()
    actions = _listed(bar.more_menu)

    export = window.findChild(QPushButton, "exportLibraryButton")
    assert export is not None
    action = actions["exportLibraryButtonMenuAction"]
    assert action.text().replace("&&", "&") == export.text()
    assert action.isEnabled() == export.isEnabled()
    assert action.toolTip() == export.toolTip()
    clicks: list[bool] = []
    export.clicked.disconnect()
    export.clicked.connect(lambda *_args: clicks.append(True))
    action.trigger()

    assert clicks == [True]


def test_a_button_hidden_by_state_stays_hidden_and_is_not_listed(
    window: MainWindow, qtbot: Any
) -> None:
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    bar = _bar(window)
    setup = window.findChild(QPushButton, "openPlexSetupButton")
    assert setup is not None

    setup.setVisible(False)
    _settle(qtbot)
    assert setup.isHidden()
    bar.more_menu.aboutToShow.emit()
    assert "openPlexSetupButtonMenuAction" not in _listed(bar.more_menu)

    setup.setVisible(True)
    _settle(qtbot)
    assert not setup.isHidden()
    bar.more_menu.aboutToShow.emit()
    assert "openPlexSetupButtonMenuAction" in _listed(bar.more_menu)


def test_the_bar_shows_everything_when_it_has_room(qtbot: Any) -> None:
    bar = ActionOverflowBar(object_name="probeActions", accessible_name="Probe actions")
    qtbot.addWidget(bar)
    buttons = [QPushButton(f"Action number {index}") for index in range(5)]
    for index, button in enumerate(buttons):
        button.setObjectName(f"probe{index}")
        bar.addWidget(button)
    layout = bar.layout()
    assert layout is not None
    needed = sum(b.sizeHint().width() for b in buttons) + layout.spacing() * 4

    bar.resize(needed + 40, 40)
    bar.show()
    qtbot.waitExposed(bar)
    _settle(qtbot)
    roomy = bar.overflowed
    assert roomy == ()
    assert not bar.more_button.isVisible()
    assert all(button.isVisible() for button in buttons)

    bar.resize(needed // 2, 40)
    _settle(qtbot)
    squeezed = bar.overflowed
    assert squeezed
    assert bar.more_button.isVisible()
    assert squeezed == tuple(buttons[len(buttons) - len(squeezed) :])

    buttons[4].setText("A much longer label for the last action")
    bar.resize(10_000, 40)
    _settle(qtbot)
    assert bar.overflowed == ()


def test_a_bar_deleted_before_its_queued_relayout_runs_raises_nothing(qtbot: Any) -> None:
    # The 0.8.3 release matrix: a window deleted before its queued work ran left the bar's
    # relayout queued on a free timer, which then touched the deleted buttons.
    parent = QWidget()
    bar = ActionOverflowBar(
        object_name="doomedActions", accessible_name="Doomed actions", parent=parent
    )
    for index in range(3):
        button = QPushButton(f"Action {index}")
        button.setObjectName(f"doomed{index}")
        bar.addWidget(button)

    parent.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    qtbot.wait(50)  # a relayout still queued would run (and raise) here
