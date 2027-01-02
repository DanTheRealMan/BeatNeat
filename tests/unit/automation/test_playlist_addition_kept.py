"""Playlists that BeatNeat makes anew every night take no added songs (0.9.13). JRiver's own is in
``test_playlist_jriver_copies``."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation import test_playlist_nightly_copies as nightly
from tests.unit.automation.test_playlist_additions import confirm, run

from beatneat.automation.service import AutomationService
from beatneat.ui import messages_playlist_additions as words

pytestmark = pytest.mark.allow_loopback
service, music, road = nightly.service, nightly.music, nightly.road


def _row(service: AutomationService, name: str, **asked: Any) -> dict[str, Any]:
    rows = run(service, "preview", **asked)["playlists"]
    [row] = [row for row in rows if row["name"] == name]
    return dict(row)


def test_a_nightly_copy_keeps_its_renewal(
    service: AutomationService, music: Path, road: Path
) -> None:
    song = music / "Later.mp3"
    song.write_bytes(b"song")
    asked: dict[str, Any] = {"program": "navidrome"}
    assert _row(service, "Road", **asked)["available"]
    nightly._tick_box(service)
    row = _row(service, "Road", **asked)
    assert (row["available"], row["reason"]) == (False, words.ADD_KEPT())
    before = road.read_bytes()
    answer = run(service, "preview", **asked, playlist_id=row["playlist_id"], paths=[str(song)])
    assert answer == {"status": "blocked", "message": words.ADD_KEPT()}
    assert road.read_bytes() == before
    nightly._source(music, nightly.FOUR[1])
    assert nightly._renew(service)["status"] == "renewed"


def test_songs_that_were_added_before_the_tick_can_still_go_out(
    service: AutomationService, music: Path, road: Path
) -> None:
    song = music / "Later.mp3"
    song.write_bytes(b"song")
    asked: dict[str, Any] = {"program": "navidrome", "playlist_id": "Road", "paths": [str(song)]}
    before = road.read_bytes()
    added = confirm(service, run(service, "preview", **asked))
    assert added["status"] == "added"
    nightly._tick_box(service)
    undo = run(service, "undo.preview", addition_id=added["addition_id"])
    assert confirm(service, undo, True)["status"] == "undone"
    assert road.read_bytes() == before


def test_the_file_of_a_saved_rule_is_not_in_the_list(
    service: AutomationService, music: Path
) -> None:
    (music / "Evening.m3u").write_text("#EXTM3U\n", "utf-8")
    rows = run(service, "preview", program="file", folder=str(music))["playlists"]
    assert "Evening" not in [row["name"] for row in rows]
