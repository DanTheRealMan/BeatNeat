"""Another naming pattern, albums whose folder names look alike, and the majority's year (0.9.2).

Every title, artist and folder here is invented."""

from __future__ import annotations

import unicodedata
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.naming_fixtures import YEAR_PATTERN, NamedLibrary, named_library

from beatneat.db.review_repository import IdentificationReviewRepository

NAME = "{disc_track} - {title}.mp3"
NO_YEAR = "{album_artist}/{album}/" + NAME
YEAR_FIRST = "{album_artist}/<{year} - >{album}/" + NAME
LETTER = "{first_letter}/{album_artist}/{album}/" + NAME


@pytest.fixture
def library(tmp_path: Path) -> Iterator[NamedLibrary]:
    with named_library(tmp_path) as found:
        yield found


def _pattern(library: NamedLibrary, template: str) -> None:
    library.service.update_settings({"naming_template": template})


def _songs(library: NamedLibrary) -> list[Path]:
    return sorted(library.root.rglob("*.mp3"))


@pytest.mark.parametrize(
    ("before", "folder", "after", "applied", "renamed"),
    (
        # The folder the pattern gives without its new parts is the album's: the song stays.
        (
            NO_YEAR,
            "The Alders/Coastlines",
            YEAR_PATTERN,
            "The Alders/Coastlines",
            "The Alders/Coastlines (1969)",
        ),
        (
            NO_YEAR,
            "The Alders/Coastlines",
            LETTER,
            "The Alders/Coastlines",
            "A/The Alders/Coastlines",
        ),
        # A folder the new pattern doesn't give: the next Apply files by the new pattern.
        (
            YEAR_PATTERN,
            "The Alders/Coastlines (1969)",
            YEAR_FIRST,
            *["The Alders/1969 - Coastlines"] * 2,
        ),
        (YEAR_PATTERN, "The Alders/Coastlines (1969)", NO_YEAR, *["The Alders/Coastlines"] * 2),
        (LETTER, "A/The Alders/Coastlines", YEAR_PATTERN, *["The Alders/Coastlines (1969)"] * 2),
    ),
)
def test_after_another_pattern_a_rename_brings_the_whole_album_over(
    library: NamedLibrary, before: str, folder: str, after: str, applied: str, renamed: str
) -> None:
    _pattern(library, before)
    library.rename(library.album("Incoming/rip", 3, year="1969"))
    _pattern(library, after)
    assert library.folders() == {folder: 3}  # the setting alone moves nothing

    first, *_others = _songs(library)
    library.apply(first, library.approve(first, date="1969"))
    assert library.folders() == ({folder: 3} if applied == folder else {folder: 2, applied: 1})

    done = library.rename(_songs(library))
    assert done["kept_album_folders"] == []
    assert library.folders() == {renamed: 3}
    assert library.rename(_songs(library))["changes"] == []


@pytest.mark.parametrize(
    "folder",
    (
        "The Alders/Coastlines 1969",
        "The Alders/1969 - Coastlines",
        "The Alders/Coastlines [1969]",
        "The Alders/Coastlines (Live)",
        "The Alders/The Alders - Coastlines (1969)",
        "The Alders - Coastlines (1969)",
        "Folk/The Alders/Coastlines (1969)",
        "Coastlines (1969)",
        "Incoming/Coastlines",
    ),
)
def test_only_the_very_folder_of_the_pattern_is_the_albums(
    library: NamedLibrary, folder: str
) -> None:
    songs = library.album(folder, 2, year="1969", genre="Folk")
    for path in songs:
        library.apply(path, library.approve(path, date="1969"))
    assert library.folders() == {"The Alders/Coastlines (1969)": 2}


