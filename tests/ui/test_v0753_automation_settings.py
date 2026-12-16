"""0.7.54: new desktop settings: Integrations > Automation access, Safety > Tag history."""

from __future__ import annotations

from pathlib import Path

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.main_window import MainWindow


def test_automation_access_and_tag_history_settings_save_and_reload(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)  # type: ignore[attr-defined]
    access = window.settings_controls.automation_access_settings
    history = window.settings_controls.tag_history_settings

    assert access.token_file_enabled.objectName() == "automationTokenFileEnabledCheckBox"
    assert access.token_file_enabled.isChecked()
    assert access.playback_token_enabled.isChecked()
    assert access.client_retry_seconds.value() == 45
    assert access.token_file.text() == ""
    assert access.token_file.placeholderText().endswith("automation-api-token.txt")
    assert history.journal_before_state.objectName() == "journalTagBeforeStateCheckBox"
    assert history.journal_before_state.isChecked()

    access.playback_token_enabled.setChecked(False)
    assert not access.playback_token_file.isEnabled()
    access.token_file.setText(str(tmp_path / "tokens" / "api.txt"))
    access.client_retry_seconds.setValue(90)
    history.journal_before_state.setChecked(False)
    window.save_settings()

    with session_factory() as session:
        settings = UserSettingsRepository(session).load()
    assert settings.automation_playback_token_enabled is False
    assert settings.automation_token_file == str(tmp_path / "tokens" / "api.txt")
    assert settings.automation_client_retry_seconds == 90
    assert settings.journal_tag_before_state is False

    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)  # type: ignore[attr-defined]
    assert (
        not reloaded.settings_controls.automation_access_settings.playback_token_enabled.isChecked()
    )
    assert reloaded.settings_controls.automation_access_settings.client_retry_seconds.value() == 90
    assert not reloaded.settings_controls.tag_history_settings.journal_before_state.isChecked()


def test_the_take_over_times_save_and_reload(qtbot: object, tmp_path: Path) -> None:
    """0.7.80: Integrations > Automation access: Take-over idle time and Take-over exit wait."""

    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)  # type: ignore[attr-defined]
    access = window.settings_controls.automation_access_settings
    idle, wait = access.takeover_idle_seconds, access.takeover_wait_minutes

    assert idle.objectName() == "desktopTakeoverIdleSecondsSpinBox"
    assert wait.objectName() == "desktopTakeoverWaitMinutesSpinBox"
    assert (idle.value(), wait.value()) == (120, 60)
    assert (idle.minimum(), idle.maximum(), wait.minimum(), wait.maximum()) == (10, 900, 1, 1440)

    idle.setValue(300)
    wait.setValue(15)
    window.save_settings()

    with session_factory() as session:
        settings = UserSettingsRepository(session).load()
    assert (settings.desktop_takeover_idle_seconds, settings.desktop_takeover_wait_minutes) == (
        300,
        15,
    )
    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)  # type: ignore[attr-defined]
    again = reloaded.settings_controls.automation_access_settings
    assert (again.takeover_idle_seconds.value(), again.takeover_wait_minutes.value()) == (300, 15)
