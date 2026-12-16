"""Desktop: Settings > Library > Duplicate copies: folders (0.7.63)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.main_window import MainWindow


def test_the_fitting_folders_setting_saves_and_reloads(qtbot: Any, tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    control = window.settings_controls.duplicate_copies_settings.fitting_folders
    assert control.objectName() == "duplicateCopiesFittingFoldersCheckBox"
    assert control.isChecked() and control.accessibleName() and control.toolTip()
    control.setChecked(False)
    window.save_settings()
    with session_factory() as session:
        settings = UserSettingsRepository(session).load()
    assert settings.duplicate_copies_prefer_fitting_folders is False
    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)
    assert not reloaded.settings_controls.duplicate_copies_settings.fitting_folders.isChecked()