def test_an_album_larger_than_one_rename_keeps_its_folder_and_says_why(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import album_name_parts

    monkeypatch.setattr(album_name_parts, "RENAME_LIMIT", 3)
    songs = library.album("The Alders/Coastlines", 4, year="1969")
    preview = library.service.preview_filename_rename(songs[:3])
    assert [album["message"] for album in preview["kept_album_folders"]] == [
        '"Coastlines" has 4 songs. BeatNeat renames up to 3 at a time, so its folder keeps its '
        "name."
    ]


# ---- apart stays apart ---------------------------------------------------------------------------


def test_a_year_never_gives_an_album_the_folder_of_another(library: NamedLibrary) -> None:
    """ "Coastlines" of 1969 beside an album titled "Coastlines (1969)"."""

    def song(album: str, year: str, number: int) -> Path:
        return library.song(
            f"Incoming/{number}.mp3", title=f"Song {number}", track=number, album=album, year=year
        )

    songs = [
        *(song("Coastlines", "1969", number) for number in (1, 2)),
        *(song("Coastlines (1969)", "1994", number) for number in (3, 4)),
    ]
    for path in songs:
        library.apply(path, library.approve(path, date=None))
    assert library.folders() == {
        "The Alders/Coastlines": 2,
        "The Alders/Coastlines (1969) (1994)": 2,
    } or library.folders() == {
        "The Alders/Coastlines (1969)": 2,
        "The Alders/Coastlines (1969) (1994)": 2,
    }


def test_the_year_is_left_out_when_the_name_belongs_to_another_album(
    library: NamedLibrary,
) -> None:
    other = library.album("The Alders/Coastlines (1969)", 2, album="Coastlines (1969)")
    mine = library.album("Incoming/rip", 2, year="1969")
    for path in mine:
        library.apply(path, library.approve(path, date="1969"))
    assert library.folders() == {"The Alders/Coastlines (1969)": 2, "The Alders/Coastlines": 2}
    # A Rename of both at once keeps them apart too.
    library.rename(_songs(library))
    assert library.folders() == {"The Alders/Coastlines (1969)": 2, "The Alders/Coastlines": 2}
    assert len(other) == 2


@pytest.mark.parametrize("together", (False, True))
def test_a_folder_another_album_is_in_is_not_the_albums(
    library: NamedLibrary, together: bool
) -> None:
    """ "Folk - 1969 - Piers" can be "Piers" of 1969 and an album titled "1969 - Piers"."""

    _pattern(library, "{album_artist}/<{genre} - ><{year} - >{album}/" + NAME)
    songs = [
        library.song(
            f"Incoming/{number}.mp3", title=f"Song {number}", track=number, album=album, year=year,
            genre="Folk",
        )
        for album, year, number in (("1969 - Piers", None, 1), ("Piers", "1969", 2))
    ]  # fmt: skip
    if together:  # one plan, in which neither is there yet
        library.rename(songs)
    else:
        for path in songs:
            library.apply(path, library.approve(path, date=None))
    assert library.folders() == {"The Alders/Folk - 1969 - Piers": 1, "The Alders/Folk - Piers": 1}


LEFT_OUT = 'Another album is called "Coastlines (1969)", so the year is left out.'
LIKE = "Coastlines (1969)"


def _apply(library: NamedLibrary, path: Path, **values: Any) -> list[str]:
    """Write one song. What its preview says about the year."""

    candidate = library.approve(path, **{"date": None, **values})
    preview = library.service.preview_review_apply(path, candidate)
    library.apply(path, candidate)
    return [album["message"] for album in preview["album_years"]]


@pytest.mark.parametrize("then", ("scanned", "approved", "applied elsewhere"))
def test_an_album_keeps_its_folder_whatever_arrives_elsewhere(
    library: NamedLibrary, then: str
) -> None:
    library.rename(library.album("Incoming/rip", 5, year="1969"))
    late = library.song("Incoming/late.mp3", title="Late Ferry", track=9, album=LIKE, year="1994")
    if then != "scanned":
        candidate = library.approve(late, date="1994")
        if then != "approved":
            library.apply(late, candidate)
    others = {"The Alders/Coastlines (1969) (1994)": 1} if late not in _songs(library) else {}
    others = others or {"Incoming": 1}
    for path in sorted((library.root / "The Alders" / LIKE).glob("*.mp3"))[:2]:
        assert _apply(library, path, date="1969") == []
    assert library.folders() == {"The Alders/Coastlines (1969)": 5, **others}
    renamed = library.rename(sorted((library.root / "The Alders" / LIKE).glob("*.mp3")))
    assert (renamed["changes"], renamed["album_years"]) == ([], [])


@pytest.mark.parametrize(("arriving", "stays"), ((2, True), (3, False)))
def test_an_album_leaves_its_folder_only_when_others_outnumber_it_there(
    library: NamedLibrary, arriving: int, stays: bool
) -> None:
    library.rename(library.album("Incoming/rip", 2, year="1969"))
    late = library.album("Incoming/late", arriving, album=LIKE)
    for path in late:  # no year: the folder has the album's very title
        _apply(library, path)
    assert library.folders() == {"The Alders/Coastlines (1969)": 2 + arriving}
    mine = [p for p in _songs(library) if library.service.get_inventory(p)["album"] != LIKE]
    said = [_apply(library, path, date="1969") for path in mine]
    if stays:
        assert said == [[], []]
        assert library.folders() == {"The Alders/Coastlines (1969)": 2 + arriving}
    else:
        assert said == [[LEFT_OUT], []]  # the second song joins the first
        assert library.folders() == {
            "The Alders/Coastlines (1969)": arriving,
            "The Alders/Coastlines": 2,
        }


@pytest.mark.parametrize(
    ("arrives", "folder"),
    (
        ("scanned", "Coastlines (1969)"),  # a file that only waits in Review doesn't count
        ("approval withdrawn", "Coastlines (1969)"),
        ("approved", "Coastlines"),
        ("approved from other tags", "Coastlines"),
        ("applied", "Coastlines"),
        ("applied and gone", "Coastlines (1969)"),
    ),
)
def test_a_new_folder_is_another_albums_when_it_has_approved_or_applied_songs(
    library: NamedLibrary, arrives: str, folder: str
) -> None:
    tag = "Harbour Tapes" if "other tags" in arrives else LIKE
    late = library.song("Incoming/late.mp3", title="Late Ferry", track=9, album=tag, year="1994")
    if arrives != "scanned":
        candidate = library.approve(late, date="1994", album=LIKE)
        if "applied" in arrives:
            library.apply(late, candidate)
        if "withdrawn" in arrives:
            library.service.unapprove(late)
    if "gone" in arrives:
        (written,) = library.root.glob("The Alders/*/*.mp3")
        written.unlink()
        library.service.scan(roots=[library.root])
    first, *others = library.album("Incoming/rip", 3, year="1969")
    assert _apply(library, first, date="1969") == ([LEFT_OUT] if folder == "Coastlines" else [])
    for path in others:
        assert _apply(library, path, date="1969") == []
    assert library.folders()[f"The Alders/{folder}"] == 3


@pytest.mark.parametrize("letter", ("", "A/"))
def test_a_rename_of_both_albums_at_once_keeps_them_apart_and_says_why(
    library: NamedLibrary, letter: str
) -> None:
    _pattern(library, ("{first_letter}/" if letter else "") + YEAR_PATTERN)
    songs = [
        *library.album("Incoming/a", 2, year="1969"),
        *library.album("Incoming/b", 2, album=LIKE),
    ]
    renamed = library.rename(songs)
    assert [album["message"] for album in renamed["album_years"]] == [LEFT_OUT]
    assert renamed["album_years"][0]["left_out"] == ["year"]
    assert library.folders() == {
        f"{letter}The Alders/Coastlines (1969)": 2,
        f"{letter}The Alders/Coastlines": 2,
    }
    # It says so as well when nothing is left to rename.
    again = library.rename(_songs(library))
    assert again["changes"] == []
    assert [album["message"] for album in again["album_years"]] == [LEFT_OUT]


@pytest.mark.parametrize(
    ("template", "year", "other", "said"),
    (
        ("{album}< ({year}, {genre})>", "1969", "Coastlines (1969, Folk)", "year and genre are"),
        ("{album}< [{genre}]>", "1969", "Coastlines [Folk]", "genre is"),
        ("{album}< ({year})>< [{genre}]>", None, "Coastlines [Folk]", "genre is"),
    ),
)
def test_the_line_names_everything_that_is_left_out(
    library: NamedLibrary, template: str, year: str | None, other: str, said: str
) -> None:
    _pattern(library, "{album_artist}/" + template + "/" + NAME)
    path = library.song("Incoming/b.mp3", title="Other", track=9, album=other)
    library.apply(path, library.approve(path, date=None))
    renamed = library.rename(library.album("Incoming/a", 2, year=year, genre="Folk"))
    assert [album["message"] for album in renamed["album_years"]] == [
        f'Another album is called "{other}", so the {said} left out.'
    ]


def test_the_name_another_album_leaves_is_free_for_the_next_rename(library: NamedLibrary) -> None:
    """The album titled "1969 - Coastlines" gets its genre and leaves the folder of that name."""

    _pattern(library, "{album_artist}/<{genre} - ><{year} - >{album}/" + NAME)
    place = "The Alders/Folk - 1969 - Coastlines"
    library.album(place, 2, album="1969 - Coastlines", genre="Rock")
    for number in (3, 4, 5):
        library.song(
            f"Incoming/{number}.mp3", title=f"Song {number}", track=number, year="1969",
            genre="Folk",
        )  # fmt: skip
    theirs, found = {"The Alders/Rock - 1969 - Coastlines": 2}, []
    for _time in range(3):
        renamed = library.rename(_songs(library))
        found.append((library.folders(), bool(renamed["changes"])))
    assert found == [
        ({**theirs, "The Alders/Folk - Coastlines": 3}, True),
        ({**theirs, place: 3}, True),
        ({**theirs, place: 3}, False),
    ]


SHARED: dict[str, Any] = {"album": "Greatest Hits"}


def test_a_researched_year_speaks_for_its_own_album_only(library: NamedLibrary) -> None:
    """Two artists' "Greatest Hits" share a folder of this pattern, so it has no year."""

    _pattern(library, "{album}< ({year})>/{artist} - {title}.mp3")

    def songs(artist: str, year: str) -> list[Path]:
        return library.album(
            f"Incoming/{artist}", 2, artist=artist, album_artist=artist, year=year, **SHARED
        )

    alma, bert = songs("Alma", "1981"), songs("Bert", "1996")
    for path in alma:
        library.approve(path, date="1981")
    path = bert[0]
    assert library.target(path, library.approve(path, date=None)).startswith("Greatest Hits/")
    library.rename([*alma, *bert])
    assert library.folders() == {"Greatest Hits": 4}


# ---- one title, several folders ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("plain", "with_year", "folders"),
    (
        # Each folder's songs agree on a year of their own.
        (["2003"] * 2, ["1969"] * 2, {"Pier (2003)": 2, "Pier (1969)": 2}),
        (["2003"] * 5, ["1969"] * 2, {"Pier (2003)": 5, "Pier (1969)": 2}),
        (["2003"] * 3 + ["1969"], ["1969"] * 2, {"Pier (2003)": 4, "Pier (1969)": 2}),
        # Everything else is one album.
        (["1969"] * 2, ["1969"] * 2, {"Pier (1969)": 4}),
        ([None, None], ["1969"] * 2, {"Pier (1969)": 4}),
        (["2003", "1987"], ["1969"] * 2, {"Pier (1969)": 4}),
        (["2003"] * 3, ["2003", "1969"], {"Pier (2003)": 5}),
    ),
)
def test_a_rename_gives_one_folder_unless_two_have_a_year_of_their_own(
    library: NamedLibrary,
    plain: list[str | None],
    with_year: list[str | None],
    folders: dict[str, int],
) -> None:
    library.album("The Alders/Pier", len(plain), album="Pier", years=plain)
    for number, year in enumerate(with_year, 11):
        library.song(
            f"The Alders/Pier (1969)/{number} - Song {number}.mp3",
            title=f"Song {number}", track=number, album="Pier", year=year,
        )  # fmt: skip
    renamed = library.rename(_songs(library))
    assert library.folders() == {f"The Alders/{name}": count for name, count in folders.items()}
    says = '"Pier" stays in two folders because the years differ.'
    said = [album["message"] for album in renamed["album_years"]]
    assert (says in said) is (len(folders) == 2)
    # A second one moves nothing, and still says why there are two.
    again = library.rename(_songs(library))
    assert again["changes"] == []
    assert (says in [album["message"] for album in again["album_years"]]) is (len(folders) == 2)


