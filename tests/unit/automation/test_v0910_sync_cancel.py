"""A cancelled sync says what Plex has got by then (0.9.10).

The hand test pressed Cancel while the sync waited for Plex. The result read like a finished one:
"Plex Sync verified", the last step done, five songs "could not be read back in full".
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.automation.plex_library import Library, Song, opened_library

from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore

CHOIR = {"Saltmarsh Choir": "Salt March Quartet"}


def _paths(library: Library, *titles: str) -> list[str]:
    return sorted(str(library.path(title)) for title in titles)


def _last_activity(library: Library) -> tuple[str, str]:
    row = WorkflowActivityEventStore(library.service.session_factory).list_recent(limit=1)[0]
    return row.event_type, row.message


def test_cancel_while_it_waits_is_no_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    songs = [
        Song("Beam", "Lens", album="Beam", plex={"title": "Lenz"}),
        Song("Tide", "Processional", "Saltmarsh Choir", "Tide", plex={"album_artist": "Quartet"}),
    ]
    with opened_library(tmp_path, monkeypatch, songs, agent_artists=CHOIR) as library:
        stopped = False

        def saw(_done: int, _total: int, message: str) -> None:
            nonlocal stopped
            stopped = stopped or "Waiting for Plex" in message

        result = library.sync(is_cancelled=lambda: stopped, progress=saw)

        assert stopped
        assert (result["status"], result["cancelled"]) == ("cancelled", True)
        assert "verification" not in result
        assert sorted(result["sent_paths"]) == _paths(library, "Lens", "Processional")
        assert (result["part_sent_paths"], result["unsent_paths"]) == ([], [])
        assert _last_activity(library)[0] == "CANCELLED"


def test_cancel_on_the_way_names_what_was_sent_and_what_was_not(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    names = [f"Song {number:02}" for number in range(40)]
    songs = [Song("Beam", name, album="Beam", plex={"title": "Old"}) for name in names]
    with opened_library(tmp_path, monkeypatch, songs) as library:
        stopped = False

        def saw(_done: int, _total: int, message: str) -> None:
            nonlocal stopped
            stopped = stopped or "Updated Plex metadata" in message

        result = library.sync(is_cancelled=lambda: stopped, progress=saw)

        now = {Path(item.plex_path).stem: item.title for item in library.plex.items.values()}
        updated = [name for name in names if now[name] == name]
        assert 0 < len(updated) < len(names)
        assert sorted(result["sent_paths"]) == _paths(library, *updated)
        assert sorted(result["unsent_paths"]) == _paths(library, *set(names) - set(updated))
        assert result["metadata_update_count"] == len(updated)
        assert f"{len(updated)} " in _last_activity(library)[1]


def test_a_song_with_its_title_sent_and_its_cover_not_is_partly_sent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A cover waits for confirmation of the new album."""

    songs = [Song("Beam", "Lens", album="Beam", cover="beam", plex={"album": "Beem"})]
    with opened_library(tmp_path, monkeypatch, songs, posters={"Beem": "old"}) as library:
        stopped = False

        def saw(_done: int, _total: int, message: str) -> None:
            nonlocal stopped
            stopped = stopped or "Verifying every synchronized" in message

        result = library.sync(is_cancelled=lambda: stopped, progress=saw)
        assert result["cancelled"] is True
        assert result["part_sent_paths"] == _paths(library, "Lens")


def test_stop_after_read_back_keeps_the_checked_title(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    songs = [Song("Beam", "Lens", album="Beam", plex={"title": "Old"})]
    with opened_library(tmp_path, monkeypatch, songs) as library:
        stopped = False

        def saw(_done: int, _total: int, message: str) -> None:
            nonlocal stopped
            stopped = stopped or "Verification complete" in message

        result = library.sync(is_cancelled=lambda: stopped, progress=saw)
        assert result["cancelled"]
        [title] = [r for r in result["sync_rows"] if r["field"] == "title"]
        assert title["state"] == "verified"
