"""0.7.51: an Apply interrupted at its intent no longer stays recovery-required forever.

Example: the API server was stopped while Full Auto applied a FLAC. The
operation's journal held INTENT_RECORDED, then startup recovery's RECOVERY_INTENT and
RECOVERY_REQUIRED: the source still held exactly the recorded bytes, the verified backup was
intact, the target did not exist, but a half-written ``.<target>.<manifest>.stage.flac`` was left,
and recovery cannot verify a staged copy before PREPARED. Every later Apply of the decision was
refused, History's reconcile answered review_required, and after the operator moved the staged copy
aside a committed cover write changed the file, so nothing could close the record even once a
renewed approval had written the file. Synthetic fixtures only.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath
from typing import Any
from uuid import NAMESPACE_URL, uuid5

import pytest
from mutagen.id3 import ID3, TIT2, TPE1
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application import file_recovery as recovery_module
from beatneat.application import metadata_mutation as mutation_module
from beatneat.application.artwork_mutation import (
    ArtworkMutationAuthorization,
    ArtworkMutationExecutor,
    ArtworkProvenance,
)
from beatneat.application.file_recovery import (
    intent_stage_not_promoted,
    recheck_intent_stage_apply,
    recover_file_transactions,
)
from beatneat.application.interrupted_stage import (
    INTERRUPTED_STAGE_FOLDER,
    RECEIPT_NAME,
    set_aside_interrupted_stage,
)
from beatneat.application.metadata_mutation import (
    MetadataMutationExecutor,
    MetadataMutationReceipt,
)
from beatneat.application.mutation_plan import (
    ManagedID3Values,
    MutationAuthorization,
    MutationManifest,
    build_mutation_manifest,
)
from beatneat.application.recovery_attention import RecoveryAttentionService
from beatneat.application.scan_service import ScanService
from beatneat.application.stale_inventory import recovery_holds
from beatneat.application.superseded_apply import (
    find_superseding_write,
    supersede_never_promoted_apply,
)
from beatneat.audio.id3_reader import inspect_mp3
from beatneat.audio.id3_writer import EmbeddedArtwork
from beatneat.db.artwork_execution_repository import ArtworkExecutionSnapshotRepository
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.models import ReviewDecisionModel
from beatneat.db.review_execution_repository import ReviewExecutionSnapshotRepository
from beatneat.domain.scope import OperationScope, ScanRoot

_PNG = b"\x89PNG\r\n\x1a\n" + b"later-cover"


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
        recovery_module, "remove_verified_file_by_handle", remove_after_descriptor_verification
    )


# --- the incident: a partial staged copy at intent stage ------------------------------------


def test_startup_sets_the_partial_stage_aside_and_records_not_promoted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _interrupted(tmp_path, monkeypatch, stage="prefix")
    partial = case.manifest.staging_path.read_bytes()

    summary = recover_file_transactions(case.store)

    assert (summary.recovered_not_promoted, summary.interrupted_stages_set_aside) == (1, 1)
    assert _events(case.store, case.operation_id) == [
        "INTENT_RECORDED",
        "RECOVERY_INTENT",
        "RECOVERED_NOT_PROMOTED",
    ]
    record = case.store.load_transaction(case.operation_id)[-1].payload["interrupted_stage"]
    assert isinstance(record, dict)
    folder = case.backup_root / INTERRUPTED_STAGE_FOLDER / case.operation_id
    recovery_copy = folder / case.manifest.staging_path.name.lstrip(".")
    assert record["staged"] == str(case.manifest.staging_path)
    assert record["recovery_path"] == str(recovery_copy)
    assert record["reason"] == "not_larger_than_source"
    assert record["sha256_hex"] == hashlib.sha256(partial).hexdigest()
    assert not case.manifest.staging_path.exists()
    assert recovery_copy.read_bytes() == partial
    receipt = json.loads((folder / RECEIPT_NAME).read_text(encoding="utf-8"))
    assert receipt["operation_id"] == case.operation_id
    assert receipt["manifest_id"] == case.manifest.manifest_id
    assert receipt["disposal"] == record
    # Nothing else moved: source, backup and the free target.
    assert case.source.read_bytes() == case.original
    assert case.manifest.backup_path.read_bytes() == case.original
    assert not case.manifest.target_path.exists()
    # The decision can be applied again, reusing the verified backup.
    receipt_again = _apply(case.store, case.manifest, moved=True)
    assert receipt_again.operation_id != case.operation_id
    assert str(ID3(case.manifest.target_path)["TIT2"]) == "Recovered Title"


def test_a_recovery_required_record_is_rechecked_at_startup_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The production state left by v0.7.50: INTENT_RECORDED, RECOVERY_INTENT, RECOVERY_REQUIRED."""

    case = _interrupted(tmp_path, monkeypatch, stage="prefix", close=True)
    before = _events(case.store, case.operation_id)
    assert intent_stage_not_promoted(case.store.load_transaction(case.operation_id)) is not None

    summary = recover_file_transactions(case.store)

    assert (summary.rechecked_not_promoted, summary.interrupted_stages_set_aside) == (1, 1)
    assert _events(case.store, case.operation_id) == [
        *before,
        "RECOVERY_INTENT",
        "RECOVERED_NOT_PROMOTED",
    ]
    assert "recovery_resolution" not in case.store.load_transaction(case.operation_id)[-1].payload
    again = recover_file_transactions(case.store)
    assert (again.examined, again.rechecked_not_promoted, again.superseded) == (0, 0, 0)
    assert len(_events(case.store, case.operation_id)) == len(before) + 2