@pytest.mark.parametrize(
    ("third", "folder"),
    (
        ([None], "Pier"),
        (["1969", "2003"], "Pier"),
        (["1990", "1990"], "Pier (1990)"),
        (["2003"], "Pier (2003)"),
    ),
)
def test_two_folders_with_a_year_of_their_own_keep_a_third_apart_as_well(
    library: NamedLibrary, third: list[str | None], folder: str
) -> None:
    for year in ("1969", "2003"):
        library.album(f"The Alders/Pier ({year})", 4, album="Pier", year=year)
    for number, year in enumerate(third, 11):
        library.song(
            f"The Alders/Pier/{number}.mp3",
            title=f"Song {number}", track=number, album="Pier", year=year,
        )  # fmt: skip
    renamed = library.rename(_songs(library))
    folders = {"Pier (1969)": 4, "Pier (2003)": 4}
    folders[folder] = folders.get(folder, 0) + len(third)
    assert library.folders() == {f"The Alders/{name}": count for name, count in folders.items()}
    count = {2: "two", 3: "three"}[len(folders)]
    says = f'"Pier" stays in {count} folders because the years differ.'
    assert [album["message"] for album in renamed["album_years"]] == [says]
    again = library.rename(_songs(library))
    assert (again["changes"], [album["message"] for album in again["album_years"]]) == ([], [says])


