"""A long stored genre still counts. Only a mark that cannot fit the full key is absent."""

from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.genre_history_support import Track, build_library, library_count
from tests.unit.application.test_v0864_played_in import Library
from tests.unit.application.test_v0864_played_in import library as library

from beatneat.application.genre_history import reads
from beatneat.application.genre_history.cube import CUBES
from beatneat.application.genre_history.models import REST_KEY, GraphLimits
from beatneat.automation.genre_history_operations import GenreHistoryOperations
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.genre_marks import GenreMark
from beatneat.domain.genre_values import genres_document

LONG = "q" * 1_025


def _song(title: str, *genres: str) -> Track:
    return Track("Band", None, "Record", title, 1980, genres)


@pytest.mark.parametrize("length", [1_024, 1_025])
@pytest.mark.parametrize(
    ("operation", "options", "field", "name"),
    [
        ("series", {"level": "genre"}, "cells", "key"),
        ("overview", {}, "rows", "genre"),
        ("lifecycles", {}, "lines", "key"),
        ("evolution", {"artists": ["Band"]}, "lanes", "value"),
        ("graph", {"min_tracks": 1}, "nodes", "genre"),
        ("owned_played", {"level": "genre"}, "rows", "key"),
        ("taxonomy", {}, "families", "genre"),
    ],
)
def test_each_operation_counts_the_whole_name_and_still_opens_its_neighbour(
    tmp_path: Path, operation: str, options: dict[str, Any], field: str, name: str, length: int
) -> None:
    key = LONG[:length]
    neighbour = key[:60]
    factory, _ = build_library(tmp_path, [_song("One", key), _song("Two", neighbour)])
    invoke = GenreHistoryOperations(factory, document=lambda item: item.title).invoke
    figure = invoke(f"analytics.genres.{operation}", options)
    rows = figure[field]
    if operation == "taxonomy":
        rows = [genre for family in rows for genre in family["genres"]]
    by_key = {row[name]: row for row in rows}
    assert set(by_key) == {key, neighbour}
    assert by_key[key]["mark"] is None and by_key[key]["tracks"] == 1
    mark = by_key[neighbour]["mark"]
    assert invoke("analytics.genres.select", {"marks": [mark]})["items"] == ["Two"]
    if operation == "overview":
        names = {item["text"]: item for item in figure["names"]}
        assert names[key]["mark"] is None and names[neighbour]["mark"]
    elif operation == "taxonomy":
        assert by_key[key]["artists"][0]["mark"] is None
        assert by_key[neighbour]["artists"][0]["mark"]
    elif operation == "evolution":
        album = figure["albums"][0]
        groups = {group["value"]: group for group in album["groups"]}
        assert groups[key]["mark"] is None and groups[neighbour]["mark"]
        assert invoke("analytics.genres.select", {"marks": [album["mark"]]})["total"] == 2


def test_a_pair_of_openable_names_can_be_too_long_together(tmp_path: Path) -> None:
    first, second = "a" * 550, "b" * 550
    factory, _ = build_library(tmp_path, [_song("Together", first, second)])
    limits = GraphLimits(min_tracks=1, min_together=1)
    figure = reads.read_graph(factory, limits=limits)
    assert [node.genre for node in figure.nodes] == [first, second]
    assert all(node.mark and library_count(factory, [node.mark]) == 1 for node in figure.nodes)
    (edge,) = figure.edges
    assert edge.tracks == edge.together == 1 and edge.mark is None


@pytest.mark.parametrize("size", [550, 1_025])
def test_an_oversized_fold_counts_only_the_folded_tracks(tmp_path: Path, size: int) -> None:
    songs = [_song("One", "a" * size), _song("Two", "b" * size), _song("Three", "rock")]
    factory, _ = build_library(tmp_path, songs)
    series = reads.read_series(factory, level="genre", top=2)
    (other,) = [cell for cell in series.cells if cell.key == REST_KEY]
    assert other.mark is None and other.tracks == other.value == 1
    assert library_count(factory, [series.period_marks[other.period]]) == 3


def test_folded_genres_at_the_facet_limit(tmp_path: Path) -> None:
    songs = [_song(f"Song {n}", f"genre{n:015d}") for n in range(43)]
    factory, _ = build_library(tmp_path, songs)
    invoke = GenreHistoryOperations(factory, document=lambda item: item.title).invoke

    def other(top: int) -> Any:
        figure = invoke("analytics.genres.series", {"level": "genre", "top": top})
        return next(cell for cell in figure["cells"] if cell["key"] == REST_KEY)

    fits = other(41)
    assert len(fits["mark"]["facet"]["value"]) == 1_024
    assert invoke("analytics.genres.select", {"marks": [fits["mark"]]})["total"] == 2
    overflow = other(42)
    assert overflow["mark"] is None and overflow["tracks"] == overflow["value"] == 1


def test_dated_and_undated_synthetic_plays_keep_the_long_genre(library: Library) -> None:
    with library.factory.begin() as session:
        track = session.get(InventoryRecordModel, library.ids[0])
        track.genre, track.genres = LONG, genres_document((LONG,))
    CUBES.clear()
    source = library.source()
    years = reads.read_played_by_year(library.factory, level="genre", plays_sources=[source])
    row = next(item for item in years.rows if item.key == LONG)
    assert row.track_count == 1 and row.mark is None and row.undated_mark is None
    cells = [item for item in years.cells if item.key == LONG]
    assert {item.year for item in cells} == {2020, 2023}
    assert all(item.mark is None and item.track_ids == (library.ids[0],) for item in cells)
    assert any(item.mark for item in years.cells if item.key != LONG)
    owned = reads.read_owned_played(library.factory, level="genre", plays_sources=[source])
    played = next(item for item in owned.rows if item.key == LONG)
    assert played.played_tracks == 1 and played.played_mark is None
    series = reads.read_series(
        library.factory, level="genre", basis="played", measure="plays", plays_sources=[source]
    )
    assert all(cell.mark is None for cell in series.cells if cell.key == LONG)


def test_a_null_mark_never_relaxes_selector_validation(tmp_path: Path) -> None:
    factory, _ = build_library(tmp_path, [_song("Track", LONG)])
    invoke = GenreHistoryOperations(factory, document=lambda item: item.title).invoke
    (row,) = invoke("analytics.genres.overview", {})["rows"]
    assert row["mark"] is None
    for bad in (row["mark"], {"kind": "genre", "genre": LONG}):
        with pytest.raises(ValueError):
            invoke("analytics.genres.select", {"marks": [bad]})
    with pytest.raises(ValueError):
        GenreMark("genre", genre=LONG)
