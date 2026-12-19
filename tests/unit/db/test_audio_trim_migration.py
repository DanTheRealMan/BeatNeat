"""Migration 0188: the measured edges and the proposed cuts (0.9.1)."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from tests.migration_head import migration_scripts
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config, _errors

from beatneat.db import sqlite_library

_REVISION = "0188_audio_trim_findings"
_BEFORE = "0187_usual_tempo"
_SCAN = {
    "normalized_path": "library/song.mp3",
    "size_bytes": 10,
    "modified_time_ns": 20,
    "scan_version": 1,
    "state": "read",
    "edges_document": "{}",
    "exact_document": None,
    "scanned_at": "2026-12-17T00:00:00+00:00",
}
_FINDING = {
    "normalized_path": "library/song.mp3",
    "path": "Library/Song.mp3",
    "size_bytes": 10,
    "modified_time_ns": 20,
    "sample_rate": 44_100,
    "total_samples": 1_000_000,
    "keep_from": 88_200,
    "keep_to": 1_000_000,
    "start_reason": "silence",
    "end_reason": None,
    "confidence": "sure",
    "offer": "trim",
    "copy_path": None,
    "copy_normalized_path": None,
    "audio_identity": "44100:2:1000000:00",
    "evidence_document": "{}",
    "state": "new",
    "found_at": "2026-12-17T00:00:00+00:00",
    "state_changed_at": "2026-12-17T00:00:00+00:00",
}


_COMPARE = {
    "offer": "compare",
    "confidence": "check",
    "copy_path": "Library/Other.flac",
    "copy_normalized_path": "library/other copy.flac",
}
_RADIO = {"start_reason": "previous_song", "confidence": "check"}


def _insert(connection: object, table: str, values: dict[str, object]) -> None:
    names = ", ".join(values)
    places = ", ".join("?" for _ in values)
    connection.execute(  # type: ignore[attr-defined]
        f"INSERT INTO {table} ({names}) VALUES ({places})",
        tuple(values.values()),
    )


def test_only_a_cut_that_keeps_the_song_is_stored(tmp_path: Path) -> None:
    database = tmp_path / "library.sqlite3"
    config = _config(database)
    assert migration_scripts().get_revision(_REVISION).down_revision == _BEFORE
    command.upgrade(config, _REVISION)
    with closing(sqlite_library.connect(database)) as connection, connection:
        _insert(connection, "audio_trim_scans", _SCAN)
        _insert(connection, "audio_trim_findings", _FINDING)
        for changed in (
            {"state": "maybe"},
            {"edges_document": "[]"},
            {"exact_document": "1"},
            {"scan_version": 0},
        ):
            with pytest.raises(_errors()):
                _insert(
                    connection,
                    "audio_trim_scans",
                    {**_SCAN, "normalized_path": "library/other.mp3", **changed},
                )
        for changed in (
            {"keep_from": 0},
            {"keep_to": 88_200},
            {"keep_to": 1_000_001},
            {"keep_to": 900_000},
            {"start_reason": "next_song"},
            {"start_reason": None},
            {"end_reason": "silence"},
            {"confidence": "certain"},
            # Another song is never sure or likely, nor is a file with another copy to compare.
            {**_RADIO, "confidence": "sure"},
            {**_RADIO, "confidence": "likely"},
            {"keep_to": 900_000, "end_reason": "next_song", "confidence": "likely"},
            {**_RADIO, **_COMPARE, "confidence": "sure"},
            {**_COMPARE, "start_reason": None, "keep_from": 0, "confidence": "sure"},
            {**_COMPARE, "copy_path": None, "copy_normalized_path": None},
            {**_COMPARE, "copy_normalized_path": None},
            {"start_reason": None, "keep_from": 0},
            {**_COMPARE, "offer": "keep_copy"},
            {**_COMPARE, "offer": "trim"},
            {"audio_identity": ""},
            {"audio_identity": None},
            {"state": "done"},
            {"evidence_document": "[]"},
            {"normalized_path": "library/song.mp3"},
        ):
            with pytest.raises(_errors()):
                _insert(
                    connection,
                    "audio_trim_findings",
                    {**_FINDING, "normalized_path": "library/other.mp3", **changed},
                )
        for number, stored in enumerate(
            (
                {"confidence": "likely"},
                {"keep_to": 900_000, "end_reason": "silence"},
                _RADIO,
                {**_RADIO, **_COMPARE},
                # Two copies to compare, and no cut.
                {**_COMPARE, "start_reason": None, "keep_from": 0},
            )
        ):
            _insert(
                connection,
                "audio_trim_findings",
                {**_FINDING, "normalized_path": f"library/{number}.mp3", **stored},
            )
        # A read that failed is listed, and holds nothing.
        _insert(
            connection,
            "audio_trim_scans",
            {**_SCAN, "normalized_path": "library/away.mp3", "state": "failed"},
        )
    command.downgrade(config, _BEFORE)
    with closing(sqlite_library.connect(database)) as connection:
        left = connection.execute(
            "SELECT count(*) FROM sqlite_master WHERE name LIKE '%audio_trim%'"
        ).fetchone()[0]
    assert left == 0
    command.upgrade(config, _REVISION)
    with closing(sqlite_library.connect(database)) as connection:
        assert connection.execute("SELECT count(*) FROM audio_trim_findings").fetchone()[0] == 0
