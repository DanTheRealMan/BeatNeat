"""BeatNeat reads the names it writes: a year is not an artist, a title or another album (0.9.2).

Every title, artist and folder here is invented."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from beatneat.application.deep_research_service import _chart_folder_year, research_cues
from beatneat.application.duplicate_copies import _path_position
from beatneat.application.proposal_quality import (
    assess_filename_proposal,
    explicit_filename_identity,
)
from beatneat.domain.content_class import name_parts
from beatneat.domain.duplicate_copies import folder_fit
from beatneat.domain.embedded_identity import identity_conflict
from beatneat.domain.naming import NAMING_PRESETS, NamingMetadata, render_relative_media_path
from beatneat.domain.naming_parts import AlbumParts, names_a_year, names_without_year
from beatneat.domain.placeholder_tags import (
    FileTags,
    folder_artists,
    misidentified_reasons,
    titles_agree,
)

ROOT = Path("M:/Music")
SONGS = (
    NamingMetadata("The Alders", "Coastlines", "Low Tide", 1, 1, 7, 12, "The Alders"),
    NamingMetadata("Rowan Pike", "Greatest Hits", "Low Tide", 2, 2, 7, 12, "Rowan Pike"),
    NamingMetadata("Various Artists", "Harbour Hits 1961", "Low Tide", 1, 1, 7, 12, "Rowan Pike"),
    NamingMetadata("The Alders", "1984", "1999", 1, 1, 7, 12, "The Alders"),
)
YEAR_PATTERNS = (
    "{album_artist}/{album}< ({year})>/{disc_track} - {title}.mp3",
    "{album_artist}/{album}< [{year}]>/{title}.mp3",
    "{album_artist}/<{year} - >{album}/{disc_track} - {title}.mp3",
    "{album_artist}/<[{year}] - >{album}/{disc_track} - {title}.mp3",
    "{album_artist}/<[{year}] >{album}/{title}.mp3",
    "{album_artist}/<{year}/>{album}/{title}.mp3",
    "{album_artist} - <{year} - >{album}/{title}.mp3",
    "<{genre}/>{album_artist}/{album}/{title}.mp3",
    "{first_letter}/{album_artist}/{album}/{title}.mp3",
    "{album_artist}/{album}/<{year} - >{title}.mp3",
    "{album_artist}/{album}/<{year} - >{artist} - {title}.mp3",
    "{album_artist}/{album}/<[{year}] >{artist} - {title}.mp3",
    "{album_artist}/{album}/<{year} - >{disc_track} - {title}.mp3",
    "{album_artist}/{album}/{disc_track} - <{year} - >{title}.mp3",
    "{album_artist}/{album}/{title}< ({year})>.mp3",
    "{album_artist}/{album}/{title}< - {year}>.mp3",
    "{album_artist}/{album}/<{disc}-><{track} - >{title}.mp3",
)
# "Title - Artist" reads as the artist first, as before 0.9.2: the name alone cannot tell.
PATTERNS = (
    *(p.template for p in NAMING_PRESETS if p.template != "{title} - {artist}.mp3"),
    *YEAR_PATTERNS,
)


def _path(pattern: str, song: NamingMetadata, year: str | None = "1999") -> Path:
    rendered = render_relative_media_path(
        pattern,
        replace(song, album_parts=AlbumParts(year, "Folk")),
        source_suffix=".mp3",
        include_disc_when_single=False,
    )
    return ROOT / rendered


@pytest.mark.parametrize("song", SONGS, ids=lambda song: song.album)
@pytest.mark.parametrize("pattern", PATTERNS)
def test_a_name_beatneat_wrote_never_speaks_against_its_song(
    pattern: str, song: NamingMetadata
) -> None:
    path = _path(pattern, song)
    found = assess_filename_proposal(
        path,
        title=song.title,
        artist=song.artist,
        album=song.album,
        current_title=song.title,
        current_artist=song.artist,
        current_album=song.album,
    )
    assert found.state in {"agrees", "no_explicit_filename"}, path
    named = explicit_filename_identity(path)
    assert named is None or not names_a_year(named[0]), path
    source, _title = name_parts(str(path), song.title)
    assert source in {None, song.artist, song.album_artist, song.title}, path


@pytest.mark.parametrize("song", SONGS, ids=lambda song: song.album)
@pytest.mark.parametrize("pattern", PATTERNS)
def test_the_folders_name_the_artist_and_the_album(pattern: str, song: NamingMetadata) -> None:
    path = _path(pattern, song)
    below = path.relative_to(ROOT).parts
    if len(below) == 1:
        return
    tags = FileTags(
        path=str(path),
        title=song.title,
        artist=song.artist,
        album=song.album,
        album_artist=song.album_artist,
    )
    assert misidentified_reasons([tags], root=ROOT) == ()
    assert titles_agree(song.album, below[-2])
    fit = folder_fit(
        str(path), album=song.album, artist=song.artist, album_artist=song.album_artist
    )
    assert fit.code in {"artist_album", "album"}, path


def test_a_year_folder_is_no_artist_unless_the_artist_is_named_so() -> None:
    def artists(place: str) -> list[str]:
        return [found.name for found in folder_artists(ROOT / place, root=ROOT)]

    assert artists("The Alders/1969/Coastlines/x.mp3") == ["The Alders"]
    assert artists("The Alders/[1969] - Coastlines/x.mp3") == ["The Alders"]
    assert artists("1969/The Alders - Coastlines/x.mp3") == ["1969", "The Alders"]
    # An act with a year as its name: its own folder is the only one above the album.
    assert artists("1938/Coastlines/x.mp3") == ["1938"]
    tags = FileTags(
        path=str(ROOT / "1969/Coastlines/x.mp3"), title="Low Tide", artist="The Alders",
        album="Coastlines", album_artist="The Alders",
    )  # fmt: skip
    assert misidentified_reasons([tags], root=ROOT) == ()


def test_an_act_named_like_a_year_still_agrees_with_its_file_names() -> None:
    path = ROOT / "1938" / "Coastlines" / "1938 - Low Tide.mp3"
    assert assess_filename_proposal(path, title="Low Tide", artist="1938").state == "agrees"
    other = assess_filename_proposal(path, title="Low Tide", artist="The Alders")
    assert other.state == "no_explicit_filename"


def test_a_title_that_is_a_year_still_speaks_against_another_song() -> None:
    path = ROOT / "The Alders - 1984.mp3"
    assert explicit_filename_identity(path) == ("The Alders", "1984")
    assert assess_filename_proposal(path, title="1984", artist="The Alders").state == "agrees"
    assert (
        assess_filename_proposal(path, title="Low Tide", artist="The Alders").state
        == "title_conflict"
    )


def test_a_disc_and_track_number_is_no_artist() -> None:
    """The default pattern's own name for a song on a second disc."""

    path = ROOT / "The Alders" / "Coastlines" / "02-07 - Low Tide.mp3"
    assert explicit_filename_identity(path) is None
    assert name_parts(str(path), "Low Tide") == (None, "Low Tide")


