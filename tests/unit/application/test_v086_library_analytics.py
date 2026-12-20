"""0.8.6: the Analytics figures, their filters and their drill-downs.

The figures are SQL aggregates over the Library (``application/library_analytics``); a bar's
drill-down lists the Library's tracks through the same expressions (``db/analytics_expressions``).
The tests hold the figures to the library statistics snapshots where both count the same thing,
and every bar of every Library figure, under several filter sets, to the tracks its drill-down
opens.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, distinct, event, func, select, text
from tests.unit.application.genre_history_support import Track, add_tracks
from tests.unit.application.library_analytics_support import seed_rows, varied_library
from tests.unit.application.library_statistics_support import (
    add_event,
    seed_fixture,
    unchecked_journals,
)

from beatneat.application.library_analytics import (
    LEFT_OUT,
    METRICS,
    TAB_IDS,
    TABS,
    MetricResult,
    catalog_document,
    change_total,
    changes_per_week,
    compute_metrics,
    compute_tab,
    filter_options,
    read_home_health,
)
from beatneat.application.library_statistics import LibraryStatisticsService, library_filter
from beatneat.db.analytics_expressions import album_key, artist_key
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.repositories import InventoryRepository, _inventory_filter_expression
from beatneat.domain.analytics import (
    AnalyticsFacet,
    AnalyticsFilters,
    AnalyticsSlice,
    facet_from_document,
    filters_from_document,
)
from beatneat.domain.library import InventoryFilter

CLOCK = datetime(2026, 11, 9, 12, 0, tzinfo=UTC)


def _engine(tmp_path: Path) -> Engine:
    return create_database(tmp_path / "inventory.sqlite3")


# ---- the domain ---------------------------------------------------------------------------------
def test_filters_validate_and_round_trip_their_documents() -> None:
    filters = AnalyticsFilters(
        folders=(" C:\\Music\\Rock ",), genres=("Rock", " rock", ""), year_from=1970, year_to=1979
    )
    assert filters.folders == ("C:\\Music\\Rock",)
    assert filters.genres == ("Rock", "rock", "")
    assert filters.active
    assert filters_from_document(filters.document()) == filters
    assert not AnalyticsFilters().active
    assert filters_from_document(None) == AnalyticsFilters()
    assert filters.document()["year_by"] == "release"
    for basis in ("release", "original", "added", "played"):
        all_years = AnalyticsFilters(year_by=basis)
        assert not all_years.active
        assert all_years.for_library() == AnalyticsFilters()
        assert all_years.document()["year_by"] == basis
    played = AnalyticsFilters(year_by="played", year_from=1991, genres=("Jazz",))
    assert played.for_library() == AnalyticsFilters(genres=("Jazz",))
    for bad in (
        {"year_by": None},
        {"year_by": "published"},
        {"year_by": ["release"]},
        {"year_from": 1990, "year_to": 1980},
        {"year_from": 1700},
        {"year_from": "1980"},
        {"genres": "Rock"},
        {"folders": [""]},
        {"colour": "blue"},
        {"genres": ["x" * 2_000]},
        {"genres": [f"g{index}" for index in range(65)]},
    ):
        with pytest.raises(ValueError):
            filters_from_document(bad)


def test_facets_name_one_dimension_and_value() -> None:
    assert AnalyticsFacet("format", " flac ").value == "flac"
    assert facet_from_document({"dimension": "decade", "value": "1980"}) == AnalyticsFacet(
        "decade", "1980"
    )
    assert facet_from_document(None) is None
    for dimension, value in (("colour", "x"), ("missing", "mood"), ("track", "abc")):
        with pytest.raises(ValueError):
            AnalyticsFacet(dimension, value)
    with pytest.raises(ValueError):
        facet_from_document({"dimension": "format", "value": "mp3", "extra": 1})
    slice_ = AnalyticsSlice(AnalyticsFilters(genres=("Rock",)), AnalyticsFacet("format", "mp3"))
    assert slice_.active and slice_.document()["facet"] == {"dimension": "format", "value": "mp3"}
    with pytest.raises(TypeError):
        InventoryFilter(analytics="format=mp3")  # type: ignore[arg-type]


def test_every_tab_names_known_metrics_and_the_catalogue_says_what_is_left_out() -> None:
    assert TAB_IDS == (
        "overview",
        "collection",
        "formats",
        "lengths",
        "time",
        "genres",
        "artists",
        "health",
        "changes",
        "plex",
        "providers",
    )
    shown = {metric for item in TABS for metric in item.metrics}
    assert shown == set(METRICS), "every metric is on a tab, and every tab metric exists"
    catalog = catalog_document()
    assert [item["tab"] for item in catalog["tabs"]] == list(TAB_IDS)
    assert {item["metric"] for item in catalog["metrics"]} == set(METRICS)
    assert len(catalog["left_out"]) == len(LEFT_OUT) >= 5
    for spec in METRICS.values():
        assert spec.title[:1].isupper() and not spec.title.endswith(".")
        assert spec.description.endswith(".")
    # The documented example figures are there.
    for metric in (
        "tracks_by_format",
        "changes_by_month",
        "tracks_by_length",
        "albums_by_genre",
        "artists_by_decade",
    ):
        assert metric in METRICS


# ---- the figures agree with the snapshots -------------------------------------------------------
def test_the_figures_agree_with_the_statistics_snapshot(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    seed_fixture(engine, tmp_path)
    factory = create_session_factory(engine)
    snapshot = LibraryStatisticsService(factory, clock=lambda: CLOCK).take("manual").row
    metrics = (snapshot.payload or {})["metrics"]
    result = compute_metrics(factory, list(METRICS), now=CLOCK).by_id()

    def values(metric: str) -> dict[str, float]:
        return {row.key: row.values[0] or 0 for row in result[metric].rows}

    kpis = values("library_kpis")
    assert kpis["tracks"] == metrics["tracks"] == 6
    assert kpis["albums"] == metrics["albums"]
    assert kpis["artists"] == metrics["artists"]
    assert kpis["size"] == metrics["total_bytes"]
    assert kpis["playing_time"] == pytest.approx(metrics["total_duration_seconds"])
    assert kpis["average_length"] == pytest.approx(metrics["average_duration_seconds"])
    assert values("tracks_by_format") == metrics["formats"]["counts"]
    assert values("bytes_by_format") == metrics["formats"]["bytes"]
    assert values("tracks_by_bitrate") == {
        key: value for key, value in metrics["bitrate_bands"].items() if value
    }
    assert values("tracks_by_length") == {
        key: value for key, value in metrics["lengths"].items() if value
    }
    decades = {key: value for key, value in values("tracks_by_decade").items() if key != "unknown"}
    assert decades == metrics["decades"]["tracks"]
    assert values("tracks_by_decade")["unknown"] == metrics["decades"]["unknown_tracks"]
    assert values("albums_by_decade") == metrics["decades"]["albums"]
    assert values("artists_by_decade") == metrics["decades"]["artists"]
    identification = values("identification")
    assert identification == metrics["identification"]["identification_states"]
    covers = values("covers")
    assert covers["embedded"] == metrics["covers"]["embedded"]
    assert covers["embedded"] + covers["reviewed"] == metrics["covers"]["with_cover"]
    assert covers["none"] == metrics["covers"]["without_cover"]
    genres = {row.label: row.values[0] for row in result["tracks_by_genre"].rows if row.key}
    assert genres == metrics["genres"]["tracks"]
    album_genres = {row.label: row.values[0] for row in result["albums_by_genre"].rows if row.key}
    assert album_genres == metrics["genres"]["albums"]
    duplicates = values("duplicate_kpis")
    assert duplicates["groups"] == metrics["duplicates"]["groups"] == 1
    assert duplicates["extra_copies"] == metrics["duplicates"]["extra_copies"] == 1
    assert duplicates["reclaimable"] == 31_000_000
    assert values("audio_check") == metrics["integrity"]


def test_the_hand_checked_library_reads_as_expected(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    seed_fixture(engine, tmp_path)
    result = compute_metrics(create_session_factory(engine), list(METRICS), now=CLOCK).by_id()
    rows = {metric: {row.key: row for row in item.rows} for metric, item in result.items()}
    # "Album One" (Rock) and "Hits" (Pop beats Rock 2 to 1): one album each.
    assert {key: row.values[0] for key, row in rows["albums_by_genre"].items()} == {
        "Pop": 1,
        "Rock": 1,
    }
    assert result["albums_by_genre"].total == 2
    assert rows["tracks_by_genre"][""].label == "No genre"
    assert rows["tracks_by_genre"][""].other
    assert rows["compilations"]["various_artists"].values == (1,)
    assert rows["missing_fields"]["year"].values == (1,)
    assert rows["missing_fields"]["cover"].values == (4,)
    assert rows["length_kpis"]["longest"].values == (3_000.0,)
    assert rows["length_kpis"]["shortest"].values == (59.0,)
    assert rows["length_kpis"]["median"].values == (400.0,)
    assert rows["length_kpis"]["unknown"].values == (1,)
    longest = result["longest_tracks"].rows[0]
    assert longest.label == "Long Mix" and longest.drill is not None
    # 1975 (Artist A), 1988 (Band B's date) and 1991 (Band C's earliest).
    assert {key: row.values[0] for key, row in rows["artists_by_debut_decade"].items()} == {
        "1970": 1,
        "1980": 1,
        "1990": 1,
    }
    assert result["tracks_by_year"].rows[0].key == "1975"
    assert result["tracks_by_year"].rows[-1].key == "2001"
    assert result["tracks_by_year"].note == "1 tracks have no year."
    assert {key: row.values[0] for key, row in rows["lossless_share"].items()} == {
        "lossless": 3,
        "lossy": 3,
    }
    # Snapshot charts say plainly that there is no history yet.
    for metric in ("library_size_over_time", "health_over_time", "backlog_over_time"):
        assert result[metric].note.startswith("Not enough history yet")
    assert not result["provider_lookups"].rows


# ---- drill-downs agree with the bars ------------------------------------------------------------
def _drilled(engine: Engine, filters: AnalyticsFilters, facet: AnalyticsFacet | None) -> Any:
    factory = create_session_factory(engine)
    with factory() as session:
        base = library_filter(session)
        inventory_filter = InventoryFilter(
            scope_roots=base.scope_roots,
            scope_required=base.scope_required,
            include_unavailable=False,
            analytics=AnalyticsSlice(filters, facet),
        )
        where = _inventory_filter_expression(inventory_filter)
        c = InventoryRecordModel
        row = session.execute(
            select(
                func.count(),
                func.coalesce(func.sum(c.size_bytes), 0),
                func.count(distinct(album_key(c))),
                func.count(distinct(artist_key(c))),
            ).where(where)
        ).one()
        listed = InventoryRepository(session).count(inventory_filter=inventory_filter)
    assert listed == row[0], "the Library's own count of the drill-down"
    return {"tracks": row[0], "bytes": row[1], "albums": row[2], "artists": row[3]}


_FILTER_SETS = (
    AnalyticsFilters(),
    AnalyticsFilters(genres=("rock",)),
    AnalyticsFilters(genres=("ÉLECTRO", "")),
    AnalyticsFilters(year_from=1970, year_to=1999),
    AnalyticsFilters(folders=("{root}/Artist 03",), genres=("Jazz",)),
)


@pytest.mark.parametrize("filters_index", range(len(_FILTER_SETS)))
def test_every_bar_opens_exactly_its_tracks(tmp_path: Path, filters_index: int) -> None:
    engine = _engine(tmp_path)
    roots = varied_library(engine, tmp_path)
    template = _FILTER_SETS[filters_index]
    filters = AnalyticsFilters(
        folders=tuple(folder.replace("{root}", str(roots[0])) for folder in template.folders),
        genres=template.genres,
        year_from=template.year_from,
        year_to=template.year_to,
    )
    _check_every_bar(engine, filters, minimum=60 if filters_index == 0 else 10)


def _check_every_bar(engine: Engine, filters: AnalyticsFilters, *, minimum: int) -> None:
    factory = create_session_factory(engine)
    metrics = [spec.metric for spec in METRICS.values() if spec.filtered]
    result = compute_metrics(factory, metrics, filters, now=CLOCK)
    checked = 0
    totals = _drilled(engine, filters, None)
    for item in result.metrics:
        if item.form == "stats":
            continue
        for row in item.rows:
            drill = row.drill
            if not drill or drill.get("kind") != "library" or drill.get("facet") is None:
                continue
            facet = AnalyticsFacet(**drill["facet"])
            drilled = _drilled(engine, filters, facet)
            expected = row.values[0]
            unit = item.unit
            if item.metric == "longest_tracks":
                assert drilled["tracks"] == 1, row.label
            elif unit in {"tracks", "bytes", "albums", "artists"}:
                assert drilled[unit] == expected, (item.metric, row.key, drilled, expected)
            checked += 1
        if item.total is not None and item.unit in {"tracks", "bytes"}:
            assert item.total == totals[item.unit], item.metric
    assert checked > minimum


def test_every_filtered_bar_uses_the_same_year_as_its_library_tracks(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    factory = create_session_factory(engine)
    ids = add_tracks(
        factory,
        tmp_path / "Music",
        (
            Track("Band", None, "After", "Remaster", 2011, ("Rock",), added=2022),
            Track("Band", None, "Before", "Early pressing", 1973, ("Rock",), added=2020),
            Track("Band", None, "Else", "Later song", 2012, ("Jazz",), added=2022),
            Track("Band", None, "Demo", "Undated", None, ("Jazz",), added=2021),
        ),
    )
    with factory.begin() as session:
        for rank, (track, status, original) in enumerate(
            (
                (0, "applied", "1980"),
                (0, "applied", "1973-03-05"),
                (0, "proposed", "1950"),
                (1, "applied", "17xx"),
                (1, "applied", "1700"),
                (2, "proposed", "1973"),
                (3, "applied", "2999"),
            ),
            1,
        ):
            session.add(
                IdentificationCandidateModel(
                    id=f"candidate-{rank}",
                    inventory_record_id=ids[track],
                    provider="fixture",
                    title="Song",
                    artist="Band",
                    status=status,
                    rank=rank,
                    original_release_date=original,
                    confidence_score=1.0,
                    query_summary="synthetic",
                    retrieved_at=CLOCK,
                )
            )

    for basis, year, expected in (
        ("release", 1973, {"Early pressing"}),
        ("original", 1973, {"Early pressing", "Remaster"}),
        ("added", 2022, {"Remaster", "Later song"}),
    ):
        filters = filters_from_document({"year_by": basis, "year_from": year, "year_to": year})
        assert filters_from_document(filters.document()) == filters
        assert filters.for_library() == filters
        _check_every_bar(engine, filters, minimum=10)
        bar = compute_metrics(factory, ("tracks_by_format",), filters).metrics[0].rows[0]
        assert bar.values[0] == len(expected) and bar.drill
        facet = AnalyticsFacet(**bar.drill["facet"])
        with factory() as session:
            selection = InventoryFilter(analytics=AnalyticsSlice(filters, facet))
            titles = session.scalars(
                select(InventoryRecordModel.title).where(_inventory_filter_expression(selection))
            )
            assert set(titles) == expected
    assert (
        _drilled(engine, AnalyticsFilters(year_by="original", year_from=1973), None)["tracks"] == 3
    )
    assert _drilled(engine, AnalyticsFilters(year_by="added", year_to=2021), None)["tracks"] == 2


def test_the_filters_scope_every_library_figure(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    roots = varied_library(engine, tmp_path)
    factory = create_session_factory(engine)
    everything = compute_metrics(factory, ["library_kpis"], now=CLOCK).metrics[0]
    tracks = everything.rows[0].values[0]
    assert tracks == 480  # hidden, unavailable and outside rows are not the Library
    by_folder = compute_metrics(
        factory, ["library_kpis"], AnalyticsFilters(folders=(str(roots[1]),)), now=CLOCK
    ).metrics[0]
    assert by_folder.rows[0].values[0] == 240
    years = compute_metrics(
        factory,
        ["tracks_by_decade"],
        AnalyticsFilters(year_from=1980, year_to=1989),
        now=CLOCK,
    ).metrics[0]
    assert [row.key for row in years.rows] == ["1980"], "a year range leaves out unknown years"
    genres = compute_metrics(
        factory, ["tracks_by_genre"], AnalyticsFilters(genres=("ROCK", "")), now=CLOCK
    ).metrics[0]
    assert {row.key for row in genres.rows} == {"Rock", ""}, "ASCII case folds; none is ''"
    accented = compute_metrics(
        factory, ["tracks_by_genre"], AnalyticsFilters(genres=("Électro",)), now=CLOCK
    ).metrics[0]
    # SQLite folds only ASCII case, as the charts group: "électro" is its own genre.
    assert [row.label for row in accented.rows] == ["Électro"]
    # Journal and snapshot figures cover the whole Library and say so.
    for spec in METRICS.values():
        assert spec.filtered == (spec.source == "library")


def test_the_figures_never_write(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    varied_library(engine, tmp_path)
    statements: list[str] = []

    @event.listens_for(engine, "before_cursor_execute")
    def _record(_conn: Any, _cursor: Any, statement: str, *_args: Any) -> None:
        statements.append(statement.lstrip().split(None, 1)[0].upper())

    factory = create_session_factory(engine)
    for tab_id in TAB_IDS:
        compute_tab(factory, tab_id, AnalyticsFilters(genres=("Rock",)), now=CLOCK)
    filter_options(factory)
    read_home_health(factory, now=CLOCK)
    assert statements
    assert set(statements) <= {"SELECT", "BEGIN", "WITH", "PRAGMA"}, set(statements)


def test_filter_options_list_the_roots_their_folders_genres_and_years(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    roots = varied_library(engine, tmp_path)
    options = filter_options(create_session_factory(engine))
    paths = [path for path, _count in options.folders]
    # The roots first (as the Library lists them), then the folders below them.
    assert set(paths[:2]) == {str(roots[0]), str(roots[1])}
    assert dict(options.folders)[str(roots[0])] == 240
    assert str(roots[0] / "Artist 00") in paths[2:]
    assert all(count > 0 for _path, count in options.folders)
    assert {genre.casefold() for genre, _count in options.genres} >= {"rock", "pop", "jazz"}
    assert options.year_range is not None and options.year_range[0] >= 1955
    document = options.document()
    assert document["years"]["first"] == options.year_range[0]


# ---- changes from the journals ------------------------------------------------------------------
def _journal_engine(tmp_path: Path) -> Engine:
    engine = _engine(tmp_path)
    unchecked_journals(engine)
    return engine


def _event_at(
    engine: Engine,
    table: str,
    kind: str,
    event_type: str,
    operation: str,
    occurred: datetime,
    payload: str = "{}",
) -> None:
    add_event(engine, table, kind, event_type, operation, payload=payload)
    with engine.begin() as connection:
        connection.execute(
            text(f"UPDATE {table} SET occurred_at = :at WHERE operation_id = :operation"),
            {"at": occurred.strftime("%Y-%m-%d %H:%M:%S.%f"), "operation": operation},
        )


def test_changes_per_week_and_month_count_each_change_once(tmp_path: Path) -> None:
    engine = _journal_engine(tmp_path)
    # A Thursday noon, local time: the day before is this week, eight days before last week.
    now = datetime(2026, 11, 12, 12, 0).astimezone()
    this_week = (now - timedelta(days=1)).astimezone(UTC)
    last_week = (now - timedelta(days=8)).astimezone(UTC)
    # The journals are append-only: events are written in time order (0.8.8 counts a span of
    # time as a span of sequences).
    # A moved file is one change (its Apply), not two.
    _event_at(
        engine, "file_transaction_events", "file_apply", "TARGET_PROMOTED", "a" * 32, last_week
    )
    add_event(engine, "file_transaction_events", "file_apply", "COMMITTED", "a" * 32)
    with engine.begin() as connection:
        connection.execute(
            text("UPDATE file_transaction_events SET occurred_at = :at WHERE operation_id = :op"),
            {"at": last_week.strftime("%Y-%m-%d %H:%M:%S.%f"), "op": "a" * 32},
        )
    _event_at(
        engine, "artwork_transaction_events", "artwork_apply", "COMMITTED", "b" * 32, last_week
    )
    for index in range(3):
        _event_at(
            engine, "file_transaction_events", "file_apply", "COMMITTED", f"{index:032x}", this_week
        )
    _event_at(engine, "file_transaction_events", "file_undo", "COMMITTED", "c" * 32, this_week)
    _event_at(
        engine,
        "duplicate_recovery_events",
        "duplicate_remove",
        "COMPLETED",
        "d" * 32,
        this_week,
        payload='{"details": {"size_bytes": 5000000}}',
    )
    _event_at(engine, "file_transaction_events", "file_apply", "FAILED", "e" * 32, this_week)
    factory = create_session_factory(engine)
    with factory() as session:
        weeks = changes_per_week(session, now=now, weeks=4)
    assert [monday.weekday() for monday, _kinds in weeks] == [0, 0, 0, 0]
    assert [change_total(kinds) for _monday, kinds in weeks][-2:] == [2, 5]
    assert weeks[-2][1]["moves"] == 1
    result = compute_metrics(
        factory,
        ["changes_by_month", "change_kpis", "moves_by_month", "removals_by_month"],
        now=now,
    ).by_id()
    month = result["changes_by_month"].rows[-1]
    total = sum(value or 0 for row in result["changes_by_month"].rows for value in row.values)
    assert total == 7
    assert month.key == now.astimezone().strftime("%Y-%m")
    kpis = {row.key: row for row in result["change_kpis"].rows}
    assert kpis["last_30_days"].values == (7,)
    assert kpis["undo_rate"].values == (round(1 / 5 * 100, 2),)
    assert kpis["recycled"].values == (1,)
    assert kpis["reclaimed"].values == (5_000_000,)
    assert sum(row.values[0] or 0 for row in result["moves_by_month"].rows) == 1
    series = result["changes_by_month"].series
    assert [item.key for item in series] == ["tags", "renames", "covers", "other"]
    assert series[-1].other and series[0].drill == {
        "kind": "history",
        "tab": "file",
        "label": "File transactions",
    }


# ---- Home's library health ------------------------------------------------------------------
def test_home_health_reads_the_latest_snapshot_and_the_week_before(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    root = tmp_path / "Library"
    factory = create_session_factory(engine)
    health = read_home_health(factory, now=CLOCK)
    assert not health.has_snapshot and health.shares == ()
    assert len(health.weekly_changes) == 8
    seed_fixture(engine, tmp_path)
    service = LibraryStatisticsService(factory, clock=lambda: CLOCK - timedelta(days=8))
    service.take("daily")
    with engine.begin() as connection:
        connection.execute(text("UPDATE inventory_records SET identification_state = 'identified'"))
    seed_rows(engine, root, ({"relative": "Z/new.mp3", "artist": "New", "album": "New"},))
    LibraryStatisticsService(factory, clock=lambda: CLOCK).take("daily")
    health = read_home_health(factory, now=CLOCK)
    assert health.has_snapshot and health.baseline_complete
    assert health.tracks == 7
    shares = {share.key: share for share in health.shares}
    identified = shares["identified"]
    assert identified.count == 6 and identified.percent == pytest.approx(6 / 7 * 100)
    # 1 of 6 a week before, 6 of 7 now.
    assert identified.change_points == round(6 / 7 * 100 - 1 / 6 * 100, 1)
    assert [name for name, _count in health.formats] == ["flac", "mp3", "other"]
    assert dict(health.formats)["other"] == 1


def test_home_health_with_one_snapshot_has_no_trend(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    seed_fixture(engine, tmp_path)
    factory = create_session_factory(engine)
    LibraryStatisticsService(factory, clock=lambda: CLOCK).take("daily")
    health = read_home_health(factory, now=CLOCK)
    assert health.has_snapshot and health.baseline_at is None and not health.baseline_complete
    assert all(share.change_points is None for share in health.shares)


def test_snapshot_series_keep_the_last_snapshot_of_each_day(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    seed_fixture(engine, tmp_path)
    factory = create_session_factory(engine)
    for days, hours in ((2, 0), (1, 0), (1, -3), (0, 0)):
        moment = CLOCK - timedelta(days=days, hours=hours)
        LibraryStatisticsService(factory, clock=lambda moment=moment: moment).take("manual")
    result = compute_metrics(
        factory, ["library_size_over_time", "health_over_time", "backlog_over_time"], now=CLOCK
    ).by_id()
    size = result["library_size_over_time"]
    assert len(size.rows) == 3 and size.note == ""
    assert [row.key for row in size.rows] == sorted(row.key for row in size.rows)
    assert size.rows[-1].values == (6.0,)
    health = result["health_over_time"].rows[-1]
    assert health.values[0] == pytest.approx(round(1 / 6 * 100, 2))
    assert [item.key for item in result["backlog_over_time"].series] == [
        "review",
        "approved",
        "attention",
    ]


def test_unknown_metrics_and_tabs_are_refused(tmp_path: Path) -> None:
    factory = create_session_factory(_engine(tmp_path))
    with pytest.raises(ValueError, match="Unknown Analytics metric"):
        compute_metrics(factory, ["nope"])
    with pytest.raises(ValueError, match="Unknown Analytics tab"):
        compute_tab(factory, "nope")


def test_metric_documents_carry_shares_drills_and_units(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    seed_fixture(engine, tmp_path)
    result = compute_metrics(
        create_session_factory(engine), ["tracks_by_format", "library_kpis"], now=CLOCK
    )
    document = result.document()
    formats = document["metrics"][0]
    assert formats["metric"] == "tracks_by_format" and formats["filtered"] is True
    assert formats["rows"][0] == {
        "key": "flac",
        "label": "FLAC",
        "values": [3.0],
        "share": 0.5,
        "drill": {
            "kind": "library",
            "facet": {"dimension": "format", "value": "flac"},
            "label": "FLAC",
            # 0.8.61: what the figure counted (the Library counts the same among its rows).
            "level": "tracks",
        },
        "other": False,
        "unit": "tracks",
        "detail": "",
    }
    kpis = {row["key"]: row for row in document["metrics"][1]["rows"]}
    assert kpis["size"]["unit"] == "bytes" and kpis["average_length"]["unit"] == "seconds"
    assert isinstance(MetricResult, type)
    assert date.fromisoformat(document["read_at"][:10]) == CLOCK.date()
