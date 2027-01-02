"""Old pairs survive both ways. A downgrade cannot split one saved decision."""

from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config, _errors

from beatneat.application.diagnostics import newer_library
from beatneat.db import sqlite_library
from beatneat.installer.native_backup import packaged_revision

pytestmark = pytest.mark.migration_round_trip
OLD = "0212_playlist_additions"
NEW = "0213_duplicate_entries"


def test_entry_upgrade(tmp_path: Path):
    file = tmp_path / "library.sqlite"
    config = _config(file)
    command.upgrade(config, OLD)
    with closing(sqlite_library.connect(file)) as db, db:
        db.execute(
            "INSERT INTO duplicate_exclusions VALUES "
            "(?, 'a','b','first','second',1,1,?,?,1,2,'now')",
            ("a" * 64, "b" * 64, "c" * 64),
        )
    command.upgrade(config, NEW)
    assert packaged_revision() == NEW and newer_library([(NEW,)]) is None
    with closing(sqlite_library.connect(file)) as db, db:
        assert tuple(
            db.execute("SELECT entry_id,kept_mask FROM duplicate_exclusions").fetchone()
        ) == (None, 3)
        for entry, mask in [(None, 1), ("a" * 64, 0), ("z" * 64, 1), ("a", 2), ("d" * 64, 4)]:
            with pytest.raises(_errors()):
                db.execute("UPDATE duplicate_exclusions SET entry_id=?,kept_mask=?", (entry, mask))
        db.execute("UPDATE duplicate_exclusions SET entry_id=?,kept_mask=1", ("d" * 64,))
    with pytest.raises(RuntimeError, match="saved"):
        command.downgrade(config, OLD)
    with closing(sqlite_library.connect(file)) as db, db:
        db.execute("UPDATE duplicate_exclusions SET entry_id=NULL,kept_mask=3")
    command.downgrade(config, OLD)
    command.upgrade(config, NEW)
    with closing(sqlite_library.connect(file)) as db:
        assert db.execute("SELECT id FROM duplicate_exclusions").fetchone()[0] == "a" * 64
        assert not db.execute("PRAGMA foreign_key_check").fetchall()


def test_copy_decisions_follow_the_inbox_and_playlists() -> None:
    from tests.migration_head import HEAD_REVISION, migration_scripts

    assert HEAD_REVISION == NEW
    assert migration_scripts().get_revision(NEW).down_revision == OLD


def test_released_library_takes_one_route_and_returns(tmp_path: Path, monkeypatch) -> None:
    from beatneat.application import diagnostics
    from beatneat.db.engine import create_database

    path = tmp_path / "songs.sqlite"
    config = _config(path)
    released = "0206_plex_field_locks"
    command.upgrade(config, released)
    with closing(sqlite_library.connect(path)) as db, db:
        db.execute(
            "INSERT INTO app_settings (key, value, updated_at) VALUES ('example','{}','now')"
        )
    command.upgrade(config, "head")
    with closing(sqlite_library.connect(path)) as db:
        assert db.execute("SELECT version_num FROM alembic_version").fetchone()[0] == NEW
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
        assert {"music_folder_moves", "inbox_arrivals", "playlist_additions"} <= tables
    with monkeypatch.context() as old:
        old.setattr(diagnostics, "_SUPPORTED_SCHEMA_REVISIONS", frozenset({released}))
        with pytest.raises(diagnostics.NewerLibraryError):
            create_database(path)
    command.downgrade(config, released)
    with closing(sqlite_library.connect(path)) as db:
        assert (
            db.execute("SELECT value FROM app_settings WHERE key='example'").fetchone()[0] == "{}"
        )
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
    command.upgrade(config, NEW)


def test_unreleased_join_without_inbox_is_refused_before_wal(tmp_path: Path) -> None:
    from beatneat.db.engine import create_database

    path = tmp_path / "songs.sqlite"
    with closing(sqlite_library.connect(path)) as db, db:
        db.execute("CREATE TABLE alembic_version (version_num TEXT)")
        db.execute("INSERT INTO alembic_version VALUES (?)", (NEW,))
        db.execute("CREATE TABLE duplicate_exclusions (entry_id TEXT, kept_mask INTEGER)")
    before = path.read_bytes()
    with pytest.raises(RuntimeError, match="unreleased"):
        create_database(path)
    assert path.read_bytes() == before
