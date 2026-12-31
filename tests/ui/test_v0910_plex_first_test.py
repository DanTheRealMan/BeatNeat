"""0.9.10: the way to the first connection test with Plex, and a good test that is kept."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from beatneat.application.plex_integration import PlexLibrary, PlexServerStatus
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import (
    PlexVerificationRepository,
    UserSettingsRepository,
    plex_configuration_digest,
)
from beatneat.ui.main_window import MainWindow


def _window(qtbot: Any, tmp_path: Path) -> MainWindow:
    settings = UserSettings(
        plex_enabled=True,
        plex_credential_ref="keyring:beatneat/plex",
        plex_library_key="1",
        plex_windows_root=str(tmp_path / "Music"),
        plex_server_root="/music",
    )
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with factory.begin() as session:
        UserSettingsRepository(session).save(settings)
    window = MainWindow(factory)
    qtbot.addWidget(window)
    return window


def _answer(window: MainWindow, windows_root: str) -> None:
    settings = window._user_settings
    signature = window._plex_configuration_signature(settings)
    window.maintenance_controller._on_maintenance_finished(
        {
            "kind": "plex",
            "status": PlexServerStatus("Lantern", "1.0", "made-up", True),
            "libraries": (PlexLibrary("1", "Music", "artist", ("/music",)),),
            "selected_key": "1",
            "mapping": (windows_root, "/music"),
            "verified_configuration": (*signature[:3], windows_root, "/music"),
        }
    )


def test_a_test_of_the_saved_settings_is_kept_without_saving_them_again(
    qtbot: Any, tmp_path: Path
) -> None:
    window = _window(qtbot, tmp_path)
    sync = window.plex_sync_controller
    assert sync.connection_untested()

    _answer(window, str(window._user_settings.plex_windows_root))

    assert not sync.connection_untested() and sync.setup_reason() == ""
    assert "Sync to Plex can run" in window.settings_controls.plex_connection_status.text()
    with window._session_factory() as session:
        assert PlexVerificationRepository(session).load_digest() == plex_configuration_digest(
            window._plex_configuration_signature(window._user_settings)
        )


def test_a_test_that_found_another_folder_waits_for_save(qtbot: Any, tmp_path: Path) -> None:
    window = _window(qtbot, tmp_path)

    _answer(window, str(tmp_path / "Other"))

    assert window.plex_sync_controller.connection_untested()
    assert "save these settings" in window.settings_controls.plex_connection_status.text()
    with window._session_factory() as session:
        assert PlexVerificationRepository(session).load_digest() is None


def test_the_answer_stands_below_the_button_and_its_tip_keeps_the_ampersand(
    qtbot: Any, tmp_path: Path
) -> None:
    window = _window(qtbot, tmp_path)
    controls = window.settings_controls
    window.navigation_controller.install_control_help()

    assert controls.plex_test_button.toolTip().startswith("Test & Discover")
