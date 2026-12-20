"""Keep the Apply estimate's journal lookups tied to the selected operations."""

from pathlib import Path

from sqlalchemy import event

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.apply_summary import write_pace_seconds


def test_apply_pace_seeks_intents_and_trouble_by_operation(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "journal.sqlite3")
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("ANALYZE")
            connection.exec_driver_sql("""
                INSERT INTO sqlite_stat1 (tbl, idx, stat)
                SELECT tbl_name, name, '2 1' FROM sqlite_schema
                WHERE type = 'index' AND tbl_name = 'file_transaction_events'
                """)
        engine.dispose()
        plan: list[str] = []

        def record(connection, _cursor, sql, parameters, _context, _many):
            if sql.lstrip().startswith("SELECT") and "file_transaction_events" in sql:
                plan.extend(
                    row[3]
                    for row in connection.exec_driver_sql("EXPLAIN QUERY PLAN " + sql, parameters)
                )

        event.listen(engine, "before_cursor_execute", record)
        assert write_pace_seconds(create_session_factory(engine)) is None
        assert (
            sum("ix_file_event_operation_sequence (operation_id=?)" in row for row in plan) == 2
        ), plan
        assert not any(row.startswith("SCAN ") for row in plan), plan
    finally:
        engine.dispose()
