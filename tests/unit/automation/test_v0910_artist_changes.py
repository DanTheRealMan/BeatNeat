"""Artist changes that only a repair of the artist in Plex can make (0.9.10).

Plex keeps a name of its own for an artist (its online match says so, or somebody renamed it).
The hand test: Sync to Plex offered three such changes, sent them twice and waited forty seconds
for them. The preview names them apart now, and nothing waits for what was sent in vain.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.automation.plex_library import Library, Song, opened_library

CHOIR = {"Saltmarsh Choir": "Salt March Quartet"}
KEPT = {"album_artist": "Salt March Quartet"}
HYMNS = (
    Song("Tide", "Processional", "Saltmarsh Choir", "Tide", plex=KEPT),
    Song("Tide", "Ebb", "Saltmarsh Choir", "Tide", plex=KEPT),
)
LENS = Song("Beam", "Lens", album="Beam", plex={"title": "Lenz"})


def _artists(library: Library, *titles: str) -> list[tuple[str, str, list[str]]]:
    return [
        (row["plex_artist"], row["expected_album_artist"], [Path(p).stem for p in row["paths"]])
        for row in library.preview(*titles)["plex_artist_changes"]
    ]


def test_an_artist_that_plex_names_itself_is_listed_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with opened_library(tmp_path, monkeypatch, (*HYMNS, LENS), agent_artists=CHOIR) as library:
        found = [("Salt March Quartet", "Saltmarsh Choir", ["Processional", "Ebb"])]
        assert _artists(library) == found
        # Comparing one of its songs gives the same answer.
        assert _artists(library, "Ebb") == [(*found[0][:2], ["Ebb"])]


@pytest.mark.parametrize(
    "songs",
    [
        # Plex is behind: the file was written after Plex read it.
        [Song("Tide", "Ebb", "Saltmarsh Choir", "Tide", plex=KEPT, read=False)],
        # Another song of the artist says what Plex says.
        [HYMNS[0], Song("Quay", "Reel", "Salt March Quartet", "Quay")],
        # Plex has the right artist already: a sync files the song there.
        [HYMNS[0], Song("Quay", "Reel", "Saltmarsh Choir", "Quay")],
        # Two names in the files.
        [HYMNS[0], Song("Quay", "Reel", "Quay Dogs", "Quay", plex=KEPT)],
        # Several artists are nobody's name.
        [Song("Tide", "Ebb", "Saltmarsh Choir", "Tide", plex={"album_artist": "Various Artists"})],
    ],
    ids=["written since", "part of the artist", "artist there", "two names", "various artists"],
)
def test_every_other_album_artist_is_an_ordinary_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, songs: list[Song]
) -> None:
    with opened_library(tmp_path, monkeypatch, songs) as library:
        assert _artists(library) == []
        assert any("album_artist" in fields for fields in library.changes().values())
        library.sync()
        assert library.changes() == {}


def test_songs_that_agree_under_an_artist_with_another_title_are_listed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    songs = [Song("Tide", "Ebb", "Saltmarsh Choir", "Tide")]
    with opened_library(tmp_path, monkeypatch, songs) as library:
        library.plex.artist_titles["Saltmarsh Choir"] = "Salt March Quartet"
        assert _artists(library) == [("Salt March Quartet", "Saltmarsh Choir", ["Ebb"])]


def test_what_is_left_out_is_not_sent_and_not_waited_for(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with opened_library(tmp_path, monkeypatch, (*HYMNS, LENS), agent_artists=CHOIR) as library:
        leave = {library.path(title): {"album_artist"} for title in ("Processional", "Ebb")}
        before = library.clock.now
        result = library.sync(leave_out=leave)

        assert library.clock.now - before < 5
        assert library.plex.requests["update_track_metadata"] == 1
        assert (result["attention_count"], result["failed_count"]) == (0, 0)
        assert library.changes() == {"Processional": {"album_artist"}, "Ebb": {"album_artist"}}


def test_a_name_that_plex_keeps_is_sent_twice_and_waited_for_twice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whoever sends it all the same (a job, an automatic update) doesn't wait five times."""

    with opened_library(tmp_path, monkeypatch, HYMNS, agent_artists=CHOIR) as library:
        before = library.clock.now
        looks: list[str] = []
        result = library.sync(
            progress=lambda _done, _total, message: looks.append(message),
        )
        waits = [line for line in looks if "Waiting for Plex to publish" in line]
        assert len(waits) == 8  # two series of four looks
        assert library.clock.now - before < 60
        assert library.plex.requests["update_track_metadata"] == 4
        assert result["attention_count"] == 2
