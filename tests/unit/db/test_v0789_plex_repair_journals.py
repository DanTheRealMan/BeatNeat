"""Migration 0074_plex_repair_journals (0.7.89): the two append-only repair journals, their
guards (shape, contiguous index, initial state, transitions, append-only), a round trip that
refuses to discard history, and the repository that must agree with the triggers."""

from __future__ import annotations

from importlib import resources
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from beatneat.db.engine import create_database
from beatneat.db.plex_repair_journal import (
    PLAYLIST_REPAIR_SPEC,
    VA_SPLIT_SPEC,
    NewJournalEvent,
    RepairJournal,
)

PREVIOUS = "0073_audio_quality_profiles"
REVISION = "0074_plex_repair_journals"
TABLES = {"plex_various_artists_split_events", "plex_playlist_repair_events"}
RUN = "a" * 32
OTHER_RUN = "b" * 32


def _config(database_path: Path) -> Config:
    config = Config()
    config.set_main_option("script_location", str(resources.files("beatneat.db.migrations")))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database_path}")
    return config


def _tables(database_path: Path) -> set[str]:
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    try:
        return set(inspect(engine).get_table_names())
    finally:
        engine.dispose()


def _va(connection: object, index: int, event: str, **values: object) -> None:
    row = {
        "repair_id": "c" * 32,
        "event_index": index,
        "event_type": event,
        "run_id": RUN,
        "path": "M:\\Music\\a.mp3",
        "payload_document": '{"message":"m"}',
        "occurred_at": "2026-10-27T00:00:00+00:00",
        **values,
    }
    connection.execute(  # type: ignore[attr-defined]
        text(
            "INSERT INTO plex_various_artists_split_events (repair_id, event_index, event_type, "
            "run_id, path, payload_document, occurred_at) VALUES (:repair_id, :event_index, "
            ":event_type, :run_id, :path, :payload_document, :occurred_at)"
        ),
        row,
    )


def _playlist(connection: object, index: int, event: str, **values: object) -> None:
    row = {
        "edit_id": "d" * 32,
        "event_index": index,
        "event_type": event,
        "run_id": RUN,
        "playlist_key": "143147",
        "payload_document": '{"message":"m"}',
        "occurred_at": "2026-10-27T00:00:00+00:00",
        **values,
    }
    connection.execute(  # type: ignore[attr-defined]
        text(
            "INSERT INTO plex_playlist_repair_events (edit_id, event_index, event_type, run_id, "
            "playlist_key, payload_document, occurred_at) VALUES (:edit_id, :event_index, "
            ":event_type, :run_id, :playlist_key, :payload_document, :occurred_at)"
        ),
        row,
    )


