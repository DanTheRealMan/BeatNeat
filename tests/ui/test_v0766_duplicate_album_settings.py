"""Desktop: Settings > Library > Duplicate copies: retain full albums (0.7.67's name of the
0.7.66 "whole albums" control), whole album size, sync backups (0.7.66)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.main_window import MainWindow


def test_the_whole_album_and_sync_backup_settings_save_and_reload(
    qtbot: Any, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    group = window.settings_controls.duplicate_copies_settings
    controls = (group.keep_whole_albums, group.whole_album_min_tracks, group.sync_backups_last)
    assert [control.objectName() for control in controls] == [
        "duplicateCopiesKeepWholeAlbumsCheckBox",
        "duplicateCopiesWholeAlbumMinTracksSpinBox",
        "duplicateCopiesSyncBackupsLastCheckBox",
    ]
    assert all(control.accessibleName() and control.toolTip() for control in controls)
    assert group.keep_whole_albums.text() == "Retain full albums"
    assert group.keep_whole_albums.isChecked() and group.sync_backups_last.isChecked()
    assert group.whole_album_min_tracks.value() == 4
    assert (group.whole_album_min_tracks.minimum(), group.whole_album_min_tracks.maximum()) == (
        2,
        99,
    )

    group.keep_whole_albums.setChecked(False)
    group.sync_backups_last.setChecked(False)
    group.whole_album_min_tracks.setValue(7)
    window.save_settings()
    with session_factory() as session:
        settings = UserSettingsRepository(session).load()
    assert settings.duplicate_copies_keep_whole_albums is False
    assert settings.duplicate_copies_rank_sync_backups_last is False
    assert settings.duplicate_copies_whole_album_min_tracks == 7

    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)
    again = reloaded.settings_controls.duplicate_copies_settings
    assert not again.keep_whole_albums.isChecked() and not again.sync_backups_last.isChecked()
    assert again.whole_album_min_tracks.value() == 7
