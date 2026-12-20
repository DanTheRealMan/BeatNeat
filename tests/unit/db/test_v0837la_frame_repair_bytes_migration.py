"""Migration 0100_frame_repair_trimmed_bytes (0.8.37 part LA) on the real chain.

The truncated-frame repair's receipt gets ``removed_offset`` and ``removed_data`` (the trimmed
bytes), so its Undo needs no backup. Old receipts keep NULL. The downgrade drops the columns, but
refuses while a repair that was not undone can be undone only from its trimmed bytes.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config

from beatneat.db import sqlite_library

PREVIOUS = "0099_ai_evidence"
REVISION = "0100_frame_repair_trimmed_bytes"


def _columns(database: Path) -> list[str]:
    connection = sqlite_library.connect(database)
    try:
        return [
            str(row[1])
            for row in connection.execute("PRAGMA table_info(audio_repair_receipts)").fetchall()
        ]
    finally:
        connection.close()


def _insert(database: Path, operation_id: str, *, data: bytes | None, backup: str | None) -> None:
    connection = sqlite_library.connect(database)
    try:
        columns = _columns(database)
        values: dict[str, object] = {
            "operation_id": operation_id,
            "path": "M:\\Music\\Artist\\Album\\01 Title.mp3",
            "repair_kind": "truncated_final_frame",
            "removed_bytes": 150,
            "before_size": 1000,
            "before_sha256": "a" * 64,
            "after_size": 850,
            "after_sha256": "b" * 64,
            "backup_path": backup,
            "created_at": "2026-11-22T00:00:00+00:00",
        }
        if "removed_data" in columns:
            values.update(removed_offset=None if data is None else 700, removed_data=data)
        names = ", ".join(values)
        marks = ", ".join("?" for _ in values)
        connection.execute(
            f"INSERT INTO audio_repair_receipts ({names}) VALUES ({marks})",  # nosec B608
            tuple(values.values()),
        )
        connection.commit()
    finally:
        connection.close()


@pytest.mark.migration_round_trip
def test_0100_adds_the_trimmed_bytes_and_keeps_old_receipts(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    config = _config(database)
    command.upgrade(config, PREVIOUS)
    assert "removed_data" not in _columns(database)
    _insert(database, "old", data=None, backup=None)

    command.upgrade(config, REVISION)

    assert {"removed_offset", "removed_data"} <= set(_columns(database))
    _insert(database, "new", data=b"\xff\xfb" + bytes(148), backup=None)
    connection = sqlite_library.connect(database)
    try:
        rows = dict(
            connection.execute(
                "SELECT operation_id, removed_data FROM audio_repair_receipts"
            ).fetchall()
        )
    finally:
        connection.close()
    assert rows["old"] is None
    assert bytes(rows["new"]) == b"\xff\xfb" + bytes(148)


@pytest.mark.migration_round_trip
def test_0100_downgrade_refuses_to_discard_an_undo_and_round_trips_otherwise(
    tmp_path: Path,
) -> None:
    database = tmp_path / "inventory.sqlite3"
    config = _config(database)
    command.upgrade(config, REVISION)
    _insert(database, "needs-bytes", data=b"x" * 150, backup=None)
    _insert(database, "has-backup", data=b"y" * 150, backup="M:\\Backups\\op\\01 Title.mp3")

    with pytest.raises(RuntimeError, match="discard that history"):
        command.downgrade(config, PREVIOUS)
    assert "removed_data" in _columns(database)

    connection = sqlite_library.connect(database)
    try:
        connection.execute(
            "UPDATE audio_repair_receipts SET undone_at = 'now' WHERE operation_id = 'needs-bytes'"
        )
        connection.commit()
    finally:
        connection.close()
    command.downgrade(config, PREVIOUS)
    assert "removed_data" not in _columns(database)
    assert "removed_offset" not in _columns(database)
    command.upgrade(config, REVISION)
    assert {"removed_offset", "removed_data"} <= set(_columns(database))
