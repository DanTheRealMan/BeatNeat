"""The companion journal upgrades additively and requires durable authority."""

from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config, _errors

from beatneat.db import sqlite_library


@pytest.mark.migration_round_trip
def test_companion_journal_round_trip_and_unbound_intent_refusal(tmp_path: Path) -> None:
    database = tmp_path / "companion.sqlite3"
    config = _config(database)
    previous, revision = "0106_acoustid_contribution", "0107_companion_creation"
    command.upgrade(config, previous)
    command.upgrade(config, revision)
    command.downgrade(config, previous)
    with closing(sqlite_library.connect(database)) as connection:
        assert not connection.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'companion_creation_events'"
        ).fetchone()

    command.upgrade(config, revision)
    with closing(sqlite_library.connect(database)) as connection, connection:
        guards = {
            name
            for (name,) in connection.execute(
                "SELECT name FROM sqlite_master WHERE tbl_name = 'companion_creation_events' "
                "AND type = 'trigger'"
            )
        }
        assert guards == {
            "companion_creation_events_insert_guard",
            "companion_creation_events_update_guard",
            "companion_creation_events_delete_guard",
        }
        insert = """
            INSERT INTO companion_creation_events (
                operation_id, parent_operation_id, event_index, event_type, plan_document,
                details_document, occurred_at
            ) VALUES (?, ?, ?, ?, ?, '{}', '2026-11-23 00:00:00.000000')
        """
        plan = '{"kind":"lyrics","plan_id":"' + ("a" * 64) + '"}'
        with pytest.raises(_errors(), match="exact manual Review"):
            connection.execute(insert, ("a" * 32, "b" * 32, 1, "INTENT_RECORDED", plan))
        with pytest.raises(_errors(), match="durable intent"):
            connection.execute(insert, ("a" * 32, "b" * 32, 1, "COMMITTED", plan))
