"""More parts for file and folder names, and text that falls out with its value (0.9.2)."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path, PureWindowsPath

import pytest

from beatneat.domain import naming
from beatneat.domain.naming import FilenameLimits, NamingError, NamingMetadata
from beatneat.domain.naming_parts import (
    NAMING_PARTS,
    AlbumParts,
    album_genre,
    album_year,
    first_letter,
    parse_naming_pattern,
    pattern_note,
)

KNOWN_GENRES = frozenset(
    map(naming.genre_folder_key, ("Folk", "Folk Rock", "Hip-Hop", "Rap", "Rock"))
)
YEAR_PATTERN = "{album_artist}/{album}< ({year})>/{title}.mp3"
GOLDEN = Path(__file__).parents[2] / "fixtures" / "naming" / "names_0_9_1.json"
SONG = NamingMetadata(
    album_artist="The Alders",
    album="Coastlines",
    title="Low Tide",
    disc_number=1,
    disc_total=2,
    track_number=3,
    track_total=9,
    artist="Juniper Vale",
)


def render(template: str, *, parts: AlbumParts | None = None, **changes: object) -> str:
    metadata = replace(SONG, **changes)  # type: ignore[arg-type]
    parts = parts or AlbumParts(first_letter=first_letter(metadata.album_artist or ""))
    metadata = replace(metadata, album_parts=parts)
    return "/".join(naming.render_relative_mp3_path(template, metadata).parts)


def test_every_name_of_0_9_1_stays_the_same_character_by_character() -> None:
    rows = json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert len(rows) > 200
    assert {row["pattern"] for row in rows} >= {
        preset.template for preset in naming.NAMING_PRESETS if "<" not in preset.template
    }
    for row in rows:
        try:
            parts = naming.render_relative_media_path(
                row["pattern"],
                NamingMetadata(**row["metadata"]),
                source_suffix=row["suffix"],
                include_disc_when_single=row["single"],
                kept_filename=row["kept"],
                limits=FilenameLimits(relative_path_characters=row["limit"]),
            ).parts
        except NamingError:
            parts = None
        assert (None if parts is None else list(parts)) == row["result"], row["pattern"]


def test_the_default_pattern_is_unchanged() -> None:
    assert naming.NAMING_PRESETS[0].template == "{album_artist}/{album}/{disc_track} - {title}.mp3"


@pytest.mark.parametrize(
    ("template", "with_year", "without"),
    (
        (
            "{album_artist}/{album}< ({year})>/{disc_track} - {title}.mp3",
            "The Alders/Coastlines (1987)/01-03 - Low Tide.mp3",
            "The Alders/Coastlines/01-03 - Low Tide.mp3",
        ),
        (
            "{album_artist}/<{year} - >{album}/{title}.mp3",
            "The Alders/1987 - Coastlines/Low Tide.mp3",
            "The Alders/Coastlines/Low Tide.mp3",
        ),
        (
            "{album_artist}/<{year}/>{album}/{title}.mp3",
            "The Alders/1987/Coastlines/Low Tide.mp3",
            "The Alders/Coastlines/Low Tide.mp3",
        ),
        (
            "<{year}>/{album}/{title}.mp3",
            "1987/Coastlines/Low Tide.mp3",
            "Coastlines/Low Tide.mp3",
        ),
        ("{album} <({year})> - {title}.mp3", "Coastlines (1987) - Low Tide.mp3", None),
        ("{album} - <{year}> - {title}.mp3", "Coastlines - 1987 - Low Tide.mp3", None),
        ("{title} - <{year}>.mp3", "Low Tide - 1987.mp3", "Low Tide.mp3"),
        ("<{year}> - {title}.mp3", "1987 - Low Tide.mp3", "Low Tide.mp3"),
        (
            "{album} <[{year}]> {title}.mp3",
            "Coastlines [1987] Low Tide.mp3",
            "Coastlines Low Tide.mp3",
        ),
        (
            "{album_artist}/{album} <({year})> /{title}.mp3",
            "The Alders/Coastlines (1987)/Low Tide.mp3",
            "The Alders/Coastlines/Low Tide.mp3",
        ),
        (
            "({album}< {year}>) {title}.mp3",
            "(Coastlines 1987) Low Tide.mp3",
            "(Coastlines) Low Tide.mp3",
        ),
    ),
)
def test_a_missing_year_leaves_nothing_behind(
    template: str, with_year: str, without: str | None
) -> None:
    naming.validate_naming_template(template)
    assert render(template, parts=AlbumParts(year="1987")) == with_year
    assert render(template) == (without or "Coastlines - Low Tide.mp3")


def test_a_text_with_two_parts_needs_both() -> None:
    template = "{album}< ({year}, {genre})>/{title}.mp3"
    assert render(template, parts=AlbumParts(year="1987", genre="Folk")) == (
        "Coastlines (1987, Folk)/Low Tide.mp3"
    )
    assert render(template, parts=AlbumParts(year="1987")) == "Coastlines/Low Tide.mp3"


def test_two_texts_fall_out_on_their_own() -> None:
    template = "{album}< ({year})>< [{genre}]>/{title}.mp3"
    assert render(template, parts=AlbumParts(genre="Folk")) == "Coastlines [Folk]/Low Tide.mp3"
    assert render(template, parts=AlbumParts(year="1987")) == "Coastlines (1987)/Low Tide.mp3"
    levels = "<{genre}> / <{year}> - {album}/{title}.mp3"
    assert render(levels) == "Coastlines/Low Tide.mp3"


def test_only_the_patterns_own_text_is_tidied_never_a_value() -> None:
    assert render("{title}< - {year}>.mp3", title="Hush -") == "Hush -.mp3"


def test_track_and_disc_are_numbers_of_their_own() -> None:
    template = "{album}/<{disc}-><{track} - >{title}.mp3"
    assert render(template) == "Coastlines/1-03 - Low Tide.mp3"
    assert render(template, disc_number=None, disc_total=None) == "Coastlines/03 - Low Tide.mp3"
    assert (
        render(template, track_number=None, track_total=None, disc_number=None, disc_total=None)
        == "Coastlines/Low Tide.mp3"
    )
    single = replace(SONG, disc_total=1, album_parts=AlbumParts())
    path = naming.render_relative_mp3_path(template, single, include_disc_when_single=False)
    assert path.name == "03 - Low Tide.mp3"


def test_the_older_parts_may_fall_out_too_and_keep_their_words_outside() -> None:
    template = "{album_artist}/<{album}/>{title}.mp3"
    assert render(template) == "The Alders/Coastlines/Low Tide.mp3"
    assert render(template, album=None) == "The Alders/Low Tide.mp3"
    assert render("{album}< ({year})>/{title}.mp3", album=None) == "Unknown Album/Low Tide.mp3"


@pytest.mark.parametrize(
    ("artist", "letter"),
    (
        ("The Alders", "A"),
        ("The", "T"),
        ("Theodora", "T"),
        ("Émile Nord", "E"),
        (".38 Nord", "0-9"),
        ("7 Hills", "0-9"),
        ("!!!", "0-9"),
        ("...And Rain", "A"),
        ("Øresund", "Ø"),
        ("海辺", "海"),
        ("various artists", "V"),
    ),
)
def test_the_first_letter_of_the_album_artist(artist: str, letter: str) -> None:
    assert first_letter(artist) == letter
    rendered = render("{first_letter}/{album_artist}/{title}.mp3", album_artist=artist)
    assert rendered.split("/")[0] == letter


@pytest.mark.parametrize(
    ("value", "year"),
    (
        ("1987-03-02", "1987"),
        (1987, "1987"),
        ("1987", "1987"),
        ("0000", None),
        ("19870302", "1987"),
        ("2 March 1987", "1987"),
        ("1724", None),
        ("87", None),
        (None, None),
        (True, None),
    ),
)
def test_the_year_of_a_date(value: object, year: str | None) -> None:
    assert album_year(value) == year


def test_a_long_genre_ends_at_a_word() -> None:
    assert album_genre("  Folk   Rock ") == "Folk Rock"
    assert album_genre("Word " * 40) == " ".join(["Word"] * 12)
    assert album_genre("") is None


@pytest.mark.parametrize(
    ("template", "words"),
    (
        ("{album} ({year})/{title}.mp3", "{year} can be missing"),
        ("{album}< ({year})/{title}.mp3", "A < has no > after it"),
        ("{album} ({year})>/{title}.mp3", "A > has no < before it"),
        ("{album}< (<{year}>)>/{title}.mp3", "can't stand between < and >"),
        ("{album}< (live)>< {year}>/{title}.mp3", "needs a part"),
        ("{album} (<{year}>)/{title}.mp3", "brackets between < and > too"),
        ("{album}/<{track}>/{title}.mp3", "{track} belongs in the file name"),
        ("{album}/<{disc}/>{title}.mp3", "{disc} belongs in the file name"),
        ("{album}/<{year}>.mp3", "always there"),
        ("{album}< ({year})>/{title}", "must end in .mp3"),
        ("{album}/{composer} - {title}.mp3", "no part named {composer}"),
        ("<{year}>//{title}.mp3", "empty or only dots"),
        ("../<{year}>/{title}.mp3", "empty or only dots"),
        ("{first_letter!r}/{title}.mp3", "with nothing else between the braces"),
    ),
)
def test_a_wrong_pattern_is_refused_in_plain_words(template: str, words: str) -> None:
    with pytest.raises(NamingError, match=None) as refused:
        naming.validate_naming_template(template)
    assert words in str(refused.value)


def test_a_stray_sign_in_an_older_pattern_keeps_its_names_and_says_so() -> None:
    template = "{artist} -> {title}.mp3"
    assert parse_naming_pattern(template).plain
    assert render(template) == "Juniper Vale -_ Low Tide.mp3"
    assert "no < before it" in (pattern_note(template) or "")
    assert pattern_note("{album}< ({year})>/{title}.mp3") is None
    assert pattern_note("{title}.mp3") is None


def test_a_pattern_with_album_values_is_refused_when_nobody_settled_them() -> None:
    with pytest.raises(NamingError, match="whole album"):
        naming.render_relative_mp3_path("{album}< ({year})>/{title}.mp3", SONG)
    assert naming.render_relative_mp3_path("<{track} >{title}.mp3", SONG).name == "03 Low Tide.mp3"


def test_the_albums_folder_does_not_depend_on_the_songs_title() -> None:
    """Without this one long title would shorten the album's folder for that song only."""

    template = "{album_artist}/{album}< ({year})>/{disc_track} - {title}.mp3"
    # The second name leaves no room for the year; it keeps its own 130 characters.
    for count, end in ((14, "Harbour (1987)"), (20, "Harbour Harbour")):
        album = " ".join(["Harbour"] * count)
        folders = {
            naming.render_relative_mp3_path(
                template,
                replace(SONG, album=album, title=title, album_parts=AlbumParts(year="1987")),
            ).parent
            for title in ("Low Tide", "Word " * 8 + "End", "Word " * 60 + "End")
        }
        assert len(folders) == 1
        (folder,) = folders
        assert folder.name.startswith(album)
        assert folder.name.endswith(end)


