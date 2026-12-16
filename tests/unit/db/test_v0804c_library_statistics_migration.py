"""Migration 0082_library_statistics_snapshots (0.8.4, part C), on the real chain: the snapshot
table, its shape check (UTC fixed-width times, the trigger vocabulary, the payload's schema
version equal to the column), its indexes, the repository's writes and reads on the migrated
table, a downgrade that refuses while the table holds rows (it would discard the statistics
history, as 0081 refuses for its journals), drops the empty table, and an upgrade that creates it
again."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from beatneat.db import sqlite_library
from beatneat.db.library_statistics_repository import (
    LibraryStatisticsRepository,
    NewSnapshot,
)

PREVIOUS = "0081_poster_riff_repairs"
REVISION = "0082_library_statistics_snapshots"
_AT = "2026-11-08T12:00:00.000000+00:00"


def _errors() -> tuple[type[BaseException], ...]:
    return sqlite_library.error_types(sqlite3.DatabaseError)


def _config(database_path: Path) -> Config:
    config = Config()
    config.set_main_option("script_location", str(resources.files("beatneat.db.migrations")))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database_path}")
    return config


def _insert(connection: Any, **overrides: Any) -> None:
    row = {
        "taken_at": _AT,
        "local_date": "2026-11-08",
        "offset": -360,
        "trigger": "daily",
        "schema": 1,
        "tracks": 10,
        "payload": '{"schema_version": 1, "metrics": {}}',
        **overrides,
    }
    connection.execute(
        "INSERT INTO library_statistics_snapshots (taken_at, local_date, utc_offset_minutes, "
        "trigger_kind, schema_version, track_count, album_count, artist_count, total_bytes, "
        "total_duration_seconds, compute_milliseconds, payload_document) VALUES "
        "(:taken_at, :local_date, :offset, :trigger, :schema, :tracks, 1, 1, 100, 10.5, 3, "
        ":payload)",
        row,
    )


def _objects(path: Path) -> set[str]:
    connection = sqlite_library.connect(path)
    try:
        return {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE tbl_name = 'library_statistics_snapshots'"
            )
        }
    finally:
        connection.close()


@pytest.mark.migration_round_trip
def test_0082_snapshot_table_shape_indexes_and_round_trip(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    config = _config(database)
    command.upgrade(config, PREVIOUS)
    assert _objects(database) == set()
    command.upgrade(config, REVISION)
    assert _objects(database) == {
        "library_statistics_snapshots",
        "ix_library_statistics_snapshots_taken",
        "ix_library_statistics_snapshots_trigger",
        "ix_library_statistics_snapshots_local_date",
    }
    connection = sqlite_library.connect(database)
    try:
        _insert(connection)
        for overrides in (
            {"trigger": "hourly"},
            {"taken_at": "2026-11-08T12:00:00+00:00"},  # not fixed-width
            {"taken_at": "2026-11-08T06:00:00.000000-06:00"},  # not UTC
            {"local_date": "2026-11-8"},
            {"schema": 2},  # the payload says 1
            {"tracks": -1},
            {"payload": "[]"},
            {"payload": "not json"},
            {"offset": 2000},
        ):
            with pytest.raises(_errors()):
                _insert(connection, **overrides)
        # Rows are derived statistics: retention updates nothing and deletes them.
        connection.execute("DELETE FROM library_statistics_snapshots")
        connection.commit()
        plan = connection.execute(
            "EXPLAIN QUERY PLAN SELECT id FROM library_statistics_snapshots "
            "WHERE taken_at >= ? AND taken_at <= ? ORDER BY taken_at",
            (_AT, _AT),
        ).fetchall()
        assert any("ix_library_statistics_snapshots_taken" in str(row) for row in plan)
    finally:
        connection.close()

    # The repository writes and reads the migrated table.
    engine = create_engine(f"sqlite:///{database}", module=sqlite_library.dbapi())
    try:
        with Session(engine) as session:
            repository = LibraryStatisticsRepository(session)
            assert repository.available
            snapshot_id = repository.insert(
                NewSnapshot(
                    taken_at=datetime(2026, 11, 8, 18, 0, tzinfo=UTC),
                    local_date="2026-11-08",
                    utc_offset_minutes=-360,
                    trigger="manual",
                    schema_version=1,
                    track_count=3,
                    album_count=1,
                    artist_count=2,
                    total_bytes=9,
                    total_duration_seconds=600.0,
                    compute_milliseconds=5,
                    payload={"metrics": {"formats": {"counts": {"mp3": 3}}}, "changes": None},
                )
            )
            session.commit()
            row = repository.get(snapshot_id)
            assert row is not None and row.trigger == "manual" and row.track_count == 3
            page = repository.page(metric_paths=("formats.counts",), with_changes=True)
            assert [item.selected for item in page] == [{"formats.counts": {"mp3": 3}}]
            assert repository.has_local_date("2026-11-08")
    finally:
        engine.dispose()

    # A table with rows refuses the downgrade and keeps them (and the revision).
    with pytest.raises(RuntimeError, match="statistics history"):
        command.downgrade(config, PREVIOUS)
    connection = sqlite_library.connect(database)
    try:
        assert (
            connection.execute("SELECT COUNT(*) FROM library_statistics_snapshots").fetchone()[0]
            == 1
        )
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone()[0] == (
            REVISION
        )
        # Retention (or the user) empties it; the empty table downgrades.
        connection.execute("DELETE FROM library_statistics_snapshots")
        connection.commit()
    finally:
        connection.close()
    command.downgrade(config, PREVIOUS)
    assert _objects(database) == set()
    command.upgrade(config, REVISION)
    assert "library_statistics_snapshots" in _objects(database)
