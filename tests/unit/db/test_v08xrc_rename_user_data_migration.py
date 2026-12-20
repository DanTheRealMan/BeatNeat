"""Migration 0088_rename_user_data_carries (0.8.x, unreleased; Plex ratings and plays follow
renamed files), on the real chain: the append-only journal, its transition guard (equal to the
spec), and a downgrade that drops it while empty and refuses to discard history.

Built on part T's 0086 while part W's 0087 was in flight; re-chained onto 0087 at the merge."""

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
from beatneat.db.plex_repair_journal import RENAME_USER_DATA_SPEC

PREVIOUS = "0087_candidate_why"
REVISION = "0088_rename_user_data_carries"


def _tables(database: Path) -> set[str]:
    connection = sqlite_library.connect(database)
    try:
        return {
            str(row[0])
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
    finally:
        connection.close()


@pytest.mark.migration_round_trip
def test_0088_journal_guards_and_downgrade(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    config = _config(database)
    command.upgrade(config, PREVIOUS)
    assert "rename_user_data_events" not in _tables(database)
    command.upgrade(config, REVISION)
    spec = RENAME_USER_DATA_SPEC
    connection = sqlite_library.connect(database)
    try:
        _check_spec(connection, spec)
        with pytest.raises(_errors(), match="append-only"):
            connection.execute(f"UPDATE {spec.table} SET event_index = 9")  # nosec B608
        with pytest.raises(_errors(), match="append-only"):
            connection.execute(f"DELETE FROM {spec.table}")  # nosec B608
        with pytest.raises(_errors(), match="invalid initial state"):
            _insert(connection, spec, "f" * 32, 1, "MOVED")
        with pytest.raises(_errors(), match="not contiguous"):
            _insert(connection, spec, "e" * 32, 2, "STARTED")
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(RuntimeError, match="discard that history"):
        command.downgrade(config, PREVIOUS)
    assert "rename_user_data_events" in _tables(database)


@pytest.mark.migration_round_trip
def test_0088_round_trips_while_empty(tmp_path: Path) -> None:
    database = tmp_path / "empty.sqlite3"
    config = _config(database)
    command.upgrade(config, REVISION)
    command.downgrade(config, PREVIOUS)
    assert "rename_user_data_events" not in _tables(database)
    connection = sqlite_library.connect(database)
    try:
        triggers = {
            str(row[0])
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'")
        }
    finally:
        connection.close()
    assert not any(name.startswith("rename_user_data_events") for name in triggers)
    command.upgrade(config, REVISION)
    assert "rename_user_data_events" in _tables(database)
