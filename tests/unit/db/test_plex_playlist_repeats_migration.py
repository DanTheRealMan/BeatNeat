"""The repeat migration preserves verification and Undo evidence."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy.exc import IntegrityError
from tests.migration_head import migration_scripts

from beatneat.application.diagnostics import read_schema_revision
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.plex_playlist_repeats import PlaylistRepeatRepository
from beatneat.db.plex_repair_journal import NewJournalEvent


def test_repeat_migration_round_trip_and_protected_evidence(tmp_path: Path) -> None:
    database = tmp_path / "repeat.sqlite3"
    engine = create_database(database)
    revision = "0132_plex_playlist_repeats"
    script = migration_scripts().get_revision(revision)
    assert script is not None
    previous = script.down_revision
    assert previous == "0131_playlist_file_checkpoints"
    config = Config()
    config.set_main_option("script_location", str(migration_scripts().dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database.as_posix()}")
    try:
        engine.dispose()
        command.downgrade(config, previous)
        assert not sa.inspect(engine).has_table("plex_playlist_repeat_events")
        assert sa.inspect(engine).has_table("accuracy_reports")
        engine.dispose()
        command.upgrade(config, revision)
        assert read_schema_revision(database) == ("ready", revision)
        assert sa.inspect(engine).has_table("plex_playlist_repeat_confirmations")
        journals = PlaylistRepeatRepository(create_session_factory(engine))
        journals.journal.append(
            NewJournalEvent("a" * 32, "STARTED", "a" * 32, "b" * 64, "Test", {"kind": "remove"})
        )
        engine.dispose()
        with pytest.raises(RuntimeError, match="discard"):
            command.downgrade(config, previous)
    finally:
        engine.dispose()


def test_repeat_history_rejects_raw_rewrites_and_illegal_transitions(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "repeat.sqlite3")
    try:
        repository = PlaylistRepeatRepository(create_session_factory(engine))
        edit, scope = "a" * 32, "c" * 64
        repository.journal.append(
            NewJournalEvent(edit, "STARTED", edit, scope, "Test", {"kind": "remove"})
        )
        for statement in (
            "UPDATE plex_playlist_repeat_events SET payload_document = '{}'",
            "DELETE FROM plex_playlist_repeat_events",
        ):
            with pytest.raises(IntegrityError, match="append-only"), engine.begin() as connection:
                connection.execute(sa.text(statement))
        with pytest.raises(IntegrityError, match="Illegal"), engine.begin() as connection:
            connection.execute(
                sa.text("""
                    INSERT INTO plex_playlist_repeat_events
                        (edit_id, event_index, event_type, run_id, server_scope,
                         payload_document, occurred_at)
                    VALUES (:edit, 2, 'VERIFIED', :edit, :scope, :payload, CURRENT_TIMESTAMP)
                """),
                {"edit": edit, "scope": scope, "payload": json.dumps({"message": "Forged"})},
            )
        other = "b" * 32
        with pytest.raises(IntegrityError, match="Resolve another"):
            repository.journal.append(
                NewJournalEvent(other, "STARTED", other, scope, "Test", {"kind": "remove"})
            )
    finally:
        engine.dispose()


def test_repeat_confirmation_is_consumed_atomically_and_scope_bound(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "repeat.sqlite3")
    try:
        repository = PlaylistRepeatRepository(create_session_factory(engine))
        edit, scope = "a" * 32, "b" * 64
        confirmation = edit + "." + "c" * 64
        event = NewJournalEvent(edit, "STARTED", edit, scope, "Test", {"kind": "remove"})
        repository.issue("remove", scope, "10", confirmation)
        with pytest.raises(ValueError, match="replaced, expired or already used"):
            repository.begin_confirmed("remove", "11", confirmation, event)
        with pytest.raises(IntegrityError, match="valid STARTED"):
            repository.begin_confirmed(
                "remove", "10", confirmation, NewJournalEvent(edit, "STARTED", edit, scope, "Test")
            )
        repository.begin_confirmed("remove", "10", confirmation, event)
        with pytest.raises(ValueError, match="replaced, expired or already used"):
            repository.begin_confirmed("remove", "10", confirmation, event)
    finally:
        engine.dispose()
