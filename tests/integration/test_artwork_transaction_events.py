"""Append-only durable artwork transaction event integration tests."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from tests.journal_lookups import ARTWORK_LOOKUP_COLUMNS, artwork_lookup_values

from beatneat.application.artwork_mutation import (
    ArtworkMutationAuthorization,
    ArtworkProvenance,
)
from beatneat.db.artwork_execution_repository import ArtworkExecutionSnapshotRepository
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import ReviewDecisionModel

_DECISION_ID = "11111111-1111-4111-8111-111111111111"
_BATCH_ID = "22222222-2222-4222-8222-222222222222"
_CANDIDATE_ID = "review-candidate-1"


def _payload(
    tmp_path: Path,
    *,
    decision_id: str = _DECISION_ID,
    candidate_id: str = _CANDIDATE_ID,
) -> dict[str, object]:
    return {
        "schema_version": 2,
        "source_path": str(tmp_path / "music" / "song.mp3"),
        "backup_path": str(tmp_path / "backups" / "operation" / "song.mp3"),
        "staged_path": str(tmp_path / "music" / ".song.mp3.operation.stage"),
        "before": {
            "size_bytes": 100,
            "modified_time_ns": 1,
            "sha256": "ab" * 32,
            "device_id": 1,
            "file_id": 1,
        },
        "after": {
            "size_bytes": 120,
            "modified_time_ns": 2,
            "sha256": "cd" * 32,
            "device_id": 1,
            "file_id": 2,
        },
        "artwork_provenance": {
            "provider_key": "itunes",
            "provider_name": "Apple iTunes",
            "candidate_id": "artwork-1",
            "context_id": candidate_id,
            "expected_url": "https://is1-ssl.mzstatic.com/image/a.jpg",
            "final_url": "https://is1-ssl.mzstatic.com/image/a.jpg",
            "payload_sha256": "ef" * 32,
            "provider_url": None,
        },
        "review_decision_id": decision_id,
        "review_candidate_id": candidate_id,
        "apply_authorized": True,
    }


def _seed_review(  # type: ignore[no-untyped-def]
    engine,
    payload: dict[str, object],
    *,
    bind_snapshot: bool = True,
) -> None:
    with create_session_factory(engine).begin() as session:
        session.add(
            ReviewDecisionModel(
                id=str(payload["review_decision_id"]),
                batch_id=_BATCH_ID,
                inventory_record_id=1,
                candidate_id=str(payload["review_candidate_id"]),
                path=str(payload["source_path"]),
                decision="approved",
                reason=None,
                provider="test",
                provider_recording_id="recording-1",
                provider_release_id="release-1",
                proposed_title="Title",
                proposed_artist="Artist",
                proposed_album="Album",
                confidence_score=1.0,
                decided_at=datetime(2026, 7, 29, 12, tzinfo=UTC),
            )
        )
    if not bind_snapshot:
        return
    provenance = payload["artwork_provenance"]
    assert isinstance(provenance, dict)
    with create_session_factory(engine).begin() as session:
        ArtworkExecutionSnapshotRepository(session).bind(
            source=Path(str(payload["source_path"])),
            provenance=ArtworkProvenance(**provenance),
            authorization=ArtworkMutationAuthorization(
                decision_id=str(payload["review_decision_id"]),
                review_candidate_id=str(payload["review_candidate_id"]),
                apply_authorized=True,
            ),
        )


def _undo_payload(payload: dict[str, object], operation_id: str) -> dict[str, object]:
    source = Path(str(payload["source_path"]))
    parent_backup = Path(str(payload["backup_path"]))
    result = dict(payload)
    result["backup_path"] = str(parent_backup.parent / f"undo-{operation_id}" / source.name)
    result["staged_path"] = str(source.parent / f".{source.name}.{operation_id}.undo.stage")
    result["before"] = payload["after"]
    result["after"] = None
    return result


def test_direct_sql_rejects_reusing_review_decision_for_second_artwork_apply(
    tmp_path: Path,
) -> None:
    engine = create_database(tmp_path / "events.sqlite3")
    payload = _payload(tmp_path)
    _seed_review(engine, payload)
    store = ArtworkTransactionEventStore(create_session_factory(engine))
    store.append(
        operation_id="a" * 32,
        transaction_kind="artwork_apply",
        event_type="INTENT_RECORDED",
        payload=payload,
    )

    with engine.begin() as connection, pytest.raises(IntegrityError):
        connection.execute(
            text(
                f"""
                INSERT INTO artwork_transaction_events (
                    operation_id, event_index, parent_operation_id, transaction_kind,
                    event_type, payload_document, occurred_at, {ARTWORK_LOOKUP_COLUMNS}
                ) VALUES (
                    :operation_id, 1, NULL, 'artwork_apply', 'INTENT_RECORDED',
                    :payload_document, :occurred_at, {artwork_lookup_values()}
                )
                """
            ),
            {
                "operation_id": "b" * 32,
                "payload_document": json.dumps(payload, sort_keys=True, separators=(",", ":")),
                "occurred_at": "2026-07-29 12:00:00.000000",
            },
        )


def test_direct_sql_rejects_artwork_provenance_outside_provider_policy(
    tmp_path: Path,
) -> None:
    engine = create_database(tmp_path / "events.sqlite3")
    payload = _payload(tmp_path)
    _seed_review(engine, payload)
    provenance = dict(payload["artwork_provenance"])  # type: ignore[arg-type]
    provenance["final_url"] = "https://attacker.invalid/unpaired.jpg"
    payload["artwork_provenance"] = provenance

    with engine.begin() as connection, pytest.raises(IntegrityError):
        connection.execute(
            text(
                f"""
                INSERT INTO artwork_transaction_events (
                    operation_id, event_index, parent_operation_id, transaction_kind,
                    event_type, payload_document, occurred_at, {ARTWORK_LOOKUP_COLUMNS}
                ) VALUES (
                    :operation_id, 1, NULL, 'artwork_apply', 'INTENT_RECORDED',
                    :payload_document, :occurred_at, {artwork_lookup_values()}
                )
                """
            ),
            {
                "operation_id": "c" * 32,
                "payload_document": json.dumps(payload, sort_keys=True, separators=(",", ":")),
                "occurred_at": "2026-07-29 12:00:00.000000",
            },
        )


def test_direct_sql_rejects_artwork_apply_without_execution_snapshot(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "events.sqlite3")
    payload = _payload(tmp_path)
    _seed_review(engine, payload, bind_snapshot=False)

    with (
        engine.begin() as connection,
        pytest.raises(IntegrityError, match=r"artwork authorization|execution snapshot"),
    ):
        _raw_insert(
            connection,
            operation_id="9" * 32,
            event_index=1,
            transaction_kind="artwork_apply",
            event_type="INTENT_RECORDED",
            payload_document=json.dumps(payload, sort_keys=True, separators=(",", ":")),
        )


def test_direct_sql_rejects_artwork_apply_different_from_execution_snapshot(
    tmp_path: Path,
) -> None:
    engine = create_database(tmp_path / "events.sqlite3")
    payload = _payload(tmp_path)
    _seed_review(engine, payload)
    provenance = dict(payload["artwork_provenance"])  # type: ignore[arg-type]
    provenance["candidate_id"] = "different-artwork"
    payload["artwork_provenance"] = provenance

    with engine.begin() as connection, pytest.raises(IntegrityError, match="execution snapshot"):
        _raw_insert(
            connection,
            operation_id="8" * 32,
            event_index=1,
            transaction_kind="artwork_apply",
            event_type="INTENT_RECORDED",
            payload_document=json.dumps(payload, sort_keys=True, separators=(",", ":")),
        )


def test_artwork_event_store_enforces_append_only_legal_transitions(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "events.sqlite3")
    store = ArtworkTransactionEventStore(create_session_factory(engine))
    operation_id = "a" * 32
    started = datetime(2026, 7, 29, 12, tzinfo=UTC)
    payload = _payload(tmp_path)
    _seed_review(engine, payload)

    recorded = store.append(
        operation_id=operation_id,
        transaction_kind="artwork_apply",
        event_type="INTENT_RECORDED",
        payload=payload,
        occurred_at=started,
    )
    prepared = store.append(
        operation_id=operation_id,
        transaction_kind="artwork_apply",
        event_type="PREPARED",
        payload=payload,
        occurred_at=started + timedelta(seconds=1),
    )
    intent = store.append(
        operation_id=operation_id,
        transaction_kind="artwork_apply",
        event_type="PROMOTION_INTENT",
        payload=payload,
        occurred_at=started + timedelta(seconds=2),
    )

    assert recorded.event_index == 1
    assert prepared.event_index == 2
    assert intent.event_index == 3
    assert store.list_incomplete()[-1] == intent

    filesystem_committed = store.append(
        operation_id=operation_id,
        transaction_kind="artwork_apply",
        event_type="FILESYSTEM_COMMITTED",
        payload=payload,
        occurred_at=started + timedelta(seconds=3),
    )
    projection_intent = store.append(
        operation_id=operation_id,
        transaction_kind="artwork_apply",
        event_type="PROJECTION_INTENT",
        payload=payload,
        occurred_at=started + timedelta(seconds=4),
    )
    assert store.list_attention() == (projection_intent,)
    projection_updated = store.append(
        operation_id=operation_id,
        transaction_kind="artwork_apply",
        event_type="PROJECTION_UPDATED",
        payload=payload,
        occurred_at=started + timedelta(seconds=5),
    )
    committed = store.append(
        operation_id=operation_id,
        transaction_kind="artwork_apply",
        event_type="COMMITTED",
        payload=payload,
        occurred_at=started + timedelta(seconds=6),
    )
    assert filesystem_committed.event_index == 4
    assert projection_intent.event_index == 5
    assert projection_updated.event_index == 6
    assert committed.event_index == 7
    assert store.list_incomplete() == ()
    assert store.list_attention() == ()
    assert [event.event_type for event in store.list_events(operation_id)] == [
        "INTENT_RECORDED",
        "PREPARED",
        "PROMOTION_INTENT",
        "FILESYSTEM_COMMITTED",
        "PROJECTION_INTENT",
        "PROJECTION_UPDATED",
        "COMMITTED",
    ]

    with pytest.raises(ValueError, match="terminal"):
        store.append(
            operation_id=operation_id,
            transaction_kind="artwork_apply",
            event_type="COMMITTED",
            payload=payload,
            occurred_at=started + timedelta(seconds=4),
        )

    with engine.begin() as connection, pytest.raises(IntegrityError):
        connection.execute(text("update artwork_transaction_events set event_type = 'ABORTED'"))
    with engine.begin() as connection, pytest.raises(IntegrityError):
        connection.execute(text("delete from artwork_transaction_events"))


def test_artwork_event_append_in_session_uses_caller_owned_transaction(
    tmp_path: Path,
) -> None:
    engine = create_database(tmp_path / "events.sqlite3")
    session_factory = create_session_factory(engine)
    store = ArtworkTransactionEventStore(session_factory)
    payload = _payload(tmp_path)
    _seed_review(engine, payload)
    operation_id = "9" * 32

    with (
        pytest.raises(RuntimeError, match="rollback projection"),
        session_factory.begin() as session,
    ):
        store.append_in_session(
            session,
            operation_id=operation_id,
            transaction_kind="artwork_apply",
            event_type="INTENT_RECORDED",
            payload=payload,
        )
        raise RuntimeError("rollback projection")

    assert store.list_events(operation_id) == ()


def test_artwork_event_store_requires_promotion_intent_and_journals_undo_separately(
    tmp_path: Path,
) -> None:
    engine = create_database(tmp_path / "events.sqlite3")
    store = ArtworkTransactionEventStore(create_session_factory(engine))
    payload = _payload(tmp_path)
    _seed_review(engine, payload)
    now = datetime(2026, 7, 29, 12, tzinfo=UTC)
    apply_id = "a" * 32
    undo_id = "b" * 32

    store.append(
        operation_id=apply_id,
        transaction_kind="artwork_apply",
        event_type="INTENT_RECORDED",
        payload=payload,
        occurred_at=now,
    )
    store.append(
        operation_id=apply_id,
        transaction_kind="artwork_apply",
        event_type="PREPARED",
        payload=payload,
        occurred_at=now + timedelta(seconds=1),
    )
    with pytest.raises(ValueError, match="legal transition"):
        store.append(
            operation_id=apply_id,
            transaction_kind="artwork_apply",
            event_type="COMMITTED",
            payload=payload,
            occurred_at=now + timedelta(seconds=2),
        )

    store.append(
        operation_id=apply_id,
        transaction_kind="artwork_apply",
        event_type="PROMOTION_INTENT",
        payload=payload,
        occurred_at=now + timedelta(seconds=2),
    )
    store.append(
        operation_id=apply_id,
        transaction_kind="artwork_apply",
        event_type="FILESYSTEM_COMMITTED",
        payload=payload,
        occurred_at=now + timedelta(seconds=3),
    )
    for offset, event_type in enumerate(
        ("PROJECTION_INTENT", "PROJECTION_UPDATED", "COMMITTED"), start=4
    ):
        store.append(
            operation_id=apply_id,
            transaction_kind="artwork_apply",
            event_type=event_type,  # type: ignore[arg-type]
            payload=payload,
            occurred_at=now + timedelta(seconds=offset),
        )

    undo = store.append(
        operation_id=undo_id,
        parent_operation_id=apply_id,
        transaction_kind="artwork_undo",
        event_type="INTENT_RECORDED",
        payload=_undo_payload(payload, undo_id),
        occurred_at=now + timedelta(seconds=3),
    )
    assert undo.parent_operation_id == apply_id
    assert undo.transaction_kind == "artwork_undo"

    with pytest.raises(ValueError, match="parent"):
        store.append(
            operation_id="c" * 32,
            transaction_kind="artwork_undo",
            event_type="INTENT_RECORDED",
            payload=payload,
            occurred_at=now + timedelta(seconds=4),
        )


@pytest.mark.parametrize("payload_document", ("not-json", "{}"))
def test_artwork_database_rejects_malformed_raw_payloads(
    payload_document: str, tmp_path: Path
) -> None:
    engine = create_database(tmp_path / "hostile-payload.sqlite3")
    with engine.begin() as connection, pytest.raises(IntegrityError):
        _raw_insert(
            connection,
            operation_id="d" * 32,
            event_index=1,
            transaction_kind="artwork_apply",
            event_type="INTENT_RECORDED",
            payload_document=payload_document,
        )


@pytest.mark.parametrize(
    ("forged_key", "forged_value"),
    (
        ("backup_path", "C:/backups/attacker.mp3"),
        ("staged_path", "C:/music/.attacker.undo.stage"),
        (
            "after",
            {
                "size_bytes": 100,
                "modified_time_ns": 1,
                "sha256": "ab" * 32,
                "device_id": 1,
                "file_id": 1,
            },
        ),
    ),
)
def test_artwork_database_rejects_raw_parent_identity_and_undo_bypasses(
    forged_key: str,
    forged_value: object,
    tmp_path: Path,
) -> None:
    engine = create_database(tmp_path / "hostile-events.sqlite3")
    store = ArtworkTransactionEventStore(create_session_factory(engine))
    payload = _payload(tmp_path)
    _seed_review(engine, payload)
    now = datetime(2026, 7, 31, 12, tzinfo=UTC)
    apply_id = "a" * 32
    for offset, event_type in enumerate(
        (
            "INTENT_RECORDED",
            "PREPARED",
            "PROMOTION_INTENT",
            "FILESYSTEM_COMMITTED",
            "PROJECTION_INTENT",
            "PROJECTION_UPDATED",
            "COMMITTED",
        )
    ):
        store.append(
            operation_id=apply_id,
            transaction_kind="artwork_apply",
            event_type=event_type,  # type: ignore[arg-type]
            payload=payload,
            occurred_at=now + timedelta(seconds=offset),
        )

    with engine.begin() as connection, pytest.raises(IntegrityError):
        _raw_insert(
            connection,
            operation_id="e" * 32,
            event_index=1,
            transaction_kind="artwork_undo",
            event_type="INTENT_RECORDED",
            payload_document=json.dumps(payload, sort_keys=True),
            parent_operation_id="f" * 32,
        )

    undo_id = "b" * 32
    forged = _undo_payload(payload, undo_id)
    forged[forged_key] = forged_value
    with engine.begin() as connection, pytest.raises(IntegrityError):
        _raw_insert(
            connection,
            operation_id=undo_id,
            event_index=1,
            transaction_kind="artwork_undo",
            event_type="INTENT_RECORDED",
            payload_document=json.dumps(forged, sort_keys=True),
            parent_operation_id=apply_id,
        )

    with engine.begin() as connection:
        _raw_insert(
            connection,
            operation_id=undo_id,
            event_index=1,
            transaction_kind="artwork_undo",
            event_type="INTENT_RECORDED",
            payload_document=json.dumps(_undo_payload(payload, undo_id), sort_keys=True),
            parent_operation_id=apply_id,
        )
    with engine.begin() as connection, pytest.raises(IntegrityError):
        second_undo_id = "c" * 32
        _raw_insert(
            connection,
            operation_id=second_undo_id,
            event_index=1,
            transaction_kind="artwork_undo",
            event_type="INTENT_RECORDED",
            payload_document=json.dumps(_undo_payload(payload, second_undo_id), sort_keys=True),
            parent_operation_id=apply_id,
        )

    second_apply = "1" * 32
    second_payload = _payload(
        tmp_path,
        decision_id="33333333-3333-4333-8333-333333333333",
        candidate_id="review-candidate-2",
    )
    _seed_review(engine, second_payload)
    with engine.begin() as connection:
        _raw_insert(
            connection,
            operation_id=second_apply,
            event_index=1,
            transaction_kind="artwork_apply",
            event_type="INTENT_RECORDED",
            payload_document=json.dumps(second_payload, sort_keys=True),
        )
    changed = dict(second_payload)
    changed["source_path"] = str(tmp_path / "attacker.mp3")
    with engine.begin() as connection, pytest.raises(IntegrityError):
        _raw_insert(
            connection,
            operation_id=second_apply,
            event_index=2,
            transaction_kind="artwork_apply",
            event_type="PREPARED",
            payload_document=json.dumps(changed, sort_keys=True),
        )


def _raw_insert(
    connection,  # type: ignore[no-untyped-def]
    *,
    operation_id: str,
    event_index: int,
    transaction_kind: str,
    event_type: str,
    payload_document: str,
    parent_operation_id: str | None = None,
) -> None:
    connection.execute(
        text(
            f"""
            INSERT INTO artwork_transaction_events (
                operation_id, event_index, parent_operation_id, transaction_kind,
                event_type, payload_document, occurred_at, {ARTWORK_LOOKUP_COLUMNS}
            ) VALUES (
                :operation_id, :event_index, :parent_operation_id, :transaction_kind,
                :event_type, :payload_document, :occurred_at, {artwork_lookup_values()}
            )
            """
        ),
        {
            "operation_id": operation_id,
            "event_index": event_index,
            "parent_operation_id": parent_operation_id,
            "transaction_kind": transaction_kind,
            "event_type": event_type,
            "payload_document": payload_document,
            "occurred_at": "2026-07-31 12:00:00.000000",
        },
    )
