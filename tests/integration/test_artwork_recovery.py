"""Crash recovery classification tests for durable artwork transactions."""

import hashlib
import os
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

import pytest
from mutagen.id3 import APIC, ID3, TIT2

from beatneat.application import artwork_mutation as mutation_module
from beatneat.application import artwork_recovery as recovery_module
from beatneat.application.artwork_mutation import (
    ArtworkMutationAuthorization,
    ArtworkMutationExecutor,
    ArtworkProvenance,
)
from beatneat.application.artwork_recovery import recover_artwork_transactions
from beatneat.audio.id3_writer import EmbeddedArtwork, stage_artwork_copy
from beatneat.db.artwork_execution_repository import ArtworkExecutionSnapshotRepository
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import ReviewDecisionModel

_PNG = b"\x89PNG\r\n\x1a\n" + b"recovered-artwork"
_DECISION_ID = "11111111-1111-4111-8111-111111111111"
_BATCH_ID = "22222222-2222-4222-8222-222222222222"
_CANDIDATE_ID = "review-candidate-1"


@pytest.fixture(autouse=True)
def _portable_verified_delete(monkeypatch: pytest.MonkeyPatch) -> None:
    """Use native recovery where supported. Only simulate removal on other platforms."""
    from beatneat.application.filesystem_safety import removes_verified_files

    if removes_verified_files():
        return

    def remove_after_descriptor_verification(path: Path, verifier: Callable[[int], bool]) -> bool:
        descriptor = os.open(path, os.O_RDONLY)
        try:
            if not verifier(descriptor):
                return False
            path.unlink()
            return True
        finally:
            os.close(descriptor)

    monkeypatch.setattr(
        recovery_module,
        "remove_verified_file_by_handle",
        remove_after_descriptor_verification,
    )


def test_recovery_classifies_bare_intent_before_any_artifacts_as_not_promoted(
    tmp_path: Path,
) -> None:
    source = _source_mp3(tmp_path / "music" / "song.mp3").resolve()
    before = mutation_module._identity(source)
    operation_id = "c" * 32
    backup = tmp_path / "backups" / operation_id / source.name
    staged = source.parent / f".{source.name}.{operation_id}.stage"
    store = _store(tmp_path, source.resolve())
    store.append(
        operation_id=operation_id,
        transaction_kind="artwork_apply",
        event_type="INTENT_RECORDED",
        payload=_payload(source, backup, staged, before, None),
        occurred_at=datetime.now(UTC),
    )

    result = recover_artwork_transactions(store)

    assert result.recovered_not_promoted == 1
    assert result.recovery_required == 0
    assert store.list_events(operation_id)[-1].event_type == "RECOVERED_NOT_PROMOTED"


