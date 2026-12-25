"""Plex-only confirmations must not promise the safeguards of a local file write."""

from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QWidget
from pytestqt.qtbot import QtBot

from beatneat.application.activity_feed import ActivityEntry, ActivityTrack
from beatneat.ui import artist_images_dialog as images
from beatneat.ui import duplicate_maintenance_dialog as maintenance
from beatneat.ui.activity_wiring import tool_undo_spec
from beatneat.ui.plex_playlists_dialog import PlexPlaylistsDialog


@pytest.mark.parametrize(("file_path", "kind"), [(None, "change"), ("C:/Lists/Radio.m3u", "write")])
def test_playlist_apply_and_undo_follow_the_target(
    qtbot: QtBot, file_path: str | None, kind: str
) -> None:
    confirm = Mock(return_value=False)
    view = PlexPlaylistsDialog(lambda: pytest.fail("Unexpected request"), confirm=confirm)
    view._first_read.stop()
    qtbot.addWidget(view)
    view.rules.add_rule("musical_key")  # what can't be saved asks nothing
    view.rules.pickers["musical_key"].setCurrentIndex(1)
    view.destination.set_value(playlist_key="7", file_path=file_path, name="Radio")
    report = {"status": "ready", "name": "Radio", "file_path": file_path, "before": [], "after": []}
    view._looked("look", (None, view._look_revision, report))
    view._apply()
    view.history.set_changes(
        [{"id": "c1", "started": {"title": "Radio", "file_path": file_path}, "state": "EDITED"}]
    )
    view.history.select("c1")
    view._undo_selected()
    assert [call.args[1].kind for call in confirm.call_args_list] == [kind, kind]


@pytest.mark.parametrize(
    ("destination", "kind"), [("plex", "change"), ("folder", "write"), ("kodi", "write")]
)
def test_artist_image_save_and_undo_follow_the_destination(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, destination: str, kind: str
) -> None:
    confirm = Mock(return_value=False)
    monkeypatch.setattr(images, "confirm_write", confirm)
    dialog = images.ArtistImagesDialog(
        lambda: pytest.fail("Unexpected request"), Path("Song.mp3"), write_blocker=lambda: None
    )
    qtbot.addWidget(dialog)
    target = {"destination": destination, "target": "Artist"}
    save = images._save_confirmation(
        {
            **target,
            "source": {"provider_name": "Fixture", "license_label": "Example"},
            "sha256": "1" * 64,
        }
    )
    dialog._receipt = {**target, "operation_id": "saved"}
    dialog._undo()
    confirm.assert_called_once()
    assert (save.kind, confirm.call_args.args[1].kind) == (kind, kind)


@pytest.mark.parametrize(("path", "kind"), [(None, "change"), ("Artist/folder.jpg", "write")])
def test_artist_image_undo_in_activity_matches_the_gallery(path: str | None, kind: str) -> None:
    now = datetime.now(UTC)
    entry = ActivityEntry(
        "artist_image:saved",
        "tool",
        (),
        "Saved an artist image",
        "Artist",
        now,
        now,
        tracks=(ActivityTrack("Artist", "Credit", path),),
        source="artist_image",
        writes_files=path is not None,
    )
    assert tool_undo_spec(entry).kind == kind


def test_undoing_duplicate_playlist_repair_only_changes_plex(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    confirm = Mock(return_value=False)
    monkeypatch.setattr(maintenance, "confirm_write", confirm)
    monkeypatch.setattr(maintenance.TaskRunner, "start", Mock(return_value=False))
    window = QWidget()
    qtbot.addWidget(window)
    dialog = maintenance.DuplicateMaintenanceDialog(
        window, repair_playlists=True, write_refusal=lambda *_a, **_k: None
    )
    dialog._succeeded("execute", {"undo": {"available": True, "operation_id": "saved"}})
    dialog._undo()
    confirm.assert_called_once()
    assert confirm.call_args.args[1].kind == "change"
