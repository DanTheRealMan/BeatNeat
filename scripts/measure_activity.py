"""Read-only measurement: how long the Activity workspace's reads take (0.8.9, Activity and Tools).

Opens an inventory database strictly read-only (SQLite ``mode=ro&immutable=1`` and ``PRAGMA
query_only``): no migrations, no ``AutomationService``, no ``-wal`` or ``-shm`` files and no
writes of any kind, so it can run on a backup snapshot while nothing else has it open. A
``-wal`` file beside the database is ignored (``immutable`` reads the main file only); the
report says so.

It times ``read_activity`` (``application/activity_feed``) for the default first page (the
``history.activity`` default of 200 rows) and the desktop's page (1,000 rows), each Activity
filter (Everything, File changes, Decisions, Duplicates, Plex, Tools, Scans) and one search,
each at 200 and at 1,000 rows, and then ``history.activity.detail`` (``find_entry`` and
``read_activity_detail``, as the operation does) for the newest few rows and the newest
batch, single-file write and decision group. It prints the timings, the row counts, the
phases of the default read and what it read (journal heads, decisions, batch intents,
sources and members). ``--json`` prints the same as JSON.

Every read is cold by default: the process's cache of committed writes' facts
(``activity_feed.clear_fact_cache``) is emptied before it, as in a process that has not read
Activity yet. ``--warm`` keeps the cache from read to read, as the desktop and the automation
server do after their first read.

Usage: ``uv run python scripts/measure_activity.py --database <inventory.sqlite3>
[--query "the"] [--details 3] [--repeat 1] [--warm] [--json]``.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import statistics
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import SingletonThreadPool

from beatneat.application.activity_feed import (
    ACTIVITY_FILTERS,
    DEFAULT_ACTIVITY_LIMIT,
    MAX_ACTIVITY_LIMIT,
    ActivityFeed,
    clear_fact_cache,
    find_entry,
    read_activity,
    read_activity_detail,
)

DEFAULT_QUERY = "the"
DEFAULT_DETAILS = 3


def connect_read_only(database: Path) -> sqlite3.Connection:
    """The database opened read-only and immutable: no locks, no ``-wal``/``-shm``, no writes."""

    connection = sqlite3.connect(
        f"{database.resolve().as_uri()}?mode=ro&immutable=1",
        uri=True,
        timeout=30,
        check_same_thread=False,
    )
    connection.execute("PRAGMA query_only=ON")
    return connection


def read_only_session_factory(database: Path) -> sessionmaker[Session]:
    # One connection reused, as the application's pooled engine reuses its connections (a new
    # connection per session would add the schema load of a large database to every read).
    engine = create_engine(
        "sqlite://", creator=lambda: connect_read_only(database), poolclass=SingletonThreadPool
    )
    return sessionmaker(bind=engine, expire_on_commit=False)


def _timed[T](call: Callable[[], T], repeat: int, *, warm: bool) -> tuple[T, list[float]]:
    times: list[float] = []
    result: T | None = None
    for _ in range(repeat):
        if not warm:
            clear_fact_cache()
        started = time.perf_counter()
        result = call()
        times.append(time.perf_counter() - started)
    assert result is not None
    return result, times


def _read_row(
    name: str,
    session_factory: sessionmaker[Session],
    repeat: int,
    *,
    limit: int,
    activity_filter: str = "everything",
    query: str | None = None,
    warm: bool = False,
) -> tuple[dict[str, Any], ActivityFeed, dict[str, float]]:
    profile: dict[str, float] = {}

    def call() -> ActivityFeed:
        profile.clear()
        return read_activity(
            session_factory,
            limit=limit,
            activity_filter=activity_filter,
            query=query,
            profile=profile,
        )

    feed, times = _timed(call, repeat, warm=warm)
    row = {
        "read": name,
        "filter": activity_filter,
        "query": query,
        "limit": limit,
        "seconds": times[0],
        "seconds_all": times,
        "seconds_median": statistics.median(times),
        "rows": len(feed.entries),
        "matching_rows": int(profile.get("count.matching_rows", len(feed.entries))),
        "truncated": feed.truncated,
    }
    return row, feed, dict(profile)


def measure(
    database: Path,
    *,
    query: str = DEFAULT_QUERY,
    details: int = DEFAULT_DETAILS,
    repeat: int = 1,
    warm: bool = False,
) -> dict[str, Any]:
    """Every timing and count the report prints."""

    if not database.is_file():
        raise FileNotFoundError(f"No database at {database}.")
    session_factory = read_only_session_factory(database)
    reads: list[dict[str, Any]] = []
    default_row, default_feed, default_profile = _read_row(
        f"default page (history.activity, limit {DEFAULT_ACTIVITY_LIMIT})",
        session_factory,
        repeat,
        limit=DEFAULT_ACTIVITY_LIMIT,
        warm=warm,
    )
    reads.append(default_row)
    desktop_row, desktop_feed, _profile = _read_row(
        f"desktop page (limit {MAX_ACTIVITY_LIMIT})",
        session_factory,
        repeat,
        limit=MAX_ACTIVITY_LIMIT,
        warm=warm,
    )
    reads.append(desktop_row)
    # Each filter and the search at history.activity's default page, then at 1,000 rows.
    for page in (DEFAULT_ACTIVITY_LIMIT, MAX_ACTIVITY_LIMIT):
        for key, label in ACTIVITY_FILTERS:
            row, _feed, _profile = _read_row(
                f"filter {label} (limit {page})",
                session_factory,
                repeat,
                limit=page,
                activity_filter=key,
                warm=warm,
            )
            reads.append(row)
        search_row, _feed, _profile = _read_row(
            f"search {query!r} (limit {page})",
            session_factory,
            repeat,
            limit=page,
            query=query,
            warm=warm,
        )
        reads.append(search_row)

    detail_rows: list[dict[str, Any]] = []
    # The newest rows, and the newest batch, single-file write and decision group as well.
    chosen = list(default_feed.entries[: max(0, details)])
    for journal in ("bulk", "file", "decisions"):
        newest = next((entry for entry in desktop_feed.entries if entry.journal == journal), None)
        if details > 0 and newest is not None and newest not in chosen:
            chosen.append(newest)
    for entry in chosen:
        find_profile: dict[str, float] = {}
        if not warm:
            clear_fact_cache()
        started = time.perf_counter()
        found = find_entry(session_factory, entry.key, profile=find_profile)
        found_at = time.perf_counter()
        steps = tracks = 0
        if found is not None:
            detail = read_activity_detail(session_factory, found)
            steps, tracks = len(detail.steps), len(detail.tracks)
        finished = time.perf_counter()
        detail_rows.append(
            {
                "key": entry.key,
                "title": entry.title,
                "found": found is not None,
                "seconds": finished - started,
                "seconds_find": found_at - started,
                "seconds_detail": finished - found_at,
                "steps": steps,
                "tracks": tracks,
            }
        )

    counts = {
        name.removeprefix("count."): int(value)
        for name, value in default_profile.items()
        if name.startswith("count.")
    }
    phases = {
        name.removeprefix("seconds."): value
        for name, value in default_profile.items()
        if name.startswith("seconds.")
    }
    wal = database.with_name(database.name + "-wal")
    return {
        "database": str(database),
        "database_bytes": database.stat().st_size,
        "wal_ignored": wal.exists() and wal.stat().st_size > 0,
        "repeat": repeat,
        "warm": warm,
        "reads": reads,
        "details": detail_rows,
        "counts": counts,
        "phases": phases,
    }


def _report(result: dict[str, Any]) -> str:
    counts = result["counts"]
    lines = [
        f"Activity read timings (read-only, immutable): {result['database']}",
        "every read with the facts cache kept from read to read (--warm)"
        if result["warm"]
        else "every read cold (the facts cache emptied before each)",
        f"database {result['database_bytes'] / 1_048_576:,.1f} MB"
        + ("; a -wal file beside it was ignored" if result["wal_ignored"] else ""),
        "read by the default page: "
        f"{counts.get('journal_heads', 0):,} journal heads, "
        f"{counts.get('recent_decisions', 0):,} recent decisions "
        f"({counts.get('pending_approvals', 0):,} approvals not applied, "
        f"{counts.get('decision_applies', 0):,} looked up for their Applies), "
        f"{counts.get('decision_facts', 0):,} decisions behind single-file writes, "
        f"{counts.get('batches', 0):,} batch intents ({counts.get('batch_members', 0):,} "
        f"members), {counts.get('batch_sources', 0):,} batch sources and "
        f"{counts.get('member_facts', 0):,} batch members' facts",
        "rows: "
        f"{counts.get('changes', 0):,} file changes, {counts.get('decision_rows', 0):,} decision "
        f"groups, {counts.get('scan_rows', 0):,} scans, {counts.get('workflow_rows', 0):,} "
        f"workflow outcomes, {counts.get('tool_rows', 0):,} tool rows; "
        f"{counts.get('matching_rows', 0):,} matching",
        "",
        f"{'read':<48} {'seconds':>8} {'rows':>6} {'matching':>9}  truncated",
    ]
    for row in result["reads"]:
        seconds = f"{row['seconds']:.3f}"
        if result["repeat"] > 1:
            seconds = f"{row['seconds_median']:.3f}"
        lines.append(
            f"{row['read'][:48]:<48} {seconds:>8} {row['rows']:>6,} {row['matching_rows']:>9,}  "
            + ("yes" if row["truncated"] else "no")
        )
    if result["repeat"] > 1:
        lines.append(f"(median of {result['repeat']} reads each)")
    lines += ["", "history.activity.detail (find_entry + read_activity_detail):"]
    if not result["details"]:
        lines.append("  no rows")
    for row in result["details"]:
        lines.append(
            f"  {row['seconds']:.3f} s (find {row['seconds_find']:.3f} s, detail "
            f"{row['seconds_detail']:.3f} s): {row['tracks']:,} tracks, {row['steps']:,} steps; "
            f"{row['title'][:60]} [{row['key']}]"
        )
    lines += ["", "phases of the default page (seconds):"]
    for name, value in result["phases"].items():
        lines.append(f"  {name:<20} {value:.3f}")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--database", required=True, type=Path)
    parser.add_argument("--query", default=DEFAULT_QUERY, help="the search to time")
    parser.add_argument(
        "--details", type=int, default=DEFAULT_DETAILS, help="newest rows to read in detail"
    )
    parser.add_argument("--repeat", type=int, default=1, help="reads of each (median shown)")
    parser.add_argument(
        "--warm", action="store_true", help="keep the facts cache from read to read"
    )
    parser.add_argument("--json", action="store_true", help="print JSON instead of text")
    arguments = parser.parse_args(argv)
    if arguments.repeat < 1:
        parser.error("--repeat must be at least 1")
    result = measure(
        arguments.database,
        query=" ".join(arguments.query.split())[:200] or DEFAULT_QUERY,
        details=arguments.details,
        repeat=arguments.repeat,
        warm=arguments.warm,
    )
    if arguments.json:
        print(json.dumps(result, indent=2))
    else:
        print(_report(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
