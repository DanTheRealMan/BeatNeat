"""0.9.9: how a run's songs are grouped so that each transaction can hold its playlist lines."""

from dataclasses import dataclass
from pathlib import Path
from random import Random
from typing import Any

import pytest

from beatneat.application import playlist_file_updates
from beatneat.application.mutation_plan import PathIdentity
from beatneat.application.playlist_file_updates import MAX_PLAYLIST_EDITS
from beatneat.application.plex_nfo_planning import NfoFileSnapshot
from beatneat.application.run_playlists import (
    _EVENT_ROOM,
    _MANIFEST_ROOM,
    RunPlaylist,
    RunPlaylists,
)
from beatneat.audio.id3_writer import ManagedID3Values
from beatneat.domain.playlist_files import PlaylistEntryChange, playlist_path_key

ROOT = Path.cwd().anchor / Path("Music")


@dataclass(frozen=True)
class Song:
    path: Path
    target_path: Path
    values: ManagedID3Values
    library_root: Path = ROOT
    size_bytes: int = 5_000_000
    modified_time_ns: int = 1_700_000_000_000_000_000


def _songs(count: int) -> list[Song]:
    return [
        Song(
            ROOT / "Band" / f"North-South - Song {number:03}.mp3",
            ROOT / "Band" / f"North_South - Song {number:03}.mp3",
            ManagedID3Values(
                title=f"Song {number:03}",
                artist="North/South",
                album_artist="North/South",
                album="Tides",
                track_number=number + 1,
                track_total=None,
                disc_number=None,
                disc_total=None,
                date="1999",
                genre="Rock",
            ),
        )
        for number in range(count)
    ]


def _run(songs: list[Song], lists: list[list[int]]) -> RunPlaylists:
    playlists = [
        RunPlaylist(
            ROOT,
            NfoFileSnapshot(
                PathIdentity(ROOT / "Lists" / f"Mix {index:03}.m3u8", 4_000, 10**18, "a" * 64),
                1,
                2,
            ),
            tuple(
                (
                    playlist_path_key(songs[song].path),
                    PlaylistEntryChange(
                        line,
                        f"../Band/{songs[song].path.name}",
                        f"../Band/{songs[song].target_path.name}",
                    ),
                )
                for line, song in enumerate(named, 2)
            ),
        )
        for index, named in enumerate(lists)
    ]
    no_library: Any = None
    return RunPlaylists(no_library, playlists, songs, ROOT.with_name("Backups"))


def test_songs_in_many_playlists_stay_together() -> None:
    songs = _songs(128)
    run = _run(songs, [list(range(index % 16, 128, 16)) for index in range(100)])
    assert [len(chunk) for chunk in run.split(songs, 64)] == [64, 64]
    assert run.too_large() == {}
    # Every playlist is in both transactions, so both record that they share it.
    assert len(run._shared) == 100


def test_a_song_in_more_playlists_than_one_file_can_hold_is_named() -> None:
    songs = _songs(3)
    run = _run(songs, [[0, 1] if index < 4 else [1] for index in range(MAX_PLAYLIST_EDITS + 1)])
    crowded = playlist_path_key(songs[1].path)
    assert run.too_large() == {crowded: MAX_PLAYLIST_EDITS + 1}
    kept = run.without({crowded})
    assert len(kept.playlists) == 4 and kept.too_large() == {}


@pytest.mark.parametrize("seed", range(5))
def test_leaving_songs_out_never_makes_a_transaction_too_large(seed: int) -> None:
    """A run may leave any of the songs of a transaction out while it writes."""

    random = Random(seed)
    songs = _songs(80)
    run = _run(songs, [random.sample(range(80), random.randint(1, 60)) for _ in range(25)])
    chunks = run.split(songs, 64)
    assert [song for chunk in chunks for song in chunk] == songs and len(chunks) > 1
    for chunk in chunks:
        for _ in range(4):
            left = [song for song in chunk if random.random() < 0.6]
            for index, song in enumerate(left):
                if playlist_path_key(song.path) in run._by_song:
                    used = run._journal(run._group(left[:index]), song)
                    assert used.manifest <= _MANIFEST_ROOM
                    assert used.manifest + used.event <= _EVENT_ROOM


@pytest.mark.parametrize("total", [None, 200, 90, 1])
def test_reading_playlists_ahead_gives_what_reading_them_in_turn_gives(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, total: int | None
) -> None:
    """The same edits, problems and limits, with several playlists read at once."""

    monkeypatch.setattr(playlist_file_updates, "MAX_PLAYLIST_BYTES", 80)
    if total is not None:
        monkeypatch.setattr(playlist_file_updates, "_MAX_TOTAL_BYTES", total)
    song = tmp_path / "Band" / "Old.mp3"
    changes: dict[Path, Path | None] = {song: song.with_name("New.mp3")}
    paths = []
    for number in range(40):
        playlist = tmp_path / f"Mix {number:02}.m3u8"
        if number % 11 != 3:  # some were removed meanwhile
            text = "Band/Old.mp3\n" if number % 3 else "Else/Other.mp3\n"
            filler = "x" * (90 if number % 7 == 5 else number % 13)  # some are too large
            playlist.write_bytes(f"#{filler}\n{text}".encode() + b"\xff" * (number % 9 == 8))
        paths.append((tmp_path, playlist, None))
    results = []
    for ahead in (False, True):
        problems: list[playlist_file_updates.PlaylistProblem] = []
        edits = playlist_file_updates._planned_from(paths, changes, problems, read_ahead=ahead)
        results.append((edits, [(item.path, item.reason) for item in problems]))
    assert results[0] == results[1]
    assert results[0][1] and (total == 1 or results[0][0])
