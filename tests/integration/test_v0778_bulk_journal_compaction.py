"""0.7.78 (part B): later bulk journal events name their intent's lists (migration 0068)."""

from __future__ import annotations

import json
from importlib import resources
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError

from beatneat.db.bulk_file_transaction_repository import (
    COMPACT_KEY,
    BulkFileTransactionEventStore,
)
from beatneat.db.engine import create_database, create_session_factory

PREVIOUS = "0067_operation_runs"
REVISION = "0068_compact_bulk_file_events"


def _payload(members: int = 2, *, seed: str = "a") -> dict[str, object]:
    return {
        "plan_id": seed * 64,
        "manifest_ids": [f"{index:064x}" for index in range(1, members + 1)],
        "member_operation_ids": [f"{index:032x}" for index in range(1, members + 1)],
        "member_count": members,
    }


def _raw_rows(engine: object) -> list[tuple[int, int, str]]:
    with engine.connect() as connection:  # type: ignore[attr-defined]
        return [
            (int(row[0]), int(row[1]), str(row[2]))
            for row in connection.execute(
                text(
                    "SELECT sequence, event_index, payload_document "
                    "FROM bulk_file_transaction_events ORDER BY sequence"
                )
            )
        ]


def _apply_batch(store: BulkFileTransactionEventStore, operation_id: str, members: int) -> None:
    payload = _payload(members)
    store.append(
        operation_id=operation_id,
        transaction_kind="bulk_file_apply",
        event_type="INTENT_RECORDED",
        payload=payload,
    )
    for index in range(members):
        store.append(
            operation_id=operation_id,
            transaction_kind="bulk_file_apply",
            event_type="MEMBER_COMMITTED",
            payload={
                **payload,
                "member_index": index,
                "member_operation_id": payload["member_operation_ids"][index],  # type: ignore[index]
            },
        )
    store.append(
        operation_id=operation_id,
        transaction_kind="bulk_file_apply",
        event_type="COMMITTED",
        payload=payload,
    )


