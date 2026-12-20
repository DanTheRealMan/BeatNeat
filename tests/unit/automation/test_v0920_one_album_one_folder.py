"""Songs that shared a folder without the new parts share one with them (0.9.2).

The album is what the older parts of the pattern file together, whatever the songs' artists are;
a folder the album has is recognised at any length; and a folder called "Incoming" is no genre.
Every title, artist and folder here is invented."""

from __future__ import annotations

import unicodedata
from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.naming_fixtures import YEAR_PATTERN, NamedLibrary, named_library

from beatneat.domain.analytics import release_year

PLAIN = "{album_artist}/{album}/{disc_track} - {title}.mp3"


@pytest.fixture
def library(tmp_path: Path) -> Iterator[NamedLibrary]:
    with named_library(tmp_path) as found:
        yield found


def use(library: NamedLibrary, pattern: str) -> None:
    library.service.update_settings({"naming_template": pattern})


def compilation(library: NamedLibrary, place: str = "Incoming/mix/{n:02d}.mp3") -> list[Path]:
    """Three songs of one album by three artists, without an album artist."""

    songs = (("Alma", "1969", "Folk"), ("Bert", "1973", "Rock"), ("Cora", "1981", "Pop"))
    return [
        library.song(
            place.format(n=number, artist=artist),
            title=f"Hit {number}",
            track=number,
            artist=artist,
            album_artist=None,
            album="Harbour Hits",
            year=year,
            genre=genre,
        )
        for number, (artist, year, genre) in enumerate(songs, 1)
    ]


COMPILATION_PATTERNS = (
    "{album}< ({year})>/{artist} - {title}.mp3",
    "<{genre}/>{album}/{artist} - {title}.mp3",
    "{first_letter}/{album}/{artist} - {title}.mp3",
    "{first_letter} - {album}/{artist} - {title}.mp3",
)


@pytest.mark.parametrize("pattern", COMPILATION_PATTERNS)
def test_an_album_without_an_album_artist_gets_one_folder(
    library: NamedLibrary, pattern: str
) -> None:
    use(library, pattern)
    library.rename(compilation(library))
    assert library.folders() == {"Harbour Hits": 3}


@pytest.mark.parametrize("pattern", COMPILATION_PATTERNS)
def test_applying_such_an_album_song_by_song_gives_one_folder(
    library: NamedLibrary, pattern: str
) -> None:
    use(library, pattern)
    for song in compilation(library):
        library.apply(song, library.approve(song, date=None))
    assert library.folders() == {"Harbour Hits": 3}


@pytest.mark.parametrize("pattern", COMPILATION_PATTERNS)
def test_such_an_album_that_has_a_folder_keeps_it(library: NamedLibrary, pattern: str) -> None:
    use(library, pattern)
    songs = compilation(library, "Harbour Hits/{artist} - Hit {n}.mp3")
    library.rename(songs)
    assert library.folders() == {"Harbour Hits": 3}
    library.rename(songs[:1])
    assert library.folders() == {"Harbour Hits": 3}


def test_an_album_artist_that_differs_on_one_song_splits_nothing(library: NamedLibrary) -> None:
    use(library, "{album}< ({year})>/{disc_track} - {title}.mp3")
    artists = (("The Alders", "1969"), ("The Alders & Guest", "1970"), ("The Alders", "1969"))
    songs = [
        library.song(
            f"Incoming/{number}.mp3",
            title=f"Song {number}",
            track=number,
            artist=artist,
            album_artist=artist,
            year=year,
        )
        for number, (artist, year) in enumerate(artists, 1)
    ]
    library.rename(songs)
    assert library.folders() == {"Coastlines": 3}


