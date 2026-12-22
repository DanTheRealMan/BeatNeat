"""Whole-library Rename must not lose or replace a confirmed album."""

from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from tests.migration_head import migration_scripts
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config, _errors

from beatneat.db import sqlite_library

pytestmark = pytest.mark.migration_round_trip
_HEAD = "0193_rename_batches"
_BEFORE = "0192_lyric_exports"


def test_round_trip_and_no_replacing_or_forging_receipts(tmp_path: Path) -> None:
    path = tmp_path / "test.sqlite"
    config = _config(path)
    assert migration_scripts().get_revision(_HEAD).down_revision == _BEFORE
    command.upgrade(config, _HEAD)
    command.downgrade(config, _BEFORE)
    with closing(sqlite_library.connect(path)) as db:
        assert not db.execute("PRAGMA table_info(rename_batches)").fetchall()
    command.upgrade(config, _HEAD)
    with closing(sqlite_library.connect(path)) as db, db:
        preview, default, copy = ("a" * 64, "b" * 64, "c" * 64)
        db.execute("PRAGMA foreign_keys=ON")
        db.execute(
            "INSERT INTO rename_batches VALUES(?,?,?,?,?)",
            (preview, default, copy, 9999999999, '{"count":1}'),
        )
        db.execute(
            "INSERT INTO rename_batch_albums VALUES(?,?,?)",
            (preview, 0, '{"status":"move","plan_id":"id"}'),
        )
        claim = "INSERT INTO rename_batch_claims VALUES(?,?,?)"
        with pytest.raises(_errors()):
            db.execute(claim, (preview, "d" * 64, "1" * 32))
        db.execute(claim, (preview, copy, "1" * 32))
        with pytest.raises(_errors()):
            db.execute(claim.replace("INSERT", "INSERT OR REPLACE"), (preview, default, "2" * 32))
        with pytest.raises(_errors()):
            db.execute(
                "INSERT INTO rename_batch_receipts VALUES(?,?,?,?,?,NULL,NULL)",
                (preview, 0, "3" * 32, "copy", ""),
            )
        db.execute(
            "INSERT INTO rename_batch_receipts VALUES(?,?,?,?,?,NULL,NULL)",
            (preview, 0, None, "held", "Changed"),
        )
        for table in (
            "rename_batches",
            "rename_batch_albums",
            "rename_batch_claims",
            "rename_batch_receipts",
        ):
            for sql in (
                f"UPDATE {table} SET preview_id=preview_id",
                f"DELETE FROM {table}",
                f"INSERT OR REPLACE INTO {table} SELECT * FROM {table}",
            ):
                with pytest.raises(_errors()):
                    db.execute(sql)
    with pytest.raises(RuntimeError, match="Rename"):
        command.downgrade(config, _BEFORE)
