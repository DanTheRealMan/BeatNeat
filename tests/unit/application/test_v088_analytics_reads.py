"""0.8.8: the Analytics reads stay bounded on a large library.

Production (190,660 tracks, 13.8 GB) took 2 to 16 s per tab and 73 s for Providers: every figure
scanned the inventory on its own, the change figures read every journal row (and its payload) to
bucket it by local month, and the cache's freshness read every cached answer. Now one statement
reads the Library's tracks per read, the journals are counted by sequence spans from their
indexes, and the provider figures come from their indexes. The 0.8.6 tests
(``test_v086_library_analytics``) still hold every bar to its drill-down; these hold the reads'
shape.
"""

from __future__ import annotations

import random
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Never
from unittest.mock import Mock, call

import pytest
from sqlalchemy import Engine, event, text
from sqlalchemy.orm import sessionmaker
from tests.performance.analytics_scale_library import build_library
from tests.unit.application.library_analytics_support import seed_rows, varied_library
from tests.unit.application.library_statistics_support import unchecked_journals

from beatneat.application import library_analytics, volume_reachability
from beatneat.application.library_analytics import (
    METRICS,
    TABS,
    _boundaries,
    change_counts,
    changes_per_month,
    compute_metrics,
    compute_tab,
    filter_options,
    outcome_of,
    read_home_health,
)
from beatneat.application.playlist_copy_memory import MEMORY_PROVIDER
from beatneat.db.engine import create_database, create_session_factory
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.analytics_labels import display_result

CLOCK = datetime(2026, 11, 9, 12, 0, tzinfo=UTC)


