"""0.8.63: a setting that is opened and scrolled to stays in view while its page's layout settles.

Opening a setting scrolled to it at once, but a row's text can still wrap onto another line when
the page gets its final width, an event-loop turn later. The page then grew above the setting and
pushed it below the view (with one machine's fonts by 94 px, so a refused save named a setting
that could not be seen). The growth here is made by the test, so it depends on no font, screen or
scaling.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QComboBox, QFormLayout, QLabel, QScrollArea, QWidget

from beatneat.db.engine import create_database, create_session_factory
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
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    return window


def _control_and_area(window: MainWindow) -> tuple[QWidget, QScrollArea]:
    form_widget = window.findChild(QWidget, "automationBatchesAdvancedSettings")
    assert form_widget is not None
    form = form_widget.layout()
    assert isinstance(form, QFormLayout)
    control = next(
        widget
        for row in reversed(range(form.rowCount()))
        if (item := form.itemAt(row, QFormLayout.ItemRole.FieldRole)) is not None
        and (widget := item.widget()) is not None
        and widget.objectName()
        and not isinstance(widget, QLabel)
    )
    area = window.settings_workspace.group_stack.widget(GROUP_KEYS.index("automation"))
    assert isinstance(area, QScrollArea)
    return control, area


def _in_view(control: QWidget, area: QScrollArea) -> bool:
    top = control.mapTo(area.viewport(), control.rect().topLeft()).y()
    return top >= 0 and top + control.height() <= area.viewport().height()


def _grow_above(area: QScrollArea, pixels: int) -> None:
    """The first card of the page (above the control) gets taller, as re-wrapped rows do."""

    page = area.widget()
    card = page.findChild(QWidget, "automationFullAutoCard")
    assert card is not None
    card.setMinimumHeight(card.height() + pixels)


def test_a_page_that_grows_above_the_setting_keeps_it_in_view(
    window: MainWindow, qtbot: Any
) -> None:
    control, area = _control_and_area(window)
    assert window.settings_workspace.reveal(control)
    _grow_above(area, 300)  # before the event loop runs: the layout was not final yet
    qtbot.wait(100)
    assert _in_view(control, area)
    _grow_above(area, 300)  # and once more, as a second pass of the layout does
    qtbot.wait(100)
    assert _in_view(control, area)


def test_a_scroll_of_yours_is_not_undone(window: MainWindow, qtbot: Any) -> None:
    control, area = _control_and_area(window)
    assert window.settings_workspace.reveal(control)
    qtbot.wait(100)
    area.verticalScrollBar().setValue(0)
    _grow_above(area, 300)
    qtbot.wait(100)
    assert area.verticalScrollBar().value() == 0


def test_later_growth_moves_nothing(window: MainWindow, qtbot: Any) -> None:
    control, area = _control_and_area(window)
    assert window.settings_workspace.reveal(control)
    qtbot.wait(900)  # the layout has long settled
    value = area.verticalScrollBar().value()
    _grow_above(area, 300)
    qtbot.wait(100)
    assert area.verticalScrollBar().value() == value


def test_revealing_another_setting_replaces_the_first(window: MainWindow, qtbot: Any) -> None:
    control, area = _control_and_area(window)
    first_form = window.findChild(QWidget, "automationFullAutoSettings")
    assert first_form is not None
    other = first_form.findChild(QComboBox)
    assert other is not None
    assert window.settings_workspace.reveal(control)
    assert window.settings_workspace.reveal(other)
    _grow_above(area, 300)
    qtbot.wait(100)
    assert _in_view(other, area)
    assert not _in_view(control, area)  # thousands of pixels down, it no longer pulls
