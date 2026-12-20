"""One album, one folder: how the shared values of an album are settled (0.9.2)."""

from __future__ import annotations

import itertools
from collections import Counter
from dataclasses import replace

import pytest

from beatneat.domain.album_name_rule import (
    AlbumSong,
    agreed,
    majority,
    parts_for_song,
    parts_for_whole_album,
    settled_parts,
    songs_by_year,
)
from beatneat.domain.naming_parts import AlbumParts

PLAIN = AlbumParts()
Y69 = AlbumParts(year="1969")
Y87 = AlbumParts(year="1987")


def test_one_value_is_agreed_and_silence_is_no_disagreement() -> None:
    assert agreed([("1969", False), (None, False), ("1969", False)]) == "1969"
    assert agreed([("1969", False), ("1970", False)]) is None
    assert agreed([(None, False)]) is None
    assert agreed([("Folk", False), ("folk", False)]) == "Folk"


def test_researched_values_outweigh_tags_and_must_agree_themselves() -> None:
    assert agreed([("1969", True), ("1987", False), ("1999", False)]) == "1969"
    assert agreed([("1969", True), ("1970", True), ("1969", False)]) is None


@pytest.mark.parametrize(
    ("years", "expected"),
    (
        ({}, None),
        ({"1973": 1}, "1973"),
        ({"1973": 2}, "1973"),
        ({"1973": 1, "2003": 1}, None),
        ({"1973": 2, "2003": 1}, None),
        ({"1973": 3, "2003": 1}, "1973"),
        ({"1973": 11, "2003": 1}, "1973"),
        ({"1973": 6, "1974": 2, "1975": 1}, None),
    ),
)
def test_three_quarters_of_the_dated_songs_give_the_year(
    years: dict[str, int], expected: str | None
) -> None:
    assert majority(years) == expected


def test_the_preview_is_told_how_many_songs_say_the_year() -> None:
    songs = [AlbumSong(year="1973")] * 11 + [AlbumSong(year="2003"), AlbumSong()]
    found = settled_parts(songs)
    assert (found.year, found.year_said) == ("1973", (11, 12))
    assert settled_parts(songs[:11]).year_said is None
    # Nothing to say about a year BeatNeat looked up.
    looked_up = settled_parts([*songs, AlbumSong(year="1973", year_researched=True)])
    assert (looked_up.year, looked_up.year_said) == ("1973", None)


def test_each_album_of_a_shared_folder_speaks_for_itself() -> None:
    alma = [AlbumSong(album_artist="alma", album="hits", year="1981", year_researched=True)] * 2
    bert = [AlbumSong(album_artist="bert", album="hits", year="1996")] * 9
    assert settled_parts([*alma, *bert]).year is None
    assert settled_parts([*alma, *(replace(song, year="1981") for song in bert)]).year == "1981"
    # One without any year does not object; one whose songs differ does.
    assert settled_parts([*alma, AlbumSong(album_artist="bert", album="hits")]).year == "1981"
    unsure = [replace(bert[0], year=year) for year in ("1981", "1996")]
    assert settled_parts([*alma, *unsure]).year is None


def test_a_song_stays_in_its_albums_folder_whatever_its_year_says_now() -> None:
    song = AlbumSong(folder=PLAIN, year="1969", year_researched=True)
    others = [AlbumSong(folder=Y69, year="1969")] * 5
    assert parts_for_song(song, others) == PLAIN
    moved = AlbumSong(folder=Y87, year="1969", year_researched=True)
    assert parts_for_song(moved, others) == Y87


def test_a_new_song_joins_the_album_also_when_years_disagree() -> None:
    song = AlbumSong(year="1987", year_researched=True)
    assert parts_for_song(song, [AlbumSong(folder=Y69, year="1969")]) == Y69
    assert parts_for_song(song, [AlbumSong(folder=PLAIN)]) == PLAIN


def test_among_several_folders_the_songs_own_year_then_most_songs_decide() -> None:
    others = [AlbumSong(folder=Y69)] * 3 + [AlbumSong(folder=Y87)]
    assert parts_for_song(AlbumSong(year="1987"), others) == Y87
    assert parts_for_song(AlbumSong(year="2001"), others) == Y69
    for order in itertools.permutations([AlbumSong(folder=Y69), AlbumSong(folder=PLAIN)]):
        assert parts_for_song(AlbumSong(), order) == PLAIN


