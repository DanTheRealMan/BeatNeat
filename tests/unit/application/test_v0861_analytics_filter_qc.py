"""0.8.61 QC: every Analytics figure that opens a list opens exactly what it counted.

On a synthetic library with known values in every bucket (``analytics_qc_support``), each chart
and stat row is read, and each of its marks' drill-downs is listed the way the Library lists it
(``slice_from_drill``, the Library's own repository count). The count the figure shows must be
the count of the list: tracks for a track chart, bytes for a space chart, the albums or artists
among the listed tracks for an album or artist chart (``level``), the one track for a length.

Selecting tracks from the 1950s did not filter correctly. These tests cover dates the
year parser missed,
"No genre" counting tracks that have a genre, Storage by folder's nested roots, the length tiles'
bands, and album and artist charts that list tracks without saying how many albums or artists
they are (``test_album_and_artist_charts_open_their_albums_and_artists``).
"""

from __future__ import annotations

import os
import statistics
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, distinct, func, select
from tests.unit.application.analytics_qc_support import (
    EXPECTED_DECADES,
    EXPECTED_GENRES,
    EXPECTED_JUNK,
    EXPECTED_NO_GENRE,
    YEAR_CASES,
    qc_library,
)

from beatneat.application.library_analytics import (
    METRICS,
    MetricResult,
    compute_metrics,
    filter_options,
    spelling_key,
)
from beatneat.application.library_statistics import library_filter
from beatneat.db.analytics_expressions import (
    artist_key,
    genre_list,
    known_year,
    last_known_year,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository, _inventory_filter_expression
from beatneat.domain.analytics import (
    AnalyticsFacet,
    AnalyticsFilters,
    AnalyticsSlice,
    release_year,
    slice_from_drill,
)
from beatneat.domain.library import InventoryFilter

CLOCK = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)
# Every Library figure whose marks open a filtered list (the snapshot, journal, Plex and
# provider figures open Activity or a workspace, never a filtered list).
LIBRARY_FIGURES = tuple(
    spec.metric for spec in METRICS.values() if spec.source == "library" and spec.filtered
)


@pytest.fixture(scope="module")
def library(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Engine, tuple[Path, ...]]]:
    base = tmp_path_factory.mktemp("qc")
    engine = create_database(base / "inventory.sqlite3")
    roots = qc_library(engine, base)
    yield engine, roots
    engine.dispose()


@pytest.fixture(scope="module")
def figures(library: tuple[Engine, tuple[Path, ...]]) -> dict[str, MetricResult]:
    engine, _roots = library
    factory = create_session_factory(engine)
    return compute_metrics(factory, list(LIBRARY_FIGURES), now=CLOCK).by_id()


def opened(engine: Engine, analytics: AnalyticsSlice) -> dict[str, Any]:
    """What the Library lists for ``analytics``: its count (the repository's own, as the
    Library's count line reads it), bytes, albums, artists, lengths and genres."""

    factory = create_session_factory(engine)
    with factory() as session:
        base = library_filter(session)
        inventory_filter = InventoryFilter(
            scope_roots=base.scope_roots,
            scope_required=base.scope_required,
            include_unavailable=False,
            analytics=analytics,
        )
        repository = InventoryRepository(session)
        listed = repository.count(inventory_filter=inventory_filter)
        c = InventoryRecordModel
        where = _inventory_filter_expression(inventory_filter)
        rows = session.execute(
            select(c.id, c.size_bytes, c.duration_seconds, genre_list(c)).where(where)
        ).all()
        artists = session.scalar(select(func.count(distinct(artist_key(c)))).where(where))
        found = {
            "tracks": listed,
            "bytes": sum(int(row[1]) for row in rows),
            "albums": repository.count_level(inventory_filter=inventory_filter, level="albums"),
            "artists": repository.count_level(inventory_filter=inventory_filter, level="artists"),
            "artists_check": int(artists or 0),
            "ids": sorted(int(row[0]) for row in rows),
            "seconds": [float(row[2]) for row in rows if row[2] and row[2] > 0],
            "genre_lists": [row[3] for row in rows],
        }
    assert found["tracks"] == len(rows), "the Library's count is the number of its rows"
    assert found["artists"] == found["artists_check"]
    return found


