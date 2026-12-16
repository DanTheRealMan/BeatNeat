from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy.exc import IntegrityError
from tests.migration_head import migration_scripts

from beatneat.application.mutation_plan import SourceIdentity
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.mood_observations import MoodObservations
from beatneat.domain.mood_measurements import AxisReading, MoodReading


def test_review_confirms_axes_independently_and_rejects_stale_decisions(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "mood.sqlite"))
    source = SourceIdentity(tmp_path / "sample.mp3", 100, 99, "a" * 64)
    reading = MoodReading(AxisReading(0.3, "High", 0.91), AxisReading(-0.1, None, 0.52), None, 0.66)
    with factory.begin() as session:
        record = InventoryRecordModel(
            path=str(source.path),
            normalized_path=str(source.path),
            filename=source.path.name,
            size_bytes=source.size_bytes,
            modified_time_ns=source.modified_time_ns,
            status="ok",
            discovered_at=datetime.now(UTC),
        )
        session.add(record)
        session.flush()
        identifier = record.id
        observations = MoodObservations(session)
        measured = observations.save(identifier, source, profile="test", reading=reading)
        assert measured.confirmed_energy is None
        assert measured.confirmed_valence is None
        assert [item.track_id for item in observations.listing(limit=5, low_confidence=True)] == [
            identifier
        ]
        assert observations.listing(limit=5, after=identifier, low_confidence=True) == []
        record.status = "unavailable"
        session.flush()
        assert observations.listing(limit=5, low_confidence=True) == []
        record.status = "ok"
        session.flush()
        first = observations.confirm(identifier, measured.review_id, source, valence="Positive")
        assert first.confirmed_energy is None
        assert first.confirmed_valence == "Positive"
        assert first.reading == reading
        assert observations.listing(limit=5, low_confidence=True) == []
        with pytest.raises(ValueError, match="updated"):
            observations.confirm(identifier, measured.review_id, source, energy="Low")
        current = observations.save(identifier, source, profile="test", reading=reading)
        assert current.confirmed_valence == "Positive"
        second = observations.confirm(identifier, current.review_id, source, energy="Low")
        assert second.confirmed_energy == "Low"
        assert second.reading.energy.band == "High"
        record.size_bytes += 1
        session.flush()
        assert observations.get(identifier) is None
        with pytest.raises(ValueError, match="updated"):
            observations.confirm(identifier, second.review_id, source, valence="Negative")


def test_mood_migration_round_trips_and_guards_band_values(tmp_path: Path) -> None:
    path = tmp_path / "upgrade.sqlite"
    engine = create_database(path)
    config = Config()
    config.set_main_option("script_location", str(migration_scripts().dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{path.as_posix()}")
    previous = "0120_checkup_file_changes"
    revision = "0121_mood_axes"
    try:
        factory = create_session_factory(engine)
        with factory.begin() as session:
            source = tmp_path / "migration.mp3"
            session.add(
                InventoryRecordModel(
                    id=1,
                    path=str(source),
                    normalized_path=str(source),
                    filename=source.name,
                    size_bytes=123,
                    modified_time_ns=56,
                    status="ok",
                    discovered_at=datetime.now(UTC),
                )
            )
        engine.dispose()
        command.downgrade(config, previous)
        assert not sa.inspect(engine).has_table("track_mood_observations")
        engine.dispose()
        command.upgrade(config, revision)
        database = sa.inspect(engine)
        assert {index["name"] for index in database.get_indexes("track_mood_observations")} == {
            "ix_track_mood_energy",
            "ix_track_mood_valence",
            "ix_track_mood_review",
        }

        with (
            pytest.raises(IntegrityError, match="ck_track_mood_energy"),
            engine.begin() as connection,
        ):
            connection.exec_driver_sql(
                "INSERT INTO track_mood_observations "
                "(track_id, size_bytes, modified_time_ns, sha256, review_id, profile,"
                " confirmed_energy) VALUES (1, 123, 56, ?, ?, 'test', 'Positive')",
                ("a" * 64, "b" * 32),
            )
    finally:
        engine.dispose()
