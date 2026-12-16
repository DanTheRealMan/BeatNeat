"""0.8.21, Analytics fixes: one spelling per group, and junk genres.

* A group of names that differ only in ASCII case (genres, artists, folders) is labelled with its
  most common spelling, on every figure and in the filter row ("Rock" for "Rock" x3, "rock" and
  "ROCK"; ``min()`` picked "ROCK").
* A junk genre (the ``junk_genres`` setting, "BadMusic" by default) counts as "No genre" in every
  figure, the filter row and the tracks a drill-down opens.
"""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Engine, func, select
from tests.unit.application.library_analytics_support import seed_rows
from tests.unit.application.library_statistics_support import add_root

from beatneat.application import library_analytics
from beatneat.application.library_analytics import (
    _folder_groups,
    compute_metrics,
    filter_options,
    junk_genres_in,
    most_common_spelling,
    spelling_groups,
    spelling_key,
)
from beatneat.application.library_statistics import library_filter
from beatneat.automation.analytics_operations import AnalyticsOperations
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository, _inventory_filter_expression
from beatneat.domain.analytics import (
    DEFAULT_JUNK_GENRES,
    AnalyticsFacet,
    AnalyticsFilters,
    AnalyticsSlice,
    junk_genres_of,
)
from beatneat.domain.library import InventoryFilter

GENRE_METRICS = ["tracks_by_genre", "albums_by_genre", "genre_kpis", "missing_fields"]


def _library(tmp_path: Path, rows: list[dict[str, Any]]) -> tuple[Engine, Path]:
    engine = create_database(tmp_path / "inventory.sqlite3")
    root = tmp_path / "Music"
    add_root(engine, root)
    seed_rows(engine, root, rows)
    return engine, root


def _tracks(index: int, genre: str | None, **values: Any) -> dict[str, Any]:
    return {"relative": f"Artist/Album/{index:02d}.mp3", "genre": genre, **values}


def _drilled(engine: Engine, slice_: AnalyticsSlice) -> int:
    with create_session_factory(engine)() as session:
        base = library_filter(session)
        inventory_filter = InventoryFilter(
            scope_roots=base.scope_roots,
            scope_required=base.scope_required,
            include_unavailable=False,
            analytics=slice_,
        )
        counted = int(
            session.execute(
                select(func.count())
                .select_from(InventoryRecordModel)
                .where(_inventory_filter_expression(inventory_filter))
            ).scalar_one()
        )
        assert InventoryRepository(session).count(inventory_filter=inventory_filter) == counted
    return counted


# ---- spellings ----------------------------------------------------------------------------------
def test_the_most_common_spelling_labels_a_group() -> None:
    assert most_common_spelling({"Rock": 3, "rock": 1, "ROCK": 1}) == "Rock"
    assert most_common_spelling({"ROCK": 5, "Rock": 2}) == "ROCK", "the count decides first"
    # A tie: mixed case before capitals or lower case, then the name.
    assert most_common_spelling({"ROCK": 1, "Rock": 1}) == "Rock"
    assert most_common_spelling({"rock": 1, "ROCK": 1}) == "ROCK"
    assert most_common_spelling({"Pop/rock": 2, "Pop/Rock": 2}) == "Pop/Rock"
    # SQLite's NOCASE folds only ASCII letters, and so does the key.
    assert spelling_key("ROCK É") == "rock É"
    # "É" and "é" stay apart, as the charts group them; "ÉLECTRO" folds into "Électro".
    assert spelling_groups([("Électro", 1), ("électro", 2), ("ÉLECTRO", 1)]) == {
        "Électro": {"Électro": 1.0, "ÉLECTRO": 1.0},
        "électro": {"électro": 2.0},
    }


def test_genres_are_labelled_with_their_most_common_spelling(tmp_path: Path) -> None:
    rows = [
        _tracks(1, "Rock", album="One", artist="Band"),
        _tracks(2, "Rock", album="One", artist="Band"),
        _tracks(3, "Rock ", album="One", artist="Band"),  # trimmed: the same spelling
        _tracks(4, "rock", album="Two", artist="Band"),
        _tracks(5, "ROCK", album="Two", artist="Band"),
        _tracks(6, "Pop", album="Three", artist="Band"),
    ]
    engine, _root = _library(tmp_path, rows)
    factory = create_session_factory(engine)
    result = compute_metrics(factory, GENRE_METRICS).by_id()
    tracks = {row.label: row.values[0] for row in result["tracks_by_genre"].rows}
    assert tracks == {"Rock": 5, "Pop": 1}
    # The album "Two" ("rock" and "ROCK") is labelled as the tracks spell the genre.
    albums = {row.label: row.values[0] for row in result["albums_by_genre"].rows}
    assert albums == {"Rock": 2, "Pop": 1}
    kpis = {row.key: row for row in result["genre_kpis"].rows}
    assert kpis["genres"].values == (2.0,)
    assert "capitals" in kpis["genres"].detail
    options = filter_options(factory)
    assert options.genres == (("Rock", 5), ("Pop", 1))
    # The bar's drill-down opens every spelling.
    rock = next(row for row in result["tracks_by_genre"].rows if row.label == "Rock")
    assert rock.drill is not None
    facet = AnalyticsFacet(**rock.drill["facet"])
    assert _drilled(engine, AnalyticsSlice(AnalyticsFilters(), facet)) == 5
    assert _drilled(engine, AnalyticsSlice(AnalyticsFilters(genres=("Rock",)))) == 5


