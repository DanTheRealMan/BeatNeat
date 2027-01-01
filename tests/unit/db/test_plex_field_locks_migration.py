"""An upgrade cannot claim old locks. Raw SQL cannot rewrite the evidence."""

from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config, _errors

from beatneat.application.diagnostics import newer_library
from beatneat.db import sqlite_library
from beatneat.installer.native_backup import packaged_revision

pytestmark = pytest.mark.migration_round_trip
OLD = "0205_long_playlist_files"
NEW = "0206_plex_field_locks"


def test_field_lock_history(tmp_path: Path) -> None:
    path = tmp_path / "library.sqlite"
    config = _config(path)
    command.upgrade(config, OLD)
    command.upgrade(config, NEW)
    assert packaged_revision() == NEW
    assert newer_library([(NEW,)]) is None
    command.downgrade(config, OLD)
    command.upgrade(config, NEW)
    with closing(sqlite_library.connect(path)) as db, db:
        assert not db.execute("SELECT * FROM plex_field_locks").fetchall()
        insert = (
            "INSERT INTO plex_field_locks (operation_id, server, library, kind, item, identity, "
            "field, before_value, before_lock, wanted_value, wanted_lock) "
            "VALUES (?, 'machine', '4', 'track', '7', 'song', ?, 'old', 0, 'new', 1)"
        )
        with pytest.raises(_errors()):
            db.execute(insert, ("a" * 32, "untrusted"))
        db.execute(insert, ("a" * 32, "title"))
        check = "INSERT INTO plex_field_lock_checks VALUES (1, ?, ?, ?, 1)"
        with pytest.raises(_errors()):
            db.execute(check, ("undo", "new", 1))
        db.execute(check, ("read", "different", 1))
        with pytest.raises(_errors()):
            db.execute(check, ("undo", "new", 1))
        with pytest.raises(_errors()):
            db.execute("INSERT OR REPLACE INTO plex_field_lock_checks VALUES (1,'read','new',1,1)")
        with pytest.raises(_errors()):
            db.execute("INSERT OR REPLACE INTO plex_field_locks SELECT * FROM plex_field_locks")
        db.execute(insert, ("b" * 32, "originalTitle"))
        db.execute("INSERT INTO plex_field_lock_checks VALUES (2,'read','new',1,2)")
        db.execute(insert, ("c" * 32, "originalTitle"))
        with pytest.raises(_errors()):
            db.execute("INSERT INTO plex_field_lock_checks VALUES (2,'undo','new',1,3)")
        with pytest.raises(_errors()):
            db.execute("INSERT INTO plex_field_lock_checks VALUES (3,'restored','old',0,3)")
        for table in ("plex_field_locks", "plex_field_lock_checks"):
            for stmt in (f"UPDATE {table} SET id=1", f"DELETE FROM {table}"):
                with pytest.raises(_errors()):
                    db.execute(stmt)
    with pytest.raises(RuntimeError, match="Plex"):
        command.downgrade(config, OLD)
