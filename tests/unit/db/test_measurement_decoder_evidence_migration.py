"""The decoder evidence upgrade adds no guesses about earlier measurements."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic import command
from sqlalchemy.exc import IntegrityError
from tests.migration_head import migration_scripts
from tests.unit.db.test_track_measurements_migration import _config, _measure, _track

from beatneat.db.engine import create_database

pytestmark = pytest.mark.migration_round_trip
TABLE = "measurement_decoder_evidence"


def test_decoder_evidence_upgrade_binds_the_current_file_and_preserves_earlier_votes(
    tmp_path: Path,
) -> None:
    revision = next(
        (
            script
            for script in migration_scripts().walk_revisions()
            if script.revision.endswith("_measurement_decoder_evidence")
        ),
        None,
    )
    assert revision is not None and isinstance(revision.down_revision, str)
    database = tmp_path / "decoder-evidence.sqlite3"
    engine = create_database(database)
    config = _config(database)
    try:
        engine.dispose()
        command.downgrade(config, revision.down_revision)
        assert not sa.inspect(engine).has_table(TABLE)
        with engine.begin() as connection:
            track = _track(connection)
            _measure(connection, track)
        engine.dispose()
        command.upgrade(config, revision.revision)
        with engine.begin() as connection:
            assert connection.exec_driver_sql(
                "SELECT bpm, retained_bpm, retained_initial_key FROM track_measurements"
            ).one() == (120.0, None, None)
            for assignment in (
                "retained_bpm = 90",
                "bpm = NULL, retained_bpm = -5",
                "retained_initial_key = ''",
                "retained_initial_key = 'Am', initial_key = 'Dm'",
            ):
                with pytest.raises(IntegrityError):
                    connection.exec_driver_sql(f"UPDATE track_measurements SET {assignment}")
        document = json.dumps(
            [
                {
                    "start_seconds": 0.0,
                    "requested_samples": 100,
                    "received_samples": 40,
                    "sample_share": 0.4,
                    "error_lines": 1,
                    "accepted": False,
                    "key_accepted": False,
                    "forced_mp3": False,
                    "first_error_lines": 0,
                    "timed_out": False,
                    "interrupted": False,
                    "no_audio": False,
                }
            ]
        )
        insert = (
            "INSERT INTO measurement_decoder_evidence "
            "(track_id, kind, size_bytes, modified_time_ns, rule_version, windows_json, "
            "stable_failure, failure_kind) VALUES (?, 'tempo_key', ?, 7, 1, ?, 1, 'decode_failed')"
        )
        with engine.begin() as connection:
            assert not connection.exec_driver_sql(
                "SELECT * FROM measurement_decoder_evidence"
            ).all()
            with pytest.raises(IntegrityError, match="snapshot"):
                connection.exec_driver_sql(insert, (track, 99, document))
            connection.exec_driver_sql(insert, (track, 100, document))
        for assignment in (
            "size_bytes = 99",
            "modified_time_ns = 8",
            "rule_version = 0",
            "kind = 'other'",
            "windows_json = 'malformed'",
            "windows_json = '[]'",
            "windows_json = '[{}]'",
            "windows_json = '[1,2,3,4]'",
            "windows_json = json_set(windows_json, '$[0].error_lines', -1)",
            "windows_json = json_set(windows_json, '$[0].sample_share', 1.1)",
            "windows_json = json_set(windows_json, '$[0].timed_out', json('true'))",
            "windows_json = json_set(windows_json, '$[0].interrupted', json('true'))",
            "stable_failure = 2",
            "failure_kind = NULL",
            "failure_kind = 'timed_out'",
            "failure_kind = 'abstained'",
            "failure_kind = 'interrupted'",
            "stable_failure = 0",
        ):
            with engine.begin() as connection, pytest.raises(IntegrityError):
                connection.exec_driver_sql(f"UPDATE measurement_decoder_evidence SET {assignment}")
        with engine.begin() as connection:
            other = _track(connection, r"X:\Music\b.mp3")
            connection.exec_driver_sql(insert, (other, 100, document))
            connection.exec_driver_sql(
                "UPDATE inventory_records SET path = ? WHERE id = ?", (r"X:\Music\c.mp3", other)
            )
            assert connection.exec_driver_sql(
                "SELECT track_id FROM measurement_decoder_evidence"
            ).scalars().all() == [track]
            connection.exec_driver_sql(insert, (other, 100, document))
            connection.exec_driver_sql("DELETE FROM inventory_records WHERE id = ?", (other,))
            assert connection.exec_driver_sql(
                "SELECT track_id FROM measurement_decoder_evidence"
            ).scalars().all() == [track]

        engine.dispose()
        command.downgrade(config, revision.down_revision)
        assert not sa.inspect(engine).has_table(TABLE)
        with engine.connect() as connection:
            assert (
                connection.exec_driver_sql("SELECT bpm FROM track_measurements").scalar() == 120.0
            )
        engine.dispose()
        command.upgrade(config, revision.revision)
        with engine.connect() as connection:
            assert not connection.exec_driver_sql(
                "SELECT * FROM measurement_decoder_evidence"
            ).all()
            assert not connection.exec_driver_sql("PRAGMA foreign_key_check").all()
    finally:
        engine.dispose()
