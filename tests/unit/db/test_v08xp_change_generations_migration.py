"""Migration 0084_change_generations (0.8.15), on the real chain.

A. ``data_generations``: one counter per kind of change, bumped by a trigger on every insert,
update and delete of each watched table (the reviewed-cover retries' ``app_settings`` row only),
and by nothing else. B. ``cover_facts.stale_at``: a changed record's facts row is kept and marked
stale, cleared when the identity comes back; the downgrade deletes the stale rows (0083 kept only
current ones) and restores 0083's delete trigger. C. ``file_check_memory``: its shape and key.
Upgrade, downgrade and upgrade again on a seeded database."""

from __future__ import annotations

import sqlite3
from importlib import resources
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config

from beatneat.db import sqlite_library
from beatneat.domain.cover_facts import FACTS_VERSION

PREVIOUS = "0083_cover_facts"
REVISION = "0084_change_generations"
_AT = "2026-11-10T12:00:00.000000+00:00"


def _errors() -> tuple[type[BaseException], ...]:
    return sqlite_library.error_types(sqlite3.DatabaseError)


def _config(database_path: Path) -> Config:
    config = Config()
    config.set_main_option("script_location", str(resources.files("beatneat.db.migrations")))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database_path}")
    return config


def _inventory(connection: Any, record_id: int) -> None:
    connection.execute(
        "INSERT INTO inventory_records (id, path, normalized_path, filename, size_bytes, "
        "modified_time_ns, status, discovered_at, artwork_count) VALUES (?, ?, ?, ?, 100, 5, "
        "'ok', '2026-11-10 12:00:00', 1)",
        (record_id, f"C:\\m\\{record_id}.mp3", f"c:\\m\\{record_id}.mp3", f"{record_id}.mp3"),
    )


def _facts(connection: Any, record_id: int) -> None:
    connection.execute(
        "INSERT INTO cover_facts (inventory_record_id, size_bytes, modified_time_ns, "
        "facts_version, status, source, read_at) VALUES (?, 100, 5, ?, 'no_picture', 'read', ?)",
        (record_id, FACTS_VERSION, _AT),
    )


def _generations(connection: Any) -> dict[str, int]:
    return {
        str(name): int(value)
        for name, value in connection.execute("SELECT name, generation FROM data_generations")
    }


def _facts_rows(connection: Any) -> dict[int, bool]:
    """Record id -> stale."""

    return {
        int(record): bool(stale)
        for record, stale in connection.execute(
            "SELECT inventory_record_id, stale_at IS NOT NULL FROM cover_facts"
        )
    }