def test_a_new_part_costs_an_album_nothing_of_its_name() -> None:
    """The older parts are as long as 0.9.1 makes them; a new part that has no room is left out."""

    template = "{first_letter}/{album_artist}/{album}< ({year})>/{title}< - {year}>.mp3"
    parts = AlbumParts(year="1987", first_letter="A")
    for words in (1, 4, 8, 12, 16, 40):
        song = replace(
            SONG,
            album_artist=" ".join(["Artist"] * words),
            album=" ".join(["Album"] * words) + " Volume 2",
            title="Low Tide",
        )
        for room in (240, 160, 110):
            limits = FilenameLimits(relative_path_characters=room)
            before = naming.render_relative_mp3_path(
                "{album_artist}/{album}/{title}.mp3", song, limits=limits
            )
            path = naming.render_relative_mp3_path(
                template, replace(song, album_parts=parts), limits=limits
            )
            assert len(str(path)) <= room
            folders = path.parts[:-1]
            if folders[0] == "A":
                assert folders[1] == before.parts[0]
                assert folders[2] == f"{before.parts[1]} (1987)"
            else:
                # As full as 0.9.1 makes it for the shortest title.
                assert len(str(path.parent)) >= len(str(before.parent)) - 6


def test_a_file_name_keeps_its_title_before_it_takes_a_new_part() -> None:
    template = "{album_artist}/{album}/<{year} - >{title}.mp3"
    song = replace(SONG, title="Word " * 60 + "End", album_parts=AlbumParts(year="1987"))
    assert naming.render_relative_mp3_path(template, song).name.startswith("1987 - Word Word")
    tight = replace(song, album=" ".join(["Harbour"] * 25))
    assert naming.render_relative_mp3_path(template, tight).name == "Word Word Word Word Word.mp3"


