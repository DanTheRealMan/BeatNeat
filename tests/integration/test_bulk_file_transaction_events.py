"""Database-enforced invariants for bounded batch transaction coordination."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.engine import create_database, create_session_factory


def test_bulk_event_stream_is_append_only_and_rejects_raw_illegal_children(
    tmp_path: Path,
) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    store = BulkFileTransactionEventStore(create_session_factory(engine))
    operation_id = "1" * 32
    payload = _payload()
    store.append(
        operation_id=operation_id,
        transaction_kind="bulk_file_apply",
        event_type="INTENT_RECORDED",
        payload=payload,
    )

    with pytest.raises(SQLAlchemyError):
        _raw_insert(
            engine,
            operation_id=operation_id,
            event_index=2,
            event_type="RECOVERED_COMMITTED",
            payload=payload,
        )
    with pytest.raises(SQLAlchemyError), engine.begin() as connection:
        connection.execute(
            text("UPDATE bulk_file_transaction_events SET event_type = 'RECOVERY_REQUIRED'")
        )
    with pytest.raises(SQLAlchemyError), engine.begin() as connection:
        connection.execute(text("DELETE FROM bulk_file_transaction_events"))

    events = store.load_transaction(operation_id)
    assert len(events) == 1 and events[0].event_type == "INTENT_RECORDED"


def test_bulk_event_raw_payload_and_undo_parent_must_be_exact(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    malformed = _payload()
    malformed["member_operation_ids"] = ["not-an-operation", "2" * 32]
    with pytest.raises(SQLAlchemyError):
        _raw_insert(
            engine,
            operation_id="3" * 32,
            event_index=1,
            event_type="INTENT_RECORDED",
            payload=malformed,
        )
    with pytest.raises(SQLAlchemyError):
        _raw_insert(
            engine,
            operation_id="4" * 32,
            event_index=1,
            event_type="INTENT_RECORDED",
            payload=_payload(),
            kind="bulk_file_undo",
            parent_operation_id="5" * 32,
        )


def test_bulk_event_repository_supports_only_legal_complete_sequence(tmp_path: Path) -> None:
    store = BulkFileTransactionEventStore(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    operation_id = "6" * 32
    payload = _payload()
    store.append(
        operation_id=operation_id,
        transaction_kind="bulk_file_apply",
        event_type="INTENT_RECORDED",
        payload=payload,
    )
    store.append(
        operation_id=operation_id,
        transaction_kind="bulk_file_apply",
        event_type="MEMBER_COMMITTED",
        payload={
            **payload,
            "member_index": 0,
            "member_operation_id": payload["member_operation_ids"][0],
        },
    )
    store.append(
        operation_id=operation_id,
        transaction_kind="bulk_file_apply",
        event_type="COMMITTED",
        payload=payload,
    )

    assert [event.event_type for event in store.load_transaction(operation_id)] == [
        "INTENT_RECORDED",
        "MEMBER_COMMITTED",
        "COMMITTED",
    ]
    assert store.latest_undoable_apply() is not None


def test_bulk_recovery_can_append_a_settled_partial_resolution(tmp_path: Path) -> None:
    store = BulkFileTransactionEventStore(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    operation_id = "f" * 32
    payload = _payload()
    store.append(
        operation_id=operation_id,
        transaction_kind="bulk_file_apply",
        event_type="INTENT_RECORDED",
        payload=payload,
    )
    store.append(
        operation_id=operation_id,
        transaction_kind="bulk_file_apply",
        event_type="RECOVERY_REQUIRED",
        payload=payload,
    )

    resolved = store.append(
        operation_id=operation_id,
        transaction_kind="bulk_file_apply",
        event_type="RECOVERY_REQUIRED",
        payload={
            **payload,
            "recovery_resolution": "settled_partial",
            "committed_member_count": 1,
            "not_started_member_count": 1,
        },
    )

    assert resolved.payload["recovery_resolution"] == "settled_partial"


def test_bulk_attention_lists_only_latest_nonterminal_operation_heads(tmp_path: Path) -> None:
    store = BulkFileTransactionEventStore(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    interrupted_id = "7" * 32
    committed_id = "8" * 32
    payload = _payload()
    store.append(
        operation_id=interrupted_id,
        transaction_kind="bulk_file_apply",
        event_type="INTENT_RECORDED",
        payload=payload,
    )
    store.append(
        operation_id=committed_id,
        transaction_kind="bulk_file_apply",
        event_type="INTENT_RECORDED",
        payload=payload,
    )
    store.append(
        operation_id=committed_id,
        transaction_kind="bulk_file_apply",
        event_type="MEMBER_COMMITTED",
        payload={
            **payload,
            "member_index": 0,
            "member_operation_id": payload["member_operation_ids"][0],
        },
    )
    store.append(
        operation_id=committed_id,
        transaction_kind="bulk_file_apply",
        event_type="COMMITTED",
        payload=payload,
    )

    attention = store.list_attention()

    assert [(event.operation_id, event.event_type) for event in attention] == [
        (interrupted_id, "INTENT_RECORDED")
    ]


def _payload() -> dict[str, object]:
    return {
        "plan_id": "a" * 64,
        "manifest_ids": ["b" * 64, "c" * 64],
        "member_operation_ids": ["1" * 32, "2" * 32],
        "member_count": 2,
    }


def _raw_insert(
    engine: object,
    *,
    operation_id: str,
    event_index: int,
    event_type: str,
    payload: dict[str, object],
    kind: str = "bulk_file_apply",
    parent_operation_id: str | None = None,
) -> None:
    with engine.begin() as connection:  # type: ignore[attr-defined]
        connection.execute(
            text(
                """
                INSERT INTO bulk_file_transaction_events (
                    operation_id, event_index, parent_operation_id, transaction_kind,
                    event_type, payload_document, occurred_at
                ) VALUES (
                    :operation_id, :event_index, :parent_operation_id, :kind,
                    :event_type, :payload_document, '2026-08-03 00:00:00'
                )
                """
            ),
            {
                "operation_id": operation_id,
                "event_index": event_index,
                "parent_operation_id": parent_operation_id,
                "kind": kind,
                "event_type": event_type,
                "payload_document": json.dumps(payload),
            },
        )
