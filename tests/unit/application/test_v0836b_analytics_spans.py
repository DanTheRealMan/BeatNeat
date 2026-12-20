"""Analytics' provider requests read in spans side by side (0.8.36, part RB, U-11).

The Providers tab took 3.6-6.7 s on a production copy (1,050,555 provider requests) and 45 s at
300,000 tracks, on one core: the requests of the last months were counted in one statement. A
long scan is now cut into spans of rowids, each read on a connection of its own on a thread
(SQLite runs a statement without the interpreter lock). The figures are those of one read.
"""

from __future__ import annotations

import random
import threading
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import event

from beatneat.application import library_analytics
from beatneat.application.library_analytics import compute_tab
from beatneat.db.engine import create_database, create_session_factory

CLOCK = datetime(2026, 11, 9, 12, 0, tzinfo=UTC)
STATUSES = ("succeeded", "no_match", "failed_retryable", "failed_terminal", "blocked", "queued")


def _requests(path: Path, count: int) -> Any:
    engine = create_database(path)
    generator = random.Random(836)
    start = CLOCK - timedelta(days=140)
    rows = []
    for number in range(count):
        moment = start + timedelta(seconds=number * (140 * 86_400 // count))
        status = generator.choice(STATUSES)
        http = generator.choice((200, 404, 429, 503, None))
        rows.append((f"r{number}", status, http, moment.strftime("%Y-%m-%d %H:%M:%S.%f")))
    raw = engine.raw_connection()
    try:
        raw.execute("PRAGMA foreign_keys=OFF")
        raw.execute(
            "INSERT INTO provider_lookup_jobs (id, fingerprint_id, provider, lookup_kind, "
            "lookup_key, request_summary, status, attempt_count, created_at, updated_at) "
            "VALUES ('1', 1, 'musicbrainz', 'recording', 'k', '{}', 'succeeded', 1, "
            "'2026-11-01', '2026-11-01')"
        )
        raw.executemany(
            "INSERT INTO provider_lookup_attempts (id, identification_run_id, "
            "provider_lookup_job_id, status, http_status, created_at) VALUES (?, 'run', '1', "
            "?, ?, ?)",
            rows,
        )
        raw.commit()
    finally:
        raw.close()
    return engine


def _figures(engine: Any) -> dict[str, Any]:
    result = compute_tab(create_session_factory(engine), "providers", now=CLOCK).by_id()
    return {
        metric: [(row.key, row.label, row.values) for row in result[metric].rows]
        for metric in ("provider_requests_by_month", "provider_errors")
    }


def test_the_requests_read_in_spans_count_as_one_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = _requests(tmp_path / "inventory.sqlite3", 6_000)
    monkeypatch.setattr(library_analytics, "SPAN_ROWS", 10**9)
    one_read = _figures(engine)
    assert sum(sum(v or 0 for v in row[2]) for row in one_read["provider_requests_by_month"]) > 0

    threads: set[str] = set()

    @event.listens_for(engine, "before_cursor_execute")
    def _record(_conn: Any, _cursor: Any, statement: str, *_args: Any) -> None:
        if "provider_lookup_attempts" in statement and "GROUP BY" in statement:
            threads.add(threading.current_thread().name)

    monkeypatch.setattr(library_analytics, "SPAN_ROWS", 500)
    monkeypatch.setattr(library_analytics, "SPAN_READERS", 4)
    assert _figures(engine) == one_read
    assert len(threads) >= 2 and all(name.startswith("analytics-span") for name in threads)


def test_the_spans_cover_every_rowid_once() -> None:
    for low, high, readers in ((1, 2, 8), (5, 1_000_005, 8), (0, 999, 3), (10, 10 + 7, 4)):
        spans = library_analytics._span_bounds(low, high, readers)
        assert spans[0][0] == low and spans[-1][1] == high
        assert all(a[1] == b[0] for a, b in pairwise(spans))
        assert len(spans) <= readers
