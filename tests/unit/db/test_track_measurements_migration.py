"""Migration 0170: each track's current mood, tempo and key measurement outcome (0.8.64)."""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy.exc import IntegrityError
from tests.migration_head import migration_scripts

from beatneat.db.engine import create_database

pytestmark = pytest.mark.migration_round_trip
MODULE = importlib.import_module("beatneat.db.migrations.versions.0170_track_measurements")
REVISION = MODULE.revision
PREVIOUS = MODULE.down_revision


def _config(database: Path) -> Config:
    config = Config()
    config.set_main_option("script_location", str(migration_scripts().dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database.as_posix()}")
    return config


def _track(connection: sa.Connection, path: str = r"X:\Music\a.mp3") -> int:
    connection.exec_driver_sql(
        "INSERT INTO inventory_records (path, normalized_path, filename, size_bytes, "
        "modified_time_ns, status, discovered_at, artwork_count) "
        "VALUES (?, ?, 'a.mp3', 100, 7, 'ok', '2026-12-03 00:00:00.000000', 0)",
        (path, path.casefold()),
    )
    return int(connection.exec_driver_sql("SELECT max(id) FROM inventory_records").scalar_one())


def _measure(
    connection: sa.Connection,
    track: int,
    *,
    kind: str = "tempo_key",
    size: int = 100,
    outcome: str = "measured",
    bpm: float | None = 120.0,
) -> None:
    connection.exec_driver_sql(
        "INSERT INTO track_measurements (track_id, kind, size_bytes, modified_time_ns, outcome, "
        "bpm, initial_key, has_suggestion, measured_at) VALUES (?, ?, ?, 7, ?, ?, ?, 0, "
        "'2026-12-03T00:00:00+00:00')",
        (track, kind, size, outcome, bpm, "Am" if bpm is not None else None),
    )


def test_a_measurement_is_bound_to_the_bytes_it_measured(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "measurements.sqlite3")
    try:
        with engine.begin() as connection:
            track = _track(connection)
            _measure(connection, track)
            _measure(connection, track, kind="mood", bpm=None)
        with engine.begin() as connection, pytest.raises(IntegrityError, match="snapshot"):
            _measure(connection, _track(connection, r"X:\Music\b.mp3"), size=101)
        with engine.begin() as connection, pytest.raises(IntegrityError):
            # A mood row never carries a tempo.
            connection.exec_driver_sql("UPDATE track_measurements SET bpm = 99 WHERE kind = 'mood'")
        with engine.begin() as connection, pytest.raises(IntegrityError):
            _measure(connection, track, kind="loudness", bpm=None)
        with engine.begin() as connection:
            # Read again unchanged: the rows stay; a changed file loses them.
            connection.exec_driver_sql("UPDATE inventory_records SET status = 'ok'")
            assert (
                connection.exec_driver_sql("SELECT count(*) FROM track_measurements").scalar_one()
                == 2
            )
            connection.exec_driver_sql("UPDATE inventory_records SET size_bytes = 120")
            assert (
                connection.exec_driver_sql("SELECT count(*) FROM track_measurements").scalar_one()
                == 0
            )
    finally:
        engine.dispose()


def test_round_trip_drops_and_recreates_the_table(tmp_path: Path) -> None:
    database = tmp_path / "round-trip.sqlite3"
    engine = create_database(database)
    script = migration_scripts().get_revision(REVISION)
    assert script is not None and script.down_revision == PREVIOUS
    config = _config(database)
    try:
        with engine.begin() as connection:
            _measure(connection, _track(connection))
        engine.dispose()
        command.downgrade(config, PREVIOUS)
        assert not sa.inspect(engine).has_table(MODULE.TABLE)
        with engine.connect() as connection:
            names = {
                row[0]
                for row in connection.exec_driver_sql(
                    "SELECT name FROM sqlite_master WHERE type = 'trigger'"
                )
            }
        assert MODULE.INVALIDATE_TRIGGER not in names
        engine.dispose()
        command.upgrade(config, REVISION)
        assert sa.inspect(engine).has_table(MODULE.TABLE)
        with engine.begin() as connection:
            assert (
                connection.exec_driver_sql("SELECT count(*) FROM track_measurements").scalar_one()
                == 0
            )
    finally:
        engine.dispose()


def _run(
    connection: sa.Connection,
    run_id: str,
    operation: str,
    finished: str,
    *,
    submitted: str | None = None,
) -> None:
    from beatneat.db.operation_run_repository import OperationRunRepository

    OperationRunRepository(connection).insert(
        run_id=run_id,
        operation=operation,
        lane="research",
        status="running",
        transport="mcp",
        arguments={"scope": {"library": True}},
        items=[],
        owner=None,
        owner_process_id=None,
        progress={},
        now=submitted,
    )
    connection.exec_driver_sql(
        "UPDATE operation_runs SET status = 'completed', finished_at = ? WHERE run_id = ?",
        (finished, run_id),
    )
    connection.exec_driver_sql(
        "INSERT INTO tempo_key_batches (run_id, scope_count, candidate_count) VALUES (?, 4, 4)",
        (run_id,),
    )


def _result(
    connection: sa.Connection,
    run_id: str,
    ordinal: int,
    track: int,
    outcome: str,
    *,
    size: int = 100,
    document: dict[str, object] | None = None,
    suggestion: bool = False,
) -> None:
    import json

    connection.exec_driver_sql(
        "INSERT INTO tempo_key_batch_tracks (run_id, ordinal, inventory_id, normalized_path, "
        "path, size_bytes, modified_time_ns, outcome, measurement_document, has_suggestion) "
        "VALUES (?, ?, ?, ?, ?, ?, 7, ?, ?, ?)",
        (
            run_id,
            ordinal,
            track,
            rf"x:\music\{track}.mp3",
            rf"X:\Music\{track}.mp3",
            size,
            outcome,
            json.dumps({"status": outcome, **(document or {})}),
            suggestion,
        ),
    )


@pytest.mark.parametrize(
    "operation", ["library.tempo_key.batch.measure", "library.mood.batch.measure"]
)
def test_unreadable_measurements_require_current_corroborated_decoder_evidence(
    tmp_path: Path, operation: str
) -> None:
    from beatneat.application.unreadable_files import health_fingerprint_failures
    from beatneat.db.engine import create_session_factory
    from beatneat.db.tempo_key_batch_repository import unreadable_measurements

    engine = create_database(tmp_path / "unreadable-evidence.sqlite3")
    run_id = "a" * 32
    cases = (
        ("ok", 100, "decode_failed", "no_audio", False),  # Explicit evidence
        ("ok", 100, "decode_failed", "no_audio", True),  # Playable fingerprint
        ("ok", 100, "decode_failed", None, False),  # Uncorroborated legacy result
        ("error", 100, "read_failed", "file_in_use", False),
        ("error", 100, "tag_read_failed", None, False),
        ("ok", 100, "decode_failed", None, False),  # Invalid JSON below
        ("error", 100, "decode_failed", None, False),  # Legacy result with a failed scan
        ("no_id3", 0, "decode_failed", None, False),  # Empty even without a scan error
        ("error", 100, "unavailable", None, False),  # Decoder failed to start
        ("error", 100, "decode_failed", None, True),  # Scan error but playable
        ("unavailable", 100, "decode_failed", "no_audio", False),
    )
    try:
        with engine.begin() as connection:
            _run(connection, run_id, operation, "2026-12-03T00:00:00Z")
            for ordinal, (status, size, outcome, marker, ready) in enumerate(cases, start=1):
                track = _track(connection, rf"X:\Music\{ordinal}.mp3")
                fingerprint = "ready" if ready else "not_started"
                connection.exec_driver_sql(
                    "UPDATE inventory_records SET status = ?, size_bytes = ?, "
                    "fingerprint_state = ? "
                    "WHERE id = ?",
                    (status, size, fingerprint, track),
                )
                document = {"failure_kind": marker} if marker is not None else None
                _result(connection, run_id, ordinal, track, outcome, size=size, document=document)
            connection.exec_driver_sql(
                "UPDATE tempo_key_batch_tracks SET measurement_document = 'broken json' "
                "WHERE run_id = ? AND ordinal = 6",
                (run_id,),
            )
        sessions = create_session_factory(engine)
        with sessions() as session:
            count, items = unreadable_measurements(session, paths=None, offset=0, limit=10)
            assert (count, [item.path for item in items]) == (
                3,
                [r"X:\Music\1.mp3", r"X:\Music\7.mp3", r"X:\Music\8.mp3"],
            )
            assert [item.message for item in items] == [
                "The decoder found no audio.",
                "The library scan and the decoder could not read the file.",
                "The file is empty.",
            ]
            scoped_count, scoped = unreadable_measurements(
                session, paths=[r"x:\music\2.mp3", r"x:\music\7.mp3"], offset=0, limit=10
            )
            assert (scoped_count, [item.path for item in scoped]) == (1, [r"X:\Music\7.mp3"])
        assert health_fingerprint_failures(sessions).measurement_unreadable == 3
        with engine.begin() as connection:
            connection.exec_driver_sql("UPDATE inventory_records SET size_bytes = 100 WHERE id = 8")
        assert health_fingerprint_failures(sessions).measurement_unreadable == 2
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "UPDATE inventory_records SET modified_time_ns = 8 WHERE id IN (1, 7)"
            )
        assert health_fingerprint_failures(sessions).measurement_unreadable == 0
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    ("measured", "submitted", "still_unreadable"),
    [
        ("2026-12-03T00:00:00+00:00", "2026-12-03T00:00:00.000000+00:00", False),
        ("2026-12-03T01:00:00+01:00", "2026-12-03T00:00:00.000000Z", False),
        ("2026-12-03T00:00:00.000001Z", "2026-12-03T00:00:00.000002Z", True),
    ],
)
def test_unreadable_measurements_compare_instants(
    tmp_path: Path, measured: str, submitted: str, still_unreadable: bool
) -> None:
    from beatneat.db.engine import create_session_factory
    from beatneat.db.tempo_key_batch_repository import BATCH_MEASURE, unreadable_measurements

    engine = create_database(tmp_path / "unreadable-timestamps.sqlite3")
    failed, successful = "a" * 32, "b" * 32
    try:
        with engine.begin() as connection:
            track = _track(connection, r"X:\Music\1.mp3")
            _run(connection, failed, BATCH_MEASURE, submitted, submitted=submitted)
            _result(
                connection,
                failed,
                1,
                track,
                "decode_failed",
                document={"failure_kind": "no_audio"},
            )
            _measure(connection, track)
            connection.exec_driver_sql(
                "UPDATE track_measurements SET measured_at = ?, run_id = ?",
                (measured, successful),
            )
        with create_session_factory(engine)() as session:
            count, items = unreadable_measurements(session, paths=None, offset=0, limit=10)
        assert count == len(items) == int(still_unreadable)
    finally:
        engine.dispose()