@pytest.mark.migration_round_trip
def test_the_journals_round_trip_keep_their_guards_and_refuse_to_drop_history(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "round-trip.sqlite3"
    config = _config(database_path)
    command.upgrade(config, PREVIOUS)
    assert not TABLES & _tables(database_path)
    command.upgrade(config, REVISION)
    assert _tables(database_path) >= TABLES
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    for insert, legal, illegal in (
        (_va, ("STARTED", "REPAIRED"), "UNVERIFIED"),
        (_playlist, ("STARTED", "EDITED", "UNDO_FAILED", "UNDONE"), "EDITED"),
    ):
        for bad in (
            {"event_type": "GUESSED"},
            {"payload_document": "[1]"},
            {"payload_document": "{}"},
            {"run_id": "short"},
            {"event_index": 0},
        ):
            with pytest.raises(IntegrityError), engine.begin() as connection:
                insert(connection, 1, "STARTED", **bad)
        with pytest.raises(IntegrityError), engine.begin() as connection:
            insert(connection, 1, legal[1])  # an entry begins with STARTED
        with engine.begin() as connection:
            for index, event in enumerate(legal, start=1):
                insert(connection, index, event)
        with pytest.raises(IntegrityError), engine.begin() as connection:
            insert(connection, len(legal) + 1, illegal)  # no transition from the head
        with pytest.raises(IntegrityError), engine.begin() as connection:
            insert(connection, len(legal) + 3, legal[-1])  # not contiguous
    # The run (and the scope) of an entry never change.
    with engine.begin() as connection:
        _va(connection, 1, "STARTED", repair_id="e" * 32)
    with pytest.raises(IntegrityError), engine.begin() as connection:
        _va(connection, 2, "FAILED", repair_id="e" * 32, run_id=OTHER_RUN)
    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(text("UPDATE plex_playlist_repair_events SET playlist_key = 'x'"))
    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(text("DELETE FROM plex_various_artists_split_events"))
    engine.dispose()
    with pytest.raises(RuntimeError, match="journaled"):
        command.downgrade(config, PREVIOUS)

    empty = tmp_path / "empty.sqlite3"
    config = _config(empty)
    command.upgrade(config, REVISION)
    command.downgrade(config, PREVIOUS)
    assert not TABLES & _tables(empty)
    command.upgrade(config, REVISION)
    assert _tables(empty) >= TABLES


def test_the_repository_agrees_with_the_triggers(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    factory = sessionmaker(bind=engine)
    splits = RepairJournal(factory, VA_SPLIT_SPEC)
    entry = "f" * 32
    splits.append(NewJournalEvent(entry, "STARTED", RUN, "M:\\a.mp3", "m", {"plex": {"x": 1}}))
    with pytest.raises(ValueError, match="Illegal"):
        splits.append(NewJournalEvent(entry, "STARTED", RUN, "M:\\a.mp3", "m"))
    with pytest.raises(ValueError, match="cannot change"):
        splits.append(NewJournalEvent(entry, "REPAIRED", OTHER_RUN, "M:\\a.mp3", "m"))
    with pytest.raises(ValueError, match="must begin"):
        splits.append(NewJournalEvent("1" * 32, "REPAIRED", RUN, "M:\\b.mp3", "m"))
    with pytest.raises(ValueError, match="hex"):
        splits.append(NewJournalEvent("XYZ", "STARTED", RUN, "M:\\b.mp3", "m"))
    splits.append(NewJournalEvent(entry, "REPAIRED", RUN, "M:\\a.mp3", "done", {"after": 1}))
    (folded,) = splits.run_entries(RUN)
    assert folded.state == "REPAIRED" and folded.started == {"plex": {"x": 1}}
    assert folded.outcome == {"after": 1} and folded.event_count == 2
    assert splits.list_recent(states=["REPAIRED"])[0].entry_id == entry
    assert splits.list_recent(states=["FAILED"]) == ()
    assert splits.runs()[0]["counts"] == {"REPAIRED": 1}
    with pytest.raises(ValueError, match="states"):
        splits.list_recent(states=["EDITED"])

    edits = RepairJournal(factory, PLAYLIST_REPAIR_SPEC)
    edit = "2" * 32
    edits.append_many(
        [
            NewJournalEvent(edit, "STARTED", RUN, "143147", "m"),
            NewJournalEvent(edit, "EDITED", RUN, "143147", "m", {"new_playlist_item_id": 7}),
            NewJournalEvent(edit, "UNDO_FAILED", RUN, "143147", "m"),
            NewJournalEvent(edit, "UNDO_FAILED", RUN, "143147", "m"),
            NewJournalEvent(edit, "UNDONE", RUN, "143147", "m"),
        ]
    )
    assert edits.entry(edit).state == "UNDONE"  # type: ignore[union-attr]
    with pytest.raises(ValueError, match="Illegal"):
        edits.append(NewJournalEvent(edit, "EDITED", RUN, "143147", "m"))
    # A failed batch writes all of its events or none.
    with pytest.raises(ValueError):
        edits.append_many(
            [
                NewJournalEvent("3" * 32, "STARTED", RUN, "1", "m"),
                NewJournalEvent("3" * 32, "UNDONE", RUN, "1", "m"),
            ]
        )
    assert edits.entry("3" * 32) is None