def test_a_kept_file_name_gets_the_albums_folder() -> None:
    template = "{album_artist}/{album}< ({year})>/{title}.mp3"
    song = replace(SONG, album_parts=AlbumParts(year="1987", disc_folder="CD2"))
    assert naming.render_relative_media_path(
        template, song, source_suffix=".flac", kept_filename="Mine.flac"
    ) == PureWindowsPath("The Alders/Coastlines (1987)/CD2/Mine.flac")
    # A long one shortens the folder around it for this song, as in 0.9.1.
    long = replace(song, album=" ".join(["Harbour"] * 12))
    for length, year in ((60, " (1987)"), (170, "")):
        kept = "n" * length + ".flac"
        path = naming.render_relative_media_path(
            template, long, source_suffix=".flac", kept_filename=kept
        )
        before = naming.render_relative_media_path(
            "{album_artist}/{album}/{title}.mp3", long, source_suffix=".flac", kept_filename=kept
        )
        assert path.parts == (before.parts[0], before.parts[1] + year, *path.parts[2:])
        assert path.name == before.name == kept
    with pytest.raises(NamingError):
        naming.render_relative_media_path(
            template, long, source_suffix=".flac", kept_filename="n" * 240 + ".flac"
        )


@pytest.mark.parametrize(
    ("template", "folders", "parts"),
    (
        (
            "{album_artist}/{album}< ({year})>/{title}.mp3",
            ("the alders", "COASTLINES (1987)"),
            AlbumParts(year="1987"),
        ),
        (
            "{album_artist}/{album}< ({year})>/{title}.mp3",
            ("The Alders", "Coastlines"),
            AlbumParts(),
        ),
        (
            "{album_artist}/{album}< ({year})>/{title}.mp3",
            ("The Alders", "Coastlines (1987)", "CD 2"),
            AlbumParts(year="1987", disc_folder="CD 2"),
        ),
        (
            "{album_artist}/{album}< ({year})>/{title}.mp3",
            ("The Alders", "Coastlines", "Disc2"),
            AlbumParts(disc_folder="Disc2"),
        ),
        ("{album_artist}/{album}< ({year})>/{title}.mp3", ("The Alders", "Coastlines Live"), None),
        ("{album_artist}/{album}< ({year})>/{title}.mp3", ("Intake", "Coastlines"), None),
        ("{album_artist}/{album}< ({year})>/{title}.mp3", (), None),
        (
            "{album_artist}/<{year} - >{album}/{title}.mp3",
            ("The Alders", "1987 - Coastlines"),
            AlbumParts(year="1987"),
        ),
        (
            "<{genre}/>{album_artist}/{album}/{title}.mp3",
            ("Folk Rock", "The Alders", "Coastlines"),
            AlbumParts(genre="Folk Rock"),
        ),
        (
            "<{genre}/>{album_artist}/{album}/{title}.mp3",
            ("The Alders", "Coastlines"),
            AlbumParts(),
        ),
        (
            "{album}< ({year}, {genre})>/{title}.mp3",
            ("Coastlines (1987, Folk)",),
            AlbumParts(year="1987", genre="Folk"),
        ),
        (
            "{first_letter}/{album_artist}/{album}/{title}.mp3",
            ("A", "The Alders", "Coastlines"),
            AlbumParts(first_letter="A"),
        ),
        (
            "{first_letter}/{album_artist}/{album}/{title}.mp3",
            ("T", "The Alders", "Coastlines"),
            None,
        ),
        (
            "{first_letter}/{album}/{title}.mp3",
            ("B", "Coastlines"),
            AlbumParts(first_letter="B"),
        ),
        (
            "{first_letter}/{album_artist}/{album}/{title}.mp3",
            ("The Alders", "Coastlines"),
            AlbumParts(),
        ),
        ("<{year}/>{artist} - {title}.mp3", ("1987",), AlbumParts(year="1987")),
        ("<{year}/>{artist} - {title}.mp3", ("Loose",), None),
        ("{album_artist}/<{year}/>{title}.mp3", ("The Alders",), AlbumParts()),
        ("{album_artist}/<{year}/>{title}.mp3", ("Intake",), None),
        (
            "{album_artist}/{album}< ({year})>/{title}.mp3",
            ("The Alders", "Coastlines (1066)"),
            None,
        ),
        (
            "{album_artist}/{album}/<{track} - >{title}.mp3",
            ("The Alders", "Coastlines"),
            AlbumParts(),
        ),
        (
            "<{genre}/>{album_artist}/{album}/{title}.mp3",
            ("Incoming", "The Alders", "Coastlines"),
            None,
        ),
        ("{album}< [{genre}]>/{title}.mp3", ("Coastlines [FLAC]",), None),
        (
            "{album}< [{genre}]>/{title}.mp3",
            ("Coastlines [Pier Songs]",),
            AlbumParts(genre="Pier Songs"),
        ),
        (
            "<{genre}/>{album}/{title}.mp3",
            ("Folk_ Hip-Hop_Rap", "Coastlines"),
            AlbumParts(genre="Folk_ Hip-Hop_Rap"),
        ),
        # Never a name that only looks like it: the signs of the pattern count.
        (YEAR_PATTERN, ("The Alders", "Coastlines 1969"), None),
        (YEAR_PATTERN, ("The Alders", "1969 - Coastlines"), None),
        (YEAR_PATTERN, ("The Alders", "Coastlines [1969]"), None),
        (YEAR_PATTERN, ("The Alders", "Coastlines (Live)"), None),
        (YEAR_PATTERN, ("The Alders", "The Alders - Coastlines (1969)"), None),
        (YEAR_PATTERN, ("Folk", "The Alders", "Coastlines (1969)"), None),
        (YEAR_PATTERN, ("Coastlines (1969)",), None),
        # A pattern without parts of 0.9.2 reads no folder.
        ("{album_artist}/{album}/{title}.mp3", ("The Alders", "Coastlines"), None),
    ),
)
def test_an_albums_present_folder_is_read_back(
    template: str, folders: tuple[str, ...], parts: AlbumParts | None
) -> None:
    """Only with true values: a year an album can have, the letter of one of its artists ("B" is
    another song's here), and a genre of its songs ("Pier Songs") or one BeatNeat knows."""

    pattern = parse_naming_pattern(template)
    found = naming.album_parts_of_folder(
        pattern,
        SONG,
        folders,
        genres=("Pier Songs",),
        letters=("B",),
        known_genres=KNOWN_GENRES,
    )
    if parts is None:
        assert found is None
        return
    assert found is not None and found.folder is not None
    assert replace(found, folder=None) == parts
    assert folders == (*found.folder, *([] if found.disc_folder is None else [found.disc_folder]))
    again = naming.render_album_folders(pattern, replace(SONG, album_parts=parts))
    assert naming.folder_key(again) == naming.folder_key(folders)


