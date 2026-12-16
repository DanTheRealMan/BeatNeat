"""Migration 0089_audio_repair_journal (0.8.x, unreleased; part D, lossless audio repairs), on the
real chain: the append-only journal, its transition guard (equal to the spec), and a downgrade
that drops it while empty and refuses to discard history."""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command
from tests.unit.db.test_v0797b_mp2_agent_match_migration import (
    _check_spec,
    _config,
    _errors,
    _insert,
    as_before_0165,
)

from beatneat.db import sqlite_library
from beatneat.db.media_repair_journal import AUDIO_REPAIR_SPEC, RIFF_MP3_REPAIR_SPEC

PREVIOUS = "0088_rename_user_data_carries"
REVISION = "0089_audio_repair_journal"


def _tables(database: Path) -> set[str]:
    connection = sqlite_library.connect(database)
    try:
        return {
            str(row[0])
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
    finally:
        connection.close()


def test_the_spec_has_the_riff_repairs_states() -> None:
    assert AUDIO_REPAIR_SPEC.event_types == RIFF_MP3_REPAIR_SPEC.event_types
    assert AUDIO_REPAIR_SPEC.transitions == RIFF_MP3_REPAIR_SPEC.transitions
    assert AUDIO_REPAIR_SPEC.table == "audio_repair_events"


@pytest.mark.migration_round_trip
def test_0089_journal_guards_and_downgrade(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    config = _config(database)
    command.upgrade(config, PREVIOUS)
    assert "audio_repair_events" not in _tables(database)
    command.upgrade(config, REVISION)
    spec = AUDIO_REPAIR_SPEC
    connection = sqlite_library.connect(database)
    try:
        _check_spec(connection, as_before_0165(spec))
        with pytest.raises(_errors(), match="append-only"):
            connection.execute(f"UPDATE {spec.table} SET event_index = 9")  # nosec B608
        with pytest.raises(_errors(), match="append-only"):
            connection.execute(f"DELETE FROM {spec.table}")  # nosec B608
        with pytest.raises(_errors(), match="invalid initial state"):
            _insert(connection, spec, "f" * 32, 1, "REPAIRED")
        with pytest.raises(_errors(), match="not contiguous"):
            _insert(connection, spec, "e" * 32, 2, "STARTED")
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(RuntimeError, match="discard that history"):
        command.downgrade(config, PREVIOUS)
    assert "audio_repair_events" in _tables(database)


@pytest.mark.migration_round_trip
def test_0089_round_trips_while_empty(tmp_path: Path) -> None:
    database = tmp_path / "empty.sqlite3"
    config = _config(database)
    command.upgrade(config, REVISION)
    command.downgrade(config, PREVIOUS)
    assert "audio_repair_events" not in _tables(database)
    connection = sqlite_library.connect(database)
    try:
        triggers = {
            str(row[0])
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'")
        }
    finally:
        connection.close()
    assert not any(name.startswith("audio_repair_events") for name in triggers)
    command.upgrade(config, REVISION)
    assert "audio_repair_events" in _tables(database)