WAITING: dict[str, tuple[tuple[tuple[str, str | None], ...], str]] = {
    "one year folder": ((*(("Pier (1969)", "1969"),) * 3, ("", "1990")), "2003"),
    "two year folders": (
        (*(("Pier (1969)", "1969"),) * 2, ("Pier (2003)", "2003"), ("", "1990")),
        "2003",
    ),
    "all songs are new": ((("", "1969"), ("", "1969"), ("", "1990"), ("", "1990")), "2003"),
    "it would outweigh all tags": ((*(("", "1969"),) * 3, ("", "1990")), "1990"),
}


@pytest.mark.parametrize("case", WAITING)
def test_an_approval_that_is_not_applied_says_nothing_in_a_rename(
    library: NamedLibrary, case: str
) -> None:
    """A Rename writes no tags, and it withdraws the approval. So only the tags count."""

    rows, approved = WAITING[case]
    songs = [
        library.song(
            f"The Alders/{folder}/{number}.mp3" if folder else f"Incoming/{number}.mp3",
            title=f"Song {number}", track=number, album="Pier", year=year,
        )
        for number, (folder, year) in enumerate(rows, 1)
    ]  # fmt: skip

    def targets(paths: list[Path]) -> dict[str, str]:
        preview = library.service.preview_filename_rename(paths)
        return {
            Path(c["source"]).name: library.below(Path(c["target"])) for c in preview["changes"]
        }

    without = targets(songs)
    library.approve(songs[-1], date=approved)
    assert targets(songs) == targets(songs[::-1]) == targets(songs[2:] + songs[:2]) == without
    library.rename(songs)
    assert library.rename(_songs(library))["changes"] == []


