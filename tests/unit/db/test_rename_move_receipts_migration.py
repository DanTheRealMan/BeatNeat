"""A receipt cannot borrow a different move, a closed move, or the move's Undo."""

import json
from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from tests.migration_head import migration_scripts
from tests.unit.db.test_move_journal_migration import _PLAN, _Journal, _plan
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config, _errors

from beatneat.db import sqlite_library
from beatneat.db.rename_batches import digest, encode

pytestmark = pytest.mark.migration_round_trip
_HEAD = "0195_rename_move_receipts"
_BEFORE = "0194_move_journal"
_TRIGGER = "rename_batch_receipts_move_guard"


def test_move_receipt_needs_the_open_intent_and_approved_digest(tmp_path: Path) -> None:
    path = tmp_path / "receipt.sqlite"
    config = _config(path)
    command.upgrade(config, "head")
    with closing(sqlite_library.connect(path)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        key, normal, copies = ("1" * 64, "2" * 64, "3" * 64)
        good, wrong, undo, other = ("a" * 32, "b" * 32, "c" * 32, "d" * 32)
        plan = _plan(good)
        approved = json.loads(plan["document"])["plan"]
        plan["digest"] = digest(encode(approved))
        page = encode(dict(status="move", move=approved, move_digest=plan["digest"]))
        db.execute(
            "INSERT INTO rename_batches VALUES(?,?,?,?,?)",
            (key, normal, copies, 9999999999, '{"count":1}'),
        )
        db.execute("INSERT INTO rename_batch_albums VALUES(?,?,?)", (key, 0, page))
        db.execute("INSERT INTO rename_batch_claims VALUES(?,?,?)", (key, normal, "f" * 32))
        sql = "INSERT INTO rename_batch_receipts VALUES(?,0,?,'move','',NULL,NULL)"

        def refused(op: str) -> None:
            with pytest.raises(_errors()):
                db.execute(sql, (key, op))

        refused(good)
        db.execute(_PLAN, plan)
        refused(good)
        db.execute(_PLAN, _plan(wrong))
        _Journal(db, wrong).event("INTENT")
        refused(wrong)
        db.execute(_PLAN, _plan(other, count=1) | {"digest": plan["digest"]})
        _Journal(db, other).event("INTENT")
        refused(other)
        journal = _Journal(db, good)
        journal.event("INTENT")
        db.execute("SAVEPOINT receipt")
        db.execute(sql, (key, good))
        db.execute("ROLLBACK TO receipt")
        db.execute("RELEASE receipt")
        journal.event("MEMBER_MOVED", 0)
        journal.event("MEMBER_MOVED", 1)
        journal.event("COMMITTED")
        refused(good)
        db.execute(_PLAN, _plan(undo, kind="undo", parent=good) | {"digest": plan["digest"]})
        _Journal(db, undo).event("INTENT")
        refused(undo)
        assert db.execute("SELECT count(*) FROM rename_batch_receipts").fetchone()[0] == 0

    assert migration_scripts().get_revision(_HEAD).down_revision == _BEFORE
    command.downgrade(config, _BEFORE)
    with closing(sqlite_library.connect(path)) as db:
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (_TRIGGER,)).fetchone()
        assert db.execute("SELECT count(*) FROM album_move_plans").fetchone()[0] == 4
        assert db.execute("SELECT count(*) FROM rename_batch_claims").fetchone()[0] == 1
    command.upgrade(config, _HEAD)
    with closing(sqlite_library.connect(path)) as db:
        assert db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (_TRIGGER,)).fetchone()
