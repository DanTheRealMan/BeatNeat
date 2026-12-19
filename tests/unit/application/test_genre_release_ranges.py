"""A family's songs released in a range of years: their counts, their artists and their marks."""

from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.genre_history_support import Track, build_library, library_count

from beatneat.application.genre_history import reads
from beatneat.application.genre_history.plays import SourcePlays
from beatneat.domain.genre_marks import ANY_PERIOD, GenreMark, YearSpan

SONGS = (
    Track("Artist A", None, "First", "One", 1966, ("Rock",), added=2024),
    Track("artist a", None, "First", "Two", 1970, ("Rock",), added=2023),
    Track("Artist B", None, "Second", "Three", 1975, ("Rock",), added=2024),
    Track("Artist C", None, "Third", "Four", 1976, ("Rock",), added=2024),
    Track("Artist D", None, "Fourth", "Five", None, ("Rock",), added=2024),
    Track("Artist E", None, "Fifth", "Six", 1970, ("Jazz",), added=2024),
)


class Copy:
    source = "jriver"
    label = "JRiver"

    def __init__(self, plays: dict[int, int]) -> None:
        self.plays = plays

    def read(self, _factory: Any, _ids: Any) -> SourcePlays:
        return SourcePlays(self.plays)


def test_a_released_range_opens_the_family_songs_of_those_years(tmp_path: Path) -> None:
    factory, _ids = build_library(tmp_path, SONGS)
    rock = GenreMark("family", family="rock", basis="original")
    for released, count in (
        ("1965-1975", 3),
        ("1800-1969", 1),
        ("1976-1976", 1),
        ("unknown", 1),
        ("1990-1999", 0),
    ):
        mark = GenreMark("family", family="rock", basis="original", released=released)
        assert library_count(factory, [mark]) == count, released
        assert GenreMark.from_facet(mark.facet()) == mark
    assert library_count(factory, [rock]) == 5
    style = GenreMark("genre", genre="jazz", released="1970-1970")
    assert library_count(factory, [style]) == 1


def test_a_released_range_stays_inside_a_range_by_another_year(tmp_path: Path) -> None:
    factory, _ids = build_library(tmp_path, SONGS)
    mark = GenreMark(
        "family",
        family="rock",
        basis="added",
        year_from=2024,
        year_to=2024,
        released="1965-1975",
    )
    assert mark.span == YearSpan(2024, 2024, "added")
    assert library_count(factory, [mark]) == 2


@pytest.mark.parametrize(
    "released", ["1975", "1975-1965", "1600-1700", "soon", "1975-", "1965 to 1975", "65-75"]
)
def test_a_released_range_is_two_years_in_order_or_unknown(released: str) -> None:
    with pytest.raises(ValueError, match="release years"):
        GenreMark("family", family="rock", released=released)


def test_only_whole_families_styles_and_played_songs_take_release_years() -> None:
    with pytest.raises(ValueError, match="release years"):
        GenreMark("period", grain="year", period="1977", released="1965-1975")
    with pytest.raises(ValueError, match="release years"):
        GenreMark("family", family="rock", basis="played", released="1965-1975")
    with pytest.raises(ValueError):
        GenreMark("cell", family="rock", grain="year", period=ANY_PERIOD)


def test_songs_played_at_least_once_open_from_the_plays(tmp_path: Path) -> None:
    factory, ids = build_library(tmp_path, SONGS)
    source = Copy({ids[0]: 5, ids[2]: 1, ids[3]: 4, ids[4]: 2, ids[5]: 9})
    board = reads.read_owned_played(factory, period="all_time", plays_sources=(source,))
    rock = next(row for row in board.rows if row.key == "rock")
    assert rock.played_mark is not None and rock.played_mark.period == ANY_PERIOD
    from dataclasses import replace

    for released, wanted in (
        (None, {ids[0], ids[2], ids[3], ids[4]}),
        ("1965-1975", {ids[0], ids[2]}),
        ("unknown", {ids[4]}),
    ):
        mark = replace(rock.played_mark, released=released)
        assert mark.needs_plays
        # Counted again from the plays, as an automation client's call does.
        chosen = reads.selection(factory, [mark], plays_sources=(source,))
        assert chosen.tracks == len(wanted)
        assert set(chosen.drill["played"][mark.facet().value]) == wanted


def test_the_played_songs_of_a_style_open_from_the_plays(tmp_path: Path) -> None:
    factory, ids = build_library(tmp_path, SONGS)
    source = Copy({ids[0]: 5, ids[5]: 9})
    board = reads.read_owned_played(
        factory, level="genre", period="all_time", plays_sources=(source,)
    )
    jazz = next(row for row in board.rows if row.key == "jazz")
    assert jazz.played_mark is not None
    chosen = reads.selection(factory, [jazz.played_mark], plays_sources=(source,))
    assert chosen.tracks == 1
    assert chosen.label == "Jazz, played at least once"


def test_the_label_names_the_release_years() -> None:
    def label(**fields: Any) -> str:
        return reads.mark_label(GenreMark(**fields))

    assert label(kind="family", family="soul", released="1965-1975") == (
        "Soul & R&B, released 1965 to 1975"
    )
    assert label(kind="family", family="soul", released="1965-1965") == "Soul & R&B, released 1965"
    assert label(kind="family", family="soul", released="unknown") == (
        "Soul & R&B, no release year"
    )
    assert label(kind="family", family="soul", released="1800-1959") == (
        "Soul & R&B, released before 1960"
    )
    assert (
        label(
            kind="played",
            family="soul",
            grain="year",
            period=ANY_PERIOD,
            released="1965-1975",
        )
        == "Soul & R&B, released 1965 to 1975, played at least once"
    )


def test_each_family_and_release_year_names_its_most_played_artists(tmp_path: Path) -> None:
    factory, ids = build_library(tmp_path, SONGS)
    source = Copy({ids[0]: 2, ids[1]: 3, ids[2]: 4, ids[3]: 1, ids[5]: 9})
    board = reads.read_owned_played(factory, period="all_time", plays_sources=(source,))
    rock = next(row for row in board.rows if row.key == "rock")
    # Spellings that differ only in case are one artist.
    assert [(item.name, item.plays) for item in rock.most_played] == [
        ("Artist A", 5.0),
        ("Artist B", 4.0),
        ("Artist C", 1.0),
    ]
    fields = {(item.year, item.key): item for item in board.release_years}
    assert [item.name for item in fields[1970, "rock"].most_played] == ["Artist A"]
    assert [item.name for item in fields[1970, "jazz"].most_played] == ["Artist E"]
    assert fields[None, "rock"].most_played == ()


def test_the_automation_result_names_the_most_played_artists(tmp_path: Path) -> None:
    from beatneat.automation.genre_history_operations import to_document

    factory, ids = build_library(tmp_path, SONGS)
    board = reads.read_owned_played(factory, period="all_time", plays_sources=(Copy({ids[0]: 2}),))
    document = to_document(board)
    rock = next(row for row in document["rows"] if row["key"] == "rock")
    assert rock["most_played"] == [{"name": "Artist A", "plays": 2.0}]
    assert rock["played_mark"]["period"] == "any"
    assert not any("_artists" in field for field in document["release_years"])