def test_the_upgrade_carries_the_earlier_runs_current_results(tmp_path: Path) -> None:
    database = tmp_path / "carried.sqlite3"
    engine = create_database(database)
    config = _config(database)
    old, new, mood = "a" * 32, "b" * 32, "c" * 32
    try:
        engine.dispose()
        command.downgrade(config, PREVIOUS)
        with engine.begin() as connection:
            first = _track(connection, r"X:\Music\1.mp3")
            stale = _track(connection, r"X:\Music\2.mp3")
            failed = _track(connection, r"X:\Music\3.mp3")
            held = _track(connection, r"X:\Music\4.mp3")
            _run(connection, old, "library.tempo_key.batch.measure", "2026-11-20T03:00:00+00:00")
            _run(connection, new, "library.tempo_key.batch.measure", "2026-12-01T03:00:00+00:00")
            _run(connection, mood, "library.mood.batch.measure", "2026-12-02T03:00:00+00:00")
            _result(connection, old, 1, first, "measured", document={"bpm": 99.0})
            _result(
                connection,
                new,
                1,
                first,
                "measured",
                document={"bpm": 121.5, "initial_key": "F# minor"},
                suggestion=True,
            )
            # Measured from bytes the file no longer has: measured again.
            _result(connection, new, 2, stale, "measured", size=90, document={"bpm": 80.0})
            # A failed read says nothing about the file: measured again.
            _result(connection, new, 3, failed, "read_failed")
            _result(connection, new, 4, held, "held_by_policy")
            _result(connection, mood, 1, first, "existing_mood")
            _result(connection, mood, 2, failed, "abstained")
            _result(connection, mood, 3, stale, "abstained", size=90)
        engine.dispose()
        command.upgrade(config, REVISION)
        with engine.begin() as connection:
            rows = {
                (track, kind): (outcome, bpm, key, suggestion, run)
                for track, kind, outcome, bpm, key, suggestion, run in connection.exec_driver_sql(
                    "SELECT track_id, kind, outcome, bpm, initial_key, has_suggestion, run_id "
                    "FROM track_measurements"
                )
            }
    finally:
        engine.dispose()
    assert rows == {
        (first, "tempo_key"): ("measured", 121.5, "F#m", 1, new),
        (held, "tempo_key"): ("held_by_policy", None, None, 0, new),
        (first, "mood"): ("existing_mood", None, None, 0, mood),
        (failed, "mood"): ("abstained", None, None, 0, mood),
    }


