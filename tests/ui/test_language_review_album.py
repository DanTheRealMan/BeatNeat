"""Album Review keeps its column IDs and source values across draft languages."""

from pathlib import Path
from typing import Any

import pytest

from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import review_messages as words
from beatneat.ui.review_album_dialog import ReviewAlbumDialog


@pytest.mark.parametrize("language", ["de", "fr", "es"])
def test_album_state_and_fields(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, language: str
) -> None:
    monkeypatch.setattr(ReviewAlbumDialog, "_load", lambda self: None)
    song = tmp_path / "Cover.mp3"
    with using_catalog(load_catalog(language)):
        album = ReviewAlbumDialog(
            song,
            lambda: pytest.fail("no service"),
            approve_blocker=lambda _paths: None,
            write_blocker=lambda _paths: None,
        )
        qtbot.addWidget(album)
        track = {
            "path": str(song),
            "state": "ready",
            "current_title": "Genre",
            "disc": 1,
            "track": 1,
            "proposal": {"reason": "Title"},
            "reasons": [],
            "fields": [{"name": "title", "current": "Genre", "proposed": "Artist"}],
        }
        album._album = {"album": "Date", "folder": str(tmp_path), "tracks": [track]}
        album._show_album()
        assert album.windowTitle() != "Review album"
        assert album._album_columns == ("position", "title", "state", "reason")
        assert album.table.horizontalHeaderItem(1).text() == words.FIELD_TITLE()
        assert album.table.item(0, 2).text() == words.LIBRARY_BADGE_READY()
        assert album.comparison.item(0, 0).text() == words.FIELD_TITLE()
        assert album.comparison.item(0, 1).text() == "Genre"
        assert album.comparison.item(0, 2).text() == "→ Artist"
        assert album.evidence.text() == "Title"
        assert track["state"] == "ready" and not album.approve_button.isEnabled()
