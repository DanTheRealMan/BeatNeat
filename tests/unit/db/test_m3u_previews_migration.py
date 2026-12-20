"""Only a current, unexpired preview can authorize a new playlist."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from tests.migration_head import migration_scripts
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config, _errors

from beatneat.db import sqlite_library

pytestmark = pytest.mark.migration_round_trip
_REVISION = "0190_m3u_previews"
_BEFORE = "0189_folder_rest_events"


def test_m3u_preview_shape_and_round_trip(tmp_path: Path) -> None:
    database = tmp_path / "library.sqlite3"
    config = _config(database)
    assert migration_scripts().get_revision(_REVISION).down_revision == _BEFORE
    command.upgrade(config, _REVISION)
    with closing(sqlite_library.connect(database)) as connection, connection:
        insert = "INSERT INTO plex_m3u_previews VALUES (?, ?, ?, ?)"
        key = "1" * 64
        preview = "a" * 32 + "." + "b" * 64
        for invalid in (
            ("", preview, 3, "{}"),
            (key, "f" * 97, 3, "{}"),
            (key, preview.upper(), 3, "{}"),
            (key, preview, 0, "{}"),
            (key, preview, 3, "[]"),
            (key, preview, 3, "{"),
        ):
            with pytest.raises(_errors()):
                connection.execute(insert, invalid)
        connection.execute(insert, (key, preview, 3, "{}"))
        with pytest.raises(_errors()):
            connection.execute(insert, (key, "c" * 32 + "." + "d" * 64, 4, "{}"))
        with pytest.raises(_errors()):
            connection.execute(insert, ("2" * 64, preview, 4, "{}"))
    command.downgrade(config, _BEFORE)
    with closing(sqlite_library.connect(database)) as connection:
        assert not connection.execute(
            "SELECT name FROM sqlite_master WHERE name='plex_m3u_previews'"
        ).fetchall()
    command.upgrade(config, _REVISION)
    with closing(sqlite_library.connect(database)) as connection:
        assert not connection.execute("SELECT * FROM plex_m3u_previews").fetchall()


def test_populated_library_across_both_upgrades_and_downgrades(
    tmp_path: Path, request: pytest.FixtureRequest
) -> None:
    """Only disposable previews disappear. The library and its older journal survive."""
    from tests.unit.db.test_folder_rest_migration import _insert

    assert request.node.get_closest_marker("real_migrations") is not None
    database = tmp_path / "populated.sqlite3"
    config = _config(database)
    head = "0191_file_comparisons"
    command.upgrade(config, _BEFORE)
    with closing(sqlite_library.connect(database)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute(
            "INSERT INTO inventory_records (id,path,normalized_path,filename,size_bytes,"
            "modified_time_ns,status,discovered_at,artwork_count,title) VALUES "
            "(1,'song.mp3','song.mp3','song.mp3',7,12,'ok','2026-12-02 00:00:00.000000',0,'Café')"
        )
        _insert(db, 1, "PLANNED")
        song = db.execute("SELECT * FROM inventory_records").fetchall()
        journal = db.execute("SELECT * FROM folder_rest_events").fetchall()
    preview = ("1" * 64, "a" * 32 + "." + "b" * 64, 42, "{}")

    def check(revision: str, *, has_preview: bool = False) -> None:
        with closing(sqlite_library.connect(database)) as db:
            assert db.execute("SELECT version_num FROM alembic_version").fetchone() == (revision,)
            assert not db.execute("PRAGMA foreign_key_check").fetchall()
            assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
            assert db.execute("SELECT * FROM inventory_records").fetchall() == song
            assert db.execute("SELECT * FROM folder_rest_events").fetchall() == journal
            assert bool(db.execute("PRAGMA table_info(file_comparisons)").fetchall()) == (
                revision == head
            )
            assert bool(db.execute("PRAGMA table_info(file_comparison_retries)").fetchall()) == (
                revision == head
            )
            if revision == _BEFORE:
                assert not db.execute("PRAGMA table_info(plex_m3u_previews)").fetchall()
            else:
                expected = [preview] if has_preview else []
                assert db.execute("SELECT * FROM plex_m3u_previews").fetchall() == expected

    check(_BEFORE)
    command.upgrade(config, _REVISION)
    check(_REVISION)
    with closing(sqlite_library.connect(database)) as db, db:
        db.execute("INSERT INTO plex_m3u_previews VALUES (?, ?, ?, ?)", preview)
    command.upgrade(config, head)
    check(head, has_preview=True)
    command.downgrade(config, _REVISION)
    check(_REVISION, has_preview=True)
    command.downgrade(config, _BEFORE)
    check(_BEFORE)
    command.upgrade(config, _REVISION)
    check(_REVISION)
    command.upgrade(config, head)
    check(head)