def test_backfill_does_not_count_prior_decode_failures(tmp_path: Path) -> None:
    # Codex T1013: a failed or timed-out decode, and a decoder that could not run, were carried
    # as current measurements and never measured again.
    database = tmp_path / "backfill.sqlite3"
    engine = create_database(database)
    config = _config(database)
    tempo, mood = "a" * 32, "b" * 32
    try:
        engine.dispose()
        command.downgrade(config, PREVIOUS)
        with engine.begin() as connection:
            first = _track(connection, r"X:\Music\first.mp3")
            second = _track(connection, r"X:\Music\second.mp3")
            _run(connection, tempo, "library.tempo_key.batch.measure", "2026-12-03T03:00:00+00:00")
            _run(connection, mood, "library.mood.batch.measure", "2026-12-03T03:00:00+00:00")
            _result(connection, tempo, 1, first, "decode_failed")
            _result(connection, tempo, 2, second, "unavailable")
            _result(connection, mood, 1, second, "unavailable")
        engine.dispose()
        command.upgrade(config, REVISION)
        with engine.connect() as connection:
            carried = connection.exec_driver_sql(
                "SELECT kind, outcome FROM track_measurements ORDER BY kind"
            ).all()
        assert carried == []
    finally:
        engine.dispose()


def test_migration_upgrades_a_legacy_row_with_a_pre_epoch_mtime(tmp_path: Path) -> None:
    # Codex T1013: a file dated before 1970 (a negative modification time, which the inventory
    # and the batch tables accept) aborted the upgrade.
    database = tmp_path / "pre-epoch.sqlite3"
    engine = create_database(database)
    config = _config(database)
    run = "a" * 32
    try:
        engine.dispose()
        command.downgrade(config, PREVIOUS)
        with engine.begin() as connection:
            # Track 1 at the path its batch result names (``_result``).
            track = _track(connection, r"X:\Music\1.mp3")
            _run(connection, run, "library.tempo_key.batch.measure", "2026-12-03T03:00:00+00:00")
            _result(connection, run, 1, track, "measured", document={"bpm": 100})
            connection.exec_driver_sql(
                "UPDATE inventory_records SET modified_time_ns = -1000000000"
            )
            connection.exec_driver_sql(
                "UPDATE tempo_key_batch_tracks SET modified_time_ns = -1000000000"
            )
        engine.dispose()
        command.upgrade(config, REVISION)
        with engine.begin() as connection:
            assert connection.exec_driver_sql(
                "SELECT modified_time_ns, bpm FROM track_measurements"
            ).all() == [(-1_000_000_000, 100.0)]
            # Measured again later, the signed time is kept as well.
            connection.exec_driver_sql("DELETE FROM track_measurements")
            connection.exec_driver_sql(
                "INSERT INTO track_measurements (track_id, kind, size_bytes, modified_time_ns, "
                "outcome, measured_at) VALUES (?, 'mood', 100, -1000000000, 'abstained', "
                "'2026-12-04T00:00:00Z')",
                (track,),
            )
    finally:
        engine.dispose()