def test_recovery_classifies_crash_after_promotion_idempotently(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = _source_mp3(tmp_path / "music" / "song.mp3")
    store = _store(tmp_path, source.resolve())
    executor = ArtworkMutationExecutor(event_store=store)
    real_fsync = mutation_module._fsync_file

    def crash_after_promotion(path: Path) -> None:
        if path == source.resolve():
            raise SystemExit("simulated process crash")
        real_fsync(path)

    monkeypatch.setattr(mutation_module, "_fsync_file", crash_after_promotion)
    with pytest.raises(SystemExit, match="simulated process crash"):
        executor.apply(
            source=source,
            artwork=EmbeddedArtwork(_PNG, "image/png"),
            backup_directory=tmp_path / "backups",
            provenance=_provenance(),
            authorization=ArtworkMutationAuthorization(_DECISION_ID, _CANDIDATE_ID, True),
        )
    monkeypatch.setattr(mutation_module, "_fsync_file", real_fsync)
    assert store.list_incomplete()[0].event_type == "PROMOTION_INTENT"

    result = recover_artwork_transactions(store)

    assert result.recovered_committed == 1
    assert result.recovery_required == 0
    assert store.list_incomplete()[0].event_type == "FILESYSTEM_COMMITTED"
    operation_id = store.list_recent(limit=1)[0].operation_id
    assert store.list_events(operation_id)[-1].event_type == "FILESYSTEM_COMMITTED"
    assert recover_artwork_transactions(store).examined == 0


def test_recovery_cleans_prepared_stage_when_source_was_not_promoted(tmp_path: Path) -> None:
    source = _source_mp3(tmp_path / "music" / "song.mp3").resolve()
    before = mutation_module._identity(source)
    operation_id = "a" * 32
    backup = tmp_path / "backups" / operation_id / source.name
    backup.parent.mkdir(parents=True)
    backup.write_bytes(source.read_bytes())
    staged = source.parent / f".{source.name}.{operation_id}.stage"
    stage_artwork_copy(source, staged, EmbeddedArtwork(_PNG, "image/png"))
    after = mutation_module._identity(staged)
    store = _store(tmp_path, source.resolve())
    store.append(
        operation_id=operation_id,
        transaction_kind="artwork_apply",
        event_type="INTENT_RECORDED",
        payload=_payload(source, backup, staged, before, None),
        occurred_at=datetime.now(UTC),
    )
    store.append(
        operation_id=operation_id,
        transaction_kind="artwork_apply",
        event_type="PREPARED",
        payload=_payload(source, backup, staged, before, after),
        occurred_at=datetime.now(UTC),
    )

    result = recover_artwork_transactions(store)

    assert result.recovered_not_promoted == 1
    assert not staged.exists()
    assert store.list_events(operation_id)[-2].event_type == "RECOVERY_CLEANUP_INTENT"
    assert store.list_events(operation_id)[-1].event_type == "RECOVERED_NOT_PROMOTED"


def test_stage_cleanup_never_deletes_a_concurrent_path_replacement(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    staged = _source_mp3(tmp_path / "music" / "stage.mp3")
    expected = mutation_module._identity(staged)
    concurrent = b"unrelated concurrent replacement"
    real_identity = recovery_module._identity

    def replace_after_verification(path: Path):  # type: ignore[no-untyped-def]
        identity = real_identity(path)
        if path == staged:
            staged.unlink()
            staged.write_bytes(concurrent)
        return identity

    monkeypatch.setattr(recovery_module, "_identity", replace_after_verification)

    assert not recovery_module._remove_verified_stage(staged, expected)
    assert staged.read_bytes() == concurrent


def test_recovery_never_overwrites_ambiguous_source(tmp_path: Path) -> None:
    source = _source_mp3(tmp_path / "music" / "song.mp3").resolve()
    before = mutation_module._identity(source)
    operation_id = "b" * 32
    backup = tmp_path / "backups" / operation_id / source.name
    backup.parent.mkdir(parents=True)
    backup.write_bytes(source.read_bytes())
    staged = source.parent / f".{source.name}.{operation_id}.stage"
    stage_artwork_copy(source, staged, EmbeddedArtwork(_PNG, "image/png"))
    after = mutation_module._identity(staged)
    store = _store(tmp_path, source.resolve())
    store.append(
        operation_id=operation_id,
        transaction_kind="artwork_apply",
        event_type="INTENT_RECORDED",
        payload=_payload(source, backup, staged, before, None),
        occurred_at=datetime.now(UTC),
    )
    store.append(
        operation_id=operation_id,
        transaction_kind="artwork_apply",
        event_type="PREPARED",
        payload=_payload(source, backup, staged, before, after),
        occurred_at=datetime.now(UTC),
    )
    source.write_bytes(source.read_bytes() + b"unrelated concurrent edit")
    ambiguous = source.read_bytes()

    result = recover_artwork_transactions(store)

    assert result.recovery_required == 1
    assert source.read_bytes() == ambiguous
    assert staged.exists()
    assert store.list_events(operation_id)[-1].event_type == "RECOVERY_REQUIRED"


def test_recovery_resumes_existing_cleanup_intent_without_duplicate_effect(
    tmp_path: Path,
) -> None:
    source = _source_mp3(tmp_path / "music" / "song.mp3").resolve()
    before = mutation_module._identity(source)
    operation_id = "f" * 32
    backup = tmp_path / "backups" / operation_id / source.name
    backup.parent.mkdir(parents=True)
    backup.write_bytes(source.read_bytes())
    staged = source.parent / f".{source.name}.{operation_id}.stage"
    stage_artwork_copy(source, staged, EmbeddedArtwork(_PNG, "image/png"))
    after = mutation_module._identity(staged)
    store = _store(tmp_path, source)
    payload = _payload(source, backup, staged, before, after)
    for event_type in ("INTENT_RECORDED", "PREPARED", "RECOVERY_CLEANUP_INTENT"):
        store.append(
            operation_id=operation_id,
            transaction_kind="artwork_apply",
            event_type=event_type,
            payload=payload,
            occurred_at=datetime.now(UTC),
        )

    result = recover_artwork_transactions(store)

    assert result.recovered_not_promoted == 1
    assert not staged.exists()
    assert [event.event_type for event in store.list_events(operation_id)] == [
        "INTENT_RECORDED",
        "PREPARED",
        "RECOVERY_CLEANUP_INTENT",
        "RECOVERED_NOT_PROMOTED",
    ]


def _store(tmp_path: Path, source: Path) -> ArtworkTransactionEventStore:
    engine = create_database(tmp_path / "events.sqlite3")
    session_factory = create_session_factory(engine)
    with session_factory.begin() as session:
        session.add(
            ReviewDecisionModel(
                id=_DECISION_ID,
                batch_id=_BATCH_ID,
                inventory_record_id=1,
                candidate_id=_CANDIDATE_ID,
                path=str(source),
                decision="approved",
                reason=None,
                provider="test",
                provider_recording_id="recording-1",
                provider_release_id="release-1",
                proposed_title="Title",
                proposed_artist="Artist",
                proposed_album="Album",
                confidence_score=1.0,
                decided_at=datetime.now(UTC),
            )
        )
    with session_factory.begin() as session:
        ArtworkExecutionSnapshotRepository(session).bind(
            source=source,
            provenance=_provenance(),
            authorization=ArtworkMutationAuthorization(_DECISION_ID, _CANDIDATE_ID, True),
        )
    return ArtworkTransactionEventStore(session_factory)


def _payload(
    source: Path,
    backup: Path,
    staged: Path,
    before: object,
    after: object | None,
) -> dict[str, object]:
    return {
        "schema_version": 2,
        "source_path": str(source),
        "backup_path": str(backup),
        "staged_path": str(staged),
        "before": asdict(before),
        "after": None if after is None else asdict(after),
        "artwork_provenance": _provenance().document(),
        "review_decision_id": _DECISION_ID,
        "review_candidate_id": _CANDIDATE_ID,
        "apply_authorized": True,
    }


def _provenance() -> ArtworkProvenance:
    return ArtworkProvenance(
        provider_key="itunes",
        provider_name="Apple iTunes",
        candidate_id="artwork-1",
        context_id=_CANDIDATE_ID,
        expected_url="https://is1-ssl.mzstatic.com/image/a.jpg",
        final_url="https://is1-ssl.mzstatic.com/image/a.jpg",
        payload_sha256=hashlib.sha256(_PNG).hexdigest(),
    )


def _source_mp3(path: Path) -> Path:
    path.parent.mkdir(parents=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Preserved title"]))
    tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="old", data=b"old-art"))
    tags.save(path, v2_version=3)
    path.write_bytes(path.read_bytes() + b"\xff\xfb\x90\x64" + b"audio" * 128)
    return path