def test_history_offers_and_reconciles_the_interrupted_apply(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _interrupted(tmp_path, monkeypatch, stage="prefix", close=True)
    service = _attention(case.store)

    item = next(
        entry for entry in service.inspect().items if entry.operation_id == case.operation_id
    )

    assert item.stage == "Interrupted before promotion"
    assert item.severity == "failure"
    assert item.resolution_options == ("reconcile_inventory", "open_in_review")
    assert item.interrupted_stage_path == str(case.manifest.staging_path)
    assert item.superseded_by_operation_id is None
    result = service.reconcile_inventory(
        [case.operation_id],
        project_file=lambda _operation: pytest.fail("nothing to project"),
        project_artwork=lambda _operation: None,
    )
    assert (result.reconciled, result.resolutions) == (1, {"not_promoted": 1})
    reconciled = result.items[0]
    assert reconciled.resolution == "not_promoted"
    assert reconciled.interrupted_stage_recovery_path is not None
    assert Path(reconciled.interrupted_stage_recovery_path).is_file()
    assert "not promoted" in reconciled.detail
    assert _events(case.store, case.operation_id)[-1] == "RECOVERED_NOT_PROMOTED"
    assert not any(entry.operation_id == case.operation_id for entry in service.inspect().items)


def test_applying_the_decision_again_closes_the_record_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every later Apply of the decision was refused ("still requires transaction recovery")."""

    case = _interrupted(tmp_path, monkeypatch, stage="prefix", close=True)

    receipt = _apply(case.store, case.manifest, moved=True)

    assert _events(case.store, case.operation_id)[-1] == "RECOVERED_NOT_PROMOTED"
    payload = case.store.load_transaction(case.operation_id)[-1].payload
    assert isinstance(payload.get("interrupted_stage"), dict)
    assert receipt.target_path == case.manifest.target_path
    assert not case.source.exists()


@pytest.mark.parametrize(
    ("stage", "state", "outcome", "reason"),
    [
        ("prefix", "intact", "RECOVERED_NOT_PROMOTED", "not_larger_than_source"),
        ("garbage_larger", "intact", "RECOVERED_NOT_PROMOTED", "not_a_verified_result"),
        ("complete_larger", "intact", "RECOVERY_REQUIRED", None),
        ("prefix", "backup_absent", "RECOVERED_NOT_PROMOTED", "not_larger_than_source"),
        ("prefix", "source_changed", "RECOVERY_REQUIRED", None),
        ("prefix", "backup_changed", "RECOVERY_REQUIRED", None),
        ("prefix", "target_exists", "RECOVERY_REQUIRED", None),
        ("directory", "intact", "RECOVERY_REQUIRED", None),
        ("none", "intact", "RECOVERED_NOT_PROMOTED", None),
    ],
)
def test_the_intent_stage_recovery_matrix(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stage: str,
    state: str,
    outcome: str,
    reason: str | None,
) -> None:
    case = _interrupted(tmp_path, monkeypatch, stage=stage)
    staged = case.manifest.staging_path
    stage_bytes = staged.read_bytes() if staged.is_file() else None
    if state == "backup_absent":
        case.manifest.backup_path.unlink()
    elif state == "source_changed":
        _retitle(case.source, "Somebody Else's Edit")
    elif state == "backup_changed":
        _retitle(case.manifest.backup_path, "Changed Backup")
    elif state == "target_exists":
        case.manifest.target_path.write_bytes(b"another file")

    recover_file_transactions(case.store)

    latest = case.store.load_transaction(case.operation_id)[-1]
    assert latest.event_type == outcome
    record = latest.payload.get("interrupted_stage")
    if reason is None:
        assert record is None
        if stage_bytes is not None:
            assert staged.read_bytes() == stage_bytes
        if stage == "directory":
            assert staged.is_dir()
        assert not (case.backup_root / INTERRUPTED_STAGE_FOLDER).exists()
    else:
        assert isinstance(record, dict)
        assert record["reason"] == reason
        assert not os.path.lexists(staged)
        assert Path(str(record["recovery_path"])).read_bytes() == stage_bytes
    if state != "source_changed":
        assert case.source.read_bytes() == case.original


def test_a_stage_that_cannot_be_removed_stays_and_a_later_recovery_reuses_its_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _interrupted(tmp_path, monkeypatch, stage="prefix", close=True)
    partial = case.manifest.staging_path.read_bytes()
    monkeypatch.setattr(recovery_module, "remove_verified_file_by_handle", lambda *_args: False)

    first = recheck_intent_stage_apply(case.store, case.operation_id)

    assert first is not None and first.outcome == "RECOVERY_REQUIRED"
    assert first.interrupted_stage is None
    assert case.manifest.staging_path.read_bytes() == partial
    assert _events(case.store, case.operation_id)[-2:] == ["RECOVERY_INTENT", "RECOVERY_REQUIRED"]
    monkeypatch.undo()
    _portable_verified_delete_now(monkeypatch)

    summary = recover_file_transactions(case.store)

    assert summary.rechecked_not_promoted == 1
    assert not case.manifest.staging_path.exists()
    copies = list((case.backup_root / INTERRUPTED_STAGE_FOLDER / case.operation_id).iterdir())
    assert sorted(path.name for path in copies) == sorted(
        [RECEIPT_NAME, case.manifest.staging_path.name.lstrip(".")]
    )


def test_a_recovery_stopped_after_the_move_records_the_receipt_next_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _interrupted(tmp_path, monkeypatch, stage="prefix")
    # A recovery that moved the copy, then stopped before the journal recorded it.
    case.store.append(
        operation_id=case.operation_id,
        transaction_kind="file_apply",
        event_type="RECOVERY_INTENT",
        payload=case.store.load_transaction(case.operation_id)[-1].payload,
    )
    moved = set_aside_interrupted_stage(
        staged=case.manifest.staging_path,
        backup_root=case.backup_root,
        operation_id=case.operation_id,
        manifest_id=case.manifest.manifest_id,
        source=case.source,
        reason="not_larger_than_source",
        remove=recovery_module.remove_verified_file_by_handle,
    )
    assert moved is not None

    recover_file_transactions(case.store)

    latest = case.store.load_transaction(case.operation_id)[-1]
    assert latest.event_type == "RECOVERED_NOT_PROMOTED"
    assert latest.payload["interrupted_stage"] == moved.document()


# --- superseded by a later committed write ---------------------------------------------------


def test_the_production_sequence_closes_as_superseded_after_the_later_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _interrupted(tmp_path, monkeypatch, stage="prefix", close=True)
    events_before = _events(case.store, case.operation_id)
    # The operator moved the staged copy aside; a cover write changed the file; it still could
    # not be closed (neither rule holds while nothing later wrote the file).
    case.manifest.staging_path.unlink()
    cover = _commit_cover(case.store._session_factory, case.source, case.backup_root)
    assert recover_file_transactions(case.store).superseded == 0
    assert _events(case.store, case.operation_id) == events_before
    # A renewed approval wrote the file (to the same target).
    renewed = _manifest(case.tmp_path, case.source, label="renewed", target=case.target_name)
    later = _apply(case.store, renewed, moved=True)
    _complete_projection(case.store, later.operation_id)

    summary = recover_file_transactions(case.store)

    assert summary.superseded == 1
    assert _events(case.store, case.operation_id) == [
        *events_before,
        "RECOVERY_INTENT",
        "RECOVERY_REQUIRED",
    ]
    payload = case.store.load_transaction(case.operation_id)[-1].payload
    assert payload["recovery_resolution"] == "superseded"
    assert payload["superseded_by_file_operation_id"] == later.operation_id
    assert payload["superseded_by_chain"] == [cover]
    assert not any(
        item.operation_id == case.operation_id for item in _attention(case.store).inspect().items
    )
    # The interrupted Apply's backup is left as it is.
    assert case.manifest.backup_path.read_bytes() == case.original
    assert recover_file_transactions(case.store).superseded == 0


def test_history_closes_an_apply_a_later_write_superseded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _interrupted(tmp_path, monkeypatch, stage="none", close=True)
    # The source changes before the record is looked at again: not provably not promoted.
    renewed = _manifest(case.tmp_path, case.source, label="renewed", target=case.target_name)
    later = _apply(case.store, renewed, moved=True)
    _complete_projection(case.store, later.operation_id)
    service = _attention(case.store)

    item = next(
        entry for entry in service.inspect().items if entry.operation_id == case.operation_id
    )

    assert item.stage == "Superseded by a later write"
    assert item.superseded_by_operation_id == later.operation_id
    assert "reconcile_inventory" in item.resolution_options
    # Nothing is left to finish on the file: no rescan of it is held back.
    assert recovery_holds(case.store._session_factory) == frozenset()
    result = service.reconcile_inventory(
        [case.operation_id],
        project_file=lambda _operation: pytest.fail("nothing to project"),
        project_artwork=lambda _operation: None,
    )
    assert result.items[0].resolution == "superseded"
    assert result.items[0].superseded_by_operation_id == later.operation_id
    assert result.resolutions == {"superseded": 1}
    payload = case.store.load_transaction(case.operation_id)[-1].payload
    assert payload["superseded_by_chain"] == []


@pytest.mark.parametrize(
    "obstacle",
    ["stage_present", "unjournaled_change", "later_write_undone", "another_copy_written"],
)
def test_a_superseded_resolution_needs_every_proof(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, obstacle: str
) -> None:
    case = _interrupted(tmp_path, monkeypatch, stage="prefix", close=True)
    if obstacle != "stage_present":
        case.manifest.staging_path.unlink()
    source = case.source
    if obstacle == "unjournaled_change":
        _retitle(source, "Edited Outside BeatNeat")
    if obstacle == "another_copy_written":
        copy = case.tmp_path / "library" / "copy" / "song.mp3"
        copy.parent.mkdir()
        shutil.copy2(source, copy)
        _retitle(source, "Edited Outside BeatNeat")
        source = copy.resolve()
    renewed = _manifest(case.tmp_path, source, label=f"renewed-{obstacle}")
    later = _apply(case.store, renewed, moved=False)
    _complete_projection(case.store, later.operation_id)
    if obstacle == "later_write_undone":
        MetadataMutationExecutor(event_store=case.store).undo(later)
    events = case.store.load_transaction(case.operation_id)

    assert find_superseding_write(case.store, events) is None
    assert supersede_never_promoted_apply(case.store, case.operation_id) is None
    recover_file_transactions(case.store)
    if obstacle == "later_write_undone":
        # Undo gave the file its original bytes back: the interrupted Apply is now provably
        # not promoted instead (its staged copy is gone, its backup exact, its target free).
        assert _events(case.store, case.operation_id)[-1] == "RECOVERED_NOT_PROMOTED"
    else:
        assert case.store.load_transaction(case.operation_id) == events


def test_an_apply_that_prepared_is_never_superseded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _source_mp3(tmp_path / "library" / "song.mp3")
    store = _store(tmp_path)
    manifest = _manifest(tmp_path, source, label="prepared")
    real_append = store.append

    def crash_at_promotion_intent(**kwargs: Any) -> object:
        if kwargs["event_type"] == "PROMOTION_INTENT":
            raise SystemExit("simulated crash before promotion")
        return real_append(**kwargs)

    monkeypatch.setattr(store, "append", crash_at_promotion_intent)
    with pytest.raises(SystemExit):
        _apply(store, manifest, moved=False)
    monkeypatch.setattr(store, "append", real_append)
    operation_id = store.list_recent(limit=1)[0].operation_id
    _close_as_recovery_required(store, operation_id)
    manifest.staging_path.unlink()
    renewed = _manifest(tmp_path, source, label="renewed")
    later = _apply(store, renewed, moved=False)
    _complete_projection(store, later.operation_id)

    assert find_superseding_write(store, store.load_transaction(operation_id)) is None
    assert intent_stage_not_promoted(store.load_transaction(operation_id)) is None


# --- helpers ---------------------------------------------------------------------------------


class _Case:
    def __init__(
        self,
        *,
        tmp_path: Path,
        source: Path,
        store: FileTransactionEventStore,
        manifest: MutationManifest,
        operation_id: str,
        original: bytes,
        target_name: str,
    ) -> None:
        self.tmp_path = tmp_path
        self.source = source
        self.store = store
        self.manifest = manifest
        self.operation_id = operation_id
        self.original = original
        self.target_name = target_name
        self.backup_root = manifest.backup_path.parent.parent


def _interrupted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, stage: str, close: bool = False
) -> _Case:
    """Stop an Apply (a rename) while it writes its staged copy, as a killed process would."""

    source = _source_mp3(tmp_path / "library" / "Matches, The - Audio Blood.mp3")
    original = source.read_bytes()
    store = _store(tmp_path)
    target_name = "The Matches - Audio Blood.mp3"
    title = "Recovered Title" if stage != "complete_larger" else "Recovered" + " Title" * 500
    manifest = _manifest(tmp_path, source, label="interrupted", target=target_name, title=title)
    real_stage = mutation_module.stage_id3_copy

    def killed_while_staging(backup: Path, staged: Path, values: Any, **kwargs: Any) -> Path:
        data = Path(backup).read_bytes()
        if stage == "prefix":
            Path(staged).write_bytes(data[: len(data) // 2])
        elif stage == "garbage_larger":
            Path(staged).write_bytes(data + b"\x00partial tag rewrite" * 64)
        elif stage == "complete_larger":
            real_stage(backup, staged, values, **kwargs)
            assert Path(staged).stat().st_size > len(data)
        elif stage == "directory":
            Path(staged).mkdir()
        raise SystemExit("simulated stop while staging")

    monkeypatch.setattr(mutation_module, "stage_id3_copy", killed_while_staging)
    with pytest.raises(SystemExit):
        _apply(store, manifest, moved=True)
    monkeypatch.setattr(mutation_module, "stage_id3_copy", real_stage)
    operation_id = store.list_recent(limit=1)[0].operation_id
    assert _events(store, operation_id) == ["INTENT_RECORDED"]
    assert manifest.backup_path.read_bytes() == original
    if close:
        _close_as_recovery_required(store, operation_id)
    return _Case(
        tmp_path=tmp_path,
        source=source,
        store=store,
        manifest=manifest,
        operation_id=operation_id,
        original=original,
        target_name=target_name,
    )


def _portable_verified_delete_now(monkeypatch: pytest.MonkeyPatch) -> None:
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
        recovery_module, "remove_verified_file_by_handle", remove_after_descriptor_verification
    )


def _commit_cover(session_factory: sessionmaker[Session], source: Path, backup_root: Path) -> str:
    """A committed cover write of the file."""

    ScanService(session_factory, inspector=inspect_mp3, batch_size=1, progress_every=1).scan(
        OperationScope(roots=(ScanRoot(source.parent, recursive=False),))
    )
    store = ArtworkTransactionEventStore(session_factory)
    context_id = "cover-candidate"
    provenance = ArtworkProvenance(
        provider_key="itunes",
        provider_name="Apple iTunes",
        candidate_id="artwork-1",
        context_id=context_id,
        expected_url="https://is1-ssl.mzstatic.com/image/a.jpg",
        final_url="https://is1-ssl.mzstatic.com/image/a.jpg",
        payload_sha256=hashlib.sha256(_PNG).hexdigest(),
    )
    decision_id = str(uuid5(NAMESPACE_URL, f"cover:{source}"))
    with session_factory.begin() as session:
        session.add(
            ReviewDecisionModel(
                id=decision_id,
                batch_id=str(uuid5(NAMESPACE_URL, f"cover-batch:{source}")),
                inventory_record_id=1,
                candidate_id=context_id,
                path=str(source),
                decision="approved",
                reason=None,
                provider="test",
                provider_recording_id=None,
                provider_release_id=None,
                proposed_title="Audio Blood",
                proposed_artist="The Matches",
                proposed_album=None,
                confidence_score=1.0,
                decided_at=datetime.now(UTC),
            )
        )
    authorization = ArtworkMutationAuthorization(decision_id, context_id, True)
    with session_factory.begin() as session:
        ArtworkExecutionSnapshotRepository(session).bind(
            source=source, provenance=provenance, authorization=authorization
        )
    receipt = ArtworkMutationExecutor(event_store=store).apply(
        source=source,
        artwork=EmbeddedArtwork(_PNG, "image/png"),
        backup_directory=backup_root,
        provenance=provenance,
        authorization=authorization,
    )
    latest = store.list_events(receipt.operation_id)[-1]
    for event_type in ("PROJECTION_INTENT", "PROJECTION_UPDATED", "COMMITTED"):
        latest = store.append(
            operation_id=receipt.operation_id,
            transaction_kind="artwork_apply",
            event_type=event_type,  # type: ignore[arg-type]
            payload=latest.payload,
        )
    return receipt.operation_id


def _close_as_recovery_required(store: FileTransactionEventStore, operation_id: str) -> None:
    latest = store.load_transaction(operation_id)[-1]
    for event_type in ("RECOVERY_INTENT", "RECOVERY_REQUIRED"):
        store.append(
            operation_id=operation_id,
            transaction_kind="file_apply",
            event_type=event_type,  # type: ignore[arg-type]
            payload=latest.payload,
        )


def _complete_projection(store: FileTransactionEventStore, operation_id: str) -> None:
    latest = store.load_transaction(operation_id)[-1]
    for event_type in ("PROJECTION_INTENT", "PROJECTION_UPDATED", "COMMITTED"):
        latest = store.append(
            operation_id=operation_id,
            parent_operation_id=latest.parent_operation_id,
            transaction_kind=latest.transaction_kind,
            event_type=event_type,  # type: ignore[arg-type]
            payload=latest.payload,
        )


def _attention(store: FileTransactionEventStore) -> RecoveryAttentionService:
    session_factory = store._session_factory
    return RecoveryAttentionService(
        file_store=store,
        artwork_store=ArtworkTransactionEventStore(session_factory),
        bulk_store=BulkFileTransactionEventStore(session_factory),
    )


def _events(store: FileTransactionEventStore, operation_id: str) -> list[str]:
    return [event.event_type for event in store.load_transaction(operation_id)]


def _apply(
    store: FileTransactionEventStore, manifest: MutationManifest, *, moved: bool
) -> MetadataMutationReceipt:
    authorization = MutationAuthorization(manifest.manifest_id, True, moved, "candidate-1")
    with store._session_factory.begin() as session:
        if (
            session.scalar(
                select(ReviewDecisionModel).where(ReviewDecisionModel.id == manifest.decision_id)
            )
            is None
        ):
            session.add(
                ReviewDecisionModel(
                    id=manifest.decision_id,
                    batch_id=str(uuid5(NAMESPACE_URL, f"batch:{manifest.decision_id}")),
                    inventory_record_id=1,
                    candidate_id="candidate-1",
                    path=str(manifest.source.path),
                    decision="approved",
                    reason=None,
                    provider="synthetic",
                    provider_recording_id=None,
                    provider_release_id=None,
                    proposed_title=manifest.managed_values.title,
                    proposed_artist=manifest.managed_values.artist,
                    proposed_album=manifest.managed_values.album,
                    confidence_score=0.99,
                    decided_at=datetime(2026, 10, 4, tzinfo=UTC),
                )
            )
            session.flush()
        ReviewExecutionSnapshotRepository(session).bind(manifest, authorization)
    return MetadataMutationExecutor(event_store=store).apply(
        manifest=manifest, authorization=authorization
    )


def _store(tmp_path: Path) -> FileTransactionEventStore:
    tmp_path.mkdir(parents=True, exist_ok=True)
    return FileTransactionEventStore(
        create_session_factory(create_database(tmp_path / "transactions.sqlite3"))
    )


def _manifest(
    tmp_path: Path,
    source: Path,
    *,
    label: str,
    target: str | None = None,
    title: str = "Recovered Title",
) -> MutationManifest:
    relative = source.relative_to((tmp_path / "library").resolve())
    target_relative = (
        PureWindowsPath(*relative.parts)
        if target is None
        else PureWindowsPath(*relative.parent.parts, target)
    )
    return build_mutation_manifest(
        decision_id=str(uuid5(NAMESPACE_URL, f"mp3-cleaner-v0751:{label}:{source}")),
        source=mutation_module.capture_source_identity(source),
        managed_values=ManagedID3Values(
            title=title,
            artist="Recovered Artist",
            album_artist=None,
            album=None,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            date=None,
            genre=None,
        ),
        library_root=(tmp_path / "library").resolve(),
        target_relative_path=target_relative,
        backup_root=(tmp_path / "backups").resolve(),
    )


def _source_mp3(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\xff\xfb\x90\x64" + b"audio-payload" * 64)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Audio Blood"]))
    tags.add(TPE1(encoding=3, text=["Matches, The"]))
    tags.save(path)
    return path.resolve()


def _retitle(path: Path, title: str) -> None:
    tags = ID3(path)
    tags.add(TIT2(encoding=3, text=[title]))
    tags.save(path)
