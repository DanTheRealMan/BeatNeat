"""The lyrics authority revision preserves old decisions and resists automatic approvals."""

from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config, _errors

from beatneat.db import sqlite_library


def test_lyrics_authority_round_trip_and_downgrade_guard(tmp_path: Path) -> None:
    database = tmp_path / "lyrics.sqlite3"
    config = _config(database)
    previous, revision = "0104_lossy_origin", "0105_reviewed_lyrics"
    command.upgrade(config, previous)
    command.upgrade(config, revision)
    command.downgrade(config, previous)
    with closing(sqlite_library.connect(database)) as connection:
        assert not any(
            column[1] == "proposed_lyrics"
            for column in connection.execute("PRAGMA table_info(review_decisions)")
        )
    command.upgrade(config, revision)
    with closing(sqlite_library.connect(database)) as connection, connection:
        statement = """
            INSERT INTO review_decisions (
                id, batch_id, inventory_record_id, candidate_id, path, decision, provider,
                provider_recording_id, proposed_title, proposed_artist,
                confidence_score, decided_at, keep_current_filename, origin, proposed_lyrics
            ) VALUES (
                '11111111-1111-4111-8111-111111111111',
                '22222222-2222-4222-8222-222222222222', 1,
                'lrclib-lyrics:synthetic', 'Music/Track.mp3', 'approved', ?, '42',
                'Track', 'Artist', 1.0, '2026-11-23 00:00:00.000000', 1, ?, ?
            )
        """
        for row in (
            ("lrclib-lyrics", "full_auto", "Proposed lyrics"),
            ("somewhere-else", "manual", "Proposed lyrics"),
            ("lrclib-lyrics", "manual", None),
            ("lrclib-lyrics", "manual", "Invalid\0lyrics"),
        ):
            with pytest.raises(_errors(), match="exact manual Review"):
                connection.execute(statement, row)
        connection.execute(statement, ("lrclib-lyrics", "manual", "Approved lyrics"))
    with pytest.raises(RuntimeError, match="discard reviewed lyrics"):
        command.downgrade(config, previous)
