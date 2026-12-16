"""Saved Plex playlist recipes and write evidence survive reopens and reject rewrites."""

from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy.exc import IntegrityError
from tests.migration_head import migration_scripts

from beatneat.application.diagnostics import read_schema_revision
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.plex_repair_journal import (
    PLAYLIST_RECIPE_SPEC,
    NewJournalEvent,
    RepairJournal,
)


def test_playlist_recipe_events_are_append_only_and_keep_one_open_target(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "playlist.sqlite3")
    try:
        factory = create_session_factory(engine)
        journal = RepairJournal(factory, PLAYLIST_RECIPE_SPEC)
        server = "a" * 64
        first, second = "1" * 32, "2" * 32

        def record(identifier: str, stage: str) -> None:
            journal.append(NewJournalEvent(identifier, stage, identifier, server, stage))

        record(first, "STARTED")
        with pytest.raises(IntegrityError, match="another playlist change"):
            record(second, "STARTED")
        with pytest.raises(ValueError, match="transition"):
            record(first, "UNDONE")
        record(first, "EDIT_STEP")
        record(first, "EDITED")
        record(second, "STARTED")
        with pytest.raises(IntegrityError, match="append-only"), factory.begin() as session:
            session.execute(
                sa.text("UPDATE plex_playlist_recipe_events SET payload_document = '{}'")
            )
        with pytest.raises(IntegrityError, match="append-only"), factory.begin() as session:
            session.execute(sa.text("DELETE FROM plex_playlist_recipe_events"))
        events = RepairJournal(factory, PLAYLIST_RECIPE_SPEC)
        assert events.entry(first).state == "EDITED"
        assert events.entry(second).state == "STARTED"
    finally:
        engine.dispose()


def test_playlist_recipe_migration_round_trips_and_refuses_discard(tmp_path: Path) -> None:
    database = tmp_path / "playlist.sqlite3"
    engine = create_database(database)
    config = Config()
    config.set_main_option("script_location", str(migration_scripts().dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database.as_posix()}")
    previous = "0117_duplicate_exclusions"
    try:
        engine.dispose()
        command.downgrade(config, previous)
        assert not sa.inspect(engine).has_table("plex_playlist_recipes")
        engine.dispose()
        command.upgrade(config, "0118_plex_playlist_recipes")
        assert read_schema_revision(database) == ("ready", "0118_plex_playlist_recipes")
        assert sa.inspect(engine).has_table("plex_playlist_recipes")
        factory = create_session_factory(engine)
        events = RepairJournal(factory, PLAYLIST_RECIPE_SPEC)
        events.append(NewJournalEvent("1" * 32, "STARTED", "1" * 32, "a" * 64, "Previewed"))
        engine.dispose()
        with pytest.raises(RuntimeError, match="discard"):
            command.downgrade(config, previous)
    finally:
        engine.dispose()
