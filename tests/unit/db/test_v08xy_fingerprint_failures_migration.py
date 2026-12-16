"""Migration 0090_fingerprint_failures (0.8.x, unreleased; part Y), on the real chain.

Three nullable columns of ``inventory_records`` (the fingerprint engine's generation, why a failed
file's audio is unreadable, the decoded share), existing rows reading as older (NULL), and a
round trip that keeps the rows.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config

from beatneat.db import sqlite_library

PREVIOUS = "0089_audio_repair_journal"
REVISION = "0090_fingerprint_failures"
COLUMNS = {"fingerprint_engine_version", "fingerprint_failure_kind", "fingerprint_decoded_share"}


def _columns(database: Path) -> set[str]:
    connection = sqlite_library.connect(database)
    try:
        return {str(row[1]) for row in connection.execute("PRAGMA table_info(inventory_records)")}
    finally:
        connection.close()


def _insert_row(database: Path) -> None:
    connection = sqlite_library.connect(database)
    try:
        connection.execute(
            "INSERT INTO inventory_records (path, normalized_path, filename, size_bytes, "
            "modified_time_ns, status, discovered_at, artwork_count, fingerprint_state) VALUES "
            "('D:\\Music\\Your Artist - Song A.mp3', 'd:\\music\\your artist - song a.mp3', "
            "'Your Artist - Song A.mp3', 10, 20, 'ok', '2026-11-18 00:00:00', 0, 'failed')"
        )
        connection.commit()
    finally:
        connection.close()


def _facts(database: Path) -> tuple[object, ...]:
    connection = sqlite_library.connect(database)
    try:
        row = connection.execute(
            "SELECT fingerprint_state, fingerprint_engine_version, fingerprint_failure_kind, "
            "fingerprint_decoded_share FROM inventory_records"
        ).fetchone()
        return tuple(row)
    finally:
        connection.close()


@pytest.mark.migration_round_trip
def test_0090_adds_nullable_columns_and_round_trips(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    config = _config(database)
    command.upgrade(config, PREVIOUS)
    assert not COLUMNS & _columns(database)
    _insert_row(database)

    command.upgrade(config, REVISION)

    assert _columns(database) >= COLUMNS
    # An existing failure has no recorded engine: it reads as older than any version.
    assert _facts(database) == ("failed", None, None, None)
    connection = sqlite_library.connect(database)
    try:
        connection.execute(
            "UPDATE inventory_records SET fingerprint_engine_version = 2, "
            "fingerprint_failure_kind = 'drm_protected', fingerprint_decoded_share = 0.25"
        )
        connection.commit()
    finally:
        connection.close()
    assert _facts(database) == ("failed", 2, "drm_protected", 0.25)

    command.downgrade(config, PREVIOUS)
    assert not COLUMNS & _columns(database)
    assert _facts_without_columns(database) == ("failed",)
    command.upgrade(config, REVISION)
    assert _columns(database) >= COLUMNS


def _facts_without_columns(database: Path) -> tuple[object, ...]:
    connection = sqlite_library.connect(database)
    try:
        return tuple(
            connection.execute("SELECT fingerprint_state FROM inventory_records").fetchone()
        )
    finally:
        connection.close()