@pytest.mark.parametrize("filesystem", ["cifs", "nfs4", "overlay", "fuse.sshfs", None])
def test_linux_analytics_maps_only_a_known_local_database(
    monkeypatch: pytest.MonkeyPatch, filesystem: str | None
) -> None:
    monkeypatch.setattr(library_analytics, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(library_analytics, "in_worker_process", lambda: True)
    monkeypatch.setattr(volume_reachability, "_PLATFORM", "linux")
    remote_or_unknown = (
        None
        if filesystem is None
        else f"44 43 0:51 / /mnt/Library rw - {filesystem} none rw\n".encode()
    )
    local_root = b"43 0 8:1 / / rw - ext4 /dev/sda1 rw\n"
    mountinfo = None if remote_or_unknown is None else local_root + remote_or_unknown
    monkeypatch.setattr(volume_reachability, "_read_linux_mountinfo", lambda: mountinfo)

    session = Mock()
    execute = session.connection.return_value.exec_driver_sql
    execute.return_value.all.return_value = [(0, "main", "/mnt/Library/library.sqlite3")]
    execute.return_value.scalar_one.return_value = 0

    with library_analytics._mapped(session):
        assert execute.call_args_list == [call("PRAGMA database_list")]

    mountinfo = local_root + b"44 43 8:1 /library /mnt/Library rw - ext4 /dev/sda1 rw\n"
    execute.reset_mock()
    with library_analytics._mapped(session):
        assert execute.call_args_list == [
            call("PRAGMA database_list"),
            call("PRAGMA mmap_size"),
            call(f"PRAGMA mmap_size={library_analytics.MMAP_LIMIT_BYTES}"),
        ]
    assert execute.call_args_list[-1] == call("PRAGMA mmap_size=0")


def _engine(tmp_path: Path) -> Engine:
    return create_database(tmp_path / "inventory.sqlite3")


@pytest.mark.parametrize("read_fails", [False, True])
def test_analytics_restores_the_mapping_on_the_connection_it_used(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, read_fails: bool
) -> None:
    engine = _engine(tmp_path)
    factory = create_session_factory(engine)
    monkeypatch.setattr(library_analytics, "in_worker_process", lambda: True)
    monkeypatch.setattr(library_analytics, "_local_database", lambda _connection: True)

    # Keep two distinct connections at the front of the pool. Returning the first and taking
    # another one to restore the setting would change both connections' original limits.
    with engine.connect() as first, engine.connect() as second:
        original = {
            connection.connection.driver_connection: connection.exec_driver_sql(
                f"PRAGMA mmap_size={limit}"
            ).scalar_one_or_none()
            for connection, limit in ((first, 128 * 1024), (second, 256 * 1024))
        }
    if not all(original.values()) or len(set(original.values())) != 2:
        pytest.skip("This SQLite build has no configurable memory mapping")

    metric = "tracks_by_format"
    if read_fails:

        def fail(*_args: object) -> Never:
            raise RuntimeError("synthetic Analytics read failed")

        monkeypatch.setitem(METRICS, metric, replace(METRICS[metric], compute=fail))
        with pytest.raises(RuntimeError, match="synthetic Analytics read failed"):
            compute_metrics(factory, [metric], now=CLOCK)
    else:
        compute_metrics(factory, [metric], now=CLOCK)

    with engine.connect() as first, engine.connect() as second:
        restored = {
            connection.connection.driver_connection: connection.exec_driver_sql(
                "PRAGMA mmap_size"
            ).scalar_one()
            for connection in (first, second)
        }
    assert restored == original


def _recorded(engine: Engine) -> list[tuple[str, Any]]:
    statements: list[tuple[str, Any]] = []

    @event.listens_for(engine, "before_cursor_execute")
    def _record(_conn: Any, _cursor: Any, statement: str, parameters: Any, *_args: Any) -> None:
        statements.append((statement, parameters))

    return statements


def test_analytics_leaves_the_callers_read_transaction_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = _engine(tmp_path)
    monkeypatch.setattr(library_analytics, "in_worker_process", lambda: True)
    monkeypatch.setattr(library_analytics, "_local_database", lambda _connection: True)
    statements = _recorded(engine)
    with engine.connect() as connection:
        connection.exec_driver_sql("BEGIN")
        factory = sessionmaker(bind=connection, join_transaction_mode="create_savepoint")

        compute_metrics(factory, ["tracks_by_format"], now=CLOCK)

        assert connection.connection.driver_connection.in_transaction
        assert all("mmap_size" not in statement for statement, _parameters in statements)


# ---- one read of the Library's tracks ------------------------------------------------------------
def test_each_tab_reads_the_library_tracks_in_one_statement(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    varied_library(engine, tmp_path)
    factory = create_session_factory(engine)
    statements = _recorded(engine)
    for tab in TABS:
        statements.clear()
        compute_tab(factory, tab.tab, now=CLOCK)
        reads = [sql for sql, _parameters in statements if "inventory_records" in sql]
        library = any(METRICS[metric].filtered for metric in tab.metrics)
        assert len(reads) == (1 if library else 0), (tab.tab, len(reads))
    # Every Library figure at once is still one statement.
    statements.clear()
    compute_metrics(factory, [metric for metric, spec in METRICS.items() if spec.filtered])
    assert sum("inventory_records" in sql for sql, _parameters in statements) == 1


def test_a_figure_reads_only_the_columns_it_needs(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    varied_library(engine, tmp_path)
    factory = create_session_factory(engine)
    statements = _recorded(engine)
    compute_metrics(factory, ["tracks_by_format"], now=CLOCK)
    (read,) = [sql for sql, _parameters in statements if "inventory_records" in sql]
    # No cover decision lookup, no fingerprint text, no pipeline column.
    assert "reviewer_decisions" not in read
    assert "fingerprint" not in read
    assert "identification_state" not in read
    statements.clear()
    compute_metrics(factory, ["covers"], now=CLOCK)
    (read,) = [sql for sql, _parameters in statements if "inventory_records" in sql]
    assert "reviewer_decisions" in read


def test_every_library_figure_reads_alike_alone_and_together(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    varied_library(engine, tmp_path)
    factory = create_session_factory(engine)
    library = [metric for metric, spec in METRICS.items() if spec.filtered]
    together = compute_metrics(factory, library, now=CLOCK).by_id()
    for metric in library:
        alone = compute_metrics(factory, [metric], now=CLOCK).metrics[0]
        # Sums of playing time may differ in the last digit with the order they are added in.
        assert _rounded(alone.document()) == _rounded(together[metric].document()), metric


def _rounded(value: Any) -> Any:
    if isinstance(value, float):
        return round(value, 6)
    if isinstance(value, dict):
        return {key: _rounded(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_rounded(item) for item in value]
    return value


def test_filter_options_read_the_tracks_once(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    roots = varied_library(engine, tmp_path)
    statements = _recorded(engine)
    options = filter_options(create_session_factory(engine))
    assert sum("inventory_records" in sql for sql, _parameters in statements) == 1
    folders = dict(options.folders)
    below = [path for path in folders if path not in {str(roots[0]), str(roots[1])}]
    # A root counts every track under it; its folders split them.
    assert folders[str(roots[0])] == sum(
        count
        for path, count in folders.items()
        if path.startswith(str(roots[0]) + "\\") or path.startswith(str(roots[0]) + "/")
    ) + (
        folders[str(roots[0])]
        - sum(
            count
            for path, count in folders.items()
            if path in below and Path(path).parent == roots[0]
        )
    )
    assert all(Path(path).parent in roots for path in below)


# ---- journals by sequence spans ------------------------------------------------------------------
def _journal_rows(engine: Engine, times: list[str], *, start: int = 1, gap: int = 3) -> list[int]:
    sequences = []
    with engine.begin() as connection:
        for index, occurred in enumerate(times):
            sequence = start + index * gap
            sequences.append(sequence)
            connection.execute(
                text(
                    "INSERT INTO file_transaction_events (sequence, operation_id, event_index, "
                    "transaction_kind, event_type, payload_document, occurred_at) VALUES (:seq, "
                    ":operation, 1, 'file_apply', 'COMMITTED', '{}', :at)"
                ),
                {"seq": sequence, "operation": f"{index:032x}", "at": occurred},
            )
    return sequences


def test_a_span_starts_at_the_first_event_at_or_after_its_time(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    unchecked_journals(engine)
    generator = random.Random(88)
    moment = datetime(2026, 1, 1, tzinfo=UTC)
    times = []
    for _index in range(300):
        # Several events can share a time; sequences have gaps.
        moment += timedelta(minutes=generator.choice((0, 0, 1, 5, 600)))
        times.append(moment.strftime("%Y-%m-%d %H:%M:%S.%f"))
    sequences = _journal_rows(engine, times, start=7, gap=generator.choice((1, 2, 5)))
    probes = sorted(
        {generator.choice(times) for _index in range(20)}
        | {"2025-12-31 00:00:00.000000", "2027-01-01 00:00:00.000000", times[0], times[-1]}
    )
    factory = create_session_factory(engine)
    with factory() as session:
        found = _boundaries(session, "file_transaction_events", probes)
        empty = _boundaries(session, "artwork_transaction_events", probes)
    for stamp, boundary in zip(probes, found, strict=True):
        expected = min(
            (sequence for sequence, at in zip(sequences, times, strict=True) if at >= stamp),
            default=sequences[-1] + 1,
        )
        # The first sequence at or after the span's start (a gap before it changes nothing).
        assert [s for s in sequences if s >= boundary] == [s for s in sequences if s >= expected]
    assert empty == [1] * len(probes)


def test_change_spans_split_the_journals_by_time(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    unchecked_journals(engine)
    now = datetime(2026, 11, 20, 12, 0).astimezone()
    months = [now - timedelta(days=days) for days in (95, 64, 33, 2)]
    _journal_rows(
        engine, [moment.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S.%f") for moment in months]
    )
    factory = create_session_factory(engine)
    with factory() as session:
        per_month = dict(changes_per_month(session, now=now, months=4))
        spans = change_counts(session, starts=(None, now - timedelta(days=30)))
        nothing = change_counts(session, starts=())
    assert [kinds.get("tags", 0) for kinds in per_month.values()] == [1, 1, 1, 1]
    assert spans == [{"tags": 3}, {"tags": 1}]
    assert nothing == []


def test_the_change_figures_never_read_a_journal_row_in_full(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    unchecked_journals(engine)
    _journal_rows(engine, ["2026-11-01 12:00:00.000000"])
    statements = _recorded(engine)
    factory = create_session_factory(engine)
    compute_tab(factory, "changes", now=CLOCK)
    read_home_health(factory, now=CLOCK)
    journal_reads = [
        sql
        for sql, _parameters in statements
        if "file_transaction_events" in sql or "artwork_transaction_events" in sql
    ]
    assert journal_reads
    for sql in journal_reads:
        assert "payload_document" not in sql
        assert "localtime" not in sql


# ---- providers -------------------------------------------------------------------------------
def _providers(engine: Engine, now: datetime) -> None:
    raw = engine.raw_connection()
    try:
        raw.execute("PRAGMA foreign_keys=OFF")
        jobs = (
            ("1", "musicbrainz", "succeeded"),
            ("2", "musicbrainz", "no_match"),
            ("3", "musicbrainz", "failed_retryable"),
            ("4", "acoustid", "queued"),
            ("5", "acoustid", "succeeded"),
        )
        for job_id, provider, status in jobs:
            raw.execute(
                "INSERT INTO provider_lookup_jobs (id, fingerprint_id, provider, lookup_kind, "
                "lookup_key, request_summary, status, attempt_count, created_at, updated_at) "
                "VALUES (?, 1, ?, 'recording', ?, '{}', ?, 1, '2026-11-01', '2026-11-01')",
                (job_id, provider, job_id, status),
            )
        this_month = now.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S.%f")
        long_ago = (now - timedelta(days=800)).astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S.%f")
        # Requests are appended in time order.
        attempts = (
            ("e", "failed_retryable", 429, long_ago),
            ("a", "succeeded", 200, this_month),
            ("b", "failed_retryable", 503, this_month),
            ("c", "failed_terminal", None, this_month),
            ("d", "no_match", 404, this_month),
        )
        for attempt_id, status, http_status, created in attempts:
            raw.execute(
                "INSERT INTO provider_lookup_attempts (id, identification_run_id, "
                "provider_lookup_job_id, status, http_status, created_at) VALUES (?, 'run', '1', "
                "?, ?, ?)",
                (attempt_id, status, http_status, created),
            )
        future = (now + timedelta(days=5)).astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S")
        past = (now - timedelta(days=5)).astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S")
        for provider, key, expires in (
            ("musicbrainz", "a", future),
            ("musicbrainz", "b", past),
            ("acoustid", "c", None),
        ):
            raw.execute(
                "INSERT INTO provider_cache_entries (provider, cache_key, payload, retrieved_at, "
                "expires_at) VALUES (?, ?, '{}', '2026-11-01', ?)",
                (provider, key, expires),
            )
        raw.commit()
    finally:
        raw.close()


def test_the_provider_figures_count_lookups_requests_and_the_cache(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    _providers(engine, CLOCK)
    result = compute_tab(create_session_factory(engine), "providers", now=CLOCK).by_id()

    def values(metric: str) -> dict[str, tuple[float | None, ...]]:
        return {row.key: row.values for row in result[metric].rows}

    assert values("provider_lookups") == {"musicbrainz": (3,), "acoustid": (2,)}
    assert result["provider_lookups"].rows[0].label == "MusicBrainz"
    assert values("provider_outcomes") == {
        "found": (2,),
        "no_match": (1,),
        "failed": (1,),
        "open": (1,),
    }
    outcomes = {row.key: row for row in result["provider_outcomes"].rows}
    assert outcomes["failed"].drill is not None and outcomes["open"].other
    assert result["provider_outcomes"].total == 5
    month = result["provider_requests_by_month"].rows[-1]
    assert month.values == (1, 1, 2)  # found, no match, failed (this month only)
    # Errors cover the same months: the failure 800 days ago is not read.
    assert values("provider_errors") == {"503": (1,), "none": (1,)}
    assert len(result["provider_requests_by_month"].rows) == 3
    assert values("provider_cache") == {"musicbrainz": (2,), "acoustid": (1,)}
    assert values("provider_cache_freshness") == {"fresh": (2,), "expired": (1,)}
    assert [outcome_of(status) for status in ("succeeded", "no_match", "blocked", "queued")] == [
        "found",
        "no_match",
        "failed",
        "open",
    ]


def test_what_beatneat_kept_about_playlist_copies_has_a_name(tmp_path: Path) -> None:
    """0.9.12: the nightly renewal keeps its last look among the answers of the providers."""

    engine = _engine(tmp_path)
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "INSERT INTO provider_cache_entries (provider, cache_key, payload, retrieved_at) "
            "VALUES (?, 'a', '{}', '2026-12-30')",
            (MEMORY_PROVIDER,),
        )
    found = compute_tab(create_session_factory(engine), "providers", now=CLOCK).by_id()
    (row,) = found["provider_cache"].rows
    assert (row.key, row.label) == (MEMORY_PROVIDER, "Playlist copies")
    for language in ("de", "fr", "es"):
        with using_catalog(load_catalog(language)):
            (shown,) = display_result(found["provider_cache"]).rows
        assert shown.label not in {MEMORY_PROVIDER, "Playlist copies"}


def test_an_empty_provider_tab_says_so(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    statements = _recorded(engine)
    result = compute_tab(create_session_factory(engine), "providers", now=CLOCK)
    for item in result.metrics:
        assert item.empty and item.note, item.metric
    assert sum("from provider_cache_entries" in sql.lower() for sql, _ in statements) == 1


# ---- the plans at the production shape ----------------------------------------------------------
_INDEXED_ONLY = (
    "file_transaction_events",
    "artwork_transaction_events",
    "provider_lookup_jobs",
    "provider_cache_entries",
)


@pytest.fixture(scope="module")
def production_shape(tmp_path_factory: pytest.TempPathFactory) -> Engine:
    """A small database with production's shape: the real indexes, planner statistics."""

    path = tmp_path_factory.mktemp("shape") / "inventory.sqlite3"
    return build_library(path, scale=0.004, clock=CLOCK, snapshot_days=3)


def test_provider_lookups_and_outcomes_share_a_single_covering_read(
    production_shape: Engine,
) -> None:
    recorded = _recorded(production_shape)
    compute_tab(create_session_factory(production_shape), "providers", now=CLOCK)
    reads = [
        (sql, parameters)
        for sql, parameters in recorded
        if "from provider_lookup_jobs" in sql.lower()
    ]
    assert len(reads) == 1, reads
    with production_shape.connect() as connection:
        sql, parameters = reads[0]
        plan = [
            row[3]
            for row in connection.exec_driver_sql("EXPLAIN QUERY PLAN " + sql, parameters or ())
        ]
    assert any("COVERING INDEX" in step for step in plan), plan
    assert all("TEMP B-TREE" not in step for step in plan), plan


def test_the_cache_read_skips_keys_payloads_and_the_unexpired_range(
    production_shape: Engine,
) -> None:
    statements = _recorded(production_shape)
    compute_tab(create_session_factory(production_shape), "providers", now=CLOCK)
    with production_shape.connect() as connection:
        steps = [
            row[3]
            for sql, params in tuple(statements)
            if "from provider_cache_entries" in sql.lower()
            for row in connection.exec_driver_sql("EXPLAIN QUERY PLAN " + sql, params)
        ]
    assert len(steps) == 2, steps
    assert any("COVERING INDEX ix_provider_cache_entries_provider" in step for step in steps)
    assert any(
        "SEARCH provider_cache_entries USING COVERING INDEX ix_provider_cache_entries_expires_at"
        in step
        for step in steps
    ), steps


@pytest.mark.parametrize("expiry", [None, "2026-11-09 12:00:00", "2026-11-09 12:00:00.001"])
def test_provider_totals_match_the_original_reads_even_with_unreadable_files(
    tmp_path: Path, expiry: str | None
) -> None:
    engine = _engine(tmp_path)
    _providers(engine, CLOCK)
    seed_rows(
        engine,
        tmp_path / "Music",
        [
            {"relative": "Missing.mp3", "status": "unavailable"},
            {"relative": "Broken.mp3", "fingerprint_state": "failed"},
        ],
    )
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "UPDATE inventory_records SET fingerprint_failure_kind='not_audio' "
            "WHERE fingerprint_state='failed'"
        )
        connection.exec_driver_sql("UPDATE provider_cache_entries SET expires_at=?", (expiry,))
        expected: dict[str, dict[str, float]] = {}
        for metric, query in (
            (
                "provider_lookups",
                "SELECT provider, COUNT(*) FROM provider_lookup_jobs GROUP BY provider",
            ),
            (
                "provider_outcomes",
                "SELECT status, COUNT(*) FROM provider_lookup_jobs GROUP BY status",
            ),
            (
                "provider_cache",
                "SELECT provider, COUNT(*) FROM provider_cache_entries GROUP BY provider",
            ),
        ):
            totals: dict[str, float] = {}
            for name, count in connection.exec_driver_sql(query):
                key = outcome_of(name) if metric == "provider_outcomes" else name
                totals[key] = totals.get(key, 0) + count
            expected[metric] = totals
        fresh, expired = connection.exec_driver_sql(
            "SELECT SUM(expires_at IS NULL OR expires_at > :now), SUM(expires_at <= :now) "
            "FROM provider_cache_entries",
            {"now": "2026-11-09 12:00:00"},
        ).one()
        expected["provider_cache_freshness"] = {
            key: count for key, count in (("fresh", fresh), ("expired", expired)) if count
        }
    factory = create_session_factory(engine)
    metrics = compute_tab(factory, "providers", now=CLOCK).by_id()
    statements = _recorded(engine)
    reverse = compute_metrics(factory, tuple(reversed(expected)), now=CLOCK).by_id()
    assert sum("from provider_lookup_jobs" in sql.lower() for sql, _ in statements) == 1
    for metric, counts in expected.items():
        assert {row.key: row.values[0] for row in metrics[metric].rows} == counts
        assert metrics[metric] == reverse[metric]
        statements.clear()
        assert compute_metrics(factory, [metric], now=CLOCK).by_id()[metric] == metrics[metric]
        if metric == "provider_cache_freshness":
            reads = [sql for sql, _ in statements if "from provider_cache_entries" in sql.lower()]
            assert len(reads) == 1 and "group by" not in reads[0].lower(), reads
    engine.dispose()


def test_the_journal_and_provider_figures_read_only_indexes(production_shape: Engine) -> None:
    engine = production_shape
    statements = _recorded(engine)
    factory = create_session_factory(engine)
    for tab in ("changes", "providers", "plex"):
        compute_tab(factory, tab, now=CLOCK)
    read_home_health(factory, now=CLOCK)
    scans: list[str] = []
    with engine.connect() as connection:
        for sql, parameters in statements:
            if not sql.lstrip().upper().startswith(("SELECT", "WITH")):
                continue
            for row in connection.exec_driver_sql("EXPLAIN QUERY PLAN " + sql, parameters or ()):
                detail = str(row[3])
                scans.append(detail)
                for table in _INDEXED_ONLY:
                    if detail.startswith(f"SCAN {table}"):
                        assert "COVERING INDEX" in detail, (detail, sql)
    assert any("COVERING INDEX" in detail for detail in scans)


def test_the_tabs_agree_with_their_figures_at_the_production_shape(
    production_shape: Engine,
) -> None:
    factory = create_session_factory(production_shape)
    overview = compute_tab(factory, "overview", now=CLOCK).by_id()
    kpis = {row.key: row.values[0] for row in overview["library_kpis"].rows}
    formats = sum(row.values[0] or 0 for row in overview["tracks_by_format"].rows)
    assert kpis["tracks"] == formats > 0
    changes = compute_tab(factory, "changes", now=CLOCK).by_id()
    assert sum(row.values[0] or 0 for row in changes["changes_by_week"].rows) > 0
    providers = compute_tab(factory, "providers", now=CLOCK).by_id()
    lookups = sum(row.values[0] or 0 for row in providers["provider_lookups"].rows)
    assert lookups == providers["provider_outcomes"].total > 0
    cached = sum(row.values[0] or 0 for row in providers["provider_cache"].rows)
    assert cached == providers["provider_cache_freshness"].total > 0


def test_analytics_does_not_map_the_database_in_the_parent_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = _engine(tmp_path)
    factory = create_session_factory(engine)
    monkeypatch.setattr(library_analytics, "_local_database", lambda _connection: True)
    statements = _recorded(engine)
    compute_metrics(factory, ["tracks_by_format"], now=CLOCK)
    filter_options(factory)
    assert all("mmap_size" not in statement for statement, _parameters in statements)