def test_an_album_folder_with_a_long_name_is_the_albums_folder(library: NamedLibrary) -> None:
    """0.9.1 gave a folder up to 240 characters; the new parts keep more room for the name."""

    use(library, PLAIN)
    artist, album = " ".join(["Alders"] * 8), " ".join(["Harbour"] * 14)
    songs = [
        library.song(
            f"Incoming/{number}.mp3",
            title=f"Song {number}",
            track=number,
            artist=artist,
            album_artist=artist,
            album=album,
            year="1969",
        )
        for number in (1, 2, 3)
    ]
    library.rename(songs)
    (before,) = library.folders()
    assert len(before) > 160
    use(library, YEAR_PATTERN)
    first, *_rest = sorted(library.root.rglob("*.mp3"))
    library.apply(first, library.approve(first, date="1969"))
    assert library.folders() == {before: 3}
    late = library.song(
        "Incoming/9.mp3", title="Late", track=9, artist=artist, album_artist=artist, album=album
    )
    library.apply(late, library.approve(late, date="1969"))
    assert library.folders() == {before: 4}


def test_a_long_folder_stays_for_a_pattern_that_only_changes_the_file_name(
    library: NamedLibrary,
) -> None:
    use(library, PLAIN)
    artist, album = " ".join(["Alders"] * 8), " ".join(["Harbour"] * 14)
    for number in (1, 2, 3):
        library.song(
            f"{artist}/{album}/{number:02d}.mp3",
            title=f"Song {number}",
            track=number,
            artist=artist,
            album_artist=artist,
            album=album,
        )
    use(library, "{album_artist}/{album}/<{track} - >{title}.mp3")
    first, *_rest = sorted(library.root.rglob("*.mp3"))
    library.apply(first, library.approve(first, date=None))
    assert library.folders() == {f"{artist}/{album}": 3}


def test_an_intake_folder_is_no_genre(library: NamedLibrary) -> None:
    use(library, "<{genre}/>{album_artist}/{album}/{disc_track} - {title}.mp3")
    for song in library.album("Incoming/The Alders/Coastlines", 3, genre="Folk", year="1969"):
        library.apply(song, library.approve(song, date="1969", genre="Folk"))
    assert library.folders() == {"Folk/The Alders/Coastlines": 3}
    library.rename(library.album("Incoming/The Alders/Northgate", 2, genre="Folk", album="North"))
    assert library.folders() == {"Folk/The Alders/Coastlines": 3, "Folk/The Alders/North": 2}
    late = library.song("Downloads/new.mp3", title="Late", track=9, genre="Folk")
    library.apply(late, library.approve(late, date="1969", genre="Folk"))
    assert library.folders()["Folk/The Alders/Coastlines"] == 4


def test_a_mark_in_brackets_is_no_genre(library: NamedLibrary) -> None:
    use(library, "{album_artist}/{album}< [{genre}]>/{disc_track} - {title}.mp3")
    for song in library.album("The Alders/Coastlines [FLAC]", 2, genre="Folk"):
        library.apply(song, library.approve(song, date="1969", genre="Folk"))
    assert library.folders() == {"The Alders/Coastlines [Folk]": 2}


def test_a_genre_folder_stays_when_the_genre_changes(library: NamedLibrary) -> None:
    """Rock is a genre BeatNeat knows; the songs' own odd genre counts as well."""

    use(library, "<{genre}/>{album_artist}/{album}/{disc_track} - {title}.mp3")
    for folder, genre in (("Rock", "Folk"), ("Pier Songs", "Pier Songs")):
        songs = library.album(f"{folder}/The Alders/{folder} Tide", 2, album=f"{folder} Tide",
                              genre=genre)  # fmt: skip
        library.apply(songs[0], library.approve(songs[0], date=None, genre="Folk"))
        assert library.folders()[f"{folder}/The Alders/{folder} Tide"] == 2


def test_the_wrong_letter_is_no_first_letter_folder(library: NamedLibrary) -> None:
    use(library, "{first_letter}/{album_artist}/{album}/{disc_track} - {title}.mp3")
    library.rename(library.album("B/The Alders/Coastlines", 2))
    assert library.folders() == {"A/The Alders/Coastlines": 2}