def test_top_artists_are_labelled_with_their_most_common_spelling(tmp_path: Path) -> None:
    rows = [
        _tracks(1, None, artist="ABBA"),
        _tracks(2, None, artist="Abba"),
        _tracks(3, None, artist="Abba"),
        _tracks(4, None, artist="Abba"),
        _tracks(5, None, artist="QUEEN"),
        _tracks(6, None, artist="queen"),
    ]
    engine, _root = _library(tmp_path, rows)
    factory = create_session_factory(engine)
    for metrics in (["top_artists"], ["top_artists", "artists_by_decade", "albums_by_genre"]):
        result = compute_metrics(factory, metrics).by_id()["top_artists"]
        assert [(row.key, row.label, row.values[0]) for row in result.rows] == [
            ("abba", "Abba", 4.0),
            ("queen", "QUEEN", 2.0),
        ], metrics


def test_folder_groups_take_the_most_common_spelling() -> None:
    key = "c:\\music\\rock"
    groups = _folder_groups(
        [
            (key, "C:\\Music\\ROCK", None, 10.0, 1),
            (key, "C:\\Music\\Rock", None, 20.0, 2),
            ("c:\\music\\pop", "C:\\Music\\Pop", None, 5.0, 1),
        ]
    )
    assert sorted(groups) == [
        ("c:\\music\\pop", "C:\\Music\\Pop", 5.0, 1.0),
        (key, "C:\\Music\\Rock", 30.0, 3.0),
    ]


@pytest.mark.skipif(os.path.normcase("A") == "A", reason="paths fold case on Windows only")
def test_storage_by_folder_labels_a_folder_as_most_of_its_paths_spell_it(tmp_path: Path) -> None:
    rows = [
        {"relative": "ROCK/a.mp3", "size_bytes": 1_000},
        {"relative": "Rock/b.mp3", "size_bytes": 1_000},
        {"relative": "Rock/c.mp3", "size_bytes": 1_000},
    ]
    engine, root = _library(tmp_path, rows)
    factory = create_session_factory(engine)
    result = compute_metrics(factory, ["storage_by_folder"]).metrics[0]
    assert [(row.label, row.values[0]) for row in result.rows] == [(str(root / "Rock"), 3_000.0)]
    folders = dict(filter_options(factory).folders)
    assert folders[str(root / "Rock")] == 3


# ---- junk genres --------------------------------------------------------------------------------
JUNK_ROWS = [
    _tracks(1, "BadMusic", album="One", artist="Band"),
    _tracks(2, "BadMusic", album="One", artist="Band"),
    _tracks(3, "Rock", album="One", artist="Band"),
    _tracks(4, "badmusic", album="Two", artist="Band"),
    _tracks(5, None, album="Two", artist="Band"),
    _tracks(6, "Rock", album="Three", artist="Band"),
]


def test_a_junk_genre_counts_as_no_genre_in_every_figure(tmp_path: Path) -> None:
    engine, _root = _library(tmp_path, JUNK_ROWS)
    factory = create_session_factory(engine)
    result = compute_metrics(factory, GENRE_METRICS).by_id()
    tracks = {row.key: row for row in result["tracks_by_genre"].rows}
    assert set(tracks) == {"Rock", ""}
    assert tracks[""].label == "No genre" and tracks[""].values == (4.0,)
    assert "3 tracks" in tracks[""].detail and "BadMusic" in tracks[""].detail
    # "One" has BadMusic twice and Rock once: a genre before none, so it is a Rock album.
    albums = {row.label: row.values[0] for row in result["albums_by_genre"].rows}
    assert albums == {"Rock": 2.0, "No genre": 1.0}
    kpis = {row.key: row for row in result["genre_kpis"].rows}
    assert kpis["genres"].values == (1.0,)
    assert kpis["tracks_without"].label == "Tracks with no genre"
    assert kpis["tracks_without"].values == (4.0,)
    assert kpis["tracks_without"].detail.startswith("66.7% of tracks")
    assert "3 with the junk genre" in kpis["tracks_without"].detail
    assert kpis["albums_without"].label == "Albums with no genre"
    assert kpis["albums_without"].values == (1.0,)
    assert kpis["albums_without"].detail == "33.3% of albums"
    missing = {row.key: row for row in result["missing_fields"].rows}["genre"]
    assert missing.values == (4.0,)
    assert missing.drill is not None and missing.drill["label"] == "No genre"
    assert result["missing_fields"].share(4.0) == result["tracks_by_genre"].share(4.0)
    options = filter_options(factory)
    assert options.genres == (("Rock", 2),)
    assert options.no_genre == 4
    assert options.document()["no_genre"] == 4


