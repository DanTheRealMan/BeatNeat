"""Migration 0059 (0.7.43): every recoverable-removal event carries a message and a source path.

Before, ``json_type(payload, '$.message') = 'text'`` was NULL for a payload without the key, so
the CHECK accepted it. 0.7.43 journals folder-art quarantines in this table.
"""

from __future__ import annotations

import json
from importlib import resources
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import DBAPIError

from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore
from beatneat.db.engine import create_database, create_session_factory

PREVIOUS = "0058_lossless_conversion_events"


def _config(database_path: Path) -> Config:
    config = Config()
    config.set_main_option("script_location", str(resources.files("beatneat.db.migrations")))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database_path}")
    return config


def _insert(engine: Engine, operation_id: str, index: int, event: str, payload: object) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO duplicate_recovery_events (operation_id, event_index, "
                "transaction_kind, event_type, payload_document, occurred_at) "
                "VALUES (:o, :i, 'library_delete', :e, :p, :at)"
            ),
            {
                "o": operation_id,
                "i": index,
                "e": event,
                "p": json.dumps(payload),
                "at": "2026-10-03 00:00:00.000000",
            },
        )


def test_head_refuses_events_without_a_message_or_source_path(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    for number, payload in enumerate(
        (
            {"source_path": "M:/Music/Club Style"},
            {"message": "Folder artwork quarantine started."},
            {"source_path": "M:/Music/Club Style", "message": 7},
            {"source_path": "", "message": "m"},
        )
    ):
        with pytest.raises(DBAPIError, match="CHECK constraint failed"):
            _insert(engine, f"{number:032x}", 1, "STARTED", payload)
    store = DuplicateRecoveryEventStore(create_session_factory(engine))
    store.append(
        operation_id="a" * 32,
        transaction_kind="library_delete",
        event_type="STARTED",
        source_path="M:/Music/Club Style",
        message="Folder artwork quarantine started.",
        details={"artifact": "folder_art"},
    )
    for statement in (
        "UPDATE duplicate_recovery_events SET event_type = 'FAILED'",
        "DELETE FROM duplicate_recovery_events",
    ):
        with pytest.raises(DBAPIError, match="append-only"), engine.begin() as connection:
            connection.execute(text(statement))
    with pytest.raises(DBAPIError, match="illegal duplicate recovery transition"):
        _insert(engine, "a" * 32, 2, "COMPLETED", {"source_path": "elsewhere", "message": "m"})
    engine.dispose()


@pytest.mark.migration_round_trip
def test_upgrade_keeps_history_and_downgrade_round_trips(tmp_path: Path) -> None:
    database_path = tmp_path / "round-trip.sqlite3"
    config = _config(database_path)
    command.upgrade(config, PREVIOUS)
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    _insert(engine, "b" * 32, 1, "STARTED", {"source_path": "C:/x.mp3", "message": "started"})
    _insert(engine, "b" * 32, 2, "COMPLETED", {"source_path": "C:/x.mp3", "message": "done"})
    engine.dispose()

    command.upgrade(config, "head")
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    with engine.connect() as connection:
        rows = connection.execute(
            text("SELECT sequence, event_type FROM duplicate_recovery_events ORDER BY sequence")
        ).all()
        triggers = {
            row[0]
            for row in connection.execute(
                text(
                    "SELECT name FROM sqlite_master WHERE type = 'trigger' "
                    "AND tbl_name = 'duplicate_recovery_events'"
                )
            )
        }
    assert [row[1] for row in rows] == ["STARTED", "COMPLETED"]
    assert triggers == {
        "duplicate_recovery_events_insert_guard",
        "duplicate_recovery_events_update_guard",
        "duplicate_recovery_events_delete_guard",
        "removal_playlist_event_insert_guard",
    }
    with pytest.raises(DBAPIError, match="CHECK constraint failed"):
        _insert(engine, "c" * 32, 1, "STARTED", {"source_path": "C:/y.mp3"})
    engine.dispose()

    command.downgrade(config, PREVIOUS)
    command.upgrade(config, "head")  # the round trip
    command.downgrade(config, PREVIOUS)
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    _insert(engine, "d" * 32, 1, "STARTED", {"source_path": "C:/z.mp3"})  # the old gap
    with engine.connect() as connection:
        count = connection.execute(text("SELECT count(*) FROM duplicate_recovery_events"))
        assert count.scalar_one() == 3
    engine.dispose()

    with pytest.raises(RuntimeError, match="1 recoverable-removal history event"):
        command.upgrade(config, "head")
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    with engine.connect() as connection:
        version = connection.execute(text("SELECT version_num FROM alembic_version"))
        assert version.scalar_one() == PREVIOUS
        count = connection.execute(text("SELECT count(*) FROM duplicate_recovery_events"))
        assert count.scalar_one() == 3
    engine.dispose()


@pytest.mark.migration_round_trip
def test_0060_lookup_indexes_round_trip(tmp_path: Path) -> None:
    database_path = tmp_path / "indexes.sqlite3"
    config = _config(database_path)
    names = {"ix_duplicate_recovery_event_kind_source", "ix_duplicate_recovery_event_batch"}

    def indexes() -> set[str]:
        engine = create_engine(f"sqlite:///{database_path}", future=True)
        try:
            with engine.connect() as connection:
                return {
                    row[0]
                    for row in connection.execute(
                        text(
                            "SELECT name FROM sqlite_master WHERE type = 'index' "
                            "AND tbl_name = 'duplicate_recovery_events'"
                        )
                    )
                }
        finally:
            engine.dispose()

    command.upgrade(config, "0059_duplicate_recovery_event_shape")
    assert not names & indexes()
    command.upgrade(config, "head")
    assert names <= indexes()
    command.downgrade(config, "0059_duplicate_recovery_event_shape")
    assert not names & indexes()
    command.upgrade(config, "head")
    assert names <= indexes()
