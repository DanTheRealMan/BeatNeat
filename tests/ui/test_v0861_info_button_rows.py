"""0.8.61: Settings keeps an info button only where it adds something, and never repeats.

- The rows whose informational adds nothing beyond its default and scope (``row_only``) have no
  info button. Their row still shows its description, choice bullets and chips (the captions
  live outside the button now, ``setting_info.install_row_captions``), plus the default as a chip.
  Their control edits them on the row (with the row's own Reset), and F1, Shift+F1, the Settings
  search and a related-setting link still reach the informational.
- Every remaining button says "More about <setting>" on hover and keeps "About <setting>" as its
  accessible name; neither repeats the description, which the control reads to screen readers.

The data side (the rule and its computed guard) is ``tests/unit/test_v0861_info_button_rule.py``.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QLabel,
    QLineEdit,
    QListWidget,
    QSpinBox,
    QWhatsThis,
    QWidget,
)

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD, SETTINGS_REFERENCE
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.setting_info import (
    SEARCH_DETAILS_PROPERTY,
    SETTING_FIELDS_PROPERTY,
    SettingInfoButton,
    _row_summary,
    _summary,
    info_button_name,
)
from beatneat.ui.settings_marks import ChipRow
from beatneat.ui.settings_row_label import SettingsRowLabel
from beatneat.ui.settings_row_traits import DEFAULT_CHIP_KIND, setting_badges

ROW_ONLY = tuple(
    reference
    for reference in SETTINGS_REFERENCE
    if reference.details is not None and reference.details.row_only
)


@pytest.fixture
def window(qtbot: Any, tmp_path: Path) -> Iterator[MainWindow]:
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    window.settings_workspace.install_info_buttons()
    yield window
    window.close()


def _control(window: MainWindow, field: str) -> QWidget:
    control = window.settings_workspace.find_control(SETTINGS_BY_FIELD[field].control)
    assert control is not None, field
    return control


def _row_label(window: MainWindow, field: str) -> SettingsRowLabel:
    label = window.settings_workspace._row_label(field)
    assert isinstance(label, SettingsRowLabel), field
    return label


def test_rows_get_a_button_only_where_the_informational_adds_something(
    window: MainWindow,
) -> None:
    buttons = window.settings_workspace.setting_info_buttons
    explained = {field for button in buttons for field in button.property(SETTING_FIELDS_PROPERTY)}
    row_only = {reference.field for reference in ROW_ONLY}

    assert len(row_only) == 26
    assert explained == {reference.field for reference in SETTINGS_REFERENCE} - row_only
    assert len(buttons) == len(window.findChildren(SettingInfoButton))
    for reference in ROW_ONLY:
        assert window.findChild(SettingInfoButton, info_button_name(reference.control)) is None


@pytest.mark.parametrize("field", [reference.field for reference in ROW_ONLY])
def test_a_row_without_a_button_shows_its_captions_and_default(
    window: MainWindow, field: str
) -> None:
    reference = SETTINGS_BY_FIELD[field]
    label = _row_label(window, field)
    control = _control(window, field)

    assert label.findChild(SettingInfoButton) is None
    summary = label.findChild(QLabel, "settingsRowSummary")
    assert summary is not None and summary.text() == _row_summary(reference)
    chips = label.findChild(ChipRow, "settingsRowChips")
    assert chips is not None
    assert chips.kinds()[0] == DEFAULT_CHIP_KIND
    assert chips.texts()[0].startswith("Default: ") and len(chips.texts()[0]) > len("Default: ")
    # The scope ("This computer only") and the other chips follow the default.
    assert chips.texts()[1:] == setting_badges((field,))
    # The control: a Tab stop on the row (a list of Home sections is several), read to screen
    # readers with the description, and explained by its tooltip, What's This (Shift+F1) and the
    # search text.
    assert any(
        widget.focusPolicy() & Qt.FocusPolicy.TabFocus
        for widget in (control, *control.findChildren(QWidget))
    )
    assert control.accessibleDescription() == _summary(reference)
    assert control.toolTip().strip()
    assert "What never changes" in control.whatsThis()
    assert str(control.property(SEARCH_DETAILS_PROPERTY) or "").strip()


def test_the_default_chip_speaks_the_controls_words(window: MainWindow) -> None:
    def default_chip(field: str) -> str:
        chips = _row_label(window, field).findChild(ChipRow, "settingsRowChips")
        assert chips is not None
        return chips.texts()[0]

    assert default_chip("home_system_refresh_seconds") == "Default: 30 s"
    assert default_chip("duplicate_copies_pattern_pilot_groups") == "Default: 50 groups"
    assert default_chip("library_track_details_open") == "Default: On"
    assert default_chip("startup_screen") == "Default: Only when startup is slow"
    assert default_chip("library_manifest_check_day") == "Default: Sunday"
    assert default_chip("home_sections") == "Default: All sections in dashboard order"


def test_every_button_says_more_about_and_never_repeats_the_description(
    window: MainWindow,
) -> None:
    buttons = window.settings_workspace.setting_info_buttons
    assert len(buttons) > 700

    for button in buttons:
        assert button.toolTip() == f"More about {button.topic}"
        assert button.accessibleName() == f"About {button.topic}"
        for reference in button.references:
            summary = _summary(reference)
            assert summary not in button.toolTip()
            assert summary not in button.accessibleDescription()
        # What's This is made when asked (Shift+F1 on the button), not for every row.
        assert not button._whats_this_ready
    first = buttons[1]
    assert "What never changes" in first.whatsThis()


def test_a_row_with_a_button_keeps_its_captions(window: MainWindow) -> None:
    """The captions moved out of the button: a row with one has them as before."""

    name = info_button_name(SETTINGS_BY_FIELD["path_update_mode"].control)
    button = window.findChild(SettingInfoButton, name)
    assert button is not None
    label = button.parentWidget()
    assert isinstance(label, SettingsRowLabel)
    assert label.findChild(QLabel, "settingsRowSummary") is not None
    chips = label.findChild(ChipRow, "settingsRowChips")
    assert chips is not None and chips.texts() == ("Changes files",)


def test_f1_and_shift_f1_open_a_row_without_a_button(qtbot: Any, window: MainWindow) -> None:
    window.show()
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    control = window.settings_workspace.open_field("home_system_refresh_seconds")
    assert control is not None
    control.setFocus(Qt.FocusReason.OtherFocusReason)
    qtbot.waitUntil(lambda: QApplication.focusWidget() is control)

    window.guidance.open_help_for_focus()

    panel = window.help_panel
    qtbot.waitUntil(panel.isVisible)
    assert panel.page_kind == "setting"
    assert [reference.field for reference in panel.setting_references] == [
        "home_system_refresh_seconds"
    ]
    panel.close_panel()

    qtbot.keyClick(control, Qt.Key.Key_F1, Qt.KeyboardModifier.ShiftModifier)
    popups = [
        widget
        for widget in QApplication.topLevelWidgets()
        if widget.isVisible() and widget.metaObject().className() == "QWhatsThat"
    ]
    assert popups, "Shift+F1 shows the setting's What's This help"
    QWhatsThis.hideText()


def test_the_search_finds_a_row_without_a_button_by_its_details(window: MainWindow) -> None:
    search = window.findChild(QLineEdit, "settingsSearchEdit")
    results = window.findChild(QListWidget, "settingsSearchResults")
    assert search is not None and results is not None

    search.setText("twice a minute")

    entries = [results.item(row).text() for row in range(results.count())]
    assert any(entry.endswith("System refresh") for entry in entries), entries


def test_a_row_without_a_button_is_edited_and_reset_on_its_row(window: MainWindow) -> None:
    workspace = window.settings_workspace
    window.show()
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    field = "duplicate_copies_pattern_pilot_groups"
    workspace.open_field(field)
    pilot = _control(window, field)
    assert isinstance(pilot, QSpinBox) and pilot.isEnabled()
    original = pilot.value()

    pilot.setValue(original - 10)
    window.settings_change_tracker.refresh()

    assert any(change.field == field for change in workspace.pending_changes)
    assert field in workspace.changed_from_profile
    mark = workspace.profile_mark(field)
    assert mark is not None and mark.marked
    # The mark and its Reset sit on the row itself.
    assert mark.parentWidget() is _row_label(window, field)
    mark.reset_button.click()
    assert pilot.value() == original


def test_a_related_link_to_a_row_without_a_button_opens_it_in_help(
    qtbot: Any, window: MainWindow
) -> None:
    window.show()
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    workspace = window.settings_workspace

    workspace._inspect_related_setting("review_pace_break_seconds")

    panel = window.help_panel
    qtbot.waitUntil(panel.isVisible)
    assert panel.page_kind == "setting"
    assert [reference.field for reference in panel.setting_references] == [
        "review_pace_break_seconds"
    ]
    # Escape returns to the setting's control, on its row.
    control = _control(window, "review_pace_break_seconds")
    focus = window.focusWidget()
    assert focus is not None and panel.isAncestorOf(focus)
    qtbot.keyClick(focus, Qt.Key.Key_Escape)
    qtbot.waitUntil(lambda: not panel.isVisible())
    qtbot.waitUntil(
        lambda: window.focusWidget() is control or control.isAncestorOf(window.focusWidget())
    )
