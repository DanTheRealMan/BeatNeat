"""The upgrade keeps the path history; what was taken over can only be undone, once."""

from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config, _errors

from beatneat.application.diagnostics import newer_library
from beatneat.db import sqlite_library
from beatneat.installer.native_backup import packaged_revision

pytestmark = pytest.mark.migration_round_trip
OLD = "0206_plex_field_locks"
NEW = "0209_moved_music_folders"
_AT = "2026-12-31T12:00:00+00:00"
_HISTORY = (
    "INSERT INTO inventory_path_history (inventory_record_id, normalized_path, path, reason, "
    "recorded_at) VALUES (7, '/old/song.mp3', '/Old/Song.mp3', ?, '2026-12-31 12:00:00')"
)
_MOVE = (
    "INSERT INTO music_folder_moves (move_id, old_root, new_root, old_key, new_key, state, "
    "created_at, document) VALUES (?, '/Old', '/New', '/old', '/new', 'comparing', "
    f"'{_AT}', '{{}}')"
)
_SONG = (
    "INSERT INTO music_folder_move_songs (move, inventory_record_id, old_path, old_key, old_size, "
    "old_time, outcome) VALUES (?, 7, '/Old/Song.mp3', '/old/song.mp3', 10, 20, 'waiting')"
)


def test_moved_music_folder_tables(tmp_path: Path) -> None:
    path = tmp_path / "library.sqlite"
    config = _config(path)
    command.upgrade(config, OLD)
    with closing(sqlite_library.connect(path)) as db, db:
        db.execute(_HISTORY, ("filename_rename",))
        before = db.execute("SELECT * FROM inventory_path_history").fetchall()
        extra = "SELECT type,name,sql FROM sqlite_schema WHERE tbl_name='inventory_path_history'"
        shape = sorted(db.execute(extra).fetchall())
        with pytest.raises(_errors()):
            db.execute(_HISTORY, ("folder_moved",))
    command.upgrade(config, NEW)
    assert packaged_revision() == "0213_duplicate_entries"
    assert newer_library([(NEW,)]) is None
    with closing(sqlite_library.connect(path)) as db, db:
        assert db.execute("SELECT * FROM inventory_path_history").fetchall() == before
        db.execute(_MOVE, ("a" * 32,))
        db.execute(_SONG, (1,))
    command.downgrade(config, OLD)
    with closing(sqlite_library.connect(path)) as db:
        assert db.execute("SELECT * FROM inventory_path_history").fetchall() == before
        old = sorted(db.execute(extra).fetchall())
        assert [row[:2] for row in old] == [row[:2] for row in shape]
        assert [row[2] for row in old if row[0] != "table"] == [
            row[2] for row in shape if row[0] != "table"
        ]
    command.upgrade(config, NEW)
    with closing(sqlite_library.connect(path)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        assert not db.execute("SELECT * FROM music_folder_moves").fetchall()
        db.execute(_MOVE, ("a" * 32,))
        move = db.execute("SELECT id FROM music_folder_moves").fetchone()[0]
        db.execute(_SONG, (move,))
        for wrong in (
            "UPDATE music_folder_move_songs SET outcome='same'",
            "UPDATE music_folder_move_songs SET taken=1",
            "UPDATE music_folder_moves SET state='taken'",
            "UPDATE music_folder_moves SET new_key=old_key",
        ):
            with pytest.raises(_errors()):
                db.execute(wrong)
        db.execute(
            "UPDATE music_folder_move_songs SET outcome='same', proof='bytes', taken=1, "
            "new_path='/New/Song.mp3', new_key='/new/song.mp3', new_size=10, new_time=21"
        )
        db.execute("UPDATE music_folder_moves SET state='taken', taken_at=?", (_AT,))
        for wrong in (
            "UPDATE music_folder_move_songs SET taken=0",
            "DELETE FROM music_folder_move_songs",
            "INSERT OR REPLACE INTO music_folder_move_songs SELECT * FROM music_folder_move_songs",
            "UPDATE music_folder_moves SET state='compared', taken_at=NULL",
            f"UPDATE music_folder_moves SET state='undone', undone_at='{_AT}', new_root='/Other'",
            "DELETE FROM music_folder_moves",
        ):
            with pytest.raises(_errors()):
                db.execute(wrong)
        db.execute("UPDATE music_folder_moves SET state='undone', undone_at=?", (_AT,))
        with pytest.raises(_errors()):
            db.execute("UPDATE music_folder_moves SET state='taken', undone_at=NULL")
    with pytest.raises(RuntimeError, match="moved to"):
        command.downgrade(config, OLD)