# ---- Codex T1013b -------------------------------------------------------------------------------
@pytest.mark.parametrize("outdated_path", [False, True])
def test_upgrade_only_carries_a_result_for_the_current_path(
    tmp_path: Path, outdated_path: bool
) -> None:
    # A replacement at another path with the same size and date took the old track's BPM.
    database = tmp_path / "legacy-path.sqlite3"
    engine = create_database(database)
    config = _config(database)
    run = "a" * 32
    try:
        engine.dispose()
        command.downgrade(config, PREVIOUS)
        with engine.begin() as connection:
            track = _track(connection, r"X:\Music\1.mp3")
            assert track == 1
            _run(connection, run, "library.tempo_key.batch.measure", "2026-12-03T03:00:00+00:00")
            _result(connection, run, 1, track, "measured", document={"bpm": 113.0})
            if outdated_path:
                replacement = r"X:\Music\replacement.mp3"
                connection.exec_driver_sql(
                    "UPDATE inventory_records SET path = ?, normalized_path = ? WHERE id = ?",
                    (replacement, replacement.casefold(), track),
                )
        engine.dispose()
        command.upgrade(config, REVISION)
        with engine.connect() as connection:
            facts = (
                connection.exec_driver_sql(
                    "SELECT bpm FROM track_measurements WHERE track_id = ?", (track,)
                )
                .scalars()
                .all()
            )
        assert facts == ([] if outdated_path else [113.0])
    finally:
        engine.dispose()


