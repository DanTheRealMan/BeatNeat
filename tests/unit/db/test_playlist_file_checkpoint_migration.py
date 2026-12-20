"""Filename playlist checkpoints preserve the existing rename event history."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError
from tests.migration_head import migration_scripts

from beatneat.db.engine import create_database

REVISION = "0131_playlist_file_checkpoints"
TABLE = "filename_playlist_checkpoints"
REMOVALS = "removal_playlist_checkpoints"
CONVERSIONS = "format_conversion_playlist_checkpoints"
LOSSLESS = "lossless_conversion_playlist_checkpoints"


def test_new_playlist_checkpoint_round_trip_preserves_old_filename_history(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    engine = create_database(database)
    scripts = migration_scripts()
    config = Config()
    config.set_main_option("script_location", str(scripts.dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database.as_posix()}")
    revision = scripts.get_revision(REVISION)
    assert revision is not None
    legacy_payload = json.dumps({"plan_id": "a" * 64, "plan_document": "{}"})
    existing = text("SELECT payload_document FROM filename_rename_events")
    try:
        # This historical fixture deliberately leaves an intent open. Exercise 0131
        # directly, without the revisions after it.
        engine.dispose()
        command.downgrade(config, REVISION)
        assert inspect(engine).has_table(TABLE)
        assert inspect(engine).has_table(REMOVALS)
        assert inspect(engine).has_table(CONVERSIONS)
        assert inspect(engine).has_table(LOSSLESS)
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO filename_rename_events "
                    "(operation_id, event_index, transaction_kind, event_type, "
                    " payload_document, occurred_at) "
                    "VALUES (:operation, 1, 'filename_apply', 'INTENT_RECORDED', :payload, :time)"
                ),
                {
                    "operation": "b" * 32,
                    "payload": legacy_payload,
                    "time": datetime.now(UTC).isoformat(),
                },
            )
        with engine.begin() as connection, pytest.raises(IntegrityError, match="playlist intent"):
            connection.execute(
                text(
                    "INSERT INTO filename_playlist_checkpoints "
                    "(operation_id, phase, filename_event_sequence, evidence_document) "
                    "VALUES (:operation, 'PREPARED', 1, '{}')"
                ),
                {"operation": "b" * 32},
            )
        with engine.begin() as connection, pytest.raises(IntegrityError, match="playlist intent"):
            connection.execute(
                text(
                    "INSERT INTO removal_playlist_checkpoints "
                    "(operation_id, removal_event_sequence, evidence_document) "
                    "VALUES (:operation, 1, '{}')"
                ),
                {"operation": "b" * 32},
            )
        engine.dispose()
        command.downgrade(config, revision.down_revision)
        assert not inspect(engine).has_table(TABLE)
        assert not inspect(engine).has_table(REMOVALS)
        assert not inspect(engine).has_table(CONVERSIONS)
        assert not inspect(engine).has_table(LOSSLESS)
        with engine.connect() as connection:
            assert connection.execute(existing).scalar_one() == legacy_payload
        engine.dispose()
        command.upgrade(config, REVISION)
        assert inspect(engine).has_table(TABLE)
        assert inspect(engine).has_table(REMOVALS)
        assert inspect(engine).has_table(CONVERSIONS)
        assert inspect(engine).has_table(LOSSLESS)
        with engine.connect() as connection:
            assert connection.execute(existing).scalar_one() == legacy_payload
            assert connection.execute(text("PRAGMA foreign_key_check")).all() == []
    finally:
        engine.dispose()


def test_conversion_cannot_commit_without_its_durable_playlist_checkpoint(tmp_path: Path) -> None:
    from beatneat.db.engine import create_session_factory
    from beatneat.db.format_conversion_repository import FORMAT_CONVERSION_SPEC
    from beatneat.db.plex_repair_journal import NewJournalEvent, RepairJournal

    engine = create_database(tmp_path / "inventory.sqlite3")
    source = str(tmp_path / "Library" / "Track.wav")
    target = str(tmp_path / "Library" / "Track.flac")
    journal = RepairJournal(create_session_factory(engine), FORMAT_CONVERSION_SPEC)

    def event(kind: str, details: dict | None = None) -> NewJournalEvent:
        return NewJournalEvent("1" * 32, kind, "2" * 32, source, kind, details)

    try:
        journal.append(
            event("STARTED", {"target": target, "retire_source": True, "playlist_bound": True})
        )
        staged = journal.append(event("STAGED"))
        with engine.begin() as connection, pytest.raises(IntegrityError, match="exact evidence"):
            connection.execute(
                text(
                    "INSERT INTO format_conversion_playlist_checkpoints "
                    "(conversion_event_sequence, conversion_id, phase, evidence_document) "
                    "VALUES (:sequence, :id, 'STAGED', '{}')"
                ),
                {"id": staged.entry_id, "sequence": staged.sequence},
            )
        with pytest.raises(IntegrityError, match="publication requires prepared evidence"):
            journal.append(event("COMMITTED"))
        assert journal.entry(staged.entry_id).state == "STAGED"
    finally:
        engine.dispose()


def test_lossless_retirement_rejects_a_missing_playlist_checkpoint(tmp_path: Path) -> None:
    from beatneat.db.engine import create_session_factory
    from beatneat.db.lossless_conversion_repository import LosslessConversionEventStore

    engine = create_database(tmp_path / "inventory.sqlite3")
    source = tmp_path / "Library" / "Track.wav"
    store = LosslessConversionEventStore(create_session_factory(engine))
    identity = "a" * 32
    try:
        store.append(
            operation_id=identity,
            event_type="STARTED",
            source_path=source,
            message="Started",
            details={"playlist_source_sha256": "c" * 64, "replace_originals": True},
        )
        for phase in ("VERIFIED", "PROMOTED", "ORIGINAL_RECOVERY_INTENT"):
            store.append(operation_id=identity, event_type=phase, source_path=source, message=phase)
        with pytest.raises(IntegrityError, match="retirement requires its playlist evidence"):
            store.append(
                operation_id=identity,
                event_type="ORIGINAL_RECOVERED",
                source_path=source,
                message="Retired without a matching playlist checkpoint",
            )
    finally:
        engine.dispose()