LONG_ALBUM = " ".join(["Harbour"] * 24)


def test_the_folder_0_9_1_shortened_is_the_albums() -> None:
    """0.9.1 allowed a folder more of the path."""

    pattern = parse_naming_pattern(YEAR_PATTERN)
    song = replace(SONG, album=LONG_ALBUM)
    written = naming.render_relative_media_path(
        "{album_artist}/{album}/{title}.mp3", song, source_suffix=".mp3"
    )
    place = tuple(written.parts[:-1])
    assert len("/".join(place)) > 160
    found = naming.album_parts_of_folder(pattern, song, place)
    assert found == AlbumParts(folder=place)
    # Every song of the album is named in that very folder.
    named = naming.render_relative_media_path(
        YEAR_PATTERN, replace(song, album_parts=found), source_suffix=".mp3"
    )
    assert tuple(named.parts[:-1]) == place
    assert len(str(named)) <= 240
    # A shorter beginning of the title may be another album's.
    cut = ("The Alders", " ".join(["Harbour"] * 9) + " (1987)")
    assert naming.album_parts_of_folder(pattern, song, cut) is None


def test_a_shorter_title_is_no_shortened_one() -> None:
    """A song whose title is corrected from "... Songs" to "... Songs (Live)" gets a new folder."""

    pattern = parse_naming_pattern(YEAR_PATTERN)
    before = "Harbour Songs from the Long Pier and the Old Lighthouse"
    song = replace(SONG, album=f"{before} (Live)")
    place = ("The Alders", before)
    assert naming.album_parts_of_folder(pattern, song, place) is None
    short = replace(SONG, album="Coastlines and Tides")
    assert naming.album_parts_of_folder(pattern, short, ("The Alders", "Coastlines and")) is None


