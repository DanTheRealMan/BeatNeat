"""Read-only measurement: how long each Analytics figure takes on a database (0.8.8).

Opens an inventory database strictly read-only (SQLite ``file:<path>?mode=ro`` and ``PRAGMA
query_only=ON``) on the bundled SQLite library, without opening the automation service, running
migrations or writing anything, and times:

* every metric of ``application/library_analytics.METRICS`` on its own;
* every tab (its metrics in one read, as the desktop and ``analytics.metrics`` read them);
* Home's library health (``read_home_health``) and the filter row's choices (``filter_options``);

with no filter, under one folder of the Folders filter and under one genre of the Genres filter
(the largest folder below the first root and the most common genre unless ``--folder`` and
``--genre`` name others). Every SQL statement slower than ``--plan-threshold`` seconds (default
0.3) is printed with its ``EXPLAIN QUERY PLAN``.

Usage: ``uv run python scripts/measure_analytics.py <inventory.sqlite3> [--folder <path>]
[--genre <name>] [--repeat 2] [--plan-threshold 0.3] [--tabs-only] [--immutable]
[--json <report.json>]``. ``--immutable`` adds ``immutable=1`` for a copy of a database that
nothing writes to while it is measured.

The report (stdout, and ``--json``) lists each read's time (the fastest and the slowest of
``--repeat`` reads, and the first, the coldest), how many statements it ran, and the slow ones with
their plans. A read's time includes fetching its rows; a statement's time is SQLite's until the
first row. The process makes one connection per
read and closes it; the database's own files are never written (``mode=ro``), and the bundled
library's self-test runs in the system's temporary folder, not beside the database.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool

from beatneat.application.library_analytics import (
    METRICS,
    TABS,
    compute_metrics,
    filter_options,
    read_home_health,
)
from beatneat.db import sqlite_library
from beatneat.db.folded_text import register_folding_functions
from beatneat.domain.analytics import AnalyticsFilters


def connect_read_only(database: Path, *, immutable: bool = False) -> Any:
    """A connection that cannot write: ``mode=ro`` and ``PRAGMA query_only``; ``immutable`` adds
    ``immutable=1`` (a copy nothing changes: SQLite opens no journal, log or lock beside it)."""

    module = sqlite_library.dbapi()
    query = "mode=ro&immutable=1" if immutable else "mode=ro"
    connection = module.connect(
        f"{database.resolve().as_uri()}?{query}", uri=True, timeout=30, check_same_thread=False
    )
    register_folding_functions(connection)  # the names' key, as the application's own connections
    connection.execute("PRAGMA query_only=ON")
    if int(connection.execute("PRAGMA query_only").fetchone()[0]) != 1:
        connection.close()
        raise RuntimeError("SQLite did not accept PRAGMA query_only.")
    return connection


@dataclass(slots=True)
class Statement:
    sql: str
    parameters: Any
    seconds: float


@dataclass(slots=True)
class Recorder:
    """The statements of the read in progress, with their times."""

    statements: list[Statement] = field(default_factory=list)
    _started: list[float] = field(default_factory=list)

    def before(self, *_arguments: Any) -> None:
        self._started.append(time.perf_counter())

    def after(
        self,
        _connection: Any,
        _cursor: Any,
        statement: str,
        parameters: Any,
        _context: Any,
        _executemany: bool,
    ) -> None:
        started = self._started.pop() if self._started else time.perf_counter()
        self.statements.append(Statement(statement, parameters, time.perf_counter() - started))


def read_only_engine(database: Path, recorder: Recorder, *, immutable: bool = False) -> Engine:
    # NullPool: each read opens and closes its own connection (nothing is kept between reads,
    # as an API request); the operating system's file cache stays warm.
    engine = create_engine(
        "sqlite://",
        creator=lambda: connect_read_only(database, immutable=immutable),
        poolclass=NullPool,
    )
    event.listen(engine, "before_cursor_execute", recorder.before)
    event.listen(engine, "after_cursor_execute", recorder.after)
    return engine


@dataclass(slots=True)
class Timing:
    label: str
    filters: str
    seconds: list[float]
    statements: list[Statement]

    @property
    def slowest(self) -> float:
        return max(self.seconds)

    def document(self, threshold: float) -> dict[str, Any]:
        return {
            "read": self.label,
            "filters": self.filters,
            "seconds": [round(value, 4) for value in self.seconds],
            "statements": len(self.statements),
            "slow_statements": [
                {"seconds": round(item.seconds, 4), "sql": " ".join(item.sql.split())[:2000]}
                for item in self.statements
                if item.seconds >= threshold
            ],
        }


@contextmanager
def recording(recorder: Recorder) -> Iterator[list[Statement]]:
    recorder.statements = []
    captured: list[Statement] = []
    try:
        yield captured
    finally:
        captured.extend(recorder.statements)
        recorder.statements = []


def explain(database: Path, statement: Statement, *, immutable: bool = False) -> list[str]:
    connection = connect_read_only(database, immutable=immutable)
    try:
        parameters = statement.parameters
        if (
            isinstance(parameters, list | tuple)
            and parameters
            and isinstance(parameters[0], list | tuple)
        ):
            parameters = parameters[0]
        rows = connection.execute(
            "EXPLAIN QUERY PLAN " + statement.sql, parameters or ()
        ).fetchall()
    except Exception as exc:  # a plan is a diagnostic; report why it is missing
        return [f"(no plan: {type(exc).__name__}: {exc})"]
    finally:
        connection.close()
    depth: dict[int, int] = {0: -1}
    lines = []
    for node, parent, _unused, detail in rows:
        depth[node] = depth.get(parent, -1) + 1
        lines.append("  " * depth[node] + str(detail))
    return lines


def measure(
    label: str,
    filters_label: str,
    read: Callable[[], object],
    recorder: Recorder,
    repeat: int,
) -> Timing:
    seconds: list[float] = []
    statements: list[Statement] = []
    for _attempt in range(max(1, repeat)):
        with recording(recorder) as captured:
            started = time.perf_counter()
            read()
            seconds.append(time.perf_counter() - started)
        if not statements or sum(item.seconds for item in captured) > sum(
            item.seconds for item in statements
        ):
            statements = captured
    return Timing(label, filters_label, seconds, statements)


def choose_filters(
    factory: sessionmaker[Session], folder: str | None, genre: str | None
) -> tuple[AnalyticsFilters, AnalyticsFilters]:
    options = filter_options(factory)
    paths = [path for path, _count in options.folders]

    def below_another(path: str) -> bool:
        for other in paths:
            stem = other.rstrip("\\/")
            if (
                path != other
                and path.casefold().startswith(stem.casefold())
                and path[len(stem) : len(stem) + 1] in {"\\", "/"}
            ):
                return True
        return False

    chosen_folder = folder
    if chosen_folder is None:
        below = sorted(
            ((path, count) for path, count in options.folders if below_another(path)),
            key=lambda item: -item[1],
        )
        chosen_folder = below[0][0] if below else (paths[0] if paths else "")
    chosen_genre = genre if genre is not None else (options.genres[0][0] if options.genres else "")
    return AnalyticsFilters(folders=(chosen_folder,)), AnalyticsFilters(genres=(chosen_genre,))


def run(arguments: argparse.Namespace) -> dict[str, Any]:
    database = Path(arguments.database)
    if not database.is_file():
        raise SystemExit(f"No database at {database}.")
    # No folder: the bootstrap file beside the database is neither read nor written.
    status = sqlite_library.activate(None)
    recorder = Recorder()
    engine = read_only_engine(database, recorder, immutable=arguments.immutable)
    factory = sessionmaker(engine, expire_on_commit=False)
    with engine.connect() as connection:
        statistics = connection.exec_driver_sql(
            "SELECT 1 FROM sqlite_master WHERE name = 'sqlite_stat1'"
        ).first()
    now = datetime.now(UTC)
    threshold = float(arguments.plan_threshold)
    repeat = int(arguments.repeat)
    timings: list[Timing] = []
    started = time.perf_counter()
    options_timing = measure(
        "filter choices", "none", lambda: filter_options(factory), recorder, repeat
    )
    timings.append(options_timing)
    folder_filters, genre_filters = choose_filters(factory, arguments.folder, arguments.genre)
    filter_sets: Sequence[tuple[str, AnalyticsFilters]] = (
        ("none", AnalyticsFilters()),
        (f"folder {folder_filters.folders[0]}", folder_filters),
        (f"genre {genre_filters.genres[0]}", genre_filters),
    )
    timings.append(
        measure("home health", "none", lambda: read_home_health(factory, now=now), recorder, repeat)
    )

    def figures(metrics: Sequence[str], filters: AnalyticsFilters) -> Callable[[], object]:
        return lambda: compute_metrics(factory, metrics, filters, now=now)

    for filters_label, filters in filter_sets:
        for tab in TABS:
            timings.append(
                measure(
                    f"tab {tab.tab}", filters_label, figures(tab.metrics, filters), recorder, repeat
                )
            )
        for metric, spec in METRICS.items():
            if arguments.tabs_only or (filters_label != "none" and not spec.filtered):
                continue
            timings.append(
                measure(
                    f"metric {metric}", filters_label, figures((metric,), filters), recorder, repeat
                )
            )
    total = time.perf_counter() - started
    print(
        f"database {database} ({database.stat().st_size / 1024**3:.2f} GB), SQLite "
        f"{status.sqlite_version} ({status.module}), planner statistics "
        f"{'present' if statistics else 'absent'}, {repeat} read(s) each"
    )
    print(
        f"{'read':<42} {'filters':<30} {'fastest s':>9} {'slowest s':>9} {'first s':>8} "
        f"{'stmts':>5}"
    )
    for timing in timings:
        print(
            f"{timing.label:<42} {timing.filters[:30]:<30} {min(timing.seconds):>9.3f} "
            f"{timing.slowest:>9.3f} {timing.seconds[0]:>8.3f} {len(timing.statements):>5}"
        )
    explained: set[str] = set()
    for timing in timings:
        for statement in timing.statements:
            if statement.seconds < threshold or statement.sql in explained:
                continue
            explained.add(statement.sql)
            print()
            print(f"-- {statement.seconds:.3f} s in {timing.label} ({timing.filters})")
            print(" ".join(statement.sql.split())[:4000])
            for line in explain(database, statement, immutable=arguments.immutable):
                print("   " + line)
    print(f"\nmeasured in {total:.1f} s")
    report = {
        "database": str(database),
        "size_bytes": database.stat().st_size,
        "sqlite_version": status.sqlite_version,
        "sqlite_module": status.module,
        "planner_statistics": bool(statistics),
        "repeat": repeat,
        "measured_at": now.isoformat(),
        "timings": [timing.document(threshold) for timing in timings],
    }
    engine.dispose()
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("database", help="the inventory database (opened read-only)")
    parser.add_argument("--folder", help="the folder for the Folders filter")
    parser.add_argument("--genre", help="the genre for the Genres filter")
    parser.add_argument("--repeat", type=int, default=2, help="reads of each figure (default 2)")
    parser.add_argument(
        "--plan-threshold",
        type=float,
        default=0.3,
        help="print the plan of statements slower than this many seconds (default 0.3)",
    )
    parser.add_argument(
        "--tabs-only", action="store_true", help="time the tabs, not each metric on its own"
    )
    parser.add_argument(
        "--immutable",
        action="store_true",
        help="open with immutable=1 too (a copy nothing writes to while it is measured)",
    )
    parser.add_argument("--json", help="also write the report to this JSON file")
    arguments = parser.parse_args(argv)
    report = run(arguments)
    if arguments.json:
        Path(arguments.json).write_text(json.dumps(report, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