def test_the_year_hides_no_track_number() -> None:
    assert _path_position(str(ROOT / "A/B/1969 - 02-07 - Low Tide.mp3")) == (2, 7)
    assert _path_position(str(ROOT / "A/B/[1969] 07 - Low Tide.mp3")) == (None, 7)
    assert _path_position(str(ROOT / "A/B/1969.mp3")) is None


def test_the_year_hides_no_chart_year() -> None:
    assert _chart_folder_year(ROOT / "VA/Harbour Hits 1961 (1999)/x.mp3") == 1961
    assert _chart_folder_year(ROOT / "VA/1999 - Harbour Hits 1961/x.mp3") == 1961


def test_a_taggers_identity_is_not_held_against_the_year() -> None:
    assert (
        identity_conflict(
            tag_title="Low Tide (Reprise)",
            tag_artist="The Alders",
            tag_album="Coastlines",
            filename="1969 - Evening.mp3",
            folders=["Coastlines (1969)", "The Alders"],
            ids=["AcoustID id"],
        )
        is None
    )


def test_the_year_is_taken_off_a_name_at_either_end() -> None:
    assert names_without_year("Coastlines (1969)") == ("Coastlines (1969)", "Coastlines")
    assert names_without_year("[1969] Coastlines") == ("[1969] Coastlines", "Coastlines")
    assert names_without_year("1999 - Harbour Hits 1961") == (
        "1999 - Harbour Hits 1961",
        "Harbour Hits 1961",
        "1999 - Harbour Hits",
        "Harbour Hits",
    )
    assert names_without_year("1984") == ("1984",)
    assert names_a_year("(1984)") and not names_a_year("1984 Live") and not names_a_year("3005")


