"""Verify the unreadable-file lookup starts from a bounded source."""

from pathlib import Path

import pytest
from sqlalchemy import event

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.tempo_key_batch_repository import unreadable_measurements


@pytest.mark.parametrize("scoped", [False, True])
def test_unreadable_query_uses_its_partial_index(tmp_path: Path, scoped: bool) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("ANALYZE")
            connection.exec_driver_sql("""
                INSERT INTO sqlite_stat1 (tbl, idx, stat)
                SELECT tbl_name, name, CASE
                    WHEN tbl_name IN ('inventory_records', 'operation_runs') THEN '2 1'
                    ELSE '50000 1'
                END
                FROM sqlite_schema
                WHERE type = 'index' AND tbl_name IN (
                    'tempo_key_batch_tracks', 'inventory_records', 'operation_runs'
                )
                """)
        engine.dispose()
        plans: list[str] = []

        def record(connection, _cursor, sql, parameters, _context, _many):
            if (
                sql.lstrip().startswith("SELECT ")
                and "ix_tempo_key_batch_unreadable_outcome" in sql
            ):
                plans.extend(
                    row[3]
                    for row in connection.exec_driver_sql("EXPLAIN QUERY PLAN " + sql, parameters)
                )

        event.listen(engine, "before_cursor_execute", record)
        with create_session_factory(engine)() as session:
            assert unreadable_measurements(
                session, paths=["synthetic"] if scoped else None, offset=0, limit=1
            ) == (0, [])
    finally:
        engine.dispose()

    assert any(
        "SEARCH " in row and "ix_tempo_key_batch_unreadable_outcome" in row for row in plans
    ), plans
    if scoped:
        assert any(
            "SEARCH " in row
            and "ix_tempo_key_batch_unreadable_outcome" in row
            and "inventory_id=?" in row
            for row in plans
        ), plans
    else:
        assert any("MATERIALIZE unreadable_keys" in row for row in plans), plans
        assert any(
            "COVERING INDEX ix_tempo_key_batch_unreadable_outcome" in row for row in plans
        ), plans
        assert any("SEARCH track USING INTEGER PRIMARY KEY" in row for row in plans), plans
    assert not any(
        row.startswith(("SCAN inventory", "SCAN operation_runs", "SCAN tempo_key_batch_tracks"))
        for row in plans
    ), plans


def test_the_list_counts_and_pages_current_findings_in_one_read(tmp_path: Path) -> None:
    from tests.unit.db.test_track_measurements_migration import _result, _run, _track

    engine = create_database(tmp_path / "inventory.sqlite3")
    run_id = "b" * 32
    try:
        with engine.begin() as connection:
            _run(connection, run_id, "library.tempo_key.batch.measure", "2026-12-03T00:00:00Z")
            for ordinal in (1, 2):
                track = _track(connection, rf"X:\Music\{ordinal}.mp3")
                _result(
                    connection,
                    run_id,
                    ordinal,
                    track,
                    "decode_failed",
                    document={"failure_kind": "no_audio"},
                )
        with create_session_factory(engine)() as session:
            statements: list[str] = []

            @event.listens_for(engine, "before_cursor_execute")
            def record(_connection, _cursor, sql, _parameters, _context, _many):
                if "ix_tempo_key_batch_unreadable_outcome" in sql:
                    statements.append(sql)

            count, items = unreadable_measurements(session, paths=None, offset=1, limit=1)
            assert len(statements) == 1
            assert count == 2 and [item.path for item in items] == [r"X:\Music\2.mp3"]
            assert unreadable_measurements(session, paths=None, offset=2, limit=1) == (2, [])
            assert unreadable_measurements(session, paths=[], offset=0, limit=1) == (0, [])
    finally:
        engine.dispose()
