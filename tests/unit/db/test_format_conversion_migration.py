"""Database guards for the journal that protects conversion and Undo."""

from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config, _errors

from beatneat.db import sqlite_library


@pytest.mark.migration_round_trip
def test_conversion_journal_round_trip_and_guards(tmp_path: Path) -> None:
    path = tmp_path / "conversion.sqlite3"
    config = _config(path)
    previous, revision = "0109_review_release_keeps", "0110_format_conversion"
    command.upgrade(config, previous)
    command.upgrade(config, revision)
    command.downgrade(config, previous)
    with closing(sqlite_library.connect(path)) as connection:
        assert not connection.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'format_conversion_events'"
        ).fetchone()
    command.upgrade(config, revision)
    statement = (
        "INSERT INTO format_conversion_events "
        "(conversion_id, event_index, event_type, run_id, source_path, "
        "payload_document, occurred_at) "
        'VALUES (?, ?, ?, ?, ?, \'{"message":"converted"}\', CURRENT_TIMESTAMP)'
    )
    with closing(sqlite_library.connect(path)) as connection, connection:
        start = ("a" * 32, 1, "STARTED", "b" * 32, str(tmp_path / "Track.wav"))
        with pytest.raises(_errors(), match="invalid initial"):
            connection.execute(statement, (start[0], 1, "COMMITTED", *start[3:]))
        connection.execute(statement, start)
        with pytest.raises(_errors(), match="illegal format conversion transition"):
            connection.execute(statement, (start[0], 2, "COMMITTED", *start[3:]))
        connection.execute(statement, (start[0], 2, "STAGED", *start[3:]))
        connection.execute(statement, (start[0], 3, "COMMITTED", *start[3:]))
        with pytest.raises(_errors(), match="append-only"):
            connection.execute("DELETE FROM format_conversion_events")
    with pytest.raises(RuntimeError, match="Undo needs"):
        command.downgrade(config, previous)
