"""0.8.61: the remembered video-track checks (provisional migration 0135) on the real chain.

``file_check_memory`` gains the kind ``video_track`` (whether a file holds a video track, which
Duplicates leaves out). The table is rebuilt with the wider CHECK: every remembered row is kept,
the shape checks stay, and the downgrade forgets only the video-track rows.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from tests.migration_head import migration_scripts
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config

pytestmark = pytest.mark.migration_round_trip

_AT = "2026-11-27T12:00:00.000000+00:00"
_INSERT = "INSERT INTO file_check_memory VALUES (?, ?, ?, ?, ?, ?, ?)"


def _revisions() -> tuple[str, str]:
    """(this revision, the one before it), found by name (the number is provisional)."""

    scripts = migration_scripts()
    found = next(
        revision
        for revision in scripts.walk_revisions()
        if revision.revision.endswith("_video_track_checks")
    )
    assert isinstance(found.down_revision, str)
    return found.revision, found.down_revision


def _rows(connection: sqlite3.Connection) -> list[tuple[object, ...]]:
    return connection.execute(
        "SELECT normalized_path, check_kind, size_bytes, modified_time_ns, check_version, result "
        "FROM file_check_memory ORDER BY normalized_path, check_kind"
    ).fetchall()


def test_the_video_track_kind_round_trips_and_keeps_every_other_check(tmp_path: Path) -> None:
    revision, previous = _revisions()
    path = tmp_path / "inventory.sqlite3"
    config = _config(path)
    command.upgrade(config, previous)
    kept = ("c:\\music\\song.mp3", "integrity", 101, 5, 1, '{"state": "pass"}', _AT)
    video = ("c:\\music\\clip.m4a", "video_track", 202, 6, 1, '{"video": true}', _AT)
    with closing(sqlite3.connect(path)) as connection:
        connection.execute(_INSERT, kept)
        connection.commit()
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(_INSERT, video)

    command.upgrade(config, revision)
    with closing(sqlite3.connect(path)) as connection:
        assert _rows(connection) == [kept[:6]]
        connection.execute(_INSERT, video)
        connection.commit()
        for bad in (
            video,  # one row per file and kind
            ("c:\\music\\x.m4a", "guess", 1, 1, 1, "{}", _AT),
            ("c:\\music\\x.m4a", "video_track", -1, 1, 1, "{}", _AT),
            ("c:\\music\\x.m4a", "video_track", 1, 1, 1, "not json", _AT),
            ("c:\\music\\x.m4a", "video_track", 1, 1, 1, "{}", "2026-11-27T12:00:00+00:00"),
        ):
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(_INSERT, bad)
        assert len(_rows(connection)) == 2
        assert connection.execute("PRAGMA quick_check").fetchone() == ("ok",)
        # Still one table without a row id, keyed by path and kind, with no other index.
        schema = connection.execute(
            "SELECT sql FROM sqlite_schema WHERE name = 'file_check_memory'"
        ).fetchone()[0]
        assert "WITHOUT ROWID" in schema and "'video_track'" in schema
        assert not connection.execute(
            "SELECT name FROM sqlite_schema WHERE tbl_name = 'file_check_memory' "
            "AND type IN ('index', 'trigger') AND sql IS NOT NULL"
        ).fetchall()

    command.downgrade(config, previous)
    with closing(sqlite3.connect(path)) as connection:
        assert _rows(connection) == [kept[:6]]
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(_INSERT, video)

    command.upgrade(config, "head")
    with closing(sqlite3.connect(path)) as connection:
        assert _rows(connection) == [kept[:6]]