def test_a_new_song_goes_to_the_disc_folder_of_its_disc() -> None:
    one = AlbumSong(folder=AlbumParts(year="1969", disc_folder="CD1"), disc_number=1)
    two = AlbumSong(folder=AlbumParts(year="1969", disc_folder="CD2"), disc_number=2)
    assert parts_for_song(AlbumSong(disc_number=2), [one, one, two]).disc_folder == "CD2"
    assert parts_for_song(AlbumSong(disc_number=3), [one, one, two]) == Y69
    assert parts_for_song(AlbumSong(), [one, two]) == Y69


def test_what_the_plan_decided_holds_until_the_album_has_a_folder() -> None:
    song = AlbumSong(year="1987", year_researched=True)
    assert parts_for_song(song, [], remembered=Y69) == Y69
    assert parts_for_song(song, [AlbumSong(folder=PLAIN)], remembered=Y69) == PLAIN


@pytest.mark.parametrize(
    ("years", "expected"),
    (
        (("1969", "1969", "1969"), "1969"),
        (("1969", None, "1969"), "1969"),
        (("1969", "1973", "1981"), None),
        ((None, None, None), None),
    ),
)
def test_every_order_of_writing_gives_one_folder(
    years: tuple[str | None, ...], expected: str | None
) -> None:
    """Songs are written one after another; each sees what the earlier ones did."""

    for order in itertools.permutations(range(len(years))):
        songs = [AlbumSong(year=year) for year in years]
        for index in order:
            others = [song for other, song in enumerate(songs) if other != index]
            parts = parts_for_song(songs[index], others)
            songs[index] = AlbumSong(folder=parts, year=years[index])
            placed = {song.folder for song in songs if song.folder is not None}
            assert placed == {AlbumParts(year=expected)}


def test_any_part_of_an_album_may_be_written_and_the_rest_later_or_never() -> None:
    """Years proven song by song, in every order and with every stop in between."""

    proven = ("1969", "1969", "1970", "1969")
    for order in itertools.permutations(range(4)):
        songs = [AlbumSong(year="1999") for _ in proven]
        for index in order:
            others = [song for other, song in enumerate(songs) if other != index]
            mine = AlbumSong(year=proven[index], year_researched=True)
            parts = parts_for_song(mine, others)
            songs[index] = AlbumSong(parts, proven[index], year_researched=True)
            assert len({song.folder for song in songs if song.folder is not None}) == 1


def test_a_rename_of_the_whole_album_gives_it_its_year() -> None:
    plain = AlbumSong(folder=PLAIN, year="1969")
    assert parts_for_whole_album([plain, plain, AlbumSong(year="1969")]) == Y69
    wrong = AlbumSong(folder=Y87, year="1969")
    assert parts_for_whole_album([wrong, wrong]) == Y69


def test_a_rename_never_takes_a_year_away() -> None:
    songs = [AlbumSong(folder=Y69, year="1969"), AlbumSong(folder=Y69, year="1999")]
    assert parts_for_whole_album(songs) == Y69
    assert parts_for_whole_album([AlbumSong(folder=Y69)]) == Y69


IN_NONE = replace(PLAIN, folder=("The Alders", "Pier"))
IN_69 = replace(Y69, folder=("The Alders", "Pier (1969)"))
IN_87 = replace(Y87, folder=("The Alders", "Pier (1987)"))


@pytest.mark.parametrize(
    ("songs", "years"),
    (
        # Each folder's songs agree on a year of their own: two albums with one name.
        (((IN_NONE, "2003", 2), (IN_69, "1969", 2)), {"2003": 2, "1969": 2}),
        (((IN_NONE, "2003", 5), (IN_69, "1969", 2)), {"2003": 5, "1969": 2}),
        (((IN_69, "1969", 1), (IN_87, "1987", 1)), {"1969": 1, "1987": 1}),
        # A song without a folder goes to its year, else to the one with the most songs.
        (((IN_69, "1969", 1), (IN_87, "1987", 1), (None, "1969", 1)), {"1969": 2, "1987": 1}),
        (((IN_69, "1969", 3), (IN_87, "1987", 1), (None, "2001", 1)), {"1969": 4, "1987": 1}),
        # It would cost that folder its year: they get a folder of their own.
        (
            ((IN_69, "1969", 2), (IN_87, "1987", 1), (None, "2001", 1), (None, None, 1)),
            {"1969": 3, "1987": 1, "2001": 1},
        ),
        # A third folder whose songs agree on no year keeps them.
        (
            ((IN_69, "1969", 4), (IN_87, "1987", 4), (IN_NONE, None, 1)),
            {"1969": 4, "1987": 4, None: 1},
        ),
        # Windows takes "Pier (1969)" and "PIER (1969)" for one folder.
        (
            (
                (IN_69, "1969", 3),
                (replace(Y69, folder=("The Alders", "PIER (1969)")), "2001", 1),
                (IN_87, "1987", 1),
            ),
            {"1969": 4, "1987": 1},
        ),
        # One folder: the same year, a folder without a dated song, or one whose songs disagree.
        (((IN_NONE, "1969", 2), (IN_69, "1969", 2)), {}),
        (((IN_NONE, None, 2), (IN_69, "1969", 2)), {}),
        (((IN_NONE, "2003", 1), (IN_NONE, "1987", 1), (IN_69, "1969", 2)), {}),
        (((IN_69, "1969", 4),), {}),
    ),
)
def test_folders_stay_apart_only_when_two_have_a_year_of_their_own(
    songs: tuple[tuple[AlbumParts | None, str | None, int], ...], years: dict[str | None, int]
) -> None:
    said = Counter({AlbumSong(folder=folder, year=year): count for folder, year, count in songs})
    assert {year: found.total() for year, found in songs_by_year(said).items()} == years