def test_an_approval_that_was_withdrawn_is_no_research(library: NamedLibrary) -> None:
    songs = [
        library.song(
            f"Incoming/{number}.mp3", title=f"Song {number}", track=number, album="Pier", year=year
        )
        for number, year in enumerate(("1969", "1969", "1969", "1990"), 1)
    ]
    library.approve(songs[3], date="1990")
    with library.service.session_factory.begin() as session:
        assert IdentificationReviewRepository(session).withdraw_approval(songs[3])
    kept = library.approve(songs[0], date="1975", keep_date=True)
    assert library.target(songs[0], kept) == "The Alders/Pier (1969)/01 - Song 1.mp3"


def test_two_look_alike_folders_become_one_when_the_year_has_no_room(
    library: NamedLibrary,
) -> None:
    """ "Café" with one letter for the accent and with two are two folders for Windows."""

    title = " ".join(["Café", *["Harbour"] * 20])[:150].rstrip()
    folders = [unicodedata.normalize(form, title) for form in ("NFC", "NFD")]
    for number, folder in enumerate((*folders, *folders), 1):
        library.song(
            f"The Alders/{folder}/{number}.mp3",
            title=f"Song {number}", track=number, album=title, year="1969",
        )  # fmt: skip
    library.rename(_songs(library))
    assert list(library.folders().values()) == [4]


