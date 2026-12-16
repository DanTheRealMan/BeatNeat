"""0.8.8: Analytics at production's shape, an eighth of its rows, stays bounded.

A production-size library (190,660 tracks, 13.8 GB) took 2 to 16 s per Analytics tab and 73 s for
Providers. ``analytics_scale_library.build_library`` writes production's row counts times
``SCALE`` (1/8: 23,833 tracks with 3 KB of fingerprint text each, 83,420 file and 49,786 artwork
journal events with 1 to 2 KB payloads, 68,688 provider lookups, 89,575 requests and 60,222
cached answers of 4 KB, about 0.7 GB) with the real indexes and planner statistics. The reads
are linear in the Library's tracks and logarithmic in the journals and the provider tables.

On a copy of the production database (12.85 GB, warm file cache) the tabs read in 0.6 to 1.7 s
(0.8.7: 2.9 to 23.6 s; Providers 15.3 s, now 1.1 s). Measured with ``scripts/measure_analytics.py``
on a full-scale build (``scale=1.0``, 5.7 GB, on
Windows, warm file cache; the fastest to the slowest of several runs, the slowest with the machine
busy with a test matrix), 0.8.6 then 0.8.8: Overview 11.6 s -> 1.1 to 2.2 s, Collection 6.4 ->
1.3 to 1.9, Formats 8.1 -> 0.7 to 1.2, Lengths 5.7 -> 0.7 to 1.1, Time 4.9 -> 0.8 to 1.2, Genres
8.1 -> 0.9 to 1.2, Artists & albums 8.1 -> 1.1 to 1.9, Health 8.0 -> 1.2 to 1.7, Changes 12.1 ->
0.6 to 0.8, Plex 0.02 -> 0.02, Providers 8.0 -> 0.7 to 0.9, Home's health 1.6 -> 0.1. Here, at an
eighth, every tab reads in about 0.1 to 0.25 s; the bound (1 s a tab, 0.5 s for Home's health)
fails reads that scan the inventory once per figure or read every journal row (0.8.6: about 1.5 s
for Overview and for Changes at this scale) and leaves room for a loaded runner. The
structure is held too: one statement reads the tracks per tab, and the journal, lookup and cache
tables are read through their indexes only.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, event
from tests.performance.analytics_scale_library import build_library, counts

from beatneat.application.library_analytics import (
    METRICS,
    TABS,
    compute_tab,
    filter_options,
    read_home_health,
)
from beatneat.db.engine import create_session_factory
from beatneat.domain.analytics import AnalyticsFilters

pytestmark = pytest.mark.performance

SCALE = 1 / 8
TAB_BOUND_SECONDS = 1.0
HOME_BOUND_SECONDS = 0.5
CLOCK = datetime(2026, 11, 9, 12, 0, tzinfo=UTC)
_INDEXED_ONLY = (
    "file_transaction_events",
    "artwork_transaction_events",
    "provider_lookup_jobs",
    "provider_cache_entries",
)


@pytest.mark.timeout(600)
def test_every_tab_at_production_shape_reads_within_its_bound(tmp_path: Path) -> None:
    engine = build_library(tmp_path / "inventory.sqlite3", scale=SCALE, clock=CLOCK)
    expected = counts(SCALE)
    factory = create_session_factory(engine)
    statements = _recorded(engine)
    options = filter_options(factory)
    folder = next(path for path, _count in options.folders[2:])
    filter_sets = (
        ("", AnalyticsFilters()),
        (" (folder)", AnalyticsFilters(folders=(folder,))),
        (" (genre)", AnalyticsFilters(genres=(options.genres[0][0],))),
    )
    timings: dict[str, float] = {}
    for suffix, filters in filter_sets:
        for tab in TABS:
            if suffix and not any(METRICS[metric].filtered for metric in tab.metrics):
                continue
            elapsed = []
            for _attempt in range(2):
                statements.clear()
                started = time.perf_counter()
                result = compute_tab(factory, tab.tab, filters, now=CLOCK)
                elapsed.append(time.perf_counter() - started)
            assert [item.metric for item in result.metrics] == list(tab.metrics)
            reads = [sql for sql, _parameters in statements if "inventory_records" in sql]
            library = any(METRICS[metric].filtered for metric in tab.metrics)
            assert len(reads) == (1 if library else 0), tab.tab
            timings[tab.tab + suffix] = min(elapsed)
    overview = compute_tab(factory, "overview", now=CLOCK).by_id()
    tracks = overview["library_kpis"].rows[0].values[0] or 0
    # Hidden and unavailable files are not the Library.
    assert expected["tracks"] * 0.97 < tracks < expected["tracks"]
    started = time.perf_counter()
    health = read_home_health(factory, now=CLOCK)
    timings["home health"] = time.perf_counter() - started
    assert health.has_snapshot and sum(count for _monday, count in health.weekly_changes) > 0
    for label, seconds in sorted(timings.items()):
        print(f"{label}: {seconds * 1000:.0f} ms")
    slow = {
        label: seconds
        for label, seconds in timings.items()
        if seconds >= (HOME_BOUND_SECONDS if label == "home health" else TAB_BOUND_SECONDS)
    }
    assert slow == {}
    _assert_indexed_only(engine, factory)


def _recorded(engine: Engine) -> list[tuple[str, Any]]:
    statements: list[tuple[str, Any]] = []

    @event.listens_for(engine, "before_cursor_execute")
    def _record(_conn: Any, _cursor: Any, statement: str, parameters: Any, *_args: Any) -> None:
        statements.append((statement, parameters))

    return statements


def _assert_indexed_only(engine: Engine, factory: Any) -> None:
    statements = _recorded(engine)
    for tab in ("changes", "providers"):
        compute_tab(factory, tab, now=CLOCK)
    read_home_health(factory, now=CLOCK)
    with engine.connect() as connection:
        for sql, parameters in statements:
            if not sql.lstrip().upper().startswith(("SELECT", "WITH")):
                continue
            for row in connection.exec_driver_sql("EXPLAIN QUERY PLAN " + sql, parameters or ()):
                detail = str(row[3])
                for table in _INDEXED_ONLY:
                    if detail.startswith(f"SCAN {table}"):
                        assert "COVERING INDEX" in detail, (detail, sql)
