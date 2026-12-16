"""Migration 0073_audio_quality_profiles (0.7.88 part B): the table, its guards, a round trip,
and the cache repository (current only while the file's size and time are the recorded ones)."""

from __future__ import annotations

import json
from importlib import resources
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from beatneat.db.audio_quality_repository import (
    AudioQualityStore,
    ProfileEntry,
    profile_key,
)
from beatneat.db.engine import create_database
from beatneat.domain import audio_quality as aq

PREVIOUS = "0072_inventory_header_duration"
REVISION = "0073_audio_quality_profiles"


def _config(database_path: Path) -> Config:
    config = Config()
    config.set_main_option("script_location", str(resources.files("beatneat.db.migrations")))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database_path}")
    return config


def _tables(database_path: Path) -> set[str]:
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    try:
        return set(inspect(engine).get_table_names())
    finally:
        engine.dispose()


def _insert(connection: object, **values: object) -> None:
    row = {
        "normalized_path": "c:\\m\\a.mp3",
        "path": "C:\\m\\a.mp3",
        "size_bytes": 10,
        "modified_time_ns": 1,
        "analysis_version": aq.ANALYSIS_VERSION,
        "status": "analysed",
        "decoded": 1,
        "profile_document": "{}",
        "analysed_at": "2026-10-26T00:00:00+00:00",
        "analysis_seconds": 1.5,
        **values,
    }
    connection.execute(  # type: ignore[attr-defined]
        text(
            "INSERT INTO audio_quality_profiles (normalized_path, path, size_bytes, "
            "modified_time_ns, analysis_version, status, decoded, profile_document, analysed_at, "
            "analysis_seconds) VALUES (:normalized_path, :path, :size_bytes, :modified_time_ns, "
            ":analysis_version, :status, :decoded, :profile_document, :analysed_at, "
            ":analysis_seconds)"
        ),
        row,
    )


@pytest.mark.migration_round_trip
def test_the_profiles_table_round_trips_and_keeps_its_guards(tmp_path: Path) -> None:
    database_path = tmp_path / "round-trip.sqlite3"
    config = _config(database_path)
    command.upgrade(config, PREVIOUS)
    assert "audio_quality_profiles" not in _tables(database_path)
    command.upgrade(config, REVISION)
    assert "audio_quality_profiles" in _tables(database_path)
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    with engine.begin() as connection:
        _insert(connection)
    for bad in (
        {"status": "guessed"},
        {"profile_document": "[1, 2]"},
        {"profile_document": "not json"},
        {"size_bytes": -1},
        {"decoded": 2},
        {"normalized_path": ""},
    ):
        with pytest.raises(IntegrityError), engine.begin() as connection:
            _insert(connection, **{"normalized_path": "c:\\m\\b.mp3", **bad})
    engine.dispose()
    command.downgrade(config, PREVIOUS)
    assert "audio_quality_profiles" not in _tables(database_path)
    command.upgrade(config, REVISION)
    assert "audio_quality_profiles" in _tables(database_path)


def test_the_store_keeps_a_profile_while_the_file_is_unchanged(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    store = AudioQualityStore(sessionmaker(bind=engine))
    profile = aq.QualityProfile(
        header=aq.HeaderFacts(codec="mp3", bitrate_kbps=192.0, bitrate_mode="vbr"),
        decoded=aq.DecodedFacts(seconds=200.0, cutoff_hz=18_500.0, decode_warnings=3),
        status="analysed",
        analysis_seconds=1.25,
    )
    path = str(tmp_path / "Music" / "a.mp3")
    assert store.put_many([ProfileEntry(path, 1_000, 5, profile)]) == 1
    assert store.current([(path, 1_000, 5)]) == {profile_key(path): profile}
    # A changed file (size or time) has no current profile; the row stays until replaced.
    assert store.current([(path, 1_001, 5)]) == {}
    assert store.current([(path, 1_000, 6)]) == {}
    stored = store.get_many([profile_key(path)])[profile_key(path)]
    assert stored.decoded and stored.status == "analysed" and stored.analysis_seconds == 1.25
    # Replaced in place by a new analysis.
    header_only = aq.QualityProfile(header=aq.HeaderFacts(codec="mp3"), status="header_only")
    store.put_many([ProfileEntry(path, 1_001, 5, header_only)])
    assert store.current([(path, 1_001, 5)])[profile_key(path)].status == "header_only"
    assert store.counts() == {"header_only": 1}
    # A restored copy takes its recovery copy's profile.
    restored = str(tmp_path / "Music" / "restored.mp3")
    assert store.copy(path, restored)
    assert store.current([(restored, 1_001, 5)])[profile_key(restored)] == header_only
    assert not store.copy(str(tmp_path / "missing.mp3"), restored)
    # An analysis of another version is not current.
    with engine.begin() as connection:
        connection.execute(
            text("UPDATE audio_quality_profiles SET analysis_version = 'audio-quality-v0'")
        )
    assert store.current([(path, 1_001, 5)]) == {}
    document = json.loads(json.dumps(profile.document()))
    assert aq.QualityProfile.from_document(document) == profile
