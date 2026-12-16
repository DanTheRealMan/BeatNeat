"""Keep saved-cover lookups bounded even when SQLite's row counts are stale."""

from pathlib import Path

from sqlalchemy import event, text

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.reviewer_decision_repository import ReviewerDecisionRepository
from beatneat.db.undone_applies import _NEWEST_APPLY_SQL, _UNDOS_SQL


def test_newest_apply_and_confirmed_covers_start_with_their_decisions(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("ANALYZE")
            connection.exec_driver_sql("""
                INSERT INTO sqlite_stat1 (tbl, idx, stat)
                SELECT tbl_name, name, CASE
                    WHEN tbl_name IN ('inventory_records', 'file_transaction_events') THEN '2 1'
                    ELSE '50000 1'
                END
                FROM sqlite_schema
                WHERE type = 'index' AND tbl_name IN (
                    'inventory_records', 'reviewer_decisions', 'review_decisions',
                    'file_transaction_events'
                )
                """)
        engine.dispose()
        with engine.connect() as connection:
            undo = connection.exec_driver_sql(
                "EXPLAIN QUERY PLAN " + _UNDOS_SQL, {"operation": "synthetic"}
            ).all()
        assert any("ix_file_event_undo_parent (parent_operation_id=?)" in row[3] for row in undo), (
            undo
        )
        plans: dict[str, list[str]] = {}

        def record(connection, _cursor, sql, parameters, _context, _many):
            if sql.startswith(("SELECT event.operation_id", "SELECT inventory_records.path")):
                plans[sql.split()[1]] = [
                    row[3]
                    for row in connection.exec_driver_sql("EXPLAIN QUERY PLAN " + sql, parameters)
                ]

        event.listen(engine, "before_cursor_execute", record)
        with create_session_factory(engine)() as session:
            assert session.execute(text(_NEWEST_APPLY_SQL), {"candidate": "synthetic"}).all() == []
            assert ReviewerDecisionRepository(session).confirmed_cover_paths() == ()
    finally:
        engine.dispose()

    applies = plans["event.operation_id"]
    assert any(
        "SEARCH event USING INDEX ix_file_event_apply_decision_id" in row for row in applies
    ), applies
    covers = plans["inventory_records.path"]
    assert any("SEARCH inventory_records USING INTEGER PRIMARY KEY" in row for row in covers), (
        covers
    )


def test_selected_cover_decisions_use_the_inventory_keys(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("ANALYZE")
            connection.exec_driver_sql("""
                INSERT INTO sqlite_stat1 (tbl, idx, stat)
                SELECT tbl_name, name, '2 1' FROM sqlite_schema
                WHERE type = 'index' AND tbl_name = 'reviewer_decisions'
                """)
        engine.dispose()
        plan: list[str] = []

        def record(connection, _cursor, sql, parameters, _context, _many):
            if sql.lstrip().startswith("SELECT") and "json_each" in sql:
                plan.extend(
                    row[3]
                    for row in connection.exec_driver_sql("EXPLAIN QUERY PLAN " + sql, parameters)
                )

        event.listen(engine, "before_cursor_execute", record)
        with create_session_factory(engine)() as session:
            repository = ReviewerDecisionRepository(session)
            assert repository.approved_cover_candidates([1]) == {}
        assert any(row.startswith("SEARCH ") and "inventory_record_id=?" in row for row in plan), (
            plan
        )
    finally:
        engine.dispose()
