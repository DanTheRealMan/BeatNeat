"""Older musical evidence survives the additive vote columns."""

from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic import command
from sqlalchemy.exc import IntegrityError
from tests.migration_head import migration_scripts
from tests.unit.db.test_track_measurements_migration import _config, _measure, _track

from beatneat.db.engine import create_database

pytestmark = pytest.mark.migration_round_trip
_COLUMNS = {
    "algorithm_version",
    "windows_measured",
    "bpm_windows_agreeing",
    "key_windows_agreeing",
}


def test_vote_columns_upgrade_round_trip_preserves_existing_rows_and_triggers(
    tmp_path: Path,
) -> None:
    scripts = migration_scripts()
    votes = next(
        (
            script
            for script in scripts.walk_revisions()
            if script.revision.endswith("_measurement_vote")
        ),
        None,
    )
    assert votes is not None
    assert isinstance(votes.down_revision, str)
    database = tmp_path / "measurement-vote.sqlite3"
    engine = create_database(database)
    config = _config(database)
    try:
        engine.dispose()
        command.downgrade(config, votes.down_revision)
        before = {column["name"] for column in sa.inspect(engine).get_columns("track_measurements")}
        assert before.isdisjoint(_COLUMNS)
        with engine.begin() as connection:
            track = _track(connection)
            _measure(connection, track)
            _measure(connection, track, kind="mood", bpm=None)
            base_generation = connection.exec_driver_sql(
                "SELECT generation FROM data_generations WHERE name = 'measurements'"
            ).scalar_one()
        engine.dispose()
        command.upgrade(config, votes.revision)
        with engine.begin() as connection:
            assert connection.exec_driver_sql(
                "SELECT outcome, bpm, initial_key, algorithm_version, windows_measured, "
                "bpm_windows_agreeing, key_windows_agreeing FROM track_measurements "
                "WHERE kind = 'tempo_key'"
            ).one() == ("measured", 120.0, "Am", 1, None, None, None)
            assert (
                connection.exec_driver_sql(
                    "SELECT generation FROM data_generations WHERE name = 'measurements'"
                ).scalar_one()
                == base_generation
            )
            connection.exec_driver_sql(
                "UPDATE track_measurements SET algorithm_version = 2, windows_measured = 3, "
                "bpm_windows_agreeing = 2, key_windows_agreeing = 0, initial_key = NULL "
                "WHERE kind = 'tempo_key'"
            )
            assert (
                connection.exec_driver_sql(
                    "SELECT generation FROM data_generations WHERE name = 'measurements'"
                ).scalar_one()
                == base_generation + 1
            )

        invalid = (
            ("algorithm_version = 0", "tempo_key"),
            ("algorithm_version = 2", "mood"),
            ("windows_measured = 4", "tempo_key"),
            ("windows_measured = 2.25", "tempo_key"),
            ("bpm_windows_agreeing = 4", "tempo_key"),
            ("key_windows_agreeing = 1", "tempo_key"),
            ("bpm_windows_agreeing = NULL", "tempo_key"),
            ("windows_measured = 1", "mood"),
        )
        for assignment, kind in invalid:
            with engine.begin() as connection, pytest.raises(IntegrityError):
                connection.exec_driver_sql(
                    f"UPDATE track_measurements SET {assignment} WHERE kind = ?", (kind,)
                )

        engine.dispose()
        command.downgrade(config, votes.down_revision)
        assert {
            column["name"] for column in sa.inspect(engine).get_columns("track_measurements")
        } == before
        with engine.connect() as connection:
            assert connection.exec_driver_sql(
                "SELECT kind, bpm, initial_key FROM track_measurements ORDER BY kind"
            ).all() == [("mood", None, None), ("tempo_key", 120.0, None)]
        engine.dispose()
        command.upgrade(config, votes.revision)
        with engine.connect() as connection:
            assert connection.exec_driver_sql(
                "SELECT kind, algorithm_version, windows_measured FROM track_measurements "
                "ORDER BY kind"
            ).all() == [("mood", 1, None), ("tempo_key", 1, None)]
    finally:
        engine.dispose()
