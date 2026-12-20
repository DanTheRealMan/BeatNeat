"""Migration 0086: a tool run that left files out, in immutable workflow History (0.8.x, part T).

Upgrade, downgrade and upgrade again: every earlier row is copied, the append-only guards and
the kind index are rebuilt, the new kind is accepted only at the head, and a downgrade refuses
while a ``tool_run`` row exists.
"""

from __future__ import annotations

import time
from importlib import resources
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy import inspect as sql_inspect
from sqlalchemy.exc import IntegrityError

from beatneat.application.tool_run_activity import left_out_tracks, record_left_out
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore

pytestmark = pytest.mark.migration_round_trip


def _config(database_path: Path) -> Config:
    config = Config()
    config.set_main_option("script_location", str(resources.files("beatneat.db.migrations")))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database_path}")
    return config


def _triggers(database: Path) -> set[str]:
    engine = create_engine(f"sqlite:///{database}")
    try:
        with engine.connect() as connection:
            return {
                str(row[0])
                for row in connection.execute(
                    text(
                        "SELECT name FROM sqlite_master WHERE type = 'trigger' "
                        "AND tbl_name = 'workflow_activity_events'"
                    )
                )
            }
    finally:
        engine.dispose()


def test_migration_0086_round_trip_keeps_history_and_guards(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    engine = create_database(database)
    factory = create_session_factory(engine)
    store = WorkflowActivityEventStore(factory)
    store.append(
        operation_kind="plex_sync",
        event_type="STARTED",
        source_path="1 track",
        message="Plex synchronization started.",
        operation_id="a" * 32,
    )
    engine.dispose()
    config = _config(database)
    started = time.perf_counter()
    command.downgrade(config, "0085_bulk_write_runs")
    plain = create_engine(f"sqlite:///{database}")
    with plain.begin() as connection:
        assert (
            connection.execute(text("SELECT count(*) FROM workflow_activity_events")).scalar_one()
            == 1
        )
        with pytest.raises(IntegrityError):
            connection.execute(
                text(
                    "INSERT INTO workflow_activity_events (operation_id, event_index, "
                    "operation_kind, event_type, source_path, message, occurred_at) VALUES "
                    "(:o, 0, 'tool_run', 'STARTED', 'Genre repair', 'x', '2026-11-15')"
                ),
                {"o": "b" * 32},
            )
    plain.dispose()
    command.upgrade(config, "0086_tool_run_workflow_history")
    assert time.perf_counter() - started < 60
    assert _triggers(database) == {
        "workflow_activity_events_update_guard",
        "workflow_activity_events_delete_guard",
    }
    plain = create_engine(f"sqlite:///{database}")
    assert "ix_workflow_activity_kind_sequence" in {
        item["name"] for item in sql_inspect(plain).get_indexes("workflow_activity_events")
    }
    plain.dispose()

    factory = create_session_factory(create_database(database))
    operation = record_left_out(
        factory,
        tool="Genre repair",
        items=[
            {"path": "M:\\Music\\a\\long.mp3", "reason": "path_too_long", "message": "Too long."},
            {"path": "M:\\Music\\b.mp3", "reason": "unsafe_name", "message": "Unsafe name."},
        ],
    )
    assert operation is not None
    events = WorkflowActivityEventStore(factory).list_recent(limit=10)
    (head,) = [
        event
        for event in events
        if event.operation_id == operation and event.event_type == "COMPLETED"
    ]
    assert head.operation_kind == "tool_run"
    assert left_out_tracks(head.message) == (
        ("long.mp3", "Too long.", "M:\\Music\\a\\long.mp3"),
        ("b.mp3", "Unsafe name.", "M:\\Music\\b.mp3"),
    )
    # Immutable: a tool-run row refuses the downgrade.
    with pytest.raises(RuntimeError, match="Tool-run workflow history"):
        command.downgrade(config, "0085_bulk_write_runs")


def test_nothing_left_out_records_nothing(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    assert record_left_out(factory, tool="Credits repair", items=[]) is None
    assert WorkflowActivityEventStore(factory).list_recent(limit=5) == ()
