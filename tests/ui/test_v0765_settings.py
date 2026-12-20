"""Desktop for 0.7.65: Settings > Artwork > Linked Discogs releases and Settings >
Integrations > Merge spelling save and reload."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.main_window import MainWindow


def test_the_linked_discogs_setting_saves_and_reloads(qtbot: Any, tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    control = window.settings_controls.artwork_linked_discogs_setting
    assert control.objectName() == "artworkLinkedDiscogsCheckBox"
    assert not control.isChecked() and control.accessibleName() and control.toolTip()
    control.setChecked(True)
    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    assert saved.artwork_include_linked_discogs is True
    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)
    assert reloaded.settings_controls.artwork_linked_discogs_setting.isChecked()


def test_the_merge_spelling_setting_saves_and_reloads(qtbot: Any, tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    control = window.settings_controls.plex_artist_repair_settings.merge_agent_title
    assert control.objectName() == "plexArtistMergeAgentMatchCanonicalCheckBox"
    assert control.isChecked() and control.accessibleName() and control.toolTip()
    control.setChecked(False)
    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    assert saved.plex_artist_merge_agent_match_canonical is False
    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)
    assert not reloaded.settings_controls.plex_artist_repair_settings.merge_agent_title.isChecked()
