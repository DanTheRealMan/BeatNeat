"""One cover for each album in Plex (0.9.10).

The hand test of Sync to Plex: two songs of "Second Pot" carry the same cover, "Saucer Waltz"
carries another. Every sync offered to replace the album's cover in Plex with the other one,
round after round. The album's cover is chosen by one rule now, also when only a part of the album
is compared, and after a sync a second comparison finds nothing.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.automation.plex_library import Library, Song, opened_library, picture

from beatneat.application.plex_album_covers import album_cover
from beatneat.application.plex_poster_state import fingerprint_image


def _seen(name: str) -> str:
    found = fingerprint_image(picture(name))
    return "" if found is None else found[0]


KETTLE, SAUCER, OLD = (_seen(name) for name in ("kettle", "saucer", "old"))


def test_the_pictures_of_these_tests_are_told_apart() -> None:
    assert len({KETTLE, SAUCER, OLD}) == 3


def test_most_files_decide() -> None:
    found = album_cover([("a", KETTLE), ("b", SAUCER), ("c", KETTLE)], poster=SAUCER)
    assert (found.files, found.covers, found.chosen_by) == ({"a", "c"}, 2, "most_files")


def test_the_albums_own_cover_file_goes_first() -> None:
    files = [("a", KETTLE), ("b", SAUCER), ("c", KETTLE)]
    found = album_cover(files, cover_files=[SAUCER], poster=KETTLE)
    assert (found.files, found.chosen_by) == ({"b"}, "cover_file")


def test_a_cover_file_that_plex_shows_stays_though_no_song_carries_it() -> None:
    found = album_cover([("a", KETTLE), ("b", SAUCER)], cover_files=[OLD], poster=OLD)
    assert (found.files, found.chosen_by) == (frozenset(), "cover_file")


@pytest.mark.parametrize(
    ("poster", "files", "chosen_by"),
    [(SAUCER, {"b"}, "plex"), (OLD, {"a"}, "first_file"), (None, {"a"}, "first_file")],
)
def test_a_tie_keeps_what_plex_shows(poster: str | None, files: set[str], chosen_by: str) -> None:
    found = album_cover([("b", SAUCER), ("a", KETTLE)], poster=poster)
    assert (found.files, found.chosen_by) == (files, chosen_by)


POT = (
    Song("Second Pot", "First Boil", cover="kettle"),
    Song("Second Pot", "Saucer Waltz", cover="saucer"),
    Song("Second Pot", "Tea at Nine", cover="kettle"),
)


def _nothing_left(library: Library) -> None:
    """After a sync another comparison finds nothing, and another sync sends no cover."""

    assert library.changes() == {}
    sent = len(library.plex.uploads)
    library.sync()
    assert len(library.plex.uploads) == sent


@pytest.mark.parametrize("poster", ["saucer", "old", ""])
def test_a_sync_ends_the_exchange_of_two_covers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, poster: str
) -> None:
    posters = {"Second Pot": poster} if poster else {}
    with opened_library(tmp_path, monkeypatch, POT, posters=posters) as library:
        assert library.changes() == {"First Boil": {"artwork"}, "Tea at Nine": {"artwork"}}
        library.sync()
        assert set(library.plex.posters.values()) == {picture("kettle")}
        _nothing_left(library)


def test_the_other_cover_is_named_and_is_no_difference(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    posters = {"Second Pot": "kettle"}
    with opened_library(tmp_path, monkeypatch, POT, posters=posters) as library:
        songs = library.compare()
        assert {title for title, item in songs.items() if "album_cover" in item} == {"Saucer Waltz"}
        waltz = songs["Saucer Waltz"]
        assert (waltz["status"], waltz["differences"]) == ("synchronized", {})
        assert waltz["artwork_content_status"] == "other_album_cover"
        assert waltz["album_cover"] == {
            "album": "Second Pot",
            "album_artist": "Copper Kettle Club",
            "folder": str(library.root / "Second Pot"),
            "covers": 2,
            "files": 3,
            "files_with_the_cover": 2,
            "chosen_by": "most_files",
        }


def test_a_part_of_an_album_gives_the_same_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    posters = {"Second Pot": "kettle"}
    with opened_library(tmp_path, monkeypatch, POT, posters=posters) as library:
        assert library.changes("Saucer Waltz") == {}
        library.sync("Saucer Waltz")
        assert library.plex.uploads == []


def test_the_cover_file_of_the_folder_decides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with opened_library(
        tmp_path,
        monkeypatch,
        POT,
        posters={"Second Pot": "kettle"},
        cover_files={"Second Pot": "saucer"},
    ) as library:
        assert library.changes() == {"Saucer Waltz": {"artwork"}}
        library.sync()
        assert set(library.plex.posters.values()) == {picture("saucer")}
        _nothing_left(library)


def test_the_song_that_moves_to_the_album_takes_its_cover_or_leaves_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Plex has one song in another album. Its own cover never replaces the one it joins."""

    songs = (*POT[:1], Song("Second Pot", "Saucer Waltz", cover="saucer", plex={"album": "Pot 2"}))
    songs += POT[2:]
    with opened_library(
        tmp_path, monkeypatch, songs, posters={"Second Pot": "kettle", "Pot 2": "old"}
    ) as library:
        library.sync()
        assert library.plex.uploads == []
        assert library.compare()["Saucer Waltz"]["differences"] == {}
        _nothing_left(library)


def test_an_album_with_one_cover_is_as_before(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    songs = [Song("Beam", title, album="Beam", cover="beam") for title in ("Lens", "Keeper")]
    with opened_library(tmp_path, monkeypatch, songs, posters={"Beam": "old"}) as library:
        assert library.changes() == {"Lens": {"artwork"}, "Keeper": {"artwork"}}
        library.sync()
        assert len(library.plex.uploads) == 1
        _nothing_left(library)
