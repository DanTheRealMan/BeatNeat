"""Migration 0067_operation_runs round-trips and refuses a downgrade over kept runs (0.7.78)."""

from __future__ import annotations

import uuid
from importlib import resources
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

from beatneat.db.operation_run_repository import OperationRunRepository

PREVIOUS = "0066_reviewer_decisions"
REVISION = "0067_operation_runs"
_AT = "2026-10-19T12:00:00.000000+00:00"


def _config(database_path: Path) -> Config:
    config = Config()
    config.set_main_option("script_location", str(resources.files("beatneat.db.migrations")))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database_path}")
    return config


def _insert(connection: object) -> str:
    run_id = uuid.uuid4().hex
    OperationRunRepository(connection).insert(  # type: ignore[arg-type]
        run_id=run_id,
        operation="library.deep_research",
        lane="research",
        status="running",
        transport="http",
        arguments={},
        items=(),
        owner="host:1:abcd",
        owner_process_id=1,
        now=_AT,
    )
    return run_id


@pytest.mark.migration_round_trip
def test_migration_round_trip_and_downgrade_refusal(tmp_path: Path) -> None:
    database_path = tmp_path / "round-trip.sqlite3"
    config = _config(database_path)
    command.upgrade(config, PREVIOUS)
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    assert "operation_runs" not in inspect(engine).get_table_names()
    engine.dispose()

    command.upgrade(config, REVISION)
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    tables = set(inspect(engine).get_table_names())
    assert {"operation_runs", "operation_run_items"} <= tables
    with engine.connect() as connection:
        triggers = {
            row[0]
            for row in connection.execute(
                text("SELECT name FROM sqlite_master WHERE type = 'trigger'")
            )
        }
        foreign_keys = inspect(engine).get_foreign_keys("operation_run_items")
    assert {
        "operation_runs_update_guard",
        "operation_runs_delete_guard",
        "operation_runs_insert_guard",
        "operation_run_items_insert_guard",
        "operation_run_items_update_guard",
        "operation_run_items_delete_guard",
    } <= triggers
    assert foreign_keys[0]["referred_table"] == "operation_runs"
    assert foreign_keys[0]["options"].get("ondelete") == "CASCADE"
    engine.dispose()

    command.downgrade(config, PREVIOUS)
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    assert "operation_runs" not in inspect(engine).get_table_names()
    engine.dispose()

    command.upgrade(config, REVISION)
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    with engine.begin() as connection:
        _insert(connection)
    engine.dispose()
    with pytest.raises(RuntimeError, match="kept operation results"):
        command.downgrade(config, PREVIOUS)