def test_look_alike_folders_of_a_very_long_title_are_settled_by_one_rename(
    library: NamedLibrary,
) -> None:
    """The year has no room, and the two folders say different ones: the next moves nothing."""

    _pattern(library, "{album}< ({year})>/{artist} - {title}.mp3")
    title = ("Café " + "Harbour " * 30)[:212].rstrip()
    places = {
        "Incoming/1": "1990", "Incoming/2": "1975", "Incoming/3": "2003",
        unicodedata.normalize("NFC", title): "2003",
        unicodedata.normalize("NFD", title): "1969",
    }  # fmt: skip
    for number, (folder, year) in enumerate(places.items(), 1):
        library.song(
            f"{folder}/{number}.mp3",
            title=f"Song {number}", track=number, album=title, year=year,
        )  # fmt: skip
    library.rename(_songs(library))
    assert library.rename(_songs(library))["changes"] == []


def test_an_apply_keeps_the_file_name_a_rename_gave_in_each_of_the_folders(
    library: NamedLibrary,
) -> None:
    """Most songs of all folders together say 1969. That is no year for the undated song."""

    _pattern(library, YEAR_PATTERN.replace("{title}", "<{year} - >{title}"))
    songs = (*((" (1969)", "1969"),) * 3, (" (2003)", "2003"), ("", None))
    for number, (folder, year) in enumerate(songs, 1):
        library.song(
            f"The Alders/Pier{folder}/{number}.mp3",
            title=f"Song {number}", track=number, album="Pier", year=year,
        )  # fmt: skip
    library.rename(_songs(library))
    given = {library.below(path) for path in _songs(library)}
    assert given == {
        "The Alders/Pier (1969)/01 - 1969 - Song 1.mp3",
        "The Alders/Pier (1969)/02 - 1969 - Song 2.mp3",
        "The Alders/Pier (1969)/03 - 1969 - Song 3.mp3",
        "The Alders/Pier (2003)/04 - 2003 - Song 4.mp3",
        "The Alders/Pier/05 - Song 5.mp3",
    }
    for path in _songs(library):
        _apply(library, path)
    assert {library.below(path) for path in _songs(library)} == given


