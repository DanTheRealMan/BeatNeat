"""Migration 0079_duplicate_user_data_carries (0.7.98, part A), on the real chain: the
append-only carry journal, its transition guard (equal to the spec), the repository's own checks,
and a downgrade that refuses to discard history."""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command
from tests.unit.db.test_v0797b_mp2_agent_match_migration import (
    _check_spec,
    _config,
    _errors,
    _insert,
)

from beatneat.db import sqlite_library
from beatneat.db.plex_repair_journal import USER_DATA_CARRY_SPEC

PREVIOUS = "0078_mp2_conversions_agent_matches"
REVISION = "0079_duplicate_user_data_carries"


@pytest.mark.migration_round_trip
def test_0079_journal_guard_and_downgrade(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    config = _config(database)
    command.upgrade(config, PREVIOUS)
    command.upgrade(config, REVISION)
    connection = sqlite_library.connect(database)
    try:
        spec = USER_DATA_CARRY_SPEC
        _check_spec(connection, spec)
        with pytest.raises(_errors(), match="append-only"):
            connection.execute(f"UPDATE {spec.table} SET event_index = 9")  # nosec B608
        with pytest.raises(_errors(), match="append-only"):
            connection.execute(f"DELETE FROM {spec.table}")  # nosec B608
        with pytest.raises(_errors(), match="invalid initial state"):
            _insert(connection, spec, "f" * 32, 1, "CARRIED")
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(RuntimeError, match="discard that history"):
        command.downgrade(config, PREVIOUS)

    empty = tmp_path / "empty.sqlite3"
    empty_config = _config(empty)
    command.upgrade(empty_config, REVISION)
    command.downgrade(empty_config, PREVIOUS)
    connection = sqlite_library.connect(empty)
    try:
        tables = {
            str(row[0])
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
    finally:
        connection.close()
    assert "duplicate_user_data_events" not in tables
    command.upgrade(empty_config, REVISION)


def test_the_spec_names_the_carry_states() -> None:
    spec = USER_DATA_CARRY_SPEC
    assert spec.terminal == {"FAILED", "UNDONE"}
    assert ("STARTED", "CARRIED") in spec.transitions
    assert ("PARTIAL", "UNDONE") in spec.transitions
    assert ("FAILED", "UNDONE") not in spec.transitions
