"""0.7.59: Settings > Integrations > Artist-name unification and the extended scan wait."""

from __future__ import annotations

from pathlib import Path

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.main_window import MainWindow


def test_the_plex_batch_sync_settings_save_and_reload(qtbot: object, tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)  # type: ignore[attr-defined]
    group = window.settings_controls.plex_batch_sync_settings

    assert group.all_fields.objectName() == "artistUnifyPlexAllFieldsCheckBox"
    assert group.progress_wait.objectName() == "plexScanProgressWaitSpinBox"
    assert group.max_wait.objectName() == "plexScanWaitMaxSpinBox"
    assert group.all_fields.isChecked() is True
    assert (group.progress_wait.value(), group.max_wait.value()) == (120, 1800)
    assert (group.progress_wait.minimum(), group.progress_wait.maximum()) == (0, 900)
    assert (group.max_wait.minimum(), group.max_wait.maximum()) == (300, 7200)
    assert "date and artwork" in group.all_fields.toolTip()
    assert all(
        control.accessibleName()
        for control in (group.all_fields, group.progress_wait, group.max_wait)
    )

    group.all_fields.setChecked(False)
    group.progress_wait.setValue(0)
    group.max_wait.setValue(900)
    window.save_settings()

    with session_factory() as session:
        settings = UserSettingsRepository(session).load()
    assert settings.artist_unify_plex_sync_all_fields is False
    assert (settings.plex_scan_progress_wait_seconds, settings.plex_scan_wait_max_seconds) == (
        0,
        900,
    )

    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)  # type: ignore[attr-defined]
    assert reloaded.settings_controls.plex_batch_sync_settings.all_fields.isChecked() is False
    assert reloaded.settings_controls.plex_batch_sync_settings.progress_wait.value() == 0
    assert reloaded.settings_controls.plex_batch_sync_settings.max_wait.value() == 900