def _searched(name: str, *, title: str | None = None, artist: str | None = None) -> list[object]:
    path = Path(f"M:/Music/The Alders/Coastlines/{name}.mp3")
    inventory = SimpleNamespace(path=path, title=title, artist=artist)
    return [(cue.artist, cue.title) for cue in research_cues(inventory)]  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "name",
    (
        "Low Tide",
        "07 - Low Tide",
        "02-07 - Low Tide",
        "1999 - Low Tide",
        "[1999] Low Tide",
        "1999 - 07 - Low Tide",
        "07 - 1999 - Low Tide",
        "02-07 - 1999 - Low Tide",
    ),
)
def test_research_looks_for_the_song_and_not_for_a_number(name: str) -> None:
    """Neither the year nor the disc and track number is searched as an artist or a title. 0.9.10:
    a bare name says nothing without an artist; it may be anything ("My voice note")."""

    assert _searched(name) == []
    assert _searched(name, artist="The Alders") == [("The Alders", "Low Tide"), (None, "Low Tide")]
    assert _searched(name, title="Low Tide", artist="The Alders")[0] == ("The Alders", "Low Tide")
    assert {title for _artist, title in _searched(name, title="Low Tide")} == {"Low Tide"}


def test_research_still_finds_the_artist_in_a_name() -> None:
    for name in ("The Alders - Low Tide", "07 - The Alders - Low Tide",
                 "1999 - The Alders - Low Tide", "The Alders - 1999 - Low Tide"):  # fmt: skip
        assert _searched(name)[0] == ("The Alders", "Low Tide"), name
    # A song whose title is a year keeps it.
    assert _searched("07 - 1999", artist="The Alders")[0] == ("The Alders", "1999")
    assert _searched("The Alders - 1999")[0] == ("The Alders", "1999")


@pytest.mark.parametrize("title", ("Low Tide", "Hello", "One", "1999", "Go"))
@pytest.mark.parametrize("genre", ("Pop", "Folk", "Alternative Rock", "Hip-Hop_Rap", "Folk; Rock"))
def test_the_genre_in_a_file_name_is_no_part_of_the_title(genre: str, title: str) -> None:
    for name in (f"The Alders - {title} [{genre}]", f"07 - The Alders - {title} ({genre})"):
        path = Path(f"M:/Music/{name}.mp3")
        found = assess_filename_proposal(path, title=title, artist="The Alders")
        assert found.state == "agrees", name
        assert ("The Alders", title) in _searched(name), name
        other = assess_filename_proposal(path, title="Harbour Lights", artist="The Alders")
        assert other.state == "title_conflict", name
    # "Pop - Hello" names no artist: the tags decide.
    path = Path(f"M:/Music/{genre} - {title}.mp3")
    assert assess_filename_proposal(path, title=title, artist="The Alders").agrees
    assert _searched(f"{genre} - {title}", title=title, artist="The Alders")[0] == (
        "The Alders",
        title,
    )


def test_words_in_brackets_that_are_no_genre_still_count() -> None:
    path = Path("M:/Music/The Alders - One [Harbour Lights].mp3")
    assert not assess_filename_proposal(path, title="One", artist="The Alders").agrees
    # An act that is called like a genre is still an artist.
    path = Path("M:/Music/Pop - One.mp3")
    assert assess_filename_proposal(path, title="One", artist="Pop").state == "agrees"
    assert not assess_filename_proposal(path, title="Low Tide", artist="The Alders").agrees