def _check_mark(engine: Engine, result: MetricResult, row_index: int, drill: dict[str, Any]) -> str:
    """Assert one mark's drill-down lists what the mark counted; returns what was compared."""

    row = result.rows[row_index]
    value = row.values[0]
    unit = row.unit or result.unit
    analytics = slice_from_drill(drill, AnalyticsFilters())
    found = opened(engine, analytics)
    where = (result.metric, row.key, unit)
    if analytics.level in {"albums", "artists"}:
        assert unit == analytics.level, where
    if unit in {"tracks", "bytes", "albums", "artists"}:
        assert found[unit] == value, (where, found[unit], value)
    elif unit == "seconds":
        seconds = found["seconds"]
        if (drill.get("facet") or {}).get("dimension") == "track":
            assert found["tracks"] == 1 and seconds == [value], where
        elif row.key in {"average", "average_length"}:
            assert value is not None and abs(statistics.fmean(seconds) - value) < 1e-6, where
        elif row.key == "median":
            ordered = sorted(seconds)
            assert value == ordered[(len(ordered) - 1) // 2], where
        elif row.key == "playing_time":
            assert abs(sum(seconds) - (value or 0)) < 1e-6, where
        else:
            raise AssertionError(f"unchecked length figure {where}")
    elif unit == "genres":
        named = {
            spelling_key(str(genre))
            for document in found["genre_lists"]
            for genre in __import__("json").loads(document)
            if genre and str(genre).strip() and spelling_key(str(genre)) != "badmusic"
        }
        assert len(named) == value, where
    else:
        raise AssertionError(f"no list check for unit {unit!r} ({where})")
    return unit


@pytest.mark.parametrize("metric", LIBRARY_FIGURES)
def test_every_mark_of_the_figure_opens_exactly_what_it_counted(
    library: tuple[Engine, tuple[Path, ...]], figures: dict[str, MetricResult], metric: str
) -> None:
    engine, _roots = library
    result = figures[metric]
    checked = 0
    for index, row in enumerate(result.rows):
        drill = row.drill
        if not drill or drill.get("kind") != "library":
            continue
        _check_mark(engine, result, index, {**drill, "chart": result.title})
        checked += 1
    if result.drill is not None and result.drill.get("kind") == "library":
        # The card's own link: every track the figure covers.
        found = opened(engine, slice_from_drill(result.drill, AnalyticsFilters()))
        if result.total is not None and result.unit in {"tracks", "bytes"}:
            assert found[result.unit] == result.total, metric
    # Audio origin's stored verdicts open nothing; the duplicate tiles open Duplicates, whose
    # groups follow its own rules (test_the_duplicate_tiles_open_the_duplicates_workspace).
    without_list = {"audio_origin", "duplicate_kpis"}
    assert checked or metric in without_list, f"{metric} opened no list"
    if metric == "duplicate_kpis":
        assert {(row.drill or {}).get("workspace") for row in result.rows} == {"duplicates"}


def test_the_decades_hold_the_known_tracks_and_the_1950s_all_seven(
    library: tuple[Engine, tuple[Path, ...]], figures: dict[str, MetricResult]
) -> None:
    engine, _roots = library
    decades = {row.key: row.values[0] for row in figures["tracks_by_decade"].rows}
    # Each decade the dated tracks name; the technical tracks add 1960s to 2000s.
    for decade, count in EXPECTED_DECADES.items():
        if decade in {"1900", "1910", "1950"}:
            assert decades[decade] == count, decade
    assert decades["1950"] == 7
    # The 1950s bar opens exactly those seven, the date-only and odd-tag ones included.
    found = opened(engine, AnalyticsSlice(facet=AnalyticsFacet("decade", "1950"), label="1950s"))
    assert found["tracks"] == 7
    years = {row.key: row.values[0] for row in figures["tracks_by_year"].rows}
    assert years["1953"] == years["1956"] == years["1957"] == years["1958"] == 1


@pytest.mark.parametrize(("year", "date", "decade"), YEAR_CASES)
def test_the_python_and_sql_year_rules_agree(
    library: tuple[Engine, tuple[Path, ...]], year: int | None, date: str | None, decade: str
) -> None:
    engine, _roots = library
    last = last_known_year()
    expected = release_year(year, date, last)
    assert (str(expected // 10 * 10) if expected is not None else "unknown") == decade
    c = InventoryRecordModel
    with create_session_factory(engine)() as session:
        found = session.scalar(
            select(known_year(c)).where(
                c.year.is_(None) if year is None else c.year == year,
                c.date.is_(None) if date is None else c.date == date,
                c.filename.like("%Dated.mp3"),
            )
        )
    assert found == expected


def test_no_genre_counts_only_tracks_without_a_real_genre(
    library: tuple[Engine, tuple[Path, ...]], figures: dict[str, MetricResult]
) -> None:
    engine, _roots = library
    rows = {row.key: row for row in figures["tracks_by_genre"].rows}
    # Only the Genres-tab tracks have these spellings; the others add Rock (dated) and Jazz
    # and Pop (technical) on their own tracks, so compare the drill-downs, then the known parts.
    none = rows[""]
    assert (
        none.values[0]
        == opened(engine, AnalyticsSlice(facet=AnalyticsFacet("genre", "")))["tracks"]
    )
    with create_session_factory(engine)() as session:
        mixed = InventoryFilter(
            scope_roots=library_filter(session).scope_roots,
            scope_required=True,
            include_unavailable=False,
            text="genre.flac",
        )
        assert InventoryRepository(session).count(inventory_filter=mixed) == 13
    mixed_only = AnalyticsFilters(folders=(str(library[1][2] / "Genres"),))
    result = compute_metrics(
        create_session_factory(engine), ["tracks_by_genre"], mixed_only, now=CLOCK
    ).by_id()["tracks_by_genre"]
    counted = {spelling_key(row.label): row.values[0] for row in result.rows if row.key}
    assert counted == EXPECTED_GENRES
    no_genre = next(row for row in result.rows if row.key == "")
    assert no_genre.values[0] == EXPECTED_NO_GENRE
    assert f"Includes {EXPECTED_JUNK} tracks" in no_genre.detail
    options = filter_options(create_session_factory(engine))
    assert (
        options.no_genre == opened(engine, AnalyticsSlice(AnalyticsFilters(genres=("",))))["tracks"]
    )
    for genre, tracks in options.genres:
        assert (
            tracks == opened(engine, AnalyticsSlice(AnalyticsFilters(genres=(genre,))))["tracks"]
        ), genre


def test_storage_by_folder_bars_with_nested_roots_open_their_own_tracks(
    library: tuple[Engine, tuple[Path, ...]], figures: dict[str, MetricResult]
) -> None:
    engine, (outer, inner, _second) = library
    result = figures["storage_by_folder"]
    by_label = {row.label: row for row in result.rows}
    # The nested root's shows are its own bars, and the outer root's "Live" folder, which holds
    # the nested root, is a bar of its other tracks only (each track counts once). Before
    # 0.8.61 that bar opened every track below "Live", the nested root's too.
    assert str(inner / "Show 1") in by_label
    live = by_label[str(outer / "Live")]
    assert live.drill is not None and live.drill["facet"]["dimension"] == "top_folder"
    below = opened(engine, AnalyticsSlice(AnalyticsFilters(folders=(str(outer / "Live"),))))
    assert below["bytes"] > (live.values[0] or 0)
    direct = [row for row in result.rows if row.key.endswith("::direct")]
    assert {row.label for row in direct} == {
        f"Files directly in {outer}",
        f"Files directly in {inner}",
    }
    for row in result.rows:
        if row.drill is None:
            continue
        found = opened(engine, slice_from_drill(row.drill, AnalyticsFilters()))
        assert found["bytes"] == row.values[0], row.label


def test_folder_choices_count_every_track_below_them(
    library: tuple[Engine, tuple[Path, ...]],
) -> None:
    engine, (outer, inner, second) = library
    options = filter_options(create_session_factory(engine))
    counts = dict(options.folders)
    for folder in (str(outer), str(inner), str(second), str(outer / "Studio"), str(outer / "Live")):
        assert (
            counts[folder]
            == opened(engine, AnalyticsSlice(AnalyticsFilters(folders=(folder,))))["tracks"]
        ), folder
    assert counts[str(outer)] > counts[str(inner)] > 0


def test_the_length_tiles_open_the_tracks_they_describe(
    library: tuple[Engine, tuple[Path, ...]],
) -> None:
    engine, _roots = library
    result = compute_metrics(create_session_factory(engine), ["length_kpis"], now=CLOCK).by_id()[
        "length_kpis"
    ]
    tiles = {row.key: row for row in result.rows}
    longest, shortest = tiles["longest"], tiles["shortest"]
    assert longest.drill is not None and longest.drill["facet"]["dimension"] == "track"
    assert opened(engine, slice_from_drill(longest.drill, AnalyticsFilters()))["seconds"] == [
        longest.values[0]
    ]
    assert shortest.drill is not None
    assert opened(engine, slice_from_drill(shortest.drill, AnalyticsFilters()))["seconds"] == [
        shortest.values[0]
    ]
    # Average and median: the tracks with a length (the timed facet), not every track.
    average = opened(engine, slice_from_drill(tiles["average"].drill or {}, AnalyticsFilters()))
    untimed = tiles["unknown"].values[0] or 0
    everything = opened(engine, AnalyticsSlice())
    assert average["tracks"] == everything["tracks"] - untimed


def test_album_and_artist_charts_open_their_albums_and_artists(
    library: tuple[Engine, tuple[Path, ...]], figures: dict[str, MetricResult]
) -> None:
    """The 1950s of "Artists by first decade" (on Overview beside "Tracks by decade") lists
    every track of those artists, from every decade: what the chart counted is artists, and the
    drill-down now says so (``level``) so the Library counts them."""

    engine, _roots = library
    debut = {row.key: row for row in figures["artists_by_debut_decade"].rows}["1950"]
    assert debut.drill is not None and debut.drill["level"] == "artists"
    found = opened(engine, slice_from_drill(debut.drill, AnalyticsFilters()))
    assert found["artists"] == debut.values[0]
    tracks_1950s = {row.key: row for row in figures["tracks_by_decade"].rows}["1950"]
    assert found["tracks"] > (tracks_1950s.values[0] or 0), "their tracks from every decade"
    for metric in ("albums_by_decade", "albums_by_genre", "album_completeness", "compilations"):
        for row in figures[metric].rows:
            if row.drill is not None:
                assert row.drill["level"] == "albums", (metric, row.key)
    assert all(
        row.drill is None or row.drill["level"] == "tracks"
        for row in figures["tracks_by_decade"].rows
    )


def test_several_marks_open_the_tracks_of_any_of_them(
    library: tuple[Engine, tuple[Path, ...]], figures: dict[str, MetricResult]
) -> None:
    engine, _roots = library
    decades = {row.key: row for row in figures["tracks_by_decade"].rows}
    drill = {
        "kind": "library",
        "facets": [
            {"dimension": "decade", "value": "1950", "label": "1950s"},
            {"dimension": "decade", "value": "1960", "label": "1960s"},
        ],
        "label": "1950s, 1960s",
        "level": "tracks",
    }
    both = slice_from_drill(drill, AnalyticsFilters())
    assert both.facet_labels == ("1950s", "1960s") and len(both.by_dimension()["decade"]) == 2
    found = opened(engine, both)
    assert found["tracks"] == (decades["1950"].values[0] or 0) + (decades["1960"].values[0] or 0)
    # Different dimensions combine with AND: the 1950s files that are MP3s.
    mp3 = AnalyticsSlice(facets=(AnalyticsFacet("decade", "1950"), AnalyticsFacet("format", "mp3")))
    assert opened(engine, mp3)["tracks"] == 7
    flac = AnalyticsSlice(
        facets=(AnalyticsFacet("decade", "1950"), AnalyticsFacet("format", "flac"))
    )
    assert opened(engine, flac)["tracks"] == 0
    # Removing a facet keeps the others and their names.
    less = both.without_facet(AnalyticsFacet("decade", "1950"))
    assert less.facets == (AnalyticsFacet("decade", "1960"),) and less.facet_labels == ("1960s",)
    assert opened(engine, less)["tracks"] == decades["1960"].values[0]
    # Non-key dimensions combine the same way (two genres, two artists' first decades).
    genres = AnalyticsSlice(
        facets=(AnalyticsFacet("genre", "jazz"), AnalyticsFacet("genre", "pop"))
    )
    jazz = opened(engine, AnalyticsSlice(facet=AnalyticsFacet("genre", "jazz")))["ids"]
    pop = opened(engine, AnalyticsSlice(facet=AnalyticsFacet("genre", "pop")))["ids"]
    assert opened(engine, genres)["ids"] == sorted(set(jazz) | set(pop))


def test_a_slice_validates_its_facets_labels_and_level() -> None:
    one = AnalyticsSlice(facet=AnalyticsFacet("format", "mp3"), facet_labels=("MP3",))
    assert one.facets == (AnalyticsFacet("format", "mp3"),) and one.facet_labels == ("MP3",)
    assert one.document()["facets"] == [{"dimension": "format", "value": "mp3"}]
    repeated = AnalyticsSlice(
        facets=(AnalyticsFacet("format", "mp3"), AnalyticsFacet("format", "mp3"))
    )
    assert len(repeated.facets) == 1 and repeated.facet == AnalyticsFacet("format", "mp3")
    with pytest.raises(ValueError, match="tracks, albums or artists"):
        AnalyticsSlice(level="genres")
    with pytest.raises(ValueError, match="at most 256"):
        AnalyticsSlice(facets=tuple(AnalyticsFacet("year", str(1700 + n)) for n in range(257)))
    assert not AnalyticsSlice().active and one.active


def test_release_year_reads_tags_and_dates() -> None:
    assert release_year(1957, None, 2027) == 1957
    assert release_year(None, "1957-06-01", 2027) == 1957
    assert release_year(None, "8/6/2015", 2027) == 2015
    assert release_year(None, "July 27, 2010", 2027) == 2010
    assert release_year(0, "1953", 2027) == 1953
    assert release_year(57, None, 2027) is None
    assert release_year(2999, None, 2027) is None
    assert release_year(None, "Summer", 2027) is None
    assert release_year(None, "", 2027) is None


def test_the_library_year_column_shows_the_year_analytics_counts() -> None:
    from beatneat.ui.inventory_table_model import _year_of

    assert _year_of(None, "8/6/1956") == 1956
    assert _year_of(0, "1953") == 1953
    assert _year_of(57, None) == 57, "a tag that is not a year is still shown"
    assert _year_of(None, None) is None
    assert os.sep  # the module imports on every platform


@pytest.mark.parametrize("metric", LIBRARY_FIGURES)
def test_two_marks_of_any_figure_open_the_union_of_their_tracks(
    library: tuple[Engine, tuple[Path, ...]], figures: dict[str, MetricResult], metric: str
) -> None:
    """Every dimension a chart uses takes several values (the Library's multi-value filter).
    Headline tiles are not chart marks: each opens on its own and cannot be selected (their
    drill-downs name different dimensions)."""

    engine, _roots = library
    if figures[metric].form == "stats":
        pytest.skip(f"{metric} is a row of tiles, not a chart")
    drills = [
        row.drill
        for row in figures[metric].rows
        if row.drill is not None and row.drill.get("kind") == "library" and row.drill["facet"]
    ][:3]
    if len(drills) < 2:
        pytest.skip(f"{metric} has fewer than two marks that open tracks")
    singles = [
        opened(engine, slice_from_drill(drill, AnalyticsFilters()))["ids"] for drill in drills
    ]
    marks = [{**drill["facet"], "label": str(drill["label"])} for drill in drills]
    together = slice_from_drill(
        {"kind": "library", "facets": marks, "label": "", "level": drills[0]["level"]},
        AnalyticsFilters(),
    )
    assert len(together.by_dimension()) == 1, "one chart, one dimension"
    assert opened(engine, together)["ids"] == sorted(set().union(*singles)), metric


def test_genre_counts_hold_for_every_shape_of_genre_list(tmp_path: Path) -> None:
    """The genre count (0.8.61 follow-up: every entry counted once, then the tracks whose genres
    hold a comma corrected per track): JSON null, a number, empty and junk entries, a comma in
    one genre's name, two spellings of one genre and several genres each land where their
    drill-down lists them, in the chart and the filter menu alike."""

    from tests.unit.application.analytics_qc_support import _insert, _row
    from tests.unit.application.library_statistics_support import add_root

    engine = create_database(tmp_path / "inventory.sqlite3")
    root = tmp_path / "Music"
    add_root(engine, root)
    cases = (
        ("Rock", None),  # no genres list: the tag alone
        ("Rock", '["Rock"]'),
        (None, "[null]"),
        (None, "[1985]"),
        ("Pop", "[]"),  # an empty list: the tag
        ("BadMusic", '["BadMusic"]'),
        ("", '[""]'),
        ("Rock", '["Rock", "ROCK", "Jazz"]'),
        ("", '["", "BadMusic"]'),
        ("", '["", ""]'),
        ("Rock, Pop", None),  # a comma in the one genre's name
        ("Électro", '["Électro", "électro"]'),
    )
    _insert(
        engine,
        [
            _row(root / f"{index:02d}.mp3", index, genre=genre, genres=genres)
            for index, (genre, genres) in enumerate(cases)
        ],
    )
    result = compute_metrics(
        create_session_factory(engine), ["tracks_by_genre"], now=CLOCK
    ).by_id()["tracks_by_genre"]
    counted = {spelling_key(row.label): row.values[0] for row in result.rows if row.key}
    assert counted == {
        "rock": 3,
        "jazz": 1,
        "pop": 1,
        "1985": 1,
        "rock, pop": 1,
        "électro": 1,  # 0.9.12: "Électro" and "électro" are one genre
    }
    no_genre = next(row for row in result.rows if row.key == "")
    assert no_genre.values[0] == 5 and "Includes 2 tracks" in no_genre.detail
    for row in result.rows:
        if row.drill is not None:
            found = opened(engine, slice_from_drill(row.drill, AnalyticsFilters()))
            assert found["tracks"] == row.values[0], row.label
    options = filter_options(create_session_factory(engine))
    assert options.no_genre == 5
    assert {spelling_key(genre): tracks for genre, tracks in options.genres} == counted
    engine.dispose()


def test_the_reads_share_the_whole_librarys_genre_split(
    library: tuple[Engine, tuple[Path, ...]],
) -> None:
    """0.8.61 follow-up: a tab read without filters keeps the genre split for the filter menu
    and the other tabs (``SharedReads``), which then skip that part of their read; a filtered
    read neither uses nor keeps it, and ``clear`` (a write) drops it."""

    from sqlalchemy import event

    from beatneat.application.library_analytics import SharedReads, compute_tab

    engine, (outer, _inner, _second) = library
    factory = create_session_factory(engine)
    statements: list[str] = []

    def record(_conn: Any, _cursor: Any, statement: str, *_args: Any) -> None:
        statements.append(statement)

    alone = filter_options(factory)
    genres_alone = compute_tab(factory, "genres", now=CLOCK).by_id()["tracks_by_genre"]
    shared = SharedReads()
    event.listen(engine, "before_cursor_execute", record)
    try:
        compute_tab(factory, "overview", now=CLOCK, shared=shared)
        assert any("json_each" in statement for statement in statements)
        statements.clear()
        shared_options = filter_options(factory, shared=shared)
        track_reads = [statement for statement in statements if "inventory_records" in statement]
        assert len(track_reads) == 1
        assert "MATERIALIZED" not in track_reads[0]
        shared_genres = compute_tab(factory, "genres", now=CLOCK, shared=shared).by_id()
        assert not any("json_each" in statement for statement in statements), "split reused"
        statements.clear()
        filtered = AnalyticsFilters(folders=(str(outer),))
        compute_tab(factory, "genres", filtered, now=CLOCK, shared=shared)
        assert any("json_each" in statement for statement in statements), "filters read anew"
        statements.clear()
        shared.clear()
        filter_options(factory, shared=shared)
        assert any("json_each" in statement for statement in statements), "cleared"
    finally:
        event.remove(engine, "before_cursor_execute", record)
    assert shared_options == alone
    assert shared_genres["tracks_by_genre"].rows == genres_alone.rows
