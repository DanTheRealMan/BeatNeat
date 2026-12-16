from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config, _errors

from beatneat.db import sqlite_library


def test_origin_cache_migration_accepts_only_well_shaped_measurements(tmp_path: Path) -> None:
    database = tmp_path / "origin.sqlite3"
    config = _config(database)
    previous, revision = "0103_intake_inbox", "0104_lossy_origin"
    command.upgrade(config, previous)
    command.upgrade(config, revision)
    statement = (
        "INSERT INTO lossy_origin_results (normalized_path, size_bytes, modified_time_ns, "
        "analysis_version, sensitivity, verdict, confidence, cutoff_hz, evidence, "
        "profile_document) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
    )
    valid = (
        "library/track.flac",
        15,
        250,
        "1",
        "balanced",
        "upsampled",
        "moderate",
        21000,
        "A measured cutoff.",
        "{}",
    )
    with closing(sqlite_library.connect(database)) as connection, connection:
        connection.execute(statement, valid)
        for index, invalid in ((1, -1), (5, "apply"), (6, "sure"), (7, -1), (9, "[]")):
            bad = list(valid)
            bad[0], bad[index] = "library/bad.flac", invalid
            with pytest.raises(_errors()):
                connection.execute(statement, bad)
    command.downgrade(config, previous)
    with closing(sqlite_library.connect(database)) as connection:
        assert (
            connection.execute(
                "SELECT name FROM sqlite_master WHERE name = 'lossy_origin_results'"
            ).fetchone()
            is None
        )
    command.upgrade(config, revision)
    with closing(sqlite_library.connect(database)) as connection:
        assert connection.execute("SELECT count(*) FROM lossy_origin_results").fetchone()[0] == 0
