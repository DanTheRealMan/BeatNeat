"""Restart-safe artwork filesystem-to-inventory projection tests."""

from __future__ import annotations

import hashlib
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

import pytest
from mutagen.id3 import APIC, ID3, TIT2

from beatneat.application.artwork_mutation import (
    ArtworkMutationAuthorization,
    ArtworkMutationExecutor,
    ArtworkProvenance,
    _identity,
)
from beatneat.application.artwork_projection import (
    ArtworkProjectionError,
    ArtworkProjectionService,
)
from beatneat.audio.id3_reader import inspect_mp3
from beatneat.audio.id3_writer import EmbeddedArtwork
from beatneat.db.artwork_execution_repository import ArtworkExecutionSnapshotRepository
from beatneat.db.artwork_transaction_repository import (
    ArtworkTransactionEvent,
    ArtworkTransactionEventStore,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel, ReviewDecisionModel
from beatneat.db.repositories import InventoryRepository, normalize_path

_PNG = b"\x89PNG\r\n\x1a\n" + b"projected-artwork"
_DECISION_ID = "11111111-1111-4111-8111-111111111111"
_BATCH_ID = "22222222-2222-4222-8222-222222222222"
_CANDIDATE_ID = "review-candidate-1"


def test_projection_refreshes_inventory_and_finalizes_lifecycle(tmp_path: Path) -> None:
    source, session_factory, store, executor, provenance, authorization = _prepared(tmp_path)
    receipt = executor.apply(
        source=source,
        artwork=EmbeddedArtwork(_PNG, "image/png"),
        backup_directory=tmp_path / "backups",
        provenance=provenance,
        authorization=authorization,
    )

    assert store.list_events(receipt.operation_id)[-1].event_type == "FILESYSTEM_COMMITTED"
    assert store.list_incomplete()[0].operation_id == receipt.operation_id

    ArtworkProjectionService(
        session_factory=session_factory,
        inspector=inspect_mp3,
    ).project(receipt.operation_id)

    assert [event.event_type for event in store.list_events(receipt.operation_id)] == [
        "INTENT_RECORDED",
        "PREPARED",
        "PROMOTION_INTENT",
        "FILESYSTEM_COMMITTED",
        "PROJECTION_INTENT",
        "PROJECTION_UPDATED",
        "COMMITTED",
    ]
    assert store.list_incomplete() == ()
    with session_factory() as session:
        record = InventoryRepository(session).get_by_path(source.resolve())
    assert record is not None
    assert record.artwork_count == 1
    assert record.size_bytes == receipt.after.size_bytes
    assert record.modified_time_ns == receipt.after.modified_time_ns


def test_projection_preserves_pipeline_state_for_verified_artwork_only_change(
    tmp_path: Path,
) -> None:
    source, session_factory, _, executor, provenance, authorization = _prepared(tmp_path)
    receipt = executor.apply(
        source=source,
        artwork=EmbeddedArtwork(_PNG, "image/png"),
        backup_directory=tmp_path / "backups",
        provenance=provenance,
        authorization=authorization,
    )
    with session_factory.begin() as session:
        model = session.query(InventoryRecordModel).filter_by(path=str(source)).one()
        # Only evidence for the verified input can follow the artwork edit.
        assert (model.size_bytes, model.modified_time_ns) == (
            receipt.before.size_bytes,
            receipt.before.modified_time_ns,
        )
        model.fingerprint_state = "ready"
        model.fingerprint = "still-valid-audio-fingerprint"
        model.provider_lookup_state = "completed"
        model.identification_state = "identified"
        model.review_state = "approved"
        model.candidate_count = 1

    ArtworkProjectionService(
        session_factory=session_factory,
        inspector=inspect_mp3,
    ).project(receipt.operation_id)

    with session_factory() as session:
        record = InventoryRepository(session).get_by_path(source)
    assert record is not None
    assert (record.size_bytes, record.modified_time_ns) == (
        receipt.after.size_bytes,
        receipt.after.modified_time_ns,
    )
    assert record.fingerprint_state.value == "ready"
    assert record.fingerprint == "still-valid-audio-fingerprint"
    assert record.provider_lookup_state.value == "completed"
    assert record.identification_state.value == "identified"
    assert record.review_state.value == "approved"
    assert record.candidate_count == 1


def test_projection_resolves_a_verified_alias_to_the_known_inventory_path(
    tmp_path: Path,
) -> None:
    source, session_factory, _, executor, provenance, authorization = _prepared(tmp_path)
    receipt = executor.apply(
        source=source,
        artwork=EmbeddedArtwork(_PNG, "image/png"),
        backup_directory=tmp_path / "backups",
        provenance=provenance,
        authorization=authorization,
    )
    inventory_alias = tmp_path / "mapped-drive" / source.name
    inventory_alias.parent.mkdir()
    inventory_alias.hardlink_to(source)
    with session_factory.begin() as session:
        model = session.query(InventoryRecordModel).filter_by(path=str(source)).one()
        model.path = str(inventory_alias)
        model.normalized_path = normalize_path(inventory_alias)

    ArtworkProjectionService(
        session_factory=session_factory,
        inspector=inspect_mp3,
    ).project(receipt.operation_id)

    with session_factory() as session:
        record = InventoryRepository(session).get_by_path(inventory_alias)
    assert record is not None
    assert record.artwork_count == 1
    assert record.size_bytes == receipt.after.size_bytes


def test_artwork_only_projection_preserves_a_pending_metadata_approval(
    tmp_path: Path,
) -> None:
    source, session_factory, _, executor, provenance, authorization = _prepared(tmp_path)
    receipt = executor.apply(
        source=source,
        artwork=EmbeddedArtwork(_PNG, "image/png"),
        backup_directory=tmp_path / "backups",
        provenance=provenance,
        authorization=authorization,
    )
    with session_factory.begin() as session:
        model = session.query(InventoryRecordModel).filter_by(path=str(source)).one()
        model.review_state = "required"
        model.identification_state = "identified"
        model.candidate_count = 1

    ArtworkProjectionService(
        session_factory=session_factory,
        inspector=inspect_mp3,
    ).project(receipt.operation_id)

    with session_factory() as session:
        record = InventoryRepository(session).get_by_path(source)
    assert record is not None
    assert record.review_state.value == "required"
    assert record.identification_state.value == "identified"
    assert record.candidate_count == 1
    assert record.artwork_count == 1


def test_projection_failure_remains_pending_without_automatic_undo(tmp_path: Path) -> None:
    source, session_factory, store, executor, provenance, authorization = _prepared(tmp_path)
    receipt = executor.apply(
        source=source,
        artwork=EmbeddedArtwork(_PNG, "image/png"),
        backup_directory=tmp_path / "backups",
        provenance=provenance,
        authorization=authorization,
    )
    committed_bytes = source.read_bytes()

    def fail_inspection(_path: Path):  # type: ignore[no-untyped-def]
        raise RuntimeError("injected inspection failure")

    with pytest.raises(ArtworkProjectionError, match="projection failed"):
        ArtworkProjectionService(
            session_factory=session_factory,
            inspector=fail_inspection,
        ).project(receipt.operation_id)

    assert source.read_bytes() == committed_bytes
    assert store.list_events(receipt.operation_id)[-1].event_type == "PROJECTION_INTENT"
    assert not any(event.transaction_kind == "artwork_undo" for event in store.list_recent())


def test_projection_marks_an_older_write_superseded_by_exact_later_bytes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source, session_factory, store, executor, provenance, authorization = _prepared(tmp_path)
    receipt = executor.apply(
        source=source,
        artwork=EmbeddedArtwork(_PNG, "image/png"),
        backup_directory=tmp_path / "backups",
        provenance=provenance,
        authorization=authorization,
    )
    source.write_bytes(source.read_bytes() + b"later verified write")
    current = _identity(source)
    superseding = ArtworkTransactionEvent(
        sequence=10_000,
        operation_id="33333333-3333-4333-8333-333333333333",
        event_index=7,
        parent_operation_id=None,
        transaction_kind="artwork_apply",
        event_type="COMMITTED",
        payload={**store.list_events(receipt.operation_id)[-1].payload, "after": asdict(current)},
        occurred_at=datetime.now(UTC),
    )
    projection = ArtworkProjectionService(
        session_factory=session_factory,
        inspector=inspect_mp3,
    )
    monkeypatch.setattr(
        projection._event_store, "list_commits_after", lambda *_args, **_kwargs: (superseding,)
    )
    projection.project(receipt.operation_id)

    final = store.list_events(receipt.operation_id)[-1]
    assert final.event_type == "RECOVERY_REQUIRED"
    assert final.payload["recovery_resolution"] == "superseded"
    assert final.payload["superseded_by_operation_id"] == superseding.operation_id
    assert store.list_attention() == ()


def test_projection_retires_old_receipt_when_fresh_inventory_proves_current_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source, session_factory, store, executor, provenance, authorization = _prepared(tmp_path)
    receipt = executor.apply(
        source=source,
        artwork=EmbeddedArtwork(_PNG, "image/png"),
        backup_directory=tmp_path / "backups",
        provenance=provenance,
        authorization=authorization,
    )
    source.write_bytes(source.read_bytes() + b"later managed metadata write")
    current = _identity(source)
    with session_factory.begin() as session:
        model = session.query(InventoryRecordModel).filter_by(path=str(source)).one()
        model.size_bytes = current.size_bytes
        model.modified_time_ns = current.modified_time_ns
        model.status = "ok"
    projection = ArtworkProjectionService(
        session_factory=session_factory,
        inspector=inspect_mp3,
    )
    monkeypatch.setattr(projection._event_store, "list_commits_after", lambda *_args, **_kwargs: ())

    projection.project(receipt.operation_id)

    final = store.list_events(receipt.operation_id)[-1]
    assert final.event_type == "RECOVERY_REQUIRED"
    assert final.payload["recovery_resolution"] == "superseded"
    assert final.payload["superseded_by_current_inventory"] is True


def test_projection_retires_old_receipt_when_available_parent_proves_source_removed(
    tmp_path: Path,
) -> None:
    source, session_factory, store, executor, provenance, authorization = _prepared(tmp_path)
    receipt = executor.apply(
        source=source,
        artwork=EmbeddedArtwork(_PNG, "image/png"),
        backup_directory=tmp_path / "backups",
        provenance=provenance,
        authorization=authorization,
    )
    source.unlink()

    ArtworkProjectionService(
        session_factory=session_factory,
        inspector=inspect_mp3,
    ).project(receipt.operation_id)

    final = store.list_events(receipt.operation_id)[-1]
    assert final.event_type == "RECOVERY_REQUIRED"
    assert final.payload["recovery_resolution"] == "superseded"
    assert final.payload["superseded_by_missing_source"] is True


def test_undo_derives_everything_from_committed_parent_operation_id(tmp_path: Path) -> None:
    source, session_factory, store, executor, provenance, authorization = _prepared(tmp_path)
    original = source.read_bytes()
    apply_receipt = executor.apply(
        source=source,
        artwork=EmbeddedArtwork(_PNG, "image/png"),
        backup_directory=tmp_path / "backups",
        provenance=provenance,
        authorization=authorization,
    )
    projection = ArtworkProjectionService(
        session_factory=session_factory,
        inspector=inspect_mp3,
    )
    projection.project(apply_receipt.operation_id)

    undo_operation_id = executor.undo(apply_receipt.operation_id)

    assert source.read_bytes() == original
    assert store.list_events(undo_operation_id)[0].parent_operation_id == apply_receipt.operation_id
    assert store.list_events(undo_operation_id)[-1].event_type == "FILESYSTEM_COMMITTED"
    projection.project(undo_operation_id)
    assert store.list_events(undo_operation_id)[-1].event_type == "COMMITTED"


def _prepared(tmp_path: Path):  # type: ignore[no-untyped-def]
    source = _source_mp3(tmp_path / "music" / "song.mp3").resolve()
    engine = create_database(tmp_path / "projection.sqlite3")
    session_factory = create_session_factory(engine)
    original = inspect_mp3(source)
    with session_factory.begin() as session:
        inventory = InventoryRepository(session).upsert_discovered_file(
            path=source,
            size_bytes=source.stat().st_size,
            modified_time_ns=source.stat().st_mtime_ns,
            status=original.status,
        )
        InventoryRepository(session).mark_inspected(path=source, **original.to_record())
        session.add(
            ReviewDecisionModel(
                id=_DECISION_ID,
                batch_id=_BATCH_ID,
                inventory_record_id=inventory.id,
                candidate_id=_CANDIDATE_ID,
                path=str(source),
                decision="approved",
                reason=None,
                provider="test",
                provider_recording_id="recording-1",
                provider_release_id="release-1",
                proposed_title="Preserved title",
                proposed_artist="Test Artist",
                proposed_album="Test Album",
                confidence_score=1.0,
                decided_at=datetime.now(UTC),
            )
        )
    provenance = ArtworkProvenance(
        provider_key="itunes",
        provider_name="Apple iTunes",
        candidate_id="artwork-1",
        context_id=_CANDIDATE_ID,
        expected_url="https://is1-ssl.mzstatic.com/image/a.jpg",
        final_url="https://is1-ssl.mzstatic.com/image/a.jpg",
        payload_sha256=hashlib.sha256(_PNG).hexdigest(),
    )
    authorization = ArtworkMutationAuthorization(_DECISION_ID, _CANDIDATE_ID, True)
    with session_factory.begin() as session:
        ArtworkExecutionSnapshotRepository(session).bind(
            source=source,
            provenance=provenance,
            authorization=authorization,
        )
    store = ArtworkTransactionEventStore(session_factory)
    return (
        source,
        session_factory,
        store,
        ArtworkMutationExecutor(event_store=store),
        provenance,
        authorization,
    )


def _source_mp3(path: Path) -> Path:
    path.parent.mkdir(parents=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Preserved title"]))
    tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="old", data=b"old-art"))
    tags.save(path, v2_version=3)
    path.write_bytes(path.read_bytes() + b"\xff\xfb\x90\x64" + b"audio" * 128)
    return path


