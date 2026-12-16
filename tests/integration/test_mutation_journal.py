"""Persisted non-executable mutation journal integration tests."""

from datetime import UTC, datetime
from importlib import resources
from pathlib import Path, PureWindowsPath

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from beatneat.application.mutation_plan import (
    MutationManifest,
    SourceIdentity,
    build_mutation_manifest,
    serialize_mutation_manifest,
)
from beatneat.audio.id3_writer import ManagedID3Values
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.mutation_repository import MutationJournalRepository


def _manifest(tmp_path: Path) -> MutationManifest:
    library_root = (tmp_path / "Library").absolute()
    return build_mutation_manifest(
        decision_id="candidate-123",
        source=SourceIdentity(
            path=library_root / "Incoming" / "source.mp3",
            size_bytes=123,
            modified_time_ns=456,
            sha256_hex="ab" * 32,
        ),
        managed_values=ManagedID3Values(
            title="Title",
            artist="Artist",
            album_artist="Artist",
            album="Album",
            track_number=1,
            track_total=1,
            disc_number=1,
            disc_total=1,
            date="2001",
            genre="Rock",
        ),
        library_root=library_root,
        target_relative_path=PureWindowsPath("Artist/Album/01-01 - Title.mp3"),
        backup_root=(tmp_path / "Backups").absolute(),
    )


def test_mutation_journal_is_immutable_non_executable_and_cancellable(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "journal.sqlite3")
    session_factory = create_session_factory(engine)
    manifest = _manifest(tmp_path)
    planned_at = datetime(2026, 7, 26, 12, tzinfo=UTC)

    with session_factory() as session:
        repository = MutationJournalRepository(session)
        created = repository.record_plan(manifest, now=planned_at)
        repeated = repository.record_plan(manifest, now=planned_at)
        session.commit()
        assert created == repeated
        assert created.status == "planned"
        assert created.manifest == manifest

    cancelled_at = datetime(2026, 7, 26, 13, tzinfo=UTC)
    with session_factory() as session:
        repository = MutationJournalRepository(session)
        cancelled = repository.cancel(
            manifest.manifest_id,
            reason="User cancelled before execution was available.",
            now=cancelled_at,
        )
        session.commit()
        assert cancelled.status == "cancelled"
        assert cancelled.cancelled_at == cancelled_at
        with pytest.raises(ValueError, match="not an active planned manifest"):
            repository.cancel(manifest.manifest_id, reason="again", now=cancelled_at)

    guarded_statements = (
        "update mutation_journal set status = 'running'",
        "update mutation_journal set manifest_document = '{}'",
        "delete from mutation_journal",
    )
    for statement in guarded_statements:
        with engine.begin() as connection, pytest.raises(IntegrityError):
            connection.execute(text(statement))


def test_mutation_journal_rejects_malformed_rows_and_preserves_cancellation_evidence(
    tmp_path: Path,
) -> None:
    engine = create_database(tmp_path / "journal-integrity.sqlite3")
    manifest = _manifest(tmp_path)
    document = serialize_mutation_manifest(manifest)
    insert_statement = text(
        """
        insert into mutation_journal (
            manifest_id, decision_id, manifest_document, status,
            created_at, updated_at, cancelled_at, cancellation_reason
        ) values (
            :manifest_id, :decision_id, :manifest_document, :status,
            :created_at, :updated_at, :cancelled_at, :cancellation_reason
        )
        """
    )
    valid_values = {
        "manifest_id": manifest.manifest_id,
        "decision_id": manifest.decision_id,
        "manifest_document": document,
        "status": "planned",
        "created_at": "2026-07-26 12:00:00.000000",
        "updated_at": "2026-07-26 12:00:00.000000",
        "cancelled_at": None,
        "cancellation_reason": None,
    }
    malformed_rows = (
        valid_values | {"manifest_document": "{}"},
        valid_values | {"manifest_id": "0" * 64},
        valid_values
        | {
            "created_at": "0000-01-01 00:00:00.000000",
            "updated_at": "0000-01-01 00:00:00.000000",
        },
    )
    for values in malformed_rows:
        with engine.begin() as connection, pytest.raises(IntegrityError):
            connection.execute(insert_statement, values)

    with engine.begin() as connection:
        connection.execute(insert_statement, valid_values)
        connection.execute(
            text(
                """
                update mutation_journal
                   set status = 'cancelled',
                       updated_at = '2026-07-26 13:00:00.000000',
                       cancelled_at = '2026-07-26 13:00:00.000000',
                       cancellation_reason = 'User cancelled.'
                """
            )
        )

    guarded_statements = (
        "update mutation_journal set manifest_id = '" + "0" * 64 + "'",
        "update mutation_journal set cancellation_reason = 'rewritten'",
        "update mutation_journal set cancelled_at = '2026-07-26 14:00:00.000000'",
        "update mutation_journal set updated_at = '2026-07-26 14:00:00.000000'",
    )
    for statement in guarded_statements:
        with engine.begin() as connection, pytest.raises(IntegrityError):
            connection.execute(text(statement))


@pytest.mark.migration_round_trip
def test_mutation_journal_migration_downgrades_and_reupgrades(tmp_path: Path) -> None:
    database_path = tmp_path / "migration.sqlite3"
    url = f"sqlite:///{database_path}"
    config = Config()
    config.set_main_option(
        "script_location",
        str(resources.files("beatneat.db.migrations")),
    )
    config.set_main_option("sqlalchemy.url", url)
    engine = create_engine(url, future=True)

    command.upgrade(config, "head")
    assert "mutation_journal" in inspect(engine).get_table_names()
    command.downgrade(config, "0015_normalized_provider_caches")
    assert "mutation_journal" not in inspect(engine).get_table_names()
    command.upgrade(config, "head")
    assert "mutation_journal" in inspect(engine).get_table_names()