def test_upgrade_skips_negative_size_and_downgrades(tmp_path: Path) -> None:
    database = tmp_path / "legacy-size.sqlite3"
    engine = create_database(database)
    config = _config(database)
    run = "a" * 32
    try:
        engine.dispose()
        command.downgrade(config, PREVIOUS)
        with engine.begin() as connection:
            negative = _track(connection, r"X:\Music\1.mp3")
            valid = _track(connection, r"X:\Music\2.mp3")
            _run(connection, run, "library.tempo_key.batch.measure", "2026-12-03T03:00:00+00:00")
            # The predecessor refuses a negative batch size: a deliberately malformed row checks
            # the fill's own guard.
            connection.exec_driver_sql("PRAGMA ignore_check_constraints = ON")
            try:
                _result(connection, run, 1, negative, "measured", size=-1, document={"bpm": 113.0})
                connection.exec_driver_sql(
                    "UPDATE inventory_records SET size_bytes = -1 WHERE id = ?", (negative,)
                )
            finally:
                connection.exec_driver_sql("PRAGMA ignore_check_constraints = OFF")
            _result(connection, run, 2, valid, "measured", document={"bpm": 101.0})
            connection.exec_driver_sql("UPDATE inventory_records SET modified_time_ns = -5")
            connection.exec_driver_sql("UPDATE tempo_key_batch_tracks SET modified_time_ns = -5")
        engine.dispose()
        command.upgrade(config, REVISION)
        with engine.connect() as connection:
            current = connection.exec_driver_sql(
                "SELECT track_id, size_bytes, modified_time_ns FROM track_measurements"
            ).all()
        assert current == [(valid, 100, -5)]
        engine.dispose()
        command.downgrade(config, PREVIOUS)
        with engine.connect() as connection:
            assert connection.exec_driver_sql(
                "SELECT size_bytes, modified_time_ns FROM inventory_records ORDER BY id"
            ).all() == [(-1, -5), (100, -5)]
            assert (
                connection.exec_driver_sql(
                    "SELECT count(*) FROM sqlite_master WHERE name = 'track_measurements'"
                ).scalar_one()
                == 0
            )
            assert (
                connection.exec_driver_sql(
                    "SELECT count(*) FROM data_generations WHERE name = 'measurements'"
                ).scalar_one()
                == 0
            )
    finally:
        engine.dispose()


def test_every_change_of_a_measurement_moves_its_change_counter(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "counter.sqlite3")

    def generation(connection: sa.Connection) -> int:
        return int(
            connection.exec_driver_sql(
                "SELECT generation FROM data_generations WHERE name = 'measurements'"
            ).scalar_one()
        )

    try:
        with engine.begin() as connection:
            track = _track(connection)
            start = generation(connection)
            _measure(connection, track)
            assert generation(connection) == start + 1
            connection.exec_driver_sql("UPDATE track_measurements SET initial_key = 'Em'")
            assert generation(connection) == start + 2
            # A changed file loses its measurement (the invalidation): the counter moves too.
            connection.exec_driver_sql("UPDATE inventory_records SET size_bytes = 120")
            assert generation(connection) == start + 3
    finally:
        engine.dispose()
