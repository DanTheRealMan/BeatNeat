"""Loading a named Settings profile stays in the same Save or Discard workflow."""

from pathlib import Path
from typing import Any

from beatneat.application.named_settings_profiles import NamedSettingsProfiles
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.main_window import MainWindow
from beatneat.ui.named_profiles_controller import SavedProfilesDialog
from beatneat.ui.navigation_map import Workspace


def test_named_profile_waits_in_the_draft_and_only_changes_on_save(
    qtbot: Any, tmp_path: Path
) -> None:
    factory = create_session_factory(create_database(tmp_path / "settings.sqlite3"))
    profiles = NamedSettingsProfiles(factory)
    entry = profiles.save("Evening", UserSettings(backup_retention_days=55, lastfm_enabled=True))
    window = MainWindow(factory)
    qtbot.addWidget(window)
    window.show()
    window.navigation.setCurrentRow(Workspace.SETTINGS)

    def load_profile() -> None:
        workspace = window.settings_workspace
        workspace.saved_profiles_button.click()
        dialog = window.findChild(SavedProfilesDialog, "settingsSavedProfilesDialog")
        assert dialog is not None
        qtbot.waitUntil(dialog.load_button.isEnabled, timeout=7_000)
        dialog.compare_button.click()
        qtbot.waitUntil(lambda: dialog.changes.isVisible(), timeout=7_000)
        assert "Last.fm covers" in dialog.status.text()
        dialog.load_button.click()
        qtbot.waitUntil(lambda: not dialog.isVisible(), timeout=7_000)
        assert workspace.save_bar.isVisible()
        assert "Last.fm covers were left off" in window.settings_save_status.text()
        assert any(
            change.label == "Loaded profile" and change.after == "Evening"
            for change in workspace.pending_changes
        )
        with factory() as session:
            assert UserSettingsRepository(session).load().backup_retention_days == 30
        assert profiles.active() is None

    workspace = window.settings_workspace
    load_profile()
    workspace.discard_button.click()
    assert not workspace.pending_changes
    assert profiles.active() is None

    load_profile()
    workspace.save_button.click()
    qtbot.waitUntil(lambda: not workspace.pending_changes)
    assert profiles.active() == entry
    with factory() as session:
        assert UserSettingsRepository(session).load().backup_retention_days == 55
        assert not UserSettingsRepository(session).load().lastfm_enabled
    assert "Evening" in workspace.profile_change_count.text()