@pytest.mark.parametrize("letter", ("", "{first_letter}/"))
def test_a_folder_that_does_not_name_the_album_never_gives_it_a_second_year(
    library: NamedLibrary, letter: str
) -> None:
    """Alma's album with a guest: the year most of its songs carry is the year of them all."""

    _pattern(library, letter + "{artist}/<{year}/>{title}.mp3")
    rows = (
        # From folders of 0.9.1, each with the songs of one artist.
        *(("Pier", "Alma", "1987", "Alma"),) * 5,
        ("Pier", "Bert", "1969", "Bert"),
        ("Pier", "Bert", None, "Incoming"),
        ("Pier", "Bert", "1987", "Incoming"),
        *(("Quay", "Alma", "1987", "Alma"),) * 11,
        ("Quay", "Bert", "1986", "Bert"),
    )
    for number, (album, artist, year, folder) in enumerate(rows, 1):
        library.song(
            f"{folder}/{number}.mp3", title=f"Song {number}", track=number, artist=artist,
            album_artist="Alma", album=album, year=year,
        )  # fmt: skip
    renamed = library.rename(_songs(library))
    top = "A/" if letter else ""
    assert library.folders() == {f"{top}Alma/1987": 16, f"{top}Bert/1987": 4}
    assert sorted(album["message"] for album in renamed["album_years"]) == [
        '"Pier" gets the year 1987: 6 of 7 songs say 1987.',
        '"Quay" gets the year 1987: 11 of 12 songs say 1987.',
    ]
    assert library.rename(_songs(library))["changes"] == []


def test_a_folder_of_two_albums_loses_a_year_that_is_only_ones(library: NamedLibrary) -> None:
    _pattern(library, "{album}< ({year})>/{artist} - {title}.mp3")
    best = {"album": "Best Of"}
    library.rename(library.album("Incoming/a", 3, artist="Alma", year="1990", **best))
    late = library.album("Incoming/b", 1, artist="Fay", album_artist="Fay", year="2001", **best)
    library.apply(late[0], library.approve(late[0], date=None))
    assert library.folders() == {"Best Of (1990)": 4}
    library.rename(_songs(library))
    assert library.folders() == {"Best Of": 4}


# ---- the majority gives the year -----------------------------------------------------------------


def test_eleven_of_twelve_songs_give_the_year_and_the_preview_says_so(
    library: NamedLibrary,
) -> None:
    songs = library.album("The Alders/Coastlines", 12, years=["1973"] * 11 + ["2003"])
    before = {path.name: path.stat().st_size for path in songs}
    preview = library.rename(songs)
    assert preview["album_years"] == [
        {
            "album": "Coastlines",
            "year": "1973",
            "songs": 11,
            "dated_songs": 12,
            "another_album": None,
            "left_out": [],
            "folders": 1,
            "message": '"Coastlines" gets the year 1973: 11 of 12 songs say 1973.',
        }
    ]
    assert library.folders() == {"The Alders/Coastlines (1973)": 12}
    assert sorted(before.values()) == sorted(path.stat().st_size for path in _songs(library))
    # Once it is there, nothing is said any more.
    assert library.rename(_songs(library))["album_years"] == []


@pytest.mark.parametrize(
    ("years", "folder"),
    (
        (["1973", "1973", "1973", "2003"], "Coastlines (1973)"),
        (["1973", "1973", "2003"], "Coastlines"),
        (["1973", "2003"], "Coastlines"),
        (["1973", None, None], "Coastlines (1973)"),
        (["1969", "1973", "1981", "1990"], "Coastlines"),
    ),
)
def test_three_quarters_of_the_dated_songs_decide(
    library: NamedLibrary, years: list[str | None], folder: str
) -> None:
    library.rename(library.album("Incoming/rip", len(years), years=years))
    assert library.folders() == {f"The Alders/{folder}": len(years)}


def test_the_song_with_the_wrong_year_gets_the_albums_year_when_it_is_applied_first(
    library: NamedLibrary,
) -> None:
    songs = library.album("Incoming/rip", 5, years=["1973"] * 4 + ["2003"])
    odd = songs[-1]
    library.apply(odd, library.approve(odd, date=None))
    assert library.folders() == {"Incoming/rip": 4, "The Alders/Coastlines (1973)": 1}
    # Its tag keeps the year it has.
    (moved,) = library.root.glob("The Alders/*/*.mp3")
    assert library.service.get_inventory(moved)["date"] == "2003"


SAYS = '"Coastlines" gets the year 1973: 11 of 12 songs say 1973.'


