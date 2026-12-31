"""0.8.4 part B: the Windows notifications setting on the desktop (Settings > Appearance &
diagnostics, below Diagnostics): saved, reloaded, in the settings reference with its
informational and found by the search."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtWidgets import QCheckBox, QComboBox, QLineEdit, QListWidget
from tests.ui.settings_layout_check import assert_placed
from tests.ui.test_v0784_curation_rule_settings import _form_row, _window

from beatneat.application.settings_profile import V0804B_PROFILE_FIELDS
from beatneat.config import UserSettings
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.notification_settings import ROW_LABELS, ROWS
from beatneat.ui.setting_details import SETTING_DETAILS
from beatneat.ui.setting_details.render import EXAMPLE_HEADING, details_html


def test_success_is_polite_and_warning_sounds_are_optional_and_coalesced(qtbot, monkeypatch):
    from PySide6.QtGui import QAccessible
    from PySide6.QtWidgets import QApplication, QWidget

    from beatneat.ui.toast import announce
    from beatneat.ui.window_banners import WindowBanners

    window = QWidget()
    qtbot.addWidget(window)
    events, beeps = [], []
    monkeypatch.setattr(
        QAccessible, "updateAccessibility", lambda event: events.append(event.type())
    )
    monkeypatch.setattr(QApplication, "beep", lambda: beeps.append(True))
    window._user_settings = UserSettings()
    banners = WindowBanners(window)
    announce(window, "Saved")
    assert events and QAccessible.Event.Alert not in events
    assert banners.problem("Check", "One folder") is not None
    assert not beeps
    from PySide6.QtCore import QThread

    from beatneat.ui.notices import job_notice

    window._user_settings = UserSettings(notification_sounds="attention")
    incident = QThread(window)
    announce(window, "Saved")
    assert not beeps
    job_notice(window, incident, "blocked")
    banners.problem("Check", "Another folder")
    job_notice(window, incident, "failed")
    banners.problem("Check", "Another folder")
    assert len(beeps) == 1
    assert len(banners.area.shown_banners()) == 1


def test_the_setting_has_a_reference_and_details_with_an_example() -> None:
    assert {row.field for row in ROWS} == set(V0804B_PROFILE_FIELDS) | {"notification_sounds"}
    for row in ROWS:
        reference = SETTINGS_BY_FIELD[row.field]
        assert reference.tab == "appearance_diagnostics"
        assert reference.label == ROW_LABELS[row.field]
        assert reference.control == row.object_name
        assert reference.governs.strip()
        details = SETTING_DETAILS[row.field]
        assert len(details.example) >= 90
        assert EXAMPLE_HEADING in details_html(reference, details)
        assert details.option_values() == {value for _label, value in row.choices}
        names = {option.value: option.name for option in details.options}
        for label, value in row.choices:
            assert names[value] == label, value
        assert getattr(UserSettings(), row.field) == row.choices[0][1]  # recommended first
        if row.field == "windows_notifications":
            assert "Recommended" in row.choices[0][0]
        # No internal rule codes in what a user reads.
        for text in details.texts():
            assert "(" not in text or ")" in text
            assert "(bt)" not in text and "(cg)" not in text


def test_the_row_sits_below_diagnostics_saves_and_reloads(qtbot: Any, tmp_path: Path) -> None:
    window, session_factory = _window(qtbot, tmp_path)
    control = window.findChild(QComboBox, "windowsNotificationsComboBox")
    assert control is not None
    placed = _form_row(control)
    assert placed is not None and placed[1] == "Windows notifications"
    diagnostics = window.findChild(QCheckBox, "diagnosticsEnabledCheckBox")
    assert diagnostics is not None
    diagnostics_row = _form_row(diagnostics)
    assert diagnostics_row is not None
    # The Settings refresh: each row sits where the layout table places it.
    assert_placed(window, "diagnostics_enabled", "windows_notifications")
    assert control.currentData() == "long_jobs"
    sound = window.findChild(QComboBox, "notificationSoundsComboBox")
    assert sound and sound.currentData() == "attention"
    sound.setCurrentIndex(sound.findData("never"))

    control.setCurrentIndex(control.findData("off"))
    window.save_settings()

    with session_factory() as session:
        assert UserSettingsRepository(session).load().windows_notifications == "off"
    assert window._user_settings.windows_notifications == "off"
    reloaded, _factory = _window(qtbot, tmp_path)
    assert reloaded.settings_controls.notification_settings.values() == {
        "windows_notifications": "off",
        "notification_sounds": "never",
    }


def test_the_settings_search_finds_it(qtbot: Any, tmp_path: Path) -> None:
    window, _factory = _window(qtbot, tmp_path)
    search = window.findChild(QLineEdit, "settingsSearchEdit")
    results = window.findChild(QListWidget, "settingsSearchResults")
    assert search is not None and results is not None

    search.setText("Action Center")

    entries = [results.item(index).text() for index in range(results.count())]
    assert any(entry.endswith("Windows notifications") for entry in entries), entries
