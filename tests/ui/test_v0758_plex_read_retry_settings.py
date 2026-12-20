"""0.7.58: Settings > Integrations > Busy-server attempts and retry window (Plex reads)."""

from __future__ import annotations

from pathlib import Path

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.main_window import MainWindow


def test_the_plex_read_retry_settings_save_and_reload(qtbot: object, tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)  # type: ignore[attr-defined]
    group = window.settings_controls.plex_read_retry_settings

    assert group.attempts.objectName() == "plexReadRetryAttemptsSpinBox"
    assert group.window.objectName() == "plexReadRetrySecondsSpinBox"
    assert (group.attempts.value(), group.window.value()) == (4, 120)
    assert (group.attempts.minimum(), group.attempts.maximum()) == (1, 10)
    assert (group.window.minimum(), group.window.maximum()) == (0, 900)
    assert "never sent twice" in group.attempts.toolTip()
    assert group.attempts.accessibleName() and group.window.accessibleName()

    group.attempts.setValue(2)
    group.window.setValue(30)
    window.save_settings()

    with session_factory() as session:
        settings = UserSettingsRepository(session).load()
    assert (settings.plex_read_retry_attempts, settings.plex_read_retry_seconds) == (2, 30)

    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)  # type: ignore[attr-defined]
    assert reloaded.settings_controls.plex_read_retry_settings.attempts.value() == 2
    assert reloaded.settings_controls.plex_read_retry_settings.window.value() == 30
