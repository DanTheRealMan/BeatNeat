"""Migration 0095_duplicate_swap_proposals (0.8.36 part DQ) on the real chain, and the reviewed
list's rules (``db/duplicate_swap_repository``): a new swap is proposed, an unchanged one keeps
its decision, one whose plan changed is proposed again, an applied one is left alone, and the
downgrade refuses to discard approved or applied proposals."""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config, _errors

from beatneat.db import sqlite_library
from beatneat.db.duplicate_swap_repository import (
    DECISIONS,
    STATES,
    ProposedItem,
    SwapProposalStore,
)
from beatneat.db.engine import create_database, create_session_factory

PREVIOUS = "0094_plain_sql_checks"
REVISION = "0095_duplicate_swap_proposals"


def _tables(database: Path) -> set[str]:
    connection = sqlite_library.connect(database)
    try:
        return {
            str(row[0])
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
    finally:
        connection.close()


@pytest.mark.migration_round_trip
def test_0095_creates_the_table_with_its_guards_and_round_trips_while_undecided(
    tmp_path: Path,
) -> None:
    database = tmp_path / "inventory.sqlite3"
    config = _config(database)
    command.upgrade(config, PREVIOUS)
    assert "duplicate_swap_proposals" not in _tables(database)
    command.upgrade(config, REVISION)
    connection = sqlite_library.connect(database)
    try:
        insert = (
            "INSERT INTO duplicate_swap_proposals (proposal_key, verdict, state, "
            "authority_digest, document, proposed_at) VALUES (?, ?, ?, ?, ?, ?)"
        )
        connection.execute(insert, ("k1", "swap", "proposed", "a" * 64, "{}", "now"))
        for bad in (
            ("k2", "swap", "maybe", "a" * 64, "{}", "now"),
            ("k3", "kept", "proposed", "a" * 64, "{}", "now"),
            ("k4", "swap", "proposed", "short", "{}", "now"),
            ("k5", "swap", "proposed", "a" * 64, "not json", "now"),
        ):
            with pytest.raises(_errors()):
                connection.execute(insert, bad)
        connection.commit()
    finally:
        connection.close()
    # Proposed (undecided) proposals may be dropped.
    command.downgrade(config, PREVIOUS)
    assert "duplicate_swap_proposals" not in _tables(database)


@pytest.mark.migration_round_trip
def test_0095_downgrade_refuses_to_discard_decisions(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    config = _config(database)
    command.upgrade(config, REVISION)
    connection = sqlite_library.connect(database)
    try:
        connection.execute(
            "INSERT INTO duplicate_swap_proposals (proposal_key, verdict, state, "
            "authority_digest, document, proposed_at) VALUES ('k', 'swap', 'approved', ?, '{}', "
            "'now')",
            ("b" * 64,),
        )
        connection.commit()
    finally:
        connection.close()
    with pytest.raises(RuntimeError, match="discard that history"):
        command.downgrade(config, PREVIOUS)
    assert "duplicate_swap_proposals" in _tables(database)


def _store(tmp_path: Path) -> SwapProposalStore:
    engine = create_database(tmp_path / "inventory.sqlite3")
    return SwapProposalStore(create_session_factory(engine))


def _item(key: str, digest: str = "c" * 64, verdict: str = "swap") -> ProposedItem:
    return ProposedItem(key, verdict, digest, {"reason": f"why {key}", "keep": [], "recycle": []})


def test_the_reviewed_list_records_decides_and_finishes_proposals(tmp_path: Path) -> None:
    store = _store(tmp_path)
    assert STATES == ("proposed", "approved", "rejected", "applied", "failed", "stale")
    assert set(DECISIONS) == {"approve", "reject", "reopen"}
    assert store.record([_item("a"), _item("b")]) == {
        "new": 2,
        "unchanged": 0,
        "reopened": 0,
        "applied_left": 0,
    }
    decided = store.decide(["a", "b", "zzz"], "approve", note="  checked  the  quality ")
    assert decided["a"] == {"outcome": "decided", "previous": "proposed", "state": "approved"}
    assert decided["zzz"] == {"outcome": "unknown"}
    assert store.get_many(["a"])["a"].note == "checked the quality"
    # Unchanged: the decision stays. A changed plan: proposed again, its decision cleared.
    outcome = store.record([_item("a"), _item("b", digest="d" * 64)])
    assert outcome == {"new": 0, "unchanged": 1, "reopened": 1, "applied_left": 0}
    found = store.get_many(["a", "b"])
    assert found["a"].state == "approved" and found["b"].state == "proposed"
    assert found["b"].decided_at is None and "plan changed" in str(found["b"].note)
    store.finish("a", applied=True, run_id="e" * 32)
    applied = store.get_many(["a"])["a"]
    assert applied.state == "applied" and applied.apply_run_id == "e" * 32
    assert store.record([_item("a", digest="f" * 64)])["applied_left"] == 1
    assert store.decide(["a"], "reject")["a"] == {"outcome": "not_allowed", "state": "applied"}
    # Stale: only proposed or approved ones; a stale one is proposed again when actionable.
    assert store.mark_stale(["a", "b"]) == 1
    assert store.get_many(["b"])["b"].state == "stale"
    assert store.record([_item("b", digest="d" * 64)])["reopened"] == 1
    rows, total = store.listing(states=["proposed"], limit=10)
    assert total == 1 and [row.key for row in rows] == ["b"]
    assert rows[0].summary()["reason"] == "why b"
    assert store.counts() == {"applied": {"swap": 1}, "proposed": {"swap": 1}}
    store.decide(["b"], "approve")
    store.finish("b", applied=False, run_id="1" * 32, note="the restore failed")
    assert store.get_many(["b"])["b"].state == "failed"
    assert store.decide(["b"], "approve")["b"]["state"] == "approved"
    with pytest.raises(ValueError, match="Unknown decision"):
        store.decide(["b"], "delete")
