"""A playlist addition and its receipts survive a restart and resist replacement."""

from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config, _errors

from beatneat.application.diagnostics import newer_library
from beatneat.db import sqlite_library
from beatneat.installer.native_backup import packaged_revision

pytestmark = pytest.mark.migration_round_trip
OLD = "0210_inbox"
NEW = "0212_playlist_additions"


def test_addition_history(tmp_path: Path) -> None:
    path = tmp_path / "library.sqlite"
    config = _config(path)
    command.upgrade(config, OLD)
    assert packaged_revision() == "0213_duplicate_entries"
    command.upgrade(config, NEW)
    assert newer_library([(NEW,)]) is None
    command.downgrade(config, OLD)
    command.upgrade(config, NEW)
    with closing(sqlite_library.connect(path)) as db, db:
        operation = "a" * 32
        insert = (
            "INSERT INTO playlist_additions(operation_id,program,digest,started,playlist,songs,"
            "already,unknown,plan) VALUES (?, 'plex', ?, 1, 'Set', 1, 0, 0, x'00')"
        )
        db.execute(insert, (operation, "b" * 64))
        with pytest.raises(_errors()):
            db.execute(insert.replace("INSERT", "INSERT OR REPLACE"), (operation, "c" * 64))
        # Nor by the number of its row, under another ID.
        with pytest.raises(_errors()):
            db.execute(
                "INSERT OR REPLACE INTO playlist_additions"
                "(rowid,operation_id,program,digest,started,playlist,songs,already,unknown,plan)"
                " VALUES (1, ?, 'plex', ?, 1, 'Set', 1, 0, 0, x'01')",
                ("e" * 32, "c" * 64),
            )
        # The run of several additions is the ID of an operation.
        with pytest.raises(_errors()):
            db.execute(
                insert.replace("(operation_id", "(run_id,operation_id").replace(
                    "VALUES (", "VALUES ('a run', "
                ),
                ("f" * 32, "c" * 64),
            )
        bind = "INSERT INTO playlist_addition_targets VALUES (?, '4','stable')"
        db.execute(bind, (operation,))
        with pytest.raises(_errors()):
            db.execute(bind.replace("INSERT", "INSERT OR REPLACE"), (operation,))
        song = "INSERT INTO playlist_addition_songs VALUES (?, ?, '9', ?)"
        with pytest.raises(_errors()):
            db.execute(song, (operation, 10000, "7"))
        db.execute(song, (operation, 0, "7"))
        with pytest.raises(_errors()):
            db.execute(song, (operation, 1, "7"))
        db.execute(
            "INSERT INTO playlist_addition_results VALUES (?, '4', 'added', 1,NULL)", (operation,)
        )
        with pytest.raises(_errors()):
            db.execute(song, (operation, 1, "8"))
        for table in (
            "playlist_additions",
            "playlist_addition_targets",
            "playlist_addition_songs",
            "playlist_addition_results",
        ):
            with pytest.raises(_errors()):
                db.execute(f"DELETE FROM {table}")
            with pytest.raises(_errors()):
                db.execute(f"UPDATE {table} SET operation_id = ?", ("d" * 32,))
    with pytest.raises(RuntimeError):
        command.downgrade(config, OLD)