def test_a_song_joins_the_folder_of_its_own_artist_before_the_year_of_another_one() -> None:
    """With ``{artist}/<{year}/>{title}`` one album is in the folders of two song artists."""

    song = AlbumSong(year="1969", place="bert")
    guest, alma = AlbumSong(folder=PLAIN, place="bert"), AlbumSong(folder=Y69, place="alma")
    assert parts_for_song(song, [guest, alma, alma]).year is None
    assert parts_for_song(song, [alma, alma]).year == "1969"


def test_a_whole_album_in_one_folder_keeps_a_value_only_one_folder_names() -> None:
    split = [AlbumSong(folder=PLAIN, year="1969"), AlbumSong(folder=Y69, year="1969")]
    assert parts_for_whole_album(split) == Y69
    unsure = [AlbumSong(folder=Y69, year="1969"), AlbumSong(folder=Y69, year="2003")]
    assert parts_for_whole_album(unsure) == Y69
    two_years = [AlbumSong(folder=Y69), AlbumSong(folder=Y87)]
    assert parts_for_whole_album(two_years) == PLAIN
    # Two artists' albums in one folder, whose years differ.
    alma = AlbumSong(folder=Y69, year="1969", album_artist="alma", album="best of")
    fay = replace(alma, album_artist="fay", year="2001")
    assert parts_for_whole_album([alma, alma, fay]) == PLAIN
    assert parts_for_whole_album([alma, alma, replace(fay, year=None)]) == Y69


def test_the_genre_follows_the_same_rule() -> None:
    songs = [AlbumSong(genre="Folk"), AlbumSong(genre="Rock")]
    assert settled_parts(songs) == PLAIN
    assert settled_parts(songs[:1]) == AlbumParts(genre="Folk")


def test_the_first_letter_is_the_one_all_album_artists_share() -> None:
    alders = AlbumSong(album_artist="the alders", first_letter="A")
    alma = AlbumSong(album_artist="alma", first_letter="A")
    assert settled_parts([alders, alders]) == AlbumParts(first_letter="A")
    assert settled_parts([alders, alma]) == AlbumParts(first_letter="A")
    bert = AlbumSong(album_artist="bert", first_letter="B")
    assert settled_parts([alders, alma, bert]) == PLAIN


def test_a_song_new_to_the_album_joins_it_before_it_claims_its_own_folder() -> None:
    song = AlbumSong(folder=Y87, year="1987")
    others = [AlbumSong(folder=Y69)]
    assert parts_for_song(song, others, joins=True) == Y69
    assert parts_for_song(song, [], joins=True, remembered=Y69) == Y69
    assert parts_for_song(song, [], joins=True) == Y87
    assert parts_for_song(song, others) == Y87


def test_a_song_gets_the_very_folder_the_others_are_in() -> None:
    full = AlbumParts(year="1969", folder=("The Alders", "Coastlines and the Long Pier (1969)"))
    cut = AlbumParts(year="1969", folder=("The Alders", "Coastlines and (1969)"))
    others = [AlbumSong(folder=cut), AlbumSong(folder=cut), AlbumSong(folder=full)]
    assert parts_for_song(AlbumSong(), others) == full
    # Another song artist has another artist folder; only the year is the album's.
    elsewhere = [replace(song, place="alma") for song in others]
    assert parts_for_song(AlbumSong(place="bert"), elsewhere) == Y69
