"""The journal of albums moved without a copy cannot be replaced, skipped, replayed or dropped."""

from __future__ import annotations

import json
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from tests.migration_head import migration_scripts
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config, _errors

from beatneat.db import sqlite_library

pytestmark = pytest.mark.migration_round_trip
_REVISION = "0194_move_journal"
_BEFORE = "0193_rename_batches"
_PLAN = (
    "INSERT INTO album_move_plans(operation_id,kind,parent_operation_id,run_id,album_key,"
    "plan_digest,plan_document,member_count,created_at) VALUES "
    "(:op,:kind,:parent,:run,:album,:digest,:document,:count,5)"
)
_EVENT = (
    "INSERT INTO album_move_events(operation_id,event_index,phase,member_ordinal,details,"
    "occurred_at) VALUES (:op,:index,:phase,:ordinal,:details,7)"
)


def _document(kind: str, members: int) -> str:
    return json.dumps(
        {
            "plan": {"members": [{"ordinal": n} for n in range(members)]},
            "kind": kind,
            "intermediates": {},
            "folders": [],
        }
    )


def _plan(op: str, *, kind: str = "move", parent: str | None = None, count: int = 2) -> dict:
    return dict(
        op=op,
        kind=kind,
        parent=parent,
        run=None if kind == "undo" else "e" * 32,
        album="the-alders/coastlines",
        digest="d" * 64,
        document=_document(kind, count),
        count=count,
    )


class _Journal:
    def __init__(self, db: Any, op: str) -> None:
        self.db, self.op, self.index = db, op, 0

    def event(self, phase: str, ordinal: int | None = None, **bad: object) -> None:
        values = (
            dict(op=self.op, index=self.index + 1, phase=phase, ordinal=ordinal, details="{}") | bad
        )
        self.db.execute(_EVENT, values)
        if not bad:
            self.index += 1

    def refused(self, phase: str, ordinal: int | None = None, **bad: object) -> None:
        with pytest.raises(_errors()):
            self.event(phase, ordinal, **bad)


def test_the_move_journal_round_trips_and_refuses_what_it_must(tmp_path: Path) -> None:
    path = tmp_path / "moves.sqlite"
    config = _config(path)
    assert migration_scripts().get_revision(_REVISION).down_revision == _BEFORE
    command.upgrade(config, _REVISION)
    command.downgrade(config, _BEFORE)
    with closing(sqlite_library.connect(path)) as db:
        assert not db.execute("PRAGMA table_info(album_move_plans)").fetchall()
    command.upgrade(config, _REVISION)
    move, other, undo = "a" * 32, "b" * 32, "c" * 32
    with closing(sqlite_library.connect(path)) as db, db:
        for bad in (
            dict(op="A" * 32),
            dict(kind="copy"),
            dict(parent="f" * 32),
            dict(run="z" * 32),
            dict(digest="x"),
            dict(document="[]"),
            dict(count=0),
            dict(count=3),
            dict(album=""),
            dict(document=_document("undo", 2)),
        ):
            with pytest.raises(_errors()):
                db.execute(_PLAN, _plan(move) | bad)
        db.execute(_PLAN, _plan(move))
        with pytest.raises(_errors()):
            db.execute(_PLAN.replace("INSERT", "INSERT OR REPLACE"), _plan(move))
        # An Undo before its move committed.
        with pytest.raises(_errors()):
            db.execute(_PLAN, _plan(undo, kind="undo", parent=move))
        journal = _Journal(db, move)
        journal.refused("MEMBER_MOVED", 0)
        journal.refused("INTENT", index=2)
        journal.event("INTENT")
        journal.refused("INTENT")
        journal.refused("COMMITTED")  # Not every member is proved yet.
        journal.refused("MEMBER_MOVED")  # A member step names its member.
        journal.refused("MEMBER_MOVED", 2)  # The plan has two members.
        journal.refused("ROLLED_BACK", details="[]")
        journal.event("MEMBER_MOVED", 0)
        journal.refused("MEMBER_MOVED", 0)  # Once per member.
        journal.refused("ROLLED_BACK")  # Member 0 moved and is not back.
        journal.refused("MEMBER_MOVED", 1, index=4)  # No gap.
        journal.event("MEMBER_MOVED", 1)
        journal.event("COMMITTED")
        journal.refused("REVERSING")
        journal.refused("KEPT")
        # A second move whose way back must return every moved member.
        db.execute(_PLAN, _plan(other))
        second = _Journal(db, other)
        second.event("INTENT")
        second.event("MEMBER_MOVED", 1)
        second.event("REVERSING")
        second.refused("MEMBER_MOVED", 0)
        second.refused("ROLLED_BACK")
        second.event("MEMBER_RETURNED", 1)
        second.refused("MEMBER_RETURNED", 1)
        second.event("ROLLED_BACK")
        second.refused("RECOVERY_REQUIRED")
        # Undo of the committed move: one at a time, one committed at most.
        db.execute(_PLAN, _plan(undo, kind="undo", parent=move))
        with pytest.raises(_errors()):
            db.execute(_PLAN, _plan("d" * 32, kind="undo", parent=move))
        with pytest.raises(_errors()):
            db.execute(_PLAN, _plan("d" * 32, kind="undo", parent=other))
        back = _Journal(db, undo)
        back.event("INTENT")
        back.event("MEMBER_MOVED", 0)
        back.event("RECOVERY_REQUIRED")
        back.event("KEPT")
        back.refused("COMMITTED")
        # The Undo that stopped for a person still blocks another one.
        with pytest.raises(_errors()):
            db.execute(_PLAN, _plan("d" * 32, kind="undo", parent=move))
        for statement in (
            "DELETE FROM album_move_events",
            "UPDATE album_move_events SET phase='KEPT'",
            "DELETE FROM album_move_plans",
            "UPDATE album_move_plans SET plan_digest='" + "0" * 64 + "'",
        ):
            with pytest.raises(_errors()):
                db.execute(statement)
        assert db.execute("SELECT count(*) FROM album_move_events").fetchone()[0] == 13
    with pytest.raises(RuntimeError, match="without a copy"):
        command.downgrade(config, _BEFORE)


def test_a_rolled_back_undo_allows_another_and_only_one_commits(tmp_path: Path) -> None:
    path = tmp_path / "moves.sqlite"
    command.upgrade(_config(path), _REVISION)
    move, first, second = "a" * 32, "b" * 32, "c" * 32
    with closing(sqlite_library.connect(path)) as db, db:
        db.execute(_PLAN, _plan(move, count=1))
        journal = _Journal(db, move)
        journal.event("INTENT")
        journal.event("MEMBER_MOVED", 0)
        journal.event("COMMITTED")
        db.execute(_PLAN, _plan(first, kind="undo", parent=move, count=1))
        undo = _Journal(db, first)
        undo.event("INTENT")
        undo.event("ROLLED_BACK")
        db.execute(_PLAN, _plan(second, kind="undo", parent=move, count=1))
        again = _Journal(db, second)
        again.event("INTENT")
        again.event("MEMBER_MOVED", 0)
        again.event("COMMITTED")
        with pytest.raises(_errors()):
            db.execute(_PLAN, _plan("d" * 32, kind="undo", parent=move, count=1))
