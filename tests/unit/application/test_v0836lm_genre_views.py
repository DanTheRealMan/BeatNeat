"""0.8.36 part LM: Analytics, its filter row, its drill-downs, the Albums view and the genre
spelling counts treat a track as matching each of its genres (``inventory_records.genres``);
rows read before 0.8.36 (NULL) count their first genre, as before."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlalchemy import Engine, func, select, text
from tests.unit.application.library_analytics_support import seed_rows
from tests.unit.application.library_statistics_support import add_root

from beatneat.application.album_index import group_rows
from beatneat.application.genre_policy import library_genre_counts
from beatneat.application.library_analytics import compute_metrics, filter_options
from beatneat.application.library_statistics import library_filter
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import _inventory_filter_expression
from beatneat.domain.analytics import AnalyticsFacet, AnalyticsFilters, AnalyticsSlice
from beatneat.domain.genre_policy import junk_keys
from beatneat.domain.library import InventoryFilter


def _library(tmp_path: Path) -> Engine:
    engine = create_database(tmp_path / "inventory.sqlite3")
    root = tmp_path / "Music"
    add_root(engine, root)
    ids = seed_rows(
        engine,
        root,
        [
            {"relative": "A/One/01.mp3", "genre": "Soft Rock", "album": "One", "artist": "A"},
            {"relative": "A/One/02.mp3", "genre": "Soft Rock", "album": "One", "artist": "A"},
            {"relative": "B/Two/01.mp3", "genre": "BadMusic", "album": "Two", "artist": "B"},
            {"relative": "C/Three/01.mp3", "genre": "Pop", "album": "Three", "artist": "C"},
            {"relative": "D/Four/01.mp3", "genre": None, "album": "Four", "artist": "D"},
        ],
    )
    documents = {
        "A/One/01.mp3": '["Soft Rock","Folk Rock"]',
        "A/One/02.mp3": '["Soft Rock"]',
        "B/Two/01.mp3": '["BadMusic","Rock"]',
        # C: read before 0.8.36 (NULL): its first genre counts.
        "D/Four/01.mp3": "[]",
    }
    with engine.begin() as connection:
        for relative, document in documents.items():
            connection.execute(
                text("UPDATE inventory_records SET genres = :genres WHERE id = :id"),
                {"genres": document, "id": ids[relative]},
            )
    return engine


def _drilled(engine: Engine, slice_: AnalyticsSlice) -> int:
    with create_session_factory(engine)() as session:
        base = library_filter(session)
        inventory_filter = InventoryFilter(
            scope_roots=base.scope_roots,
            scope_required=base.scope_required,
            include_unavailable=False,
            analytics=slice_,
        )
        return int(
            session.execute(
                select(func.count())
                .select_from(InventoryRecordModel)
                .where(_inventory_filter_expression(inventory_filter))
            ).scalar_one()
        )


def test_analytics_counts_each_genre_of_a_track(tmp_path: Path) -> None:
    engine = _library(tmp_path)
    factory = create_session_factory(engine)
    result = compute_metrics(factory, ["tracks_by_genre", "missing_fields"]).by_id()
    tracks = {row.label: row.values[0] for row in result["tracks_by_genre"].rows}
    assert tracks["Soft Rock"] == 2 and tracks["Folk Rock"] == 1
    assert tracks["Rock"] == 1 and tracks["Pop"] == 1
    folk = next(row for row in result["tracks_by_genre"].rows if row.label == "Folk Rock")
    assert folk.drill is not None
    assert (
        _drilled(engine, AnalyticsSlice(AnalyticsFilters(), AnalyticsFacet(**folk.drill["facet"])))
        == 1
    )
    assert _drilled(engine, AnalyticsSlice(AnalyticsFilters(genres=("Folk Rock",)))) == 1
    assert _drilled(engine, AnalyticsSlice(AnalyticsFilters(genres=("Rock",)))) == 1
    # No real genre: only the track without genres (a junk first genre beside Rock is not).
    assert _drilled(engine, AnalyticsSlice(AnalyticsFilters(genres=("",)))) == 1
    names = dict(filter_options(factory).genres)
    assert names.get("Folk Rock") == 1


def test_the_spelling_counts_count_each_genre(tmp_path: Path) -> None:
    engine = _library(tmp_path)
    with create_session_factory(engine)() as session:
        counts = library_genre_counts(session, junk_keys(["BadMusic"]))
    assert counts == {"Soft Rock": 2, "Folk Rock": 1, "Rock": 1, "Pop": 1}


def _album_row(index: int, genre: str | None, genres: str | None, *, album: str = "Live") -> Any:
    return (
        index,
        album,
        "Act",
        "Act",
        1977,
        None,
        genre,
        0,
        1,
        index,
        "",
        f"T{index}",
        "a.mp3",
        genres,
    )


def test_the_albums_view_counts_each_genre_of_a_track() -> None:
    entries, _ = group_rows(
        [
            _album_row(1, "Rock", '["Rock","Live Performance"]'),
            _album_row(2, "Rock", '["Rock","Live Performance"]'),
            _album_row(3, "Rock", None),
        ]
    )
    (entry,) = entries
    assert entry.genre == "Rock"
    # Two of three tracks carry the live-show genre beside Rock.
    assert entry.live_genre_tracks == 2
    # A row without the 14th column (as before 0.8.36) still groups.
    legacy, _ = group_rows([_album_row(1, "Pop", None)[:13]])
    assert legacy[0].genre == "Pop"