def test_later_events_are_stored_compact_and_read_whole(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    store = BulkFileTransactionEventStore(create_session_factory(engine))
    operation_id = "1" * 32
    _apply_batch(store, operation_id, 256)

    rows = _raw_rows(engine)
    intent = json.loads(rows[0][2])
    assert len(intent["manifest_ids"]) == 256
    for _sequence, event_index, document in rows[1:]:
        stored = json.loads(document)
        assert event_index > 1
        assert "manifest_ids" not in stored and "member_operation_ids" not in stored
        assert stored[COMPACT_KEY] == ["manifest_ids", "member_operation_ids"]
        assert len(document) < 400
    # 258 events of a 256-member batch: about 6.6 MB whole, under 0.2 MB now.
    assert sum(len(document) for _s, _i, document in rows) < 200_000

    events = store.load_transaction(operation_id)
    payload = _payload(256)
    assert [event.event_type for event in events][-1] == "COMMITTED"
    assert events[5].payload == {
        **payload,
        "member_index": 4,
        "member_operation_id": payload["member_operation_ids"][4],  # type: ignore[index]
    }
    assert events[-1].payload == payload
    assert store.latest_undoable_apply() is not None
    assert store.latest_undoable_apply().payload == payload  # type: ignore[union-attr]
    recent = store.list_recent(limit=3)
    assert all(event.payload["manifest_ids"] == payload["manifest_ids"] for event in recent)


def test_an_undo_and_open_batches_read_whole_through_every_listing(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    store = BulkFileTransactionEventStore(create_session_factory(engine))
    apply_id = "2" * 32
    _apply_batch(store, apply_id, 3)
    undo_id = "3" * 32
    payload = {**_payload(3), "undo_operation_ids": ["4" * 32, "5" * 32, "6" * 32]}
    store.append(
        operation_id=undo_id,
        transaction_kind="bulk_file_undo",
        event_type="INTENT_RECORDED",
        payload=payload,
        parent_operation_id=apply_id,
    )
    store.append(
        operation_id=undo_id,
        transaction_kind="bulk_file_undo",
        event_type="MEMBER_UNDONE",
        payload={**payload, "member_index": 0},
        parent_operation_id=apply_id,
    )

    stored = json.loads(_raw_rows(engine)[-1][2])
    assert stored[COMPACT_KEY] == ["manifest_ids", "member_operation_ids", "undo_operation_ids"]
    for event in (*store.list_incomplete(), *store.list_attention()):
        assert event.operation_id == undo_id
        assert event.payload == {**payload, "member_index": 0}


def test_an_event_whose_identity_lists_differ_stays_whole_and_the_guard_refuses_it(
    tmp_path: Path,
) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    store = BulkFileTransactionEventStore(create_session_factory(engine))
    operation_id = "7" * 32
    payload = _payload(2)
    store.append(
        operation_id=operation_id,
        transaction_kind="bulk_file_apply",
        event_type="INTENT_RECORDED",
        payload=payload,
    )
    changed = {**payload, "manifest_ids": list(reversed(payload["manifest_ids"]))}  # type: ignore[call-overload]
    with pytest.raises(ValueError, match="identity fields cannot change"):
        store.append(
            operation_id=operation_id,
            transaction_kind="bulk_file_apply",
            event_type="MEMBER_COMMITTED",
            payload=changed,
        )
    with pytest.raises(SQLAlchemyError):
        _raw_insert(engine, operation_id, 2, "MEMBER_COMMITTED", changed)


@pytest.mark.parametrize(
    "compact",
    [
        {"plan_id": "a" * 64, "member_count": 2, COMPACT_KEY: ["manifest_ids"]},
        {"plan_id": "a" * 64, "member_count": 2, COMPACT_KEY: ["member_operation_ids"]},
        {
            "plan_id": "a" * 64,
            "member_count": 2,
            COMPACT_KEY: ["manifest_ids", "member_operation_ids", "undo_operation_ids"],
        },
        {
            "plan_id": "a" * 64,
            "member_count": 2,
            "manifest_ids": ["0" * 63 + "1", "0" * 63 + "2"],
            COMPACT_KEY: ["manifest_ids", "member_operation_ids"],
        },
        {
            "plan_id": "a" * 64,
            "member_count": 3,
            COMPACT_KEY: ["manifest_ids", "member_operation_ids"],
        },
        {
            "plan_id": "b" * 64,
            "member_count": 2,
            COMPACT_KEY: ["manifest_ids", "member_operation_ids"],
        },
        {"plan_id": "a" * 64, "member_count": 2, COMPACT_KEY: "manifest_ids"},
    ],
)
def test_the_database_refuses_a_compact_event_that_does_not_name_its_intent_exactly(
    tmp_path: Path, compact: dict[str, object]
) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    operation_id = "8" * 32
    _raw_insert(engine, operation_id, 1, "INTENT_RECORDED", _payload(2))

    with pytest.raises(SQLAlchemyError):
        _raw_insert(engine, operation_id, 2, "MEMBER_COMMITTED", compact)
    _raw_insert(
        engine,
        operation_id,
        2,
        "MEMBER_COMMITTED",
        {
            "plan_id": "a" * 64,
            "member_count": 2,
            COMPACT_KEY: ["manifest_ids", "member_operation_ids"],
        },
    )


def test_an_intent_can_never_be_compact(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    with pytest.raises(SQLAlchemyError):
        _raw_insert(
            engine,
            "9" * 32,
            1,
            "INTENT_RECORDED",
            {
                "plan_id": "a" * 64,
                "member_count": 2,
                COMPACT_KEY: ["manifest_ids", "member_operation_ids"],
            },
        )


@pytest.mark.migration_round_trip
def test_the_migration_compacts_byte_exactly_and_the_downgrade_restores_every_byte(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "round-trip.sqlite3"
    config = Config()
    config.set_main_option("script_location", str(resources.files("beatneat.db.migrations")))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database_path}")
    command.upgrade(config, PREVIOUS)
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    batch = "a" * 32
    payload = _payload(4)
    _raw_insert(engine, batch, 1, "INTENT_RECORDED", payload, canonical=True)
    for index in range(4):
        _raw_insert(
            engine,
            batch,
            index + 2,
            "MEMBER_COMMITTED",
            {**payload, "member_index": index, "member_operation_id": f"{index + 1:032x}"},
            canonical=True,
        )
    # Written by an older encoder (spaces after separators): copied unchanged, never re-encoded.
    _raw_insert(engine, batch, 6, "COMMITTED", payload, canonical=False)
    # The same lists in another order: the guard of 0026 accepts it, and it stays whole.
    other = "b" * 32
    _raw_insert(engine, other, 1, "INTENT_RECORDED", payload, canonical=True)
    reordered = {
        **payload,
        "member_operation_ids": list(reversed(payload["member_operation_ids"])),  # type: ignore[call-overload]
    }
    _raw_insert(engine, other, 2, "MEMBER_COMMITTED", reordered, canonical=True)
    before = _raw_rows(engine)
    engine.dispose()

    command.upgrade(config, REVISION)
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    after = _raw_rows(engine)
    assert [(sequence, index) for sequence, index, _d in after] == [
        (sequence, index) for sequence, index, _d in before
    ]
    compacted = [
        sequence for sequence, _index, document in after if COMPACT_KEY in json.loads(document)
    ]
    assert compacted == [2, 3, 4, 5]
    unchanged = {sequence: document for sequence, _index, document in before}
    for sequence, _index, document in after:
        if sequence not in compacted:
            assert document == unchanged[sequence]
    store = BulkFileTransactionEventStore(create_session_factory(engine))
    assert [event.payload for event in store.load_transaction(batch)] == [
        json.loads(document) for _s, _i, document in before[:6]
    ]
    # The rebuilt table keeps its guards.
    with pytest.raises(SQLAlchemyError), engine.begin() as connection:
        connection.execute(text("DELETE FROM bulk_file_transaction_events"))
    with pytest.raises(SQLAlchemyError), engine.begin() as connection:
        connection.execute(
            text("UPDATE bulk_file_transaction_events SET event_type = 'ROLLED_BACK'")
        )
    engine.dispose()

    command.downgrade(config, PREVIOUS)
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    assert _raw_rows(engine) == before
    with engine.connect() as connection:
        guard = connection.execute(
            text(
                "SELECT sql FROM sqlite_master WHERE type = 'trigger' "
                "AND name = 'bulk_file_transaction_events_insert_guard'"
            )
        ).scalar_one()
    assert COMPACT_KEY not in guard
    engine.dispose()
    command.upgrade(config, REVISION)


def _raw_insert(
    engine: object,
    operation_id: str,
    event_index: int,
    event_type: str,
    payload: dict[str, object],
    *,
    canonical: bool = True,
) -> None:
    document = (
        json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        if canonical
        else json.dumps(payload)
    )
    with engine.begin() as connection:  # type: ignore[attr-defined]
        connection.execute(
            text(
                "INSERT INTO bulk_file_transaction_events (operation_id, event_index, "
                "parent_operation_id, transaction_kind, event_type, payload_document, "
                "occurred_at) VALUES (:operation_id, :event_index, NULL, 'bulk_file_apply', "
                ":event_type, :document, '2026-10-19 00:00:00')"
            ),
            {
                "operation_id": operation_id,
                "event_index": event_index,
                "event_type": event_type,
                "document": document,
            },
        )
