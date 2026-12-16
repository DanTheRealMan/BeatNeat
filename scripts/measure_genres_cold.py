"""Time the first Genres over time read of a database file not in the operating system's cache.

Usage: ``uv run python scripts/measure_genres_cold.py <inventory.sqlite3>``.

Run it in a fresh process on a fresh copy made without the cache (``robocopy /J``, unbuffered),
so the read pays for every page it touches, as the first figure after a cold start does. It
prints the query plan of the one read of the tracks (a covering index scan once migration 0160
is applied), the read's own time and the first figure's. The file is opened read-only (``mode=ro``
and ``PRAGMA query_only``); nothing is stored between runs.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from measure_genres import factory_for

from beatneat.application.genre_history import reads
from beatneat.application.genre_history.cube import CUBES, read_rules, read_statement
from beatneat.domain.analytics import AnalyticsFilters


def main() -> int:
    database = Path(sys.argv[1])
    factory = factory_for(database, immutable=False)
    with factory() as session:
        rules = read_rules(session)
        statement = read_statement(session, AnalyticsFilters(), rules.junk)
        compiled = statement.compile(
            dialect=session.get_bind().dialect,
            compile_kwargs={"literal_binds": True, "render_postcompile": True},
        )
        plan = [
            str(row[-1])
            for row in session.connection().exec_driver_sql(f"EXPLAIN QUERY PLAN {compiled}")
        ]
    CUBES.clear()
    started = time.perf_counter()
    # The section's first view: the settings' year (the original release year by default).
    series = reads.read_series(factory)
    first = time.perf_counter() - started
    started = time.perf_counter()
    reads.read_flows(factory)
    second = time.perf_counter() - started
    report = {
        "plan": plan,
        "shared_read_seconds": series.version.seconds,
        "first_figure_seconds": round(first, 3),
        "next_figure_seconds": round(second, 3),
        "tracks": series.version.tracks,
    }
    print(json.dumps(report, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