@pytest.mark.migration_round_trip
def test_0084_generations_stale_facts_and_file_checks_round_trip(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    config = _config(database)
    command.upgrade(config, PREVIOUS)
    connection = sqlite_library.connect(database)
    try:
        for record_id in (1, 2, 3, 4):
            _inventory(connection, record_id)
            _facts(connection, record_id)
        connection.commit()
    finally:
        connection.close()

    command.upgrade(config, REVISION)
    connection = sqlite_library.connect(database)
    try:
        connection.execute("PRAGMA foreign_keys=ON")
        # Every row 0083 kept is current after the upgrade.
        assert _facts_rows(connection) == {1: False, 2: False, 3: False, 4: False}
        assert _generations(connection) == {
            "inventory": 0,
            "identification": 0,
            "cover_journal": 0,
            "cover_facts": 0,
            "audio_quality": 0,
        }
        # B: a changed identity marks the row stale (kept), any other update keeps it current,
        # the identity coming back makes it current again.
        connection.execute("UPDATE inventory_records SET title = 'x' WHERE id = 1")
        connection.execute("UPDATE inventory_records SET size_bytes = 101 WHERE id = 2")
        connection.execute("UPDATE inventory_records SET modified_time_ns = 6 WHERE id = 3")
        connection.execute("UPDATE inventory_records SET size_bytes = 101 WHERE id = 4")
        connection.execute("UPDATE inventory_records SET size_bytes = 100 WHERE id = 4")
        assert _facts_rows(connection) == {1: False, 2: True, 3: True, 4: False}
        (stamp,) = connection.execute(
            "SELECT stale_at FROM cover_facts WHERE inventory_record_id = 2"
        ).fetchone()
        assert len(stamp) == 32 and stamp.endswith("+00:00") and stamp[10] == "T"
        # A later change keeps the first stale time.
        connection.execute("UPDATE inventory_records SET size_bytes = 102 WHERE id = 2")
        assert connection.execute(
            "SELECT stale_at FROM cover_facts WHERE inventory_record_id = 2"
        ).fetchone() == (stamp,)
        # The partial index holds the stale rows only.
        assert connection.execute(
            "SELECT name FROM sqlite_master WHERE name = 'ix_cover_facts_stale'"
        ).fetchone()
        # A: each watched table bumps its generation; nothing else does.
        before = _generations(connection)
        assert before["inventory"] > 0 and before["cover_facts"] > 0
        connection.execute(
            "INSERT INTO app_settings (key, value, updated_at) VALUES ('other-key', '{}', ?)",
            (_AT,),
        )
        connection.execute("UPDATE app_settings SET value = '[]' WHERE key = 'other-key'")
        connection.execute(
            "INSERT INTO writer_leases (id, holder, kind, process_id, acquired_at, "
            "heartbeat_at) VALUES (1, 'x', 'api', 1, ?, ?)",
            (_AT, _AT),
        )
        connection.execute("UPDATE writer_leases SET heartbeat_at = ?", (_AT,))
        assert _generations(connection) == before
        connection.execute(
            "INSERT INTO app_settings (key, value, updated_at) "
            "VALUES ('reviewed-cover-retries-v1', '{}', ?)",
            (_AT,),
        )
        assert _generations(connection)["cover_journal"] == before["cover_journal"] + 1
        connection.execute(
            "INSERT INTO scan_roots (path, normalized_path, recursive, available) "
            "VALUES ('C:\\m', 'c:\\m', 1, 1)"
        )
        connection.execute("DELETE FROM inventory_records WHERE id = 1")
        after = _generations(connection)
        assert after["inventory"] == before["inventory"] + 2
        assert after["cover_facts"] == before["cover_facts"] + 1  # the cascaded facts row
        connection.execute(
            "INSERT INTO audio_quality_profiles (normalized_path, path, size_bytes, "
            "modified_time_ns, analysis_version, status, decoded, profile_document, analysed_at) "
            "VALUES ('c:\\m\\2.mp3', 'C:\\m\\2.mp3', 1, 1, '1', 'analysed', 1, '{}', ?)",
            (_AT,),
        )
        assert _generations(connection)["audio_quality"] == before["audio_quality"] + 1
        # C: the remembered checks' shape and key.
        good = ("c:\\m\\2.mp3", "file_sha256", 101, 5, 1, '{"whole": "ab"}', _AT)
        connection.execute("INSERT INTO file_check_memory VALUES (?, ?, ?, ?, ?, ?, ?)", good)
        for bad in (
            good,  # one row per file and kind
            ("c:\\m\\2.mp3", "guess", 1, 1, 1, "{}", _AT),
            ("", "integrity", 1, 1, 1, "{}", _AT),
            ("c:\\m\\3.mp3", "integrity", -1, 1, 1, "{}", _AT),
            ("c:\\m\\3.mp3", "integrity", 1, 1, 0, "{}", _AT),
            ("c:\\m\\3.mp3", "integrity", 1, 1, 1, "not json", _AT),
            ("c:\\m\\3.mp3", "integrity", 1, 1, 1, "{}", "2026-11-10T12:00:00+00:00"),
        ):
            with pytest.raises(_errors()):
                connection.execute(
                    "INSERT INTO file_check_memory VALUES (?, ?, ?, ?, ?, ?, ?)", bad
                )
        connection.commit()
    finally:
        connection.close()

    # The downgrade keeps 0083's invariant: stale rows go, the current ones stay, the delete
    # trigger is back; the generations and remembered checks are dropped.
    command.downgrade(config, PREVIOUS)
    connection = sqlite_library.connect(database)
    try:
        assert {
            int(row[0]) for row in connection.execute("SELECT inventory_record_id FROM cover_facts")
        } == {4}
        columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(cover_facts)")}
        assert "stale_at" not in columns
        assert not connection.execute(
            "SELECT name FROM sqlite_master WHERE name IN ('data_generations', "
            "'file_check_memory', 'ix_cover_facts_stale') OR name LIKE 'trg_generation_%'"
        ).fetchall()
        connection.execute("UPDATE inventory_records SET size_bytes = 103 WHERE id = 4")
        assert connection.execute("SELECT count(*) FROM cover_facts").fetchone() == (0,)
        connection.commit()
    finally:
        connection.close()

    command.upgrade(config, REVISION)
    connection = sqlite_library.connect(database)
    try:
        assert _generations(connection)["inventory"] == 0
        assert connection.execute("SELECT count(*) FROM file_check_memory").fetchone() == (0,)
    finally:
        connection.close()
