"""SQLite guards protect confirmed AcoustID submission history."""

from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config, _errors

from beatneat.db import sqlite_library


def test_contribution_migration_guards_and_round_trip(tmp_path: Path) -> None:
    database = tmp_path / "contributions.sqlite3"
    config = _config(database)
    previous, revision = "0105_reviewed_lyrics", "0106_acoustid_contribution"
    command.upgrade(config, previous)
    command.upgrade(config, revision)
    insert = (
        "INSERT INTO acoustid_submission_events (confirmation_id, event, happened_at_ms, "
        "submission_id) VALUES (?, ?, ?, ?)"
    )
    preview_insert = (
        "INSERT INTO acoustid_contribution_previews "
        "(confirmation_id, plan_digest, payload_digest, decision_id, duration_seconds, "
        "recording_id, created_at_ms) VALUES (?, ?, ?, ?, ?, ?, ?)"
    )
    preview = (
        "1" * 32,
        "a" * 64,
        "b" * 64,
        "1" * 36,
        180,
        "12345678-1234-4234-9234-123456789abc",
        1000,
    )
    with closing(sqlite_library.connect(database)) as connection, connection:
        connection.execute(preview_insert, preview)
        with pytest.raises(_errors()):
            connection.execute(insert, (preview[0], "queued", 1002, 12))
        connection.execute(insert, (preview[0], "intent", 1001, None))
        connection.execute(insert, (preview[0], "queued", 1002, 12))
        with pytest.raises(_errors()):
            connection.execute(
                insert.replace("INSERT INTO", "INSERT OR REPLACE INTO"),
                (
                    preview[0],
                    "queued",
                    1003,
                    13,
                ),
            )
        with pytest.raises(_errors()):
            connection.execute(
                preview_insert.replace("INSERT INTO", "INSERT OR REPLACE INTO"),
                (
                    preview[0],
                    "c" * 64,
                    *preview[2:],
                ),
            )

        duplicate_preview = ("2" * 32, *preview[1:])
        connection.execute(preview_insert, duplicate_preview)
        with pytest.raises(_errors()):
            connection.execute(insert, (duplicate_preview[0], "intent", 1003, None))
        with pytest.raises(_errors()):
            connection.execute(insert, (preview[0], "unknown", 1003, None))
        with pytest.raises(_errors()):
            connection.execute("UPDATE acoustid_submission_events SET happened_at_ms=1004")
        with pytest.raises(_errors()):
            connection.execute("DELETE FROM acoustid_submission_events")
        with pytest.raises(_errors()):
            connection.execute(
                "DELETE FROM acoustid_contribution_previews WHERE confirmation_id = ?",
                (preview[0],),
            )
    with pytest.raises(RuntimeError, match="submission history"):
        command.downgrade(config, previous)


def test_empty_contribution_journal_downgrades_and_upgrades(tmp_path: Path) -> None:
    database = tmp_path / "contributions.sqlite3"
    config = _config(database)
    previous, revision = "0105_reviewed_lyrics", "0106_acoustid_contribution"
    command.upgrade(config, revision)
    command.downgrade(config, previous)
    with closing(sqlite_library.connect(database)) as connection:
        assert (
            connection.execute(
                "SELECT name FROM sqlite_master WHERE name = 'acoustid_submission_events'"
            ).fetchone()
            is None
        )
    command.upgrade(config, revision)
    with closing(sqlite_library.connect(database)) as connection:
        assert (
            connection.execute("SELECT count(*) FROM acoustid_submission_events").fetchone()[0] == 0
        )
