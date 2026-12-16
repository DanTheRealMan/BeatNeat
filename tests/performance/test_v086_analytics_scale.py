"""0.8.6: every Analytics tab of an 18,000-track library reads in well under a second.

The library is the library statistics scale test's (``test_library_statistics_scale``): 18,000
tracks in 1,500 albums by 1,200 artists under two roots, 300 genre spellings, 1950-2025, mostly
MP3 with FLAC and AAC, 2,000 cover decisions, 400 duplicate fingerprint groups and 6,000
committed file Applies, plus one statistics snapshot. Each tab is read twice (the desktop reads a
tab once when it is shown; the second read is the warm one) with and without filters, and Home's
library health once. Measured here on Windows: every tab under 0.3 s (Overview, the largest,
about 0.28 s; filtered under 0.2 s), Home's health about 0.06 s, the filter choices about 0.2 s.
The bound leaves room for a loaded machine.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
from tests.performance.test_library_statistics_scale import TRACKS, _library

from beatneat.application.library_analytics import (
    TABS,
    compute_tab,
    filter_options,
    read_home_health,
)
from beatneat.application.library_statistics import LibraryStatisticsService
from beatneat.db.engine import create_database, create_session_factory
from beatneat.domain.analytics import AnalyticsFilters

pytestmark = pytest.mark.performance

TAB_BOUND_SECONDS = 2.0
CLOCK = datetime(2026, 11, 8, 12, 0, tzinfo=UTC)


def test_every_tab_of_eighteen_thousand_tracks_reads_well_under_two_seconds(
    tmp_path: Path,
) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    _library(engine, tmp_path)
    factory = create_session_factory(engine)
    LibraryStatisticsService(factory, clock=lambda: CLOCK).take("daily")
    filters = AnalyticsFilters(
        folders=(str(tmp_path / "Music"),),
        genres=("Genre 1", "genre 2", "Genre 7"),
        year_from=1970,
        year_to=1999,
    )
    timings: dict[str, float] = {}
    for tab in TABS:
        for label, chosen in ((tab.tab, None), (f"{tab.tab} (filtered)", filters)):
            elapsed = []
            for _attempt in range(2):
                started = time.perf_counter()
                result = compute_tab(factory, tab.tab, chosen, now=CLOCK)
                elapsed.append(time.perf_counter() - started)
            assert [item.metric for item in result.metrics] == list(tab.metrics)
            timings[label] = max(elapsed)
    overview = compute_tab(factory, "overview", now=CLOCK).by_id()
    assert overview["library_kpis"].rows[0].values[0] == TRACKS
    started = time.perf_counter()
    health = read_home_health(factory, now=CLOCK)
    timings["home health"] = time.perf_counter() - started
    assert health.tracks == TRACKS
    started = time.perf_counter()
    options = filter_options(factory)
    timings["filter choices"] = time.perf_counter() - started
    assert len(options.genres) == 150 and options.folders
    for label, seconds in timings.items():
        print(f"{label}: {seconds * 1000:.0f} ms")
    slow = {label: seconds for label, seconds in timings.items() if seconds >= TAB_BOUND_SECONDS}
    assert slow == {}
