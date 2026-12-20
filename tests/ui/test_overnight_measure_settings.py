"""Settings > Audio and formats > Formats and conversion: measure mood, tempo and key overnight
(0.8.64)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtWidgets import QCheckBox, QComboBox, QFormLayout, QWidget
from tests.ui.settings_layout_check import assert_placed

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.main_window import MainWindow
from beatneat.ui.overnight_measure_settings import (
    MOOD_UNAVAILABLE,
    SAME_TIMES,
    TIMES,
    OvernightMeasureSettingsGroup,
)
from beatneat.ui.setting_details import SETTING_DETAILS

FIELDS = (
    "overnight_measure",
    "overnight_measure_start",
    "overnight_measure_end",
    "overnight_measure_tempo_key",
    "overnight_measure_mood",
)


def _choose(combo: QComboBox, value: str) -> None:
    index = combo.findData(value)
    assert index >= 0, value
    combo.setCurrentIndex(index)


def test_it_starts_off_with_the_early_morning_window(qtbot: Any) -> None:
    group = OvernightMeasureSettingsGroup(UserSettings(), mood_available=True)
    for widget in (group.schedule, group.start, group.end, group.tempo_key, group.mood):
        qtbot.addWidget(widget)
    assert group.schedule.currentData() == "off"
    assert (group.start.currentData(), group.end.currentData()) == ("02:00", "06:30")
    assert group.tempo_key.isChecked() and group.mood.isChecked()
    # Off: the window and what it measures wait until Every night is chosen.
    assert not any(c.isEnabled() for c in (group.start, group.end, group.tempo_key, group.mood))
    assert TIMES[0] == "00:00" and TIMES[-1] == "23:30" and len(TIMES) == 48
    assert all(time.endswith((":00", ":30")) for time in TIMES)
    _choose(group.schedule, "nightly")
    assert all(c.isEnabled() for c in (group.start, group.end, group.tempo_key, group.mood))
    assert group.mood_note.isHidden()
    assert group.mood.text() == "Measure mood"


def _in_settings(qtbot: Any, group: OvernightMeasureSettingsGroup) -> QWidget:
    """The group's rows in a form on a page, as Settings adds them: its notes show only there,
    never as a window of their own before (tests/ui/test_v0861_help_flash.py)."""

    assert not group.mood_note.isVisible() and not group.window_note.isVisible()
    page = QWidget()
    qtbot.addWidget(page)
    group.add_rows(QFormLayout(page))
    return page


def test_mood_says_in_words_when_the_add_on_is_missing(qtbot: Any) -> None:
    group = OvernightMeasureSettingsGroup(
        UserSettings(overnight_measure="nightly"), mood_available=False
    )
    page = _in_settings(qtbot, group)
    assert group.mood_note.parentWidget() is page
    assert not group.mood.isEnabled()
    assert "needs the mood add-on" in group.mood.text()
    assert group.mood.toolTip() == MOOD_UNAVAILABLE
    assert not group.mood_note.isHidden() and group.mood_note.text() == MOOD_UNAVAILABLE
    assert "not installed" in MOOD_UNAVAILABLE and "Add or remove add-ons" in MOOD_UNAVAILABLE
    # Its stored value is kept, not turned off by the missing add-on.
    assert group.values()["overnight_measure_mood"] is True


def test_the_same_start_and_end_say_nothing_is_measured(qtbot: Any) -> None:
    group = OvernightMeasureSettingsGroup(
        UserSettings(overnight_measure="nightly"), mood_available=True
    )
    page = _in_settings(qtbot, group)
    assert group.window_note.isHidden() and group.window_note.parentWidget() is page
    _choose(group.end, "02:00")
    assert not group.window_note.isHidden() and group.window_note.text() == SAME_TIMES
    _choose(group.schedule, "off")
    assert group.window_note.isHidden()


def test_saved_same_times_show_the_note_in_its_row_and_no_window_before(qtbot: Any) -> None:
    group = OvernightMeasureSettingsGroup(
        UserSettings(
            overnight_measure="nightly",
            overnight_measure_start="03:00",
            overnight_measure_end="03:00",
        ),
        mood_available=False,
    )
    # Neither note is a window of its own before the rows are in the form (_in_settings).
    page = _in_settings(qtbot, group)
    assert not group.window_note.isHidden() and group.window_note.parentWidget() is page
    assert not group.mood_note.isHidden() and group.mood_note.parentWidget() is page


def test_the_values_round_trip(qtbot: Any) -> None:
    chosen = UserSettings(
        overnight_measure="nightly",
        overnight_measure_start="23:30",
        overnight_measure_end="05:00",
        overnight_measure_tempo_key=False,
        overnight_measure_mood=False,
    )
    group = OvernightMeasureSettingsGroup(chosen, mood_available=True)
    qtbot.addWidget(group.schedule)
    assert group.values() == {field: getattr(chosen, field) for field in FIELDS}
    group.set_values(UserSettings())
    assert group.values() == {field: getattr(UserSettings(), field) for field in FIELDS}
    assert set(group.field_widgets()) == set(FIELDS)


def _window(qtbot: Any, tmp_path: Path) -> MainWindow:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    return window


def test_the_rows_are_named_placed_and_saved(qtbot: Any, tmp_path: Path) -> None:
    window = _window(qtbot, tmp_path)
    for field in FIELDS:
        assert field in SETTING_DETAILS, field
        control = window.settings_workspace.find_control(SETTINGS_BY_FIELD[field].control)
        assert control is not None and control.accessibleName(), field
    assert_placed(window, *FIELDS)
    schedule = window.settings_workspace.find_control("overnightMeasureComboBox")
    start = window.settings_workspace.find_control("overnightMeasureStartComboBox")
    tempo_key = window.settings_workspace.find_control("overnightMeasureTempoKeyCheckBox")
    assert isinstance(schedule, QComboBox) and isinstance(start, QComboBox)
    assert isinstance(tempo_key, QCheckBox)
    assert schedule.currentData() == "off"
    _choose(schedule, "nightly")
    _choose(start, "01:30")
    tempo_key.setChecked(False)
    window.save_settings()
    reloaded = MainWindow(window._session_factory)
    qtbot.addWidget(reloaded)
    settings = reloaded.settings_form.settings_from_controls()
    assert settings.overnight_measure == "nightly"
    assert settings.overnight_measure_start == "01:30"
    assert settings.overnight_measure_end == "06:30"
    assert settings.overnight_measure_tempo_key is False
    assert isinstance(reloaded.settings_workspace.find_control("overnightMeasureComboBox"), QWidget)
