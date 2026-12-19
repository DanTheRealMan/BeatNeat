"""Startup and Library reads must still work without SQLAlchemy's deprecated row filters."""

from __future__ import annotations

import warnings
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy.exc import SADeprecationWarning

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.recent_file_changes import format_export_proofs, recent_verified_changes
from beatneat.db.trigger_health import inspect_startup_triggers, startup_missing_triggers


def test_startup_reports_a_missing_guard_using_current_result_rows(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "library.sqlite3")
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("DROP TRIGGER review_decisions_delete_guard")
        with warnings.catch_warnings(action="error", category=SADeprecationWarning):
            inspect_startup_triggers(engine)
        assert startup_missing_triggers(engine) == ("review_decisions_delete_guard",)
    finally:
        engine.dispose()


def test_library_reads_empty_export_and_restore_journals_without_deprecated_calls(
    tmp_path: Path,
) -> None:
    engine = create_database(tmp_path / "library.sqlite3")
    try:
        with (
            create_session_factory(engine)() as session,
            warnings.catch_warnings(action="error", category=SADeprecationWarning),
        ):
            assert format_export_proofs(session) == {}
            assert recent_verified_changes(session, datetime.now(UTC), include_restores=True) == {}
    finally:
        engine.dispose()