def test_the_apply_preview_says_it_where_the_year_names_a_new_folder(
    library: NamedLibrary,
) -> None:
    songs = library.album("Incoming/rip", 12, years=["1973"] * 11 + ["2003"])
    approved = {song: library.approve(song, date=None) for song in songs}

    def said(preview: dict[str, Any]) -> list[str]:
        return [album["message"] for album in preview["album_years"]]

    first, second, *_others = songs
    assert said(library.service.preview_review_apply(first, approved[first])) == [SAYS]
    # Once for the album, not once for each song.
    three = [{"path": str(song), "candidate_id": approved[song]} for song in songs[:3]]
    assert said(library.service.preview_bulk_review_apply(three)) == [SAYS]

    library.apply(first, approved[first])
    assert library.folders()["The Alders/Coastlines (1973)"] == 1
    # The next song joins a folder that is there.
    assert said(library.service.preview_review_apply(second, approved[second])) == []


def test_the_apply_preview_has_nothing_to_say_without_a_new_year_folder(
    library: NamedLibrary,
) -> None:
    def said(songs: list[Path]) -> list[dict[str, Any]]:
        candidate = library.approve(songs[0], date=None)
        return list(library.service.preview_review_apply(songs[0], candidate)["album_years"])

    years = ["1973"] * 11 + ["2003"]
    assert said(library.album("Incoming/one year", 3, album="Piers", year="1973")) == []
    assert said(library.album("The Alders/Coastlines", 12, years=years)) == []  # it stays there
    _pattern(library, "{album_artist}/{album}/<{year} - >{title}.mp3")
    assert said(library.album("Incoming/in the name", 12, album="Tide", years=years)) == []


# ---- songs without an album ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("template", "folder"),
    (
        ("{first_letter}/{artist}/{title}.mp3", "A/The Alders"),
        ("{first_letter}/{album_artist}/{title}.mp3", "A/The Alders"),
        ("{first_letter}/{artist} - {title}.mp3", "A"),
    ),
)
def test_the_letter_needs_no_album(library: NamedLibrary, template: str, folder: str) -> None:
    _pattern(library, template)
    songs = [
        library.song("Incoming/1.mp3", title="One"),
        library.song("Incoming/2.mp3", title="Two", album=None),
        library.song("Incoming/3.mp3", title="Three", album=None, album_artist=None),
    ]
    for path in songs:
        library.apply(path, library.approve(path, date=None))
    assert library.folders() == {folder: 3}
    assert library.rename(_songs(library))["changes"] == []


@pytest.mark.parametrize(
    ("artists", "folder"),
    (
        (("Die Straße", "Die Strasse"), "D/Coastlines"),
        (("Die Straße", "Alma"), "Coastlines"),
    ),
)
def test_a_folder_has_the_letter_all_share_and_a_file_name_its_own(
    library: NamedLibrary, artists: tuple[str, ...], folder: str
) -> None:
    _pattern(library, "{first_letter}/{album}/{first_letter} {title}.mp3")
    library.rename(
        [
            library.song(f"Incoming/{number}.mp3", title=f"Song {number}", album_artist=artist)
            for number, artist in enumerate(artists)
        ]
    )
    names = {f"{folder}/{artist[0]} Song {number}.mp3" for number, artist in enumerate(artists)}
    assert {library.below(path) for path in _songs(library)} == names
    # Neither an Apply nor another Rename changes a name again.
    for path in _songs(library):
        assert library.target(path, library.approve(path, date=None)) == library.below(path)
    assert library.rename(_songs(library))["changes"] == []


def test_a_rename_gives_the_letter_to_songs_with_and_without_an_album(
    library: NamedLibrary,
) -> None:
    _pattern(library, "{first_letter}/{artist}/{title}.mp3")
    songs = [
        library.song("The Alders/One.mp3", title="One"),
        library.song("The Alders/Two.mp3", title="Two", album=None),
    ]
    library.rename(songs)
    assert library.folders() == {"A/The Alders": 2}
