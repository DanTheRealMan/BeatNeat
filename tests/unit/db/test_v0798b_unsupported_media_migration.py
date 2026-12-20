"""Migration 0080_unsupported_media_files (0.7.98, part B), on the real chain: the
derived list of the audio files a scan finds but BeatNeat does not read, its shape checks, the
repository's upsert / reconcile / page, and an upgrade-downgrade-upgrade round trip."""

from __future__ import annotations

import sqlite3
from importlib import resources
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from beatneat.db import sqlite_library
from beatneat.db.unsupported_media_repository import UnsupportedMediaRepository
from beatneat.domain.scope import ScanRoot

# Part A's 0079 (the 0.7.98 merge re-chained 0080 onto it; built on 0078).
PREVIOUS = "0079_duplicate_user_data_carries"
REVISION = "0080_unsupported_media_files"
_AT = "2026-11-04T12:00:00+00:00"


def _errors() -> tuple[type[BaseException], ...]:
    return sqlite_library.error_types(sqlite3.DatabaseError)


def _config(database_path: Path) -> Config:
    config = Config()
    config.set_main_option("script_location", str(resources.files("beatneat.db.migrations")))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database_path}")
    return config


def _tables(database: Path) -> set[str]:
    connection = sqlite_library.connect(database)
    try:
        return {
            str(row[0])
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
    finally:
        connection.close()


@pytest.mark.migration_round_trip
def test_0080_table_checks_repository_and_round_trip(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    config = _config(database)
    command.upgrade(config, PREVIOUS)
    command.upgrade(config, REVISION)
    connection = sqlite_library.connect(database)
    try:
        insert = (
            "INSERT INTO unsupported_media_files (path, normalized_path, suffix, size_bytes, "
            "modified_time_ns, content, status, first_seen_at, last_seen_at) "
            "VALUES (?, ?, ?, ?, 0, NULL, ?, ?, ?)"
        )
        with pytest.raises(_errors()):
            connection.execute(insert, ("a", "a", ".shn", -1, "present", _AT, _AT))
        with pytest.raises(_errors()):
            connection.execute(insert, ("a", "a", ".shn", 0, "deleted", _AT, _AT))
        connection.execute(insert, ("a", "a", ".shn", 0, "present", _AT, _AT))
        with pytest.raises(_errors()):
            connection.execute(insert, ("A", "a", ".shn", 0, "present", _AT, _AT))
        connection.rollback()
    finally:
        connection.close()

    engine = create_engine(f"sqlite:///{database}")
    sessions = sessionmaker(engine)
    root = tmp_path / "Music"
    show = root / "Bootlegs" / "sci"
    try:
        with sessions.begin() as session:
            repository = UnsupportedMediaRepository(session)
            for name, size, content in (("t1.shn", 0, "empty"), ("t2.wav", 44, "wav")):
                repository.upsert(
                    path=show / name,
                    size_bytes=size,
                    modified_time_ns=1,
                    content=content,
                    scan_job_id="job",
                )
            repository.upsert(
                path=show / "t1.shn",
                size_bytes=0,
                modified_time_ns=2,
                content="empty",
                scan_job_id="j2",
            )
        with sessions.begin() as session:
            gone = UnsupportedMediaRepository(session).mark_gone(
                roots=(ScanRoot(root, True),), seen=[]
            )
        with sessions() as session:
            items, total, counts = UnsupportedMediaRepository(session).page(
                statuses=("present", "gone")
            )
            empty, empty_total, _counts = UnsupportedMediaRepository(session).page(
                statuses=("gone",), zero_length_only=True, suffixes=["shn"]
            )
    finally:
        engine.dispose()
    assert gone == 2 and total == 2
    assert {item.status for item in items} == {"gone"}
    assert counts["by_suffix"] == {
        ".shn": {"files": 1, "zero_length": 1, "bytes": 0},
        ".wav": {"files": 1, "zero_length": 0, "bytes": 44},
    }
    assert empty_total == 1 and empty[0].zero_length and empty[0].modified_time_ns == 2

    # A derived index: the downgrade drops it and the next upgrade creates it empty.
    command.downgrade(config, PREVIOUS)
    assert "unsupported_media_files" not in _tables(database)
    command.upgrade(config, REVISION)
    assert "unsupported_media_files" in _tables(database)
