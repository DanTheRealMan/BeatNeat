"""Migration 0077_cleared_fields_regroup (0.7.96, part B), on the real chain: the
cleared-fields table and its guards, the Plex regroup journal's transitions, the short clips a
failed fingerprint run left marked ``too_short``, and a downgrade that refuses to discard history
and marks them ``failed`` again."""

from __future__ import annotations

import sqlite3
from importlib import resources
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

from beatneat.db import sqlite_library

PREVIOUS = "0076_tranche_item_verification"
REVISION = "0077_cleared_fields_regroup"
_AT = "2026-11-01T12:00:00+00:00"
_RUN = "a" * 32
_REGROUP = "b" * 32


def _config(database_path: Path) -> Config:
    config = Config()
    config.set_main_option("script_location", str(resources.files("beatneat.db.migrations")))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database_path}")
    return config


def _connect(database_path: Path) -> sqlite3.Connection:
    connection = sqlite_library.connect(database_path)
    connection.execute("PRAGMA foreign_keys=ON")
    return connection


def _seed_short_clip(connection: sqlite3.Connection, *, duration: float, record_id: int) -> None:
    connection.execute(
        "INSERT INTO fingerprints (id, algorithm, algorithm_version, duration_ms, "
        "fingerprint_payload, fingerprint_digest, generated_at) VALUES "
        "(?, 'unavailable', '1', ?, 'unavailable:v1', ?, ?)",
        (record_id, int(duration * 1000), f"{record_id:064x}", _AT),
    )
    connection.execute(
        "INSERT INTO inventory_records (id, path, normalized_path, filename, size_bytes, "
        "modified_time_ns, status, discovered_at, duration_seconds, fingerprint_state, "
        "artwork_count, "
        "current_fingerprint_id) VALUES (?, ?, ?, ?, 10, 1, 'ok', ?, ?, 'failed', 0, ?)",
        (
            record_id,
            f"C:/m/{record_id}.mp3",
            f"c:/m/{record_id}.mp3",
            f"{record_id}.mp3",
            _AT,
            duration,
            record_id,
        ),
    )
    connection.commit()


def _event(connection: sqlite3.Connection, index: int, event_type: str) -> None:
    connection.execute(
        "INSERT INTO plex_regroup_events (regroup_id, event_index, event_type, run_id, album_key, "
        "payload_document, occurred_at) VALUES (?, ?, ?, ?, 'folder|album|artist', ?, ?)",
        (_REGROUP, index, event_type, _RUN, '{"message": "regroup"}', _AT),
    )


@pytest.mark.migration_round_trip
def test_0077_upgrade_guards_backfill_and_downgrade(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    config = _config(database)
    command.upgrade(config, PREVIOUS)
    connection = _connect(database)
    _seed_short_clip(connection, duration=0.5, record_id=1)
    _seed_short_clip(connection, duration=4.0, record_id=2)
    connection.close()

    command.upgrade(config, REVISION)
    connection = _connect(database)
    states = dict(connection.execute("SELECT id, fingerprint_state FROM inventory_records"))
    assert states == {1: "too_short", 2: "failed"}

    # The regroup journal's transitions and append-only guards.
    _event(connection, 1, "STARTED")
    _event(connection, 2, "MERGED")
    _event(connection, 3, "UNDONE")
    connection.commit()
    with pytest.raises(Exception, match="illegal"):
        _event(connection, 4, "MERGED")
    with pytest.raises(Exception, match="append-only"):
        connection.execute("DELETE FROM plex_regroup_events")
    connection.rollback()

    # Clears: only sorted, known field lists.
    connection.execute("PRAGMA foreign_keys=OFF")
    for bad in ('["title"]', '["genre","date"]', "[]"):
        with pytest.raises(Exception, match="unknown or unsorted"):
            connection.execute(
                "INSERT INTO review_decision_clears VALUES (?, ?, ?)", ("x" * 36, bad, _AT)
            )
    connection.rollback()
    connection.close()

    # The downgrade refuses while a regroup is journaled.
    with pytest.raises(Exception, match="journaled"):
        command.downgrade(config, PREVIOUS)

    fresh = tmp_path / "fresh.sqlite3"
    fresh_config = _config(fresh)
    command.upgrade(fresh_config, PREVIOUS)
    connection = _connect(fresh)
    _seed_short_clip(connection, duration=1.0, record_id=7)
    connection.close()
    command.upgrade(fresh_config, REVISION)
    command.downgrade(fresh_config, PREVIOUS)
    connection = _connect(fresh)
    tables = {
        str(row[0])
        for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    assert "review_decision_clears" not in tables and "plex_regroup_events" not in tables
    assert connection.execute("SELECT fingerprint_state FROM inventory_records").fetchone() == (
        "failed",
    )
    connection.close()
    command.upgrade(fresh_config, REVISION)
