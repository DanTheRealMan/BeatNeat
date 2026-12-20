"""Migration 0172: who asked a run's Pause (0.8.64 review, T1013c/T1013d)."""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy.exc import IntegrityError
from tests.migration_head import HEAD_REVISION, migration_scripts

from beatneat.db.engine import create_database
from beatneat.db.operation_run_repository import OperationRunRepository

pytestmark = pytest.mark.migration_round_trip
MODULE = importlib.import_module("beatneat.db.migrations.versions.0172_operation_run_pause_origin")
REVISION = MODULE.revision
PREVIOUS = MODULE.down_revision
# The unreleased build's 0170 is below JRiver's 0171 since the integration chained 0172 above it.
TRACK_MEASUREMENTS = "0170_track_measurements"
RUN = "a" * 32


def _config(database: Path) -> Config:
    config = Config()
    config.set_main_option("script_location", str(migration_scripts().dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database.as_posix()}")
    return config


def _columns(engine: sa.Engine) -> set[str]:
    return {column["name"] for column in sa.inspect(engine).get_columns("operation_runs")}


def _insert(connection: sa.Connection) -> None:
    OperationRunRepository(connection).insert(
        run_id=RUN,
        operation="library.tempo_key.batch.measure",
        lane="research",
        status="running",
        transport="schedule",
        arguments={},
        items=[],
        owner=None,
        owner_process_id=None,
        progress={},
    )


def test_it_follows_the_jriver_playlist_snapshots() -> None:
    # Built above 0170; chained above JRiver's 0171 at the 0.8.64 integration.
    script = migration_scripts().get_revision(REVISION)
    assert script is not None and script.down_revision == "0171_media_server_playlist_snapshots"


def test_a_runs_pause_request_keeps_who_asked_it(tmp_path: Path) -> None:
    database = tmp_path / "pause-origin.sqlite3"
    engine = create_database(database)
    config = _config(database)
    try:
        with engine.begin() as connection:
            runs = OperationRunRepository(connection)
            _insert(connection)
            assert runs.request_control(RUN, "pause", segment=1, origin="schedule_window")
            row = runs.get(RUN)
            assert row is not None and row.pause_origin == "schedule_window"
            assert runs.stored_pause_origin(RUN, segment=1) == "schedule_window"
            assert runs.stored_pause_origin(RUN, segment=2) is None
        with engine.begin() as connection, pytest.raises(IntegrityError):
            connection.exec_driver_sql("UPDATE operation_runs SET pause_origin = 'someone'")
        with engine.begin() as connection:
            # A Cancel replaces the Pause and its origin.
            assert OperationRunRepository(connection).request_control(RUN, "cancel", segment=1)
            row = OperationRunRepository(connection).get(RUN)
            assert row is not None and (row.control, row.pause_origin) == ("cancel", None)
        engine.dispose()
        command.downgrade(config, PREVIOUS)
        assert "pause_origin" not in _columns(engine)
        engine.dispose()
        command.upgrade(config, REVISION)
        assert "pause_origin" in _columns(engine)
    finally:
        engine.dispose()


def test_a_database_stamped_by_either_form_of_0170_converges(tmp_path: Path) -> None:
    # An unreleased build added the column in 0170 itself; the released 0170 does not.
    for has_column in (False, True):
        database = tmp_path / f"old-0170-{has_column}.sqlite3"
        engine = create_database(database)
        config = _config(database)
        try:
            engine.dispose()
            command.downgrade(config, TRACK_MEASUREMENTS)
            with engine.begin() as connection:
                _insert(connection)
                if has_column:
                    connection.exec_driver_sql(MODULE._ADD_SQL)
            engine.dispose()
            reopened = create_database(database)
            try:
                with reopened.connect() as connection:
                    row = OperationRunRepository(connection).get(RUN)
                    assert row is not None and row.pause_origin is None
                    version = connection.exec_driver_sql(
                        "SELECT version_num FROM alembic_version"
                    ).scalar_one()
                assert version == HEAD_REVISION
                assert "pause_origin" in _columns(reopened)
            finally:
                reopened.dispose()
        finally:
            engine.dispose()


def test_the_downgrade_runs_without_the_column_too(tmp_path: Path) -> None:
    database = tmp_path / "no-column.sqlite3"
    engine = create_database(database)
    config = _config(database)
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("ALTER TABLE operation_runs DROP COLUMN pause_origin")
        engine.dispose()
        command.downgrade(config, PREVIOUS)
        assert "pause_origin" not in _columns(engine)
    finally:
        engine.dispose()


@pytest.mark.xfail(
    strict=True,
    reason=(
        "Known limitation (T1013e ruling D): an explicit Alembic downgrade below 0172 forgets an "
        "interrupted run's kept Pause; a finished run's row never changes, so no durable "
        "equivalent can be written on the way down."
    ),
)
def test_an_interrupted_runs_kept_pause_survives_a_downgrade_and_upgrade(tmp_path: Path) -> None:
    database = tmp_path / "round-trip.sqlite3"
    engine = create_database(database)
    config = _config(database)
    try:
        with engine.begin() as connection:
            runs = OperationRunRepository(connection)
            _insert(connection)
            assert runs.request_control(RUN, "pause", segment=1, origin="user")
            assert runs.mark_interrupted(keep_owner=None) == [RUN]
        engine.dispose()
        command.downgrade(config, PREVIOUS)
        command.upgrade(config, REVISION)
        with engine.connect() as connection:
            row = OperationRunRepository(connection).get(RUN)
        assert row is not None and (row.status, row.pause_origin) == ("interrupted", "user")
    finally:
        engine.dispose()
