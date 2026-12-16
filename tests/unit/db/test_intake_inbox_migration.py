from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config, _errors

from beatneat.db import sqlite_library


def test_intake_inbox_adds_only_snapshot_evidence_and_round_trips(tmp_path: Path) -> None:
    database = tmp_path / "intake.sqlite3"
    config = _config(database)
    previous = "0102_ai_provider_choices"
    revision = "0103_intake_inbox"
    command.upgrade(config, previous)
    command.upgrade(config, revision)
    with closing(sqlite_library.connect(database)) as connection, connection:
        connection.execute(
            "INSERT INTO intake_entries VALUES (?, ?, ?, ?, ?)",
            ("incoming/track.flac", 10, 50, "better_copy", "library/track.mp3"),
        )
        for data in (
            ("incoming/bad.flac", -1, 50, "new", None),
            ("incoming/bad.flac", 10, 50, "apply", None),
            ("incoming/bad.flac", 10, 50, "better_copy", None),
            ("incoming/bad.flac", 10, 50, "new", "library/track.mp3"),
        ):
            with pytest.raises(_errors()):
                connection.execute("INSERT INTO intake_entries VALUES (?, ?, ?, ?, ?)", data)
    command.downgrade(config, previous)
    with closing(sqlite_library.connect(database)) as connection:
        assert (
            connection.execute(
                "SELECT name FROM sqlite_master WHERE name = 'intake_entries'"
            ).fetchone()
            is None
        )
    command.upgrade(config, revision)
    with closing(sqlite_library.connect(database)) as connection:
        assert connection.execute("SELECT count(*) FROM intake_entries").fetchone()[0] == 0
