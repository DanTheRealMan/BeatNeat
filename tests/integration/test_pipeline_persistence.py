"""Persistence contracts for explicit fingerprint and identification stages."""

from pathlib import Path

from sqlalchemy import inspect, text
from tests.migration_head import HEAD_REVISION

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.pipeline import (
    FingerprintState,
    IdentificationState,
    MetadataState,
    ReviewState,
)


def test_phase_3_migration_adds_pipeline_columns_without_losing_inventory(tmp_path: Path) -> None:
    """Existing rows survive the pipeline-state schema upgrade with conservative defaults."""
    database_path = tmp_path / "inventory.sqlite3"
    engine = create_database(database_path)
    session_factory = create_session_factory(engine)
    song = tmp_path / "song.mp3"
    with session_factory() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=song,
            size_bytes=10,
            modified_time_ns=20,
            status="ok",
        )
        session.commit()
    engine.dispose()

    upgraded = create_database(database_path)

    columns = {column["name"] for column in inspect(upgraded).get_columns("inventory_records")}
    assert {
        "metadata_state",
        "fingerprint_state",
        "fingerprint",
        "fingerprint_duration_seconds",
        "fingerprinted_at",
        "identification_state",
        "confidence_score",
        "review_state",
        "unresolved_reason",
        "candidate_count",
        "identified_at",
        "composer",
        "producer",
        "publisher",
        "metadata_inspection_version",
    } <= columns
    with upgraded.connect() as connection:
        assert connection.execute(text("select version_num from alembic_version")).scalar_one() == (
            HEAD_REVISION
        )
        assert connection.execute(text("select count(*) from inventory_records")).scalar_one() == 1


def test_inventory_stages_never_treat_tag_reading_as_identification(tmp_path: Path) -> None:
    """Repository records expose every stage independently after successful inspection."""
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "song.mp3"
    with session_factory() as session:
        inventory = InventoryRepository(session)
        discovered = inventory.upsert_discovered_file(
            path=song,
            size_bytes=10,
            modified_time_ns=20,
            status="pending",
        )
        assert discovered.metadata_state is MetadataState.PENDING
        assert discovered.fingerprint_state is FingerprintState.NOT_STARTED
        assert discovered.identification_state is IdentificationState.NOT_STARTED
        assert discovered.review_state is ReviewState.NOT_READY
        inventory.mark_inspected(
            path=song,
            status="ok",
            error_message=None,
            title="Existing title",
            artist="Existing artist",
            album="Existing album",
            album_artist=None,
            track_number=1,
            track_total=10,
            disc_number=1,
            disc_total=1,
            year=2001,
            date="2001",
            genre="Rock",
            composer="Composer",
            producer="Producer",
            publisher="Publisher",
            artwork_count=1,
            duration_seconds=180.0,
            bitrate=320000,
            sample_rate=44100,
            channels=2,
        )
        session.commit()

    with session_factory() as session:
        inspected = InventoryRepository(session).get_by_path(song)

    assert inspected is not None
    assert inspected.metadata_state is MetadataState.READ
    assert inspected.fingerprint_state is FingerprintState.NOT_STARTED
    assert inspected.identification_state is IdentificationState.NOT_STARTED
    assert inspected.review_state is ReviewState.NOT_READY
    assert inspected.confidence_score is None
    assert inspected.unresolved_reason is None
    assert inspected.candidate_count == 0
    assert inspected.metadata_inspection_version == 5
    assert (inspected.composer, inspected.producer, inspected.publisher) == (
        "Composer",
        "Producer",
        "Publisher",
    )