def test_the_no_genre_drill_downs_open_the_junk_tracks_too(tmp_path: Path) -> None:
    engine, _root = _library(tmp_path, JUNK_ROWS)
    factory = create_session_factory(engine)
    result = compute_metrics(factory, GENRE_METRICS).by_id()
    checked = 0
    for metric in GENRE_METRICS:
        for row in result[metric].rows:
            if not row.drill or row.drill.get("facet") is None:
                continue
            facet = AnalyticsFacet(**row.drill["facet"])
            if facet.dimension in {"genre", "missing"} and facet.value in {"", "genre"}:
                assert _drilled(engine, AnalyticsSlice(AnalyticsFilters(), facet)) == 4, metric
                checked += 1
            elif facet.dimension == "album_genre" and facet.value == "":
                # The tracks of the album with no genre ("Two").
                assert _drilled(engine, AnalyticsSlice(AnalyticsFilters(), facet)) == 2
                checked += 1
    assert checked >= 4
    # The filter row: "No genre" keeps the junk tracks; a junk genre by name is no genre.
    no_genre = AnalyticsFilters(genres=("",))
    kpis = compute_metrics(factory, ["library_kpis"], no_genre).metrics[0]
    assert kpis.rows[0].values == (4.0,)
    assert _drilled(engine, AnalyticsSlice(no_genre)) == 4
    named = AnalyticsFilters(genres=("BadMusic",))
    assert compute_metrics(factory, ["library_kpis"], named).metrics[0].rows[0].values == (0.0,)
    assert _drilled(engine, AnalyticsSlice(named)) == 0
    # The interfaces list the same tracks.
    operations = AnalyticsOperations(factory, document=lambda item: {"id": item.id})
    listed = operations.tracks(facet={"dimension": "genre", "value": ""})
    assert listed["total"] == 4


def test_the_junk_genres_follow_the_setting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine, _root = _library(tmp_path, [*JUNK_ROWS, _tracks(7, "Noise", album="Four")])
    factory = create_session_factory(engine)
    with factory() as session:
        assert junk_genres_in(session) == DEFAULT_JUNK_GENRES
    monkeypatch.setattr(library_analytics, "junk_genres_in", lambda _session: ("Noise",))
    result = compute_metrics(factory, ["tracks_by_genre"]).metrics[0]
    tracks = {row.label: row.values[0] for row in result.rows}
    assert tracks == {"BadMusic": 3.0, "Rock": 2.0, "No genre": 2.0}
    slice_ = AnalyticsSlice(AnalyticsFilters(), AnalyticsFacet("genre", ""), junk_genres=("Noise",))
    assert _drilled(engine, slice_) == 2
    monkeypatch.setattr(library_analytics, "junk_genres_in", lambda _session: ())
    result = compute_metrics(factory, ["tracks_by_genre"]).metrics[0]
    assert {row.label: row.values[0] for row in result.rows}["No genre"] == 1.0
    assert result.rows[-1].detail == ""


def test_junk_genres_come_from_the_setting_or_the_default() -> None:
    assert junk_genres_of(None) == DEFAULT_JUNK_GENRES
    assert junk_genres_of(SimpleNamespace()) == DEFAULT_JUNK_GENRES
    assert junk_genres_of(SimpleNamespace(junk_genres=["Noise", " Junk ", "", "Noise"])) == (
        "Noise",
        "Junk",
    )
    assert junk_genres_of(SimpleNamespace(junk_genres="Noise; Junk,")) == ("Noise", "Junk")
    assert junk_genres_of(SimpleNamespace(junk_genres=[])) == ()
    assert AnalyticsSlice().junk_genres == DEFAULT_JUNK_GENRES
    assert AnalyticsSlice(junk_genres=(" Noise ", "")).junk_genres == ("Noise",)
    with pytest.raises(TypeError):
        AnalyticsSlice(junk_genres=["Noise"])  # type: ignore[arg-type]