@pytest.mark.parametrize(
    ("genre", "artist", "album"),
    (
        ("Stra\N{LATIN SMALL LETTER SHARP S}enrap", "Kolja", "Nacht"),
        ("Rock", "Die Stra\N{LATIN SMALL LETTER SHARP S}e", "Tag"),
        ("Rock", "Kolja", "Ma\N{LATIN SMALL LETTER SHARP S}e"),
        ("Rock", "\N{LATIN CAPITAL LETTER I WITH DOT ABOVE}stanbul", "Gece"),
        (
            "Rock",
            "\N{LATIN SMALL LIGATURE FI}nale",
            "\N{LATIN SMALL LETTER N PRECEDED BY APOSTROPHE}",
        ),
    ),
)
def test_the_folder_on_disk_is_taken_letter_for_letter(
    library: NamedLibrary, genre: str, artist: str, album: str
) -> None:
    """Letters whose small form has another length: the folder is never spelled anew."""

    use(library, "<{genre}/>{album_artist}/{album}/{title}.mp3")
    songs = library.album("Incoming", 3, artist=artist, album_artist=artist, album=album,
                          genre=genre)  # fmt: skip
    library.rename(songs)
    assert library.folders() == {f"{genre}/{artist}/{album}": 3}
    first, *_rest = sorted(library.root.rglob("*.mp3"))
    library.apply(first, library.approve(first, date="1969", genre=genre))
    assert library.folders() == {f"{genre}/{artist}/{album}": 3}


def test_a_new_part_never_costs_an_album_its_own_name(library: NamedLibrary) -> None:
    """Two volumes with one long name have two folders in 0.9.1. The year has no room there."""

    artist, name = "The " + " ".join(["Alders"] * 6), " ".join(["Harbour"] * 15)

    def volumes(word: str) -> list[Path]:
        return [
            library.song(
                f"Incoming/{word}{volume}{number}.mp3",
                title=f"{word} {volume} {number}",
                track=number,
                artist=artist,
                album_artist=artist,
                album=f"{name} {word} {volume}",
                year="1969",
            )
            for volume in (1, 2)
            for number in (1, 2)
        ]

    use(library, PLAIN)
    library.rename(volumes("Volume"))
    before = {f"{artist}/{name} Volume {volume}": 2 for volume in (1, 2)}
    assert library.folders() == before
    use(library, YEAR_PATTERN)
    library.rename(sorted(library.root.rglob("*.mp3")))
    library.rename(volumes("Part"))
    assert library.folders() == before | {f"{artist}/{name} Part {part}": 2 for part in (1, 2)}


@pytest.mark.parametrize(
    "date", ("19690926", "1969-09-26T00:00:00", "c. 1969", "1969/1970", "(1969)", "0000", "69")
)
def test_the_name_has_the_year_the_library_shows(library: NamedLibrary, date: str) -> None:
    use(library, YEAR_PATTERN)
    song = library.song("Incoming/1.mp3", title="Low Tide", year=date)
    record = library.service.get_inventory(song)
    shown = release_year(record["year"], record["date"], 2099)
    library.rename([song])
    assert library.folders() == {f"The Alders/Coastlines{f' ({shown})' if shown else ''}": 1}


def test_a_song_joins_a_folder_a_mac_wrote(library: NamedLibrary) -> None:
    """Its accents are decomposed, the tags are composed: one album, in the folder on disk."""

    composed = (
        "\N{LATIN CAPITAL LETTER A WITH RING ABOVE}ngstr\N{LATIN SMALL LETTER O WITH DIAERESIS}m"
    )
    folder = f"The Alders/{unicodedata.normalize('NFD', composed)} (1969)"
    library.album(folder, 2, year="1969", album=composed)
    late = library.song("Incoming/z.mp3", title="Late", track=9, album=composed, year="1971")
    library.apply(late, library.approve(late, date="1971"))
    other = library.song("Incoming/y.mp3", title="Other", track=8, album=composed, year="1971")
    library.rename([other])
    assert library.folders() == {folder: 4}
