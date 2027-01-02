"""The filtered count shares the chart worker, including on a large collection."""

import time
from pathlib import Path

import pytest
from pytestqt.qtbot import QtBot
from tests.performance.test_v0911_proof_large_library import Beats, _turns
from tests.unit.application.library_analytics_support import normalized
from tests.unit.application.library_statistics_support import add_root

from beatneat.application.library_analytics import FilterOptions, compute_tab
from beatneat.db.engine import create_database, create_session_factory
from beatneat.domain.analytics import AnalyticsFilters
from beatneat.messages import display_number
from beatneat.ui.analytics_workspace import AnalyticsWorkspace
from beatneat.ui.appearance import appearance_stylesheet
from beatneat.ui.fonts import register_bundled_fonts

pytestmark = pytest.mark.performance


def test_filtering_three_hundred_thousand_tracks_leaves_the_window_its_turns(
    qtbot: QtBot, tmp_path: Path
) -> None:
    assert register_bundled_fonts().complete
    engine = create_database(tmp_path / "inventory.sqlite3")
    folder = tmp_path / "Tracks"
    add_root(engine, folder)
    with engine.begin() as connection:
        connection.exec_driver_sql(
            """
            WITH RECURSIVE tracks(n) AS (
                SELECT 1 UNION ALL SELECT n+1 FROM tracks WHERE n < 300000
            )
            INSERT INTO inventory_records (
                path, normalized_path, filename, size_bytes, modified_time_ns, status,
                discovered_at, artwork_count, metadata_state, fingerprint_state,
                provider_lookup_state, identification_state, recording_confidence_band,
                release_confidence_band, review_state, candidate_count, genre, year
            )
            SELECT printf(?, n), printf(?, n), printf('sample-%06d.mp3', n), 1000000+n, n,
                   'ok', '2026-10-03 12:00:00.000000', 0, 'read', 'not_started', 'not_started',
                   'not_started', 'unmatched', 'unmatched', 'not_ready', 0,
                   CASE WHEN n%2=0 THEN 'Folk' ELSE 'Jazz' END, 1995
            FROM tracks
            """,
            (str(folder / "sample-%06d.mp3"), normalized(folder / "sample-%06d.mp3")),
        )
    factory = create_session_factory(engine)
    workspace = AnalyticsWorkspace(
        lambda tab, filters: compute_tab(factory, tab, filters),
        lambda: FilterOptions((), (), None),
    )
    qtbot.addWidget(workspace)
    workspace.setStyleSheet(appearance_stylesheet("midnight", "medium"))
    workspace.resize(1050, 800)
    workspace.show()
    # Let Qt paint the empty window before applying the first filter. Use the
    # native event loop throughout the read, including building and laying out cards.
    _turns(100)
    try:
        with Beats() as beats:
            workspace.set_filters(AnalyticsFilters(genres=("Folk",)))
            assert workspace.reading_status()
            deadline = time.monotonic() + 80
            while workspace.reading or not workspace.page("overview").complete_built:
                _turns(20)
                assert time.monotonic() < deadline
            _turns(50)
        assert workspace.track_count.text() == f"{display_number(150000)} tracks"
        assert beats.longest < 0.25, (beats.longest, beats.hardest)
    finally:
        workspace.shutdown()
        engine.dispose()
