"""The album rules against what real servers made of 195 albums. No server is started here."""

import json
from dataclasses import replace
from itertools import combinations
from pathlib import Path
from typing import Any

import pytest

from beatneat.domain.player_albums import (
    FACTS,
    PLAYERS,
    PLEX_LOCAL,
    AlbumSong,
    alike,
    differences,
    splits,
    why_apart,
)

_TABLE = json.loads(
    (Path(__file__).parents[2] / "fixtures" / "player_albums.json").read_text("utf-8")
)
_ALBUMS = {album["name"]: album for album in _TABLE["albums"]}


def _songs(name: str) -> list[AlbumSong]:
    found: list[dict[str, Any]] = _ALBUMS[name]["songs"]
    return [
        AlbumSong(
            key=key,
            **{
                field: tuple(value) if isinstance(value, list) else value
                for field, value in song.items()
            },
            title=f"Song {key}",
        )
        for key, song in enumerate(found)
    ]


@pytest.mark.parametrize("player", PLAYERS)
def test_every_album_is_shown_as_the_real_server_showed_it(player: str) -> None:
    assert len(_ALBUMS) == len(_TABLE["albums"]) == 195
    wrong = {
        name: (album["shown"][player], "".join(map(str, PLAYERS[player](_songs(name)))))
        for name, album in _ALBUMS.items()
        if album["shown"][player] != "".join(map(str, PLAYERS[player](_songs(name))))
    }
    assert wrong == {}


def test_reasons_and_cures_follow_from_the_table() -> None:
    """Without its reasons a split is gone, and each cure makes one album of the songs."""

    seen: set[str] = set()
    for name in _ALBUMS:
        songs = _songs(name)
        split_by = {player for split in splits(songs) for player in split.players}
        assert split_by == {
            player for player, shown in _ALBUMS[name]["shown"].items() if len(set(shown)) > 1
        }
        for split in splits(songs):
            for player in split.players:
                rule = PLAYERS[player]
                assert len(set(rule(songs))) == split.albums
                for apart in split.apart:
                    assert apart.reasons and set(apart.reasons) <= set(differences(songs))
                    seen.update(apart.reasons)
                    without = rule(alike(songs, apart.reasons))
                    assert {without[key] for key in apart.songs} & {
                        without[key] for key in split.main
                    }
                    assert apart.cures
                    for cure in apart.cures:
                        shown = rule(alike(songs, cure))
                        assert len({shown[key] for key in (*apart.songs, *split.main)}) == 1
    assert seen == set(FACTS)


@pytest.mark.parametrize(
    "name",
    [
        "year: another one",
        "release date: another one",
        "format: FLAC",
        "artist ID: in half",
        "release type: in half",
        "title sort name: in half",
        "owner sort name: in half",
        "owner: missing",
        "singer: other singers",
        "disc: 2",
        "folders CD 1 and CD 2",
    ],
)
def test_differences_that_split_nowhere_are_no_finding(name: str) -> None:
    assert splits(_songs(name)) == ()


def test_the_reasons_of_a_combination_are_all_named() -> None:
    found = {
        player: split.apart[0]
        for split in splits(_songs("2 folders, owner: another one"))
        for player in split.players
    }
    assert found["Plex"].reasons == ("folder", "album_artist")
    assert found["Plex"].cures == (("folder",), ("album_artist",))
    assert found["Jellyfin"].reasons == ("folder",)
    for player in (PLEX_LOCAL, "Navidrome", "Kodi"):
        assert found[player].reasons == ("album_artist",)


def test_an_album_artist_is_the_cure_for_other_singers() -> None:
    songs = _songs("2 folders, no owners, two singers")
    assert not any(song.owners for song in songs)
    for split in splits(songs):
        for apart in split.apart:
            if "artist" in apart.reasons:
                assert ("album_artist",) in apart.cures
            assert not any("artist" in cure for cure in apart.cures)


def test_a_third_songs_release_id_is_not_a_reason_between_two_untagged_songs() -> None:
    songs = [
        AlbumSong(1, "One", "Park", ("Rain",), number=1),
        AlbumSong(2, "One", "Park", ("Leaf",), number=2),
        AlbumSong(3, "One", "Park", ("Rain",), number=3, release_id="release"),
    ]
    for player in ("Navidrome", "Kodi"):
        found = next(split for split in splits(songs) if player in split.players)
        assert found.main == (1,)
        apart = next(part for part in found.apart if 2 in part.songs)
        assert apart.reasons == ("album_artist",)
        assert ("release_id",) not in apart.cures


_MAIN = [
    AlbumSong(n, "/m/Park", "Park", ("Loom",), ("Loom",), n, title=f"Song {n}") for n in (1, 2, 3)
]


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ({}, "copies"),
        ({"title": "New"}, ""),
        ({"disc": 2}, ""),
        ({"album": "Park (Deluxe Edition)"}, "edition"),
        ({"album": "Park (Disc 2)"}, "disc"),
        ({"owners": ("Quiet Hills",), "singers": ("Quiet Hills",)}, "other"),
        ({"owners": ("Loom & Friends",), "title": "New"}, ""),
        ({"owners": ("Various Artists",), "singers": ("Ann",), "title": "New"}, ""),
    ],
)
def test_what_may_stay_apart(change: dict[str, Any], why: str) -> None:
    songs = [replace(song, folder="/m/Park 2", **change) for song in _MAIN]
    assert why_apart(songs, _MAIN) == why


def test_equivalent_accent_spellings_are_not_evidence_of_an_unrelated_artist() -> None:
    one = AlbumSong(1, "One", "Park", ("RÊVE",), number=1)
    two = AlbumSong(2, "Two", "Park", ("Re\u0302ve",), number=2)
    assert why_apart([one], [two]) == ""


def test_two_releases_in_two_folders_are_editions_and_in_one_folder_a_mix() -> None:
    one, two = "0" * 8 + "-0000-4000-8000-000000000001", "0" * 8 + "-0000-4000-8000-000000000002"
    main = [replace(song, release_id=one) for song in _MAIN]
    other = [replace(song, release_id=two, title="New", number=song.key + 3) for song in _MAIN]
    assert why_apart(other, main) == ""
    assert why_apart([replace(song, folder="/m/Park 2") for song in other], main) == "edition"


def test_a_large_album_with_every_difference_is_answered_quickly() -> None:
    """256 songs, the limit of the page, that differ in everything."""

    from time import perf_counter

    songs = [
        AlbumSong(
            n,
            f"/m/{n % 5}",
            "Park" if n % 7 else "Park ",
            (f"Loom {n % 3}",) if n % 11 else (),
            (f"Guest {n % 4}",),
            n % 60 + 1,
            None,
            "" if n % 13 else "00000000-0000-4000-8000-000000000001",
            "Live" if n % 17 == 0 else "",
            n % 19 == 0,
            f"Song {n}",
            f"{n:03d}.mp3",
        )
        for n in range(256)
    ]
    assert len(differences(songs)) == len(FACTS)
    started = perf_counter()
    assert splits(songs)
    assert perf_counter() - started < 20
    assert len(list(combinations(FACTS, 2))) == 28