def test_commits_after_select_one_exact_source_after_an_event(tmp_path: Path) -> None:
    """0.7.15: superseding commits are found by path in SQL, not in the newest 500 events."""

    source, session_factory, store, executor, provenance, authorization = _prepared(tmp_path)
    receipt = executor.apply(
        source=source,
        artwork=EmbeddedArtwork(_PNG, "image/png"),
        backup_directory=tmp_path / "backups",
        provenance=provenance,
        authorization=authorization,
    )
    ArtworkProjectionService(session_factory=session_factory, inspector=inspect_mp3).project(
        receipt.operation_id
    )
    committed = store.list_events(receipt.operation_id)[-1]
    assert committed.event_type == "COMMITTED"

    assert store.list_commits_after(str(source), after_sequence=0) == (committed,)
    assert store.list_commits_after(str(source), after_sequence=committed.sequence) == ()
    assert store.list_commits_after(str(source) + ".other", after_sequence=0) == ()


def test_incomplete_events_are_the_latest_nonterminal_event_of_each_operation(
    tmp_path: Path,
) -> None:
    source, session_factory, store, executor, provenance, authorization = _prepared(tmp_path)
    receipt = executor.apply(
        source=source,
        artwork=EmbeddedArtwork(_PNG, "image/png"),
        backup_directory=tmp_path / "backups",
        provenance=provenance,
        authorization=authorization,
    )

    assert [(event.operation_id, event.event_type) for event in store.list_incomplete()] == [
        (receipt.operation_id, "FILESYSTEM_COMMITTED")
    ]
    ArtworkProjectionService(session_factory=session_factory, inspector=inspect_mp3).project(
        receipt.operation_id
    )
    assert store.list_incomplete() == ()
