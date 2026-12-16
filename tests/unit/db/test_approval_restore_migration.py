"""Migration 0161: the journal of approvals put back after a failed Apply (0.8.63)."""

from __future__ import annotations

import importlib
import uuid
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy.exc import IntegrityError
from tests.migration_head import migration_scripts

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.plex_repair_journal import NewJournalEvent, RepairJournal
from beatneat.db.rolled_back_approvals import APPROVAL_RESTORE_SPEC

pytestmark = pytest.mark.migration_round_trip
REVISION = "0161_approval_restore_events"
TABLE = "approval_restore_events"


def _config(database: Path) -> Config:
    config = Config()
    config.set_main_option("script_location", str(migration_scripts().dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database.as_posix()}")
    return config


def _event(entry: str, run: str, event_type: str) -> NewJournalEvent:
    return NewJournalEvent(entry, event_type, run, r"X:\Music\a.mp3", event_type, {"n": 1})


def test_the_spec_and_the_migration_agree() -> None:
    migration = importlib.import_module(
        "beatneat.db.migrations.versions.0161_approval_restore_events"
    )
    assert APPROVAL_RESTORE_SPEC.table == migration.TABLE
    assert set(migration.EVENT_TYPES) == APPROVAL_RESTORE_SPEC.event_types
    assert {tuple(item.split(">")) for item in migration.TRANSITIONS} == (
        APPROVAL_RESTORE_SPEC.transitions
    )


def test_the_journal_is_append_only_and_guards_its_transitions(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "journal.sqlite3")
    try:
        journal = RepairJournal(create_session_factory(engine), APPROVAL_RESTORE_SPEC)
        entry, run = uuid.uuid4().hex, uuid.uuid4().hex
        journal.append(_event(entry, run, "STARTED"))
        journal.append(_event(entry, run, "RESTORED"))
        journal.append(_event(entry, run, "UNDONE"))
        assert [item.state for item in journal.run_entries(run)] == ["UNDONE"]
        with engine.begin() as connection, pytest.raises(IntegrityError, match="append-only"):
            connection.exec_driver_sql(f"UPDATE {TABLE} SET event_type = 'STARTED'")
        with engine.begin() as connection, pytest.raises(IntegrityError, match="append-only"):
            connection.exec_driver_sql(f"DELETE FROM {TABLE}")
        # The database refuses an illegal transition on its own (the guard agrees with the spec).
        other = uuid.uuid4().hex
        with engine.begin() as connection, pytest.raises(IntegrityError, match="initial state"):
            connection.exec_driver_sql(
                f"INSERT INTO {TABLE} (restore_id, event_index, event_type, run_id, source_path, "
                "payload_document, occurred_at) VALUES (?, 1, 'RESTORED', ?, 'a', "
                "'{\"message\":\"x\"}', '2026-11-29 00:00:00')",
                (other, run),
            )
        with pytest.raises(ValueError, match="Illegal approval restore transition"):
            journal.append(_event(entry, run, "RESTORED"))
    finally:
        engine.dispose()


def test_round_trip_keeps_the_undo_evidence(tmp_path: Path) -> None:
    database = tmp_path / "round-trip.sqlite3"
    engine = create_database(database)
    script = migration_scripts().get_revision(REVISION)
    assert script is not None and script.down_revision == "0160_genre_history_index"
    config = _config(database)
    try:
        engine.dispose()
        command.downgrade(config, "0160_genre_history_index")
        assert not sa.inspect(engine).has_table(TABLE)
        engine.dispose()
        command.upgrade(config, REVISION)
        assert sa.inspect(engine).has_table(TABLE)
        journal = RepairJournal(create_session_factory(engine), APPROVAL_RESTORE_SPEC)
        entry, run = uuid.uuid4().hex, uuid.uuid4().hex
        journal.append(_event(entry, run, "STARTED"))
        engine.dispose()
        with pytest.raises(RuntimeError, match="Undo needs"):
            command.downgrade(config, "0160_genre_history_index")
        assert sa.inspect(engine).has_table(TABLE)
    finally:
        engine.dispose()
