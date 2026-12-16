"""Migration 0072_inventory_header_duration (0.7.85): the column, a round trip and its data."""

from __future__ import annotations

from importlib import resources
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

PREVIOUS = "0071_tranche_jobs"
REVISION = "0072_inventory_header_duration"


def _config(database_path: Path) -> Config:
    config = Config()
    config.set_main_option("script_location", str(resources.files("beatneat.db.migrations")))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database_path}")
    return config


def _columns(database_path: Path) -> dict[str, object]:
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    try:
        return {
            str(column["name"]): column["nullable"]
            for column in inspect(engine).get_columns("inventory_records")
        }
    finally:
        engine.dispose()


@pytest.mark.migration_round_trip
def test_the_header_duration_column_round_trips_and_keeps_rows(tmp_path: Path) -> None:
    database_path = tmp_path / "round-trip.sqlite3"
    config = _config(database_path)
    command.upgrade(config, PREVIOUS)
    assert "header_duration_seconds" not in _columns(database_path)
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO inventory_records (path, normalized_path, filename, size_bytes, "
                "modified_time_ns, status, discovered_at, artwork_count, duration_seconds) "
                "VALUES ('C:/m/a.mp3', 'c:/m/a.mp3', 'a.mp3', 10, 1, 'ok', "
                "'2026-10-25 00:00:00', 0, 1191.0)"
            )
        )
    engine.dispose()

    command.upgrade(config, REVISION)
    columns = _columns(database_path)
    assert columns["header_duration_seconds"] is True  # nullable
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    with engine.begin() as connection:
        row = connection.execute(
            text("SELECT duration_seconds, header_duration_seconds FROM inventory_records")
        ).one()
        assert tuple(row) == (1191.0, None)  # a row keeps NULL until its next inspection
        connection.execute(
            text(
                "UPDATE inventory_records SET duration_seconds = 242.7, "
                "header_duration_seconds = 1191.0"
            )
        )
    engine.dispose()

    command.downgrade(config, PREVIOUS)
    assert "header_duration_seconds" not in _columns(database_path)
    command.upgrade(config, REVISION)
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    with engine.connect() as connection:
        row = connection.execute(
            text("SELECT duration_seconds, header_duration_seconds FROM inventory_records")
        ).one()
    engine.dispose()
    assert tuple(row) == (242.7, None)
