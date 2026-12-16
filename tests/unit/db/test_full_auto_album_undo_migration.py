"""Whole-album Undo uses a separate, append-only receipt and claim."""

from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config, _errors

from beatneat.db import sqlite_library


@pytest.mark.migration_round_trip
def test_full_auto_album_undo_migration_round_trip_and_unbound_insert(tmp_path: Path) -> None:
    path = tmp_path / "groups.sqlite3"
    config = _config(path)
    previous, revision = "0107_companion_creation", "0108_full_auto_album_undo"
    command.upgrade(config, previous)
    command.upgrade(config, revision)
    command.downgrade(config, previous)
    with closing(sqlite_library.connect(path)) as connection:
        assert not connection.execute(
            "SELECT 1 FROM sqlite_master WHERE name LIKE 'full_auto_album_%'"
        ).fetchone()
    command.upgrade(config, revision)
    with closing(sqlite_library.connect(path)) as connection, connection:
        group = "a" * 32
        with pytest.raises(_errors(), match="recorded group"):
            connection.execute(
                "INSERT INTO full_auto_album_undo_claims (group_id) VALUES (?)", (group,)
            )
        with pytest.raises(_errors(), match="finished Full Auto batch"):
            connection.execute(
                "INSERT INTO full_auto_album_moves VALUES (?, ?, ?, '[]')",
                (group, "b" * 32, "c" * 64),
            )