def test_the_first_letter_falls_out_with_what_joins_it() -> None:
    nothing = AlbumParts()
    assert render("{first_letter}/{album}/{title}.mp3", parts=nothing) == "Coastlines/Low Tide.mp3"
    assert render("{first_letter} - {album}/{title}.mp3", parts=nothing) == (
        "Coastlines/Low Tide.mp3"
    )
    with pytest.raises(NamingError, match="always there"):
        naming.validate_naming_template("{first_letter}.mp3")


def test_the_disc_and_track_belong_in_the_file_name_of_a_new_pattern() -> None:
    with pytest.raises(NamingError, match="belongs in the file name"):
        naming.validate_naming_template("{album}< ({year})>/{disc_track}/{title}.mp3")
    naming.validate_naming_template("{album}/{disc_track}/{title}.mp3")  # as before 0.9.2


def test_an_album_named_after_a_year_is_read_back() -> None:
    pattern = parse_naming_pattern("{album}< ({year})>/{title}.mp3")
    song = replace(SONG, album="1989")
    for place, year in (("1989", None), ("1989 (2014)", "2014")):
        found = naming.album_parts_of_folder(pattern, song, (place,))
        assert found == AlbumParts(year=year, folder=(place,))


def test_the_parts_settings_shows_are_complete_and_render() -> None:
    assert [part.name for part in NAMING_PARTS] == [
        "album_artist",
        "album",
        "year",
        "artist",
        "title",
        "disc_track",
        "track",
        "disc",
        "genre",
        "first_letter",
        "edition",
        "release_type",
    ]
    for part in NAMING_PARTS:
        assert part.field in part.insert
        assert part.label and part.explanation.endswith(".")
        if part.name in {"edition", "release_type"}:
            naming.validate_naming_template(f"{{album}}{part.insert}/{{title}}.mp3")
        else:
            naming.validate_naming_template(f"{{album}}/{part.insert}{{title}}.mp3")


def test_the_new_presets() -> None:
    added = {p.preset_id: p.template for p in naming.NAMING_PRESETS[6:]}
    parts = AlbumParts(year="1987", first_letter="A")
    names = {key: render(value, parts=parts) for key, value in added.items()}
    assert names == {
        "album-year-disc-track-title": "The Alders/Coastlines (1987)/01-03 - Low Tide.mp3",
        "year-album-disc-track-title": "The Alders/1987 - Coastlines/01-03 - Low Tide.mp3",
        "letter-album-year-disc-track-title": (
            "A/The Alders/Coastlines (1987)/01-03 - Low Tide.mp3"
        ),
    }
