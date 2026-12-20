"""0.8.37 (part LE, AUTO-13b): Analytics charts the embedded covers' sizes.

Cover facts store each read picture's width and height (0.8.14). Health > Cover sizes counts the
tracks with an embedded cover by its shorter side, from their *current* facts (a fact read from a
file that changed since is not counted as read), with how many have their size read; every bar
opens exactly its tracks in Library (the ``cover_size`` facet).
"""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import Engine, func, select, text
from tests.unit.application.library_analytics_support import seed_rows
from tests.unit.application.library_statistics_support import add_root

from beatneat.application.library_analytics import LEFT_OUT, METRICS, compute_metrics, tab
from beatneat.application.library_statistics import library_filter
from beatneat.db.cover_facts_repository import CoverFactsStore, FactEntry
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository, _inventory_filter_expression
from beatneat.domain.analytics import AnalyticsFacet, AnalyticsFilters, AnalyticsSlice
from beatneat.domain.cover_facts import CoverFacts
from beatneat.domain.library import InventoryFilter


def _picture(width: int, height: int) -> CoverFacts:
    return CoverFacts(
        status="picture",
        width=width,
        height=height,
        byte_count=1000,
        mime_type="image/jpeg",
        sha256=f"{width:032x}{height:032x}",
        fingerprint="0" * 16,
    )


def _library(tmp_path: Path) -> Engine:
    engine = create_database(tmp_path / "inventory.sqlite3")
    root = tmp_path / "Music"
    add_root(engine, root)
    names = [f"Artist/Album/{index:02d} Title.mp3" for index in range(9)]
    ids = seed_rows(
        engine,
        root,
        [
            {"relative": name, "artwork_count": 0 if index in {7, 8} else 1}
            for index, name in enumerate(names)
        ],
    )
    facts = {
        0: _picture(250, 250),  # under 300 px
        1: _picture(600, 280),  # the shorter side decides: under 300 px
        2: _picture(400, 400),
        3: _picture(1200, 1200),
        4: _picture(3000, 1600),
        5: CoverFacts(status="picture_unreadable", byte_count=10, sha256="a" * 64),
        # 6: an embedded cover whose size is not read yet
        7: CoverFacts(status="no_picture"),
        # 8: no cover and no facts
    }
    entries = [FactEntry(ids[names[index]], 1_000_000, 1, fact) for index, fact in facts.items()]
    CoverFactsStore(create_session_factory(engine)).put_many(entries)
    return engine


def _drilled(engine: Engine, value: str) -> int:
    factory = create_session_factory(engine)
    with factory() as session:
        base = library_filter(session)
        inventory_filter = InventoryFilter(
            scope_roots=base.scope_roots,
            scope_required=base.scope_required,
            include_unavailable=False,
            analytics=AnalyticsSlice(AnalyticsFilters(), AnalyticsFacet("cover_size", value)),
        )
        counted = session.execute(
            select(func.count()).where(_inventory_filter_expression(inventory_filter))
        ).scalar_one()
        listed = InventoryRepository(session).count(inventory_filter=inventory_filter)
    assert listed == counted
    return int(counted)


def test_the_cover_sizes_chart_counts_the_shorter_side_of_current_facts(tmp_path: Path) -> None:
    engine = _library(tmp_path)
    factory = create_session_factory(engine)
    result = compute_metrics(factory, ["cover_sizes"]).by_id()["cover_sizes"]
    values = {row.key: row.values[0] for row in result.rows}
    assert values == {
        "under_300": 2,
        "300_to_499": 1,
        "1000_to_1499": 1,
        "1500_and_over": 1,
        "unreadable": 1,
        "not_read": 1,
    }
    assert [row.label for row in result.rows][:2] == ["Under 300 px", "300 to 499 px"]
    assert all(row.other for row in result.rows if row.key in {"unreadable", "not_read"})
    assert result.subtitle == "Sizes read for 5 of 7 tracks with a cover (71.4%)"
    assert "Read cover facts" in result.note
    assert result.total is None  # a figure's total is the filtered tracks; this one is not
    # Every bar opens exactly its tracks.
    for row in result.rows:
        assert row.drill is not None and row.drill["facet"]["dimension"] == "cover_size"
        assert _drilled(engine, row.key) == row.values[0], row.key


def test_a_fact_of_a_file_changed_since_counts_as_not_read(tmp_path: Path) -> None:
    engine = _library(tmp_path)
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE inventory_records SET modified_time_ns = 2 "
                "WHERE filename IN ('00 Title.mp3', '03 Title.mp3')"
            )
        )
    result = compute_metrics(create_session_factory(engine), ["cover_sizes"]).by_id()
    values = {row.key: row.values[0] for row in result["cover_sizes"].rows}
    assert values["under_300"] == 1 and "1000_to_1499" not in values
    assert values["not_read"] == 3
    assert _drilled(engine, "not_read") == 3


def test_cover_resolution_is_no_longer_left_out_and_health_shows_the_chart() -> None:
    assert "Cover resolution" not in {name for name, _why in LEFT_OUT}
    assert "cover_sizes" in tab("health").metrics
    spec = METRICS["cover_sizes"]
    assert (spec.title, spec.form, spec.unit, spec.source) == (
        "Cover sizes",
        "bars",
        "tracks",
        "library",
    )
    assert InventoryRecordModel.__tablename__ == "inventory_records"
