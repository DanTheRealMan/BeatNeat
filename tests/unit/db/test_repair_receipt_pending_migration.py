"""Migration 0165 (0.8.64), on the real chain: the frame trim's receipt has a pending state, and
an original kept in recovery may journal why (``ORIGINAL_RECOVERED`` after itself).

* Receipts written before it stay valid: they read as finished (``done``).
* Only the four states are accepted, and one open receipt (a trim's or an Undo's) per file.
* The three repair journals accept the new transition, and every other guard is unchanged.
* The downgrade refuses while a receipt is open or owes its projection (before its first step),
  deletes rolled-back receipts (they changed nothing), drops the index and the columns and puts
  the former guards back.
* A retry completes after a partly applied upgrade.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from tests.migration_head import migration_scripts
from tests.unit.db.test_v0797b_mp2_agent_match_migration import (
    _check_spec,
    _errors,
    as_before_0165,
)

from beatneat.db import sqlite_library
from beatneat.db.media_repair_journal import (
    AUDIO_REPAIR_SPEC,
    MP2_CONTAINER_SPEC,
    RIFF_MP3_REPAIR_SPEC,
)

pytestmark = pytest.mark.migration_round_trip
_TARGET = "0165_repair_receipt_pending"
_SPECS = (AUDIO_REPAIR_SPEC, MP2_CONTAINER_SPEC, RIFF_MP3_REPAIR_SPEC)
_NEW = {"state", "projection_pending", "before_modified_time_ns", "after_modified_time_ns"}
_INDEX = "uq_audio_repair_receipts_open"


def _alembic(path: Path) -> tuple[Config, str]:
    scripts = migration_scripts()
    config = Config()
    config.set_main_option("script_location", str(scripts.dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{path.as_posix()}")
    revision = scripts.get_revision(_TARGET)
    assert revision is not None and isinstance(revision.down_revision, str)
    return config, revision.down_revision


def _receipt(connection: sqlite3.Connection, operation: str, **values: object) -> None:
    columns = {
        "operation_id": operation,
        "inventory_record_id": None,
        "path": f"C:/Synthetic/{operation}.mp3",
        "repair_kind": "truncated_final_frame",
        "removed_bytes": 3,
        "before_size": 13,
        "before_sha256": "a" * 64,
        "after_size": 10,
        "after_sha256": "b" * 64,
        "backup_path": None,
        "created_at": "2026-11-29T12:00:00+00:00",
        "undone_at": None,
        **values,
    }
    names = ", ".join(columns)
    marks = ", ".join("?" for _ in columns)
    connection.execute(
        f"INSERT INTO audio_repair_receipts ({names}) VALUES ({marks})",  # nosec B608
        tuple(columns.values()),
    )


def _columns(connection: sqlite3.Connection) -> set[str]:
    return {str(row[1]) for row in connection.execute("PRAGMA table_info(audio_repair_receipts)")}


def _states(connection: sqlite3.Connection) -> dict[str, str]:
    return {
        str(operation): str(state)
        for operation, state in connection.execute(
            "SELECT operation_id, state FROM audio_repair_receipts"
        )
    }


def _indexes(connection: sqlite3.Connection) -> set[str]:
    return {str(row[1]) for row in connection.execute("PRAGMA index_list(audio_repair_receipts)")}


def _version(path: Path) -> str:
    connection = sqlite_library.connect(path)
    try:
        return str(connection.execute("SELECT version_num FROM alembic_version").fetchone()[0])
    finally:
        connection.close()


def test_receipts_get_a_pending_state_and_the_journals_the_kept_reason(tmp_path: Path) -> None:
    path = tmp_path / "receipts.sqlite3"
    config, base = _alembic(path)
    command.upgrade(config, base)
    connection = sqlite_library.connect(path)
    try:
        assert not _NEW & _columns(connection)
        _receipt(connection, "1" * 32)  # a receipt written before 0165
        connection.commit()
    finally:
        connection.close()

    command.upgrade(config, _TARGET)
    connection = sqlite_library.connect(path)
    try:
        # It stays valid: a finished repair that owes nothing.
        assert _columns(connection) >= _NEW and _INDEX in _indexes(connection)
        assert _states(connection) == {"1" * 32: "done"}
        assert connection.execute(
            "SELECT projection_pending, before_modified_time_ns FROM audio_repair_receipts"
        ).fetchall() == [(0, None)]
        _receipt(connection, "2" * 32, state="pending")
        _receipt(connection, "3" * 32, state="rolled_back", undone_at="2026-11-29T12:01:00Z")
        with pytest.raises(_errors(), match="CHECK"):
            _receipt(connection, "4" * 32, state="maybe")
        with pytest.raises(_errors(), match="CHECK"):
            _receipt(connection, "4" * 32, projection_pending=2)
        # One open receipt per file, whichever kind it is; finished ones are not limited.
        for open_state in ("pending", "undo_pending"):
            with pytest.raises(_errors(), match="UNIQUE"):
                _receipt(
                    connection, "5" * 32, state=open_state, path=f"C:/Synthetic/{'2' * 32}.mp3"
                )
        _receipt(connection, "6" * 32, state="undo_pending")
        connection.execute("DELETE FROM audio_repair_receipts WHERE operation_id = ?", ("6" * 32,))
        connection.commit()
        assert _states(connection) == {
            "1" * 32: "done",
            "2" * 32: "pending",
            "3" * 32: "rolled_back",
        }
        # The three journals accept ORIGINAL_RECOVERED after itself, and only what the specs say.
        for spec in _SPECS:
            assert ("ORIGINAL_RECOVERED", "ORIGINAL_RECOVERED") in spec.transitions
            _check_spec(connection, spec)
        connection.rollback()
    finally:
        connection.close()

    # An open receipt refuses the downgrade before its first step: the database stays. So does
    # one that owes its projection.
    for change in (
        "state = 'pending'",
        "state = 'undo_pending'",
        "state = 'done', projection_pending = 1",
    ):
        connection = sqlite_library.connect(path)
        try:
            connection.execute(
                f"UPDATE audio_repair_receipts SET {change} WHERE operation_id = ?",  # nosec B608
                ("2" * 32,),
            )
            connection.commit()
        finally:
            connection.close()
        with pytest.raises(RuntimeError, match="stopped in the middle"):
            command.downgrade(config, base)
        assert _version(path) == _TARGET

    connection = sqlite_library.connect(path)
    try:
        connection.execute(
            "UPDATE audio_repair_receipts SET projection_pending = 0 WHERE operation_id = ?",
            ("2" * 32,),
        )
        connection.commit()
    finally:
        connection.close()
    command.downgrade(config, base)
    connection = sqlite_library.connect(path)
    try:
        assert not _NEW & _columns(connection) and _INDEX not in _indexes(connection)
        # The rolled-back receipt (nothing changed) is gone; the finished ones stay.
        remaining = {
            str(row[0])
            for row in connection.execute("SELECT operation_id FROM audio_repair_receipts")
        }
        assert remaining == {"1" * 32, "2" * 32}
        for spec in _SPECS:
            _check_spec(connection, as_before_0165(spec))
        connection.rollback()
    finally:
        connection.close()

    command.upgrade(config, _TARGET)
    connection = sqlite_library.connect(path)
    try:
        assert _states(connection) == {"1" * 32: "done", "2" * 32: "done"}
    finally:
        connection.close()


def test_a_retry_completes_after_a_partly_applied_upgrade(tmp_path: Path) -> None:
    """SQLite runs the DDL outside a transaction: the column can be there while the database is
    still at the revision before (a stop after the first step). The next start must complete."""

    path = tmp_path / "retry.sqlite3"
    config, base = _alembic(path)
    command.upgrade(config, base)
    connection = sqlite_library.connect(path)
    try:
        connection.execute(
            "ALTER TABLE audio_repair_receipts ADD COLUMN state TEXT NOT NULL DEFAULT 'done' "
            "CHECK (state IN ('pending','done','rolled_back','undo_pending'))"
        )
        connection.execute("DROP TRIGGER audio_repair_events_insert_guard")
        connection.commit()
    finally:
        connection.close()

    command.upgrade(config, _TARGET)
    assert _version(path) == _TARGET
    connection = sqlite_library.connect(path)
    try:
        assert _columns(connection) >= _NEW and _INDEX in _indexes(connection)
        for spec in _SPECS:
            _check_spec(connection, spec)
        connection.rollback()
    finally:
        connection.close()
