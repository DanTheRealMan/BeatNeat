"""0.7.38: an Apply whose exact bytes prove the write is committed, not left recovery-required.

Example (Full Auto, v0.7.37): the in-place rewrite of
"The Dixie Dregs - Take It Off the Top.mp3" on a NAS share was promoted, reopening the new file for
the durability flush failed with a sharing violation (Plex was reading it), and the rollback that
followed could not rename its ".<name>.rollback" copy over the file either. The transaction ended
INTENT_RECORDED -> PREPARED -> PROMOTION_INTENT -> RECOVERY_INTENT -> RECOVERY_REQUIRED although the
file held exactly the approved bytes and the backup exactly the original; startup recovery never
looks at a RECOVERY_REQUIRED head, History offered only Review, and the hidden rollback copy stayed
beside the file. Synthetic fixtures only.
"""

from __future__ import annotations

import hashlib
import os
import shutil
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath
from typing import Any
from uuid import NAMESPACE_URL, uuid5

import pytest
from mutagen.id3 import ID3, TIT2, TPE1
from tests.retry_clock import clock_with_sleep

from beatneat.application import file_recovery as recovery_module
from beatneat.application import metadata_mutation as mutation_module
from beatneat.application.file_recovery import (
    file_apply_write_is_complete,
    recover_file_transactions,
    roll_forward_file_apply,
)
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    MetadataMutationExecutor,
    MetadataMutationReceipt,
)
from beatneat.application.mutation_plan import (
    ManagedID3Values,
    MutationAuthorization,
    MutationManifest,
    SourceIdentity,
    build_mutation_manifest,
)
from beatneat.application.recovery_attention import RecoveryAttentionService
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.models import ReviewDecisionModel
from beatneat.db.review_execution_repository import ReviewExecutionSnapshotRepository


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


@pytest.fixture(autouse=True)
def _no_retry_sleep(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    delays: list[float] = []
    monkeypatch.setattr(mutation_module, "time", clock_with_sleep(delays.append))
    return delays


# --- the apply path -------------------------------------------------------------------------


def test_a_brief_access_denial_of_the_flush_is_retried_and_commits_normally(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _no_retry_sleep: list[float]
) -> None:
    source, store, manifest = _prepared(tmp_path)
    original = source.read_bytes()
    _deny_flush_after_promotion(monkeypatch, source, original, times=2)

    receipt = _apply(store, manifest)

    assert _events(store, receipt.operation_id) == [
        "INTENT_RECORDED",
        "PREPARED",
        "PROMOTION_INTENT",
        "FILESYSTEM_COMMITTED",
    ]
    assert _no_retry_sleep == [0.05, 0.10]
    assert str(ID3(source)["TIT2"]) == "Recovered Title"


def test_the_incident_access_errors_roll_the_apply_forward_instead_of_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _no_retry_sleep: list[float]
) -> None:
    """The flush keeps failing and so would the rollback rename: the Apply commits."""

    source, store, manifest = _prepared(tmp_path)
    original = source.read_bytes()
    _deny_flush_after_promotion(monkeypatch, source, original)
    renames = _deny_rollback_rename(monkeypatch, source)

    receipt = _apply(store, manifest)

    assert _events(store, receipt.operation_id) == [
        "INTENT_RECORDED",
        "PREPARED",
        "PROMOTION_INTENT",
        "RECOVERY_INTENT",
        "FILESYSTEM_COMMITTED",
    ]
    # Five bounded retries, then the roll-forward; the rollback was never attempted.
    assert _no_retry_sleep == [0.05, 0.10, 0.20, 0.40, 0.80]
    assert renames == []
    assert not _rollback_copy(source).exists()
    assert _sha256(source) == receipt.after.sha256_hex
    assert source.stat().st_size == receipt.after.size_bytes
    committed = store.load_transaction(receipt.operation_id)[-1]
    assert (
        committed.payload["after"]
        == store.load_transaction(receipt.operation_id)[2].payload["after"]
    )
    assert isinstance(committed.payload["filesystem_committed_at"], str)
    _complete_projection(store, receipt.operation_id)
    executor = MetadataMutationExecutor(event_store=store)
    assert executor.latest_undoable_receipt() is not None
    executor.undo(receipt)
    assert source.read_bytes() == original


def test_a_failed_byte_verification_is_never_rolled_forward(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, store, manifest = _prepared(tmp_path)
    original = source.read_bytes()
    real_same_content = mutation_module._same_content
    checks: list[int] = []

    def one_mismatch(left: SourceIdentity, right: SourceIdentity) -> bool:
        if left.path == manifest.target_path and not checks:
            checks.append(1)
            return False
        return real_same_content(left, right)

    monkeypatch.setattr(mutation_module, "_same_content", one_mismatch)

    with pytest.raises(MetadataMutationError, match="failed exact verification"):
        _apply(store, manifest)

    assert source.read_bytes() == original
    operation_id = store.list_recent(limit=1)[0].operation_id
    assert _events(store, operation_id)[-2:] == ["RECOVERY_INTENT", "RECOVERED_NOT_PROMOTED"]


def test_a_failed_rollback_rename_leaves_no_hidden_copy_and_restart_rolls_forward(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A database failure after promotion still compensates; its copy no longer lingers."""

    source, store, manifest = _prepared(tmp_path)
    original = source.read_bytes()
    renames = _deny_rollback_rename(monkeypatch, source)
    real_append = store.append

    def fail_commit_record(**kwargs: Any) -> object:
        if kwargs["event_type"] == "FILESYSTEM_COMMITTED":
            raise RuntimeError("injected commit-record failure")
        return real_append(**kwargs)

    monkeypatch.setattr(store, "append", fail_commit_record)
    with pytest.raises(MetadataMutationError, match="Apply failed safely"):
        _apply(store, manifest)
    monkeypatch.setattr(store, "append", real_append)

    operation_id = store.list_recent(limit=1)[0].operation_id
    assert _events(store, operation_id)[-2:] == ["RECOVERY_INTENT", "RECOVERY_REQUIRED"]
    # 0.8.65: the rename is retried through a brief sharing violation before it gives up.
    assert len(renames) == 1 + len(mutation_module._POST_PROMOTION_ACCESS_RETRY_DELAYS)
    assert not _rollback_copy(source).exists()
    assert source.read_bytes() != original
    assert manifest.backup_path.read_bytes() == original

    summary = recover_file_transactions(store)

    assert (summary.rolled_forward, summary.rollback_copies_kept) == (1, 0)
    assert _events(store, operation_id)[-2:] == ["RECOVERY_INTENT", "FILESYSTEM_COMMITTED"]


def test_rollback_refuses_a_changed_backup_instead_of_restoring_unknown_bytes(
    tmp_path: Path,
) -> None:
    source = _source_mp3(tmp_path / "library" / "song.mp3")
    before = mutation_module.capture_source_identity(source)
    backup = tmp_path / "backup" / "song.mp3"
    backup.parent.mkdir()
    backup.write_bytes(b"not the original")
    shutil.copyfile(source, tmp_path / "staged.mp3")
    _retitle(tmp_path / "staged.mp3", "Written")
    os.replace(tmp_path / "staged.mp3", source)
    after = mutation_module.capture_source_identity(source)
    written = source.read_bytes()

    restored = mutation_module._rollback_apply(
        source=source,
        target=source,
        backup=backup,
        before=before,
        after=after,
        moved=False,
        promoted=True,
        source_removed=False,
    )

    assert restored is False
    assert source.read_bytes() == written
    assert not _rollback_copy(source).exists()


# --- startup recovery and History ----------------------------------------------------------


def test_restart_rolls_the_incident_forward_and_removes_its_rollback_copy(
    tmp_path: Path,
) -> None:
    source, store, operation_id, manifest = _incident(tmp_path)
    original = manifest.backup_path.read_bytes()
    events_before = _events(store, operation_id)

    summary = recover_file_transactions(store)

    assert (summary.examined, summary.rolled_forward, summary.rollback_copies_kept) == (0, 1, 0)
    assert _events(store, operation_id) == [
        *events_before,
        "RECOVERY_INTENT",
        "FILESYSTEM_COMMITTED",
    ]
    assert not _rollback_copy(source).exists()
    assert manifest.backup_path.read_bytes() == original
    committed = store.load_transaction(operation_id)[-1]
    promotion = store.load_transaction(operation_id)[2]
    assert promotion.event_type == "PROMOTION_INTENT"
    assert committed.payload["after"] == promotion.payload["after"]
    assert "recovery_resolution" not in committed.payload
    _complete_projection(store, operation_id)
    assert MetadataMutationExecutor(event_store=store).latest_undoable_receipt() is not None
    # Idempotent: nothing is left to examine or roll forward.
    again = recover_file_transactions(store)
    assert (again.examined, again.rolled_forward) == (0, 0)


def test_history_offers_and_performs_the_roll_forward_without_a_media_write(
    tmp_path: Path,
) -> None:
    source, store, operation_id, _incident_manifest = _incident(tmp_path)
    written = source.read_bytes()
    service = _attention(store)

    item = next(item for item in service.inspect().items if item.operation_id == operation_id)

    assert item.event_type == "RECOVERY_REQUIRED"
    assert item.stage == "Committed write not recorded"
    assert item.severity == "attention"
    assert item.resolution_options == ("reconcile_inventory", "open_in_review")
    projected: list[str] = []

    result = service.reconcile_inventory(
        [operation_id],
        project_file=lambda operation: projected.append(operation),
        project_artwork=lambda _operation: None,
    )

    assert result.reconciled == 1
    assert projected == [operation_id]
    assert "recorded as committed" in result.items[0].detail
    assert "rollback copy" in result.items[0].detail
    assert _events(store, operation_id)[-2:] == ["RECOVERY_INTENT", "FILESYSTEM_COMMITTED"]
    assert not _rollback_copy(source).exists()
    assert source.read_bytes() == written


def test_a_rollback_copy_with_other_bytes_is_kept_and_reported(tmp_path: Path) -> None:
    source, store, operation_id, _incident_manifest = _incident(tmp_path)
    foreign = b"an older operation's hidden copy"
    _rollback_copy(source).write_bytes(foreign)

    rolled = roll_forward_file_apply(store, operation_id)

    assert rolled is not None
    assert rolled.rollback_copy_outcome == "kept"
    assert _rollback_copy(source).read_bytes() == foreign
    assert _events(store, operation_id)[-1] == "FILESYSTEM_COMMITTED"


def test_a_leftover_staged_copy_of_the_written_bytes_is_removed(tmp_path: Path) -> None:
    source, store, operation_id, manifest = _incident(tmp_path)
    shutil.copyfile(source, manifest.staging_path)

    rolled = roll_forward_file_apply(store, operation_id)

    assert rolled is not None
    assert not manifest.staging_path.exists()


def test_a_file_that_holds_its_original_again_closes_as_not_promoted(tmp_path: Path) -> None:
    """0.8.65 (ASF3): not ambiguous. The file and the backup hold exactly the original, so
    nothing of the Apply stays in the file: it closes as not promoted (never rolled forward),
    and the hidden rollback copy, exactly the original too, goes."""

    source, store, operation_id, manifest = _incident(tmp_path)
    original = manifest.backup_path.read_bytes()
    source.write_bytes(original)

    summary = recover_file_transactions(store)

    assert summary.rolled_forward == 0
    assert summary.rechecked_not_promoted == 1
    assert _events(store, operation_id)[-1] == "RECOVERED_NOT_PROMOTED"
    assert source.read_bytes() == original
    assert not _rollback_copy(source).exists()


@pytest.mark.parametrize(
    "damage",
    [
        "target_neither",
        "target_missing",
        "backup_missing",
        "backup_changed",
        "staged_other_bytes",
    ],
)
def test_ambiguous_states_stay_recovery_required_without_new_events(
    tmp_path: Path, damage: str
) -> None:
    source, store, operation_id, manifest = _incident(tmp_path)
    if damage == "target_neither":
        _retitle(source, "Somebody Else's Edit")
    elif damage == "target_missing":
        source.unlink()
    elif damage == "backup_missing":
        manifest.backup_path.unlink()
    elif damage == "backup_changed":
        _retitle(manifest.backup_path, "Changed Backup")
    else:
        manifest.staging_path.write_bytes(b"unknown staged bytes")
    events_before = _events(store, operation_id)
    copy_bytes = _rollback_copy(source).read_bytes()

    assert not file_apply_write_is_complete(store.load_transaction(operation_id))
    summary = recover_file_transactions(store)
    reconciled = _attention(store).reconcile_inventory(
        [operation_id],
        project_file=lambda _operation: None,
        project_artwork=lambda _operation: None,
    )

    assert summary.rolled_forward == 0
    assert reconciled.review_required == 1
    assert _events(store, operation_id) == events_before
    assert _rollback_copy(source).read_bytes() == copy_bytes


def test_a_moved_apply_whose_original_is_still_present_is_not_rolled_forward(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _source_mp3(tmp_path / "library" / "incoming" / "song.mp3")
    store = _store(tmp_path)
    manifest = _manifest(tmp_path, source, target="Recovered Artist/Recovered Title.mp3")
    real_append = store.append

    def crash_at_target_checkpoint(**kwargs: Any) -> object:
        if kwargs["event_type"] == "TARGET_PROMOTED":
            raise SystemExit("simulated crash after the hard-link promotion")
        return real_append(**kwargs)

    monkeypatch.setattr(store, "append", crash_at_target_checkpoint)
    with pytest.raises(SystemExit):
        _apply(store, manifest, moved=True)
    monkeypatch.setattr(store, "append", real_append)
    operation_id = store.list_recent(limit=1)[0].operation_id
    _close_as_recovery_required(store, operation_id)
    assert source.is_file() and manifest.target_path.is_file()

    written = manifest.target_path.read_bytes()
    original = source.read_bytes()

    summary = recover_file_transactions(store)

    # 0.8.65 (ASF3, L4): never rolled forward; the original stays at its old name, and the
    # copy at the new name, exactly the written bytes, goes. It closes as not promoted.
    assert summary.rolled_forward == 0
    assert _events(store, operation_id)[-1] == "RECOVERED_NOT_PROMOTED"
    assert source.read_bytes() == original
    assert not manifest.target_path.exists()
    assert written != original


def test_a_superseded_or_pre_promotion_head_is_never_rolled_forward(tmp_path: Path) -> None:
    source, store, operation_id, _incident_manifest = _incident(tmp_path)
    latest = store.load_transaction(operation_id)[-1]
    store.append(
        operation_id=operation_id,
        transaction_kind="file_apply",
        event_type="RECOVERY_INTENT",
        payload=latest.payload,
    )
    store.append(
        operation_id=operation_id,
        transaction_kind="file_apply",
        event_type="RECOVERY_REQUIRED",
        payload={**latest.payload, "recovery_resolution": "superseded"},
    )

    assert roll_forward_file_apply(store, operation_id) is None
    assert recover_file_transactions(store).rolled_forward == 0

    second_source = _source_mp3(tmp_path / "other" / "library" / "song.mp3")
    second_store = _store(tmp_path / "other")
    manifest = _manifest(tmp_path / "other", second_source, label="pre-promotion")
    executor = MetadataMutationExecutor(event_store=second_store)
    authorization = _authorize(second_store, manifest)
    real_append = second_store.append

    def crash_at_promotion_intent(**kwargs: Any) -> object:
        if kwargs["event_type"] == "PROMOTION_INTENT":
            raise SystemExit("simulated crash before promotion intent")
        return real_append(**kwargs)

    second_store.append = crash_at_promotion_intent  # type: ignore[method-assign]
    with pytest.raises(SystemExit):
        executor.apply(manifest=manifest, authorization=authorization)
    second_store.append = real_append  # type: ignore[method-assign]
    pending = second_store.list_recent(limit=1)[0].operation_id
    _close_as_recovery_required(second_store, pending)
    # The staged copy holds the written bytes, the file the original: nothing was promoted.
    shutil.copyfile(manifest.staging_path, second_source)

    assert roll_forward_file_apply(second_store, pending) is None
    assert _events(second_store, pending)[-1] == "RECOVERY_REQUIRED"
    assert source.is_file()


# --- helpers ---------------------------------------------------------------------------------


def _incident(tmp_path: Path) -> tuple[Path, FileTransactionEventStore, str, MutationManifest]:
    """The production state: written bytes in place, original in the backup and the copy."""

    source, store, manifest = _prepared(tmp_path)
    original = source.read_bytes()
    executor = MetadataMutationExecutor(event_store=store)
    authorization = _authorize(store, manifest)
    real_fsync = mutation_module._fsync_file

    def crash_after_promotion(path: Path) -> None:
        if path == source and source.read_bytes() != original:
            raise SystemExit("simulated stop after promotion")
        real_fsync(path)

    mutation_module._fsync_file = crash_after_promotion  # type: ignore[assignment]
    try:
        with pytest.raises(SystemExit):
            executor.apply(manifest=manifest, authorization=authorization)
    finally:
        mutation_module._fsync_file = real_fsync  # type: ignore[assignment]
    operation_id = store.list_recent(limit=1)[0].operation_id
    assert _events(store, operation_id)[-1] == "PROMOTION_INTENT"
    # What v0.7.37 recorded and left on the share.
    _close_as_recovery_required(store, operation_id)
    shutil.copy2(manifest.backup_path, _rollback_copy(source))
    assert _rollback_copy(source).read_bytes() == original
    return source, store, operation_id, manifest


def _close_as_recovery_required(store: FileTransactionEventStore, operation_id: str) -> None:
    latest = store.load_transaction(operation_id)[-1]
    for event_type in ("RECOVERY_INTENT", "RECOVERY_REQUIRED"):
        store.append(
            operation_id=operation_id,
            transaction_kind="file_apply",
            event_type=event_type,  # type: ignore[arg-type]
            payload=latest.payload,
        )


def _deny_flush_after_promotion(
    monkeypatch: pytest.MonkeyPatch, source: Path, original: bytes, *, times: int | None = None
) -> None:
    real_fsync = mutation_module._fsync_file
    denied: list[int] = []

    def flush(path: Path) -> None:
        if (
            path == source
            and source.read_bytes() != original
            and (times is None or len(denied) < times)
        ):
            denied.append(1)
            raise PermissionError(13, "The process cannot access the file", str(path))
        real_fsync(path)

    monkeypatch.setattr(mutation_module, "_fsync_file", flush)


def _deny_rollback_rename(monkeypatch: pytest.MonkeyPatch, source: Path) -> list[str]:
    real_replace = mutation_module.exact_files.replace
    attempts: list[str] = []

    def replace(src: Any, dst: Any, **proof) -> None:
        if Path(src).name.endswith(".rollback") and Path(dst) == source:
            attempts.append(str(src))
            raise PermissionError(13, "The process cannot access the file", str(dst))
        real_replace(src, dst, **proof)

    monkeypatch.setattr(mutation_module.exact_files, "replace", replace)
    return attempts


def _rollback_copy(source: Path) -> Path:
    return source.parent / f".{source.name}.rollback"


def _attention(store: FileTransactionEventStore) -> RecoveryAttentionService:
    session_factory = store._session_factory
    return RecoveryAttentionService(
        file_store=store,
        artwork_store=ArtworkTransactionEventStore(session_factory),
        bulk_store=BulkFileTransactionEventStore(session_factory),
    )


def _prepared(
    tmp_path: Path,
) -> tuple[Path, FileTransactionEventStore, MutationManifest]:
    source = _source_mp3(tmp_path / "library" / "song.mp3")
    store = _store(tmp_path)
    return source, store, _manifest(tmp_path, source)


def _apply(
    store: FileTransactionEventStore, manifest: MutationManifest, *, moved: bool = False
) -> MetadataMutationReceipt:
    return MetadataMutationExecutor(event_store=store).apply(
        manifest=manifest, authorization=_authorize(store, manifest, moved=moved)
    )


def _events(store: FileTransactionEventStore, operation_id: str) -> list[str]:
    return [event.event_type for event in store.load_transaction(operation_id)]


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


def _authorize(
    store: FileTransactionEventStore, manifest: MutationManifest, *, moved: bool = False
) -> MutationAuthorization:
    authorization = MutationAuthorization(manifest.manifest_id, True, moved, "candidate-1")
    with store._session_factory.begin() as session:
        if session.get(ReviewDecisionModel, manifest.decision_id) is None:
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
                    decided_at=datetime(2026, 10, 2, tzinfo=UTC),
                )
            )
            session.flush()
        ReviewExecutionSnapshotRepository(session).bind(manifest, authorization)
    return authorization


def _store(tmp_path: Path) -> FileTransactionEventStore:
    tmp_path.mkdir(parents=True, exist_ok=True)
    return FileTransactionEventStore(
        create_session_factory(create_database(tmp_path / "transactions.sqlite3"))
    )


def _manifest(
    tmp_path: Path, source: Path, *, target: str = "song.mp3", label: str = "incident"
) -> MutationManifest:
    return build_mutation_manifest(
        decision_id=str(uuid5(NAMESPACE_URL, f"mp3-cleaner-v0738:{label}:{target}")),
        source=mutation_module.capture_source_identity(source.resolve()),
        managed_values=ManagedID3Values(
            title="Recovered Title",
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
        target_relative_path=PureWindowsPath(target),
        backup_root=(tmp_path / "planned-backups").resolve(),
    )


def _source_mp3(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\xff\xfb\x90\x64" + b"audio-payload" * 64)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Old Title"]))
    tags.add(TPE1(encoding=3, text=["Old Artist"]))
    tags.save(path)
    return path.resolve()


def _retitle(path: Path, title: str) -> None:
    tags = ID3(path)
    tags.add(TIT2(encoding=3, text=[title]))
    tags.save(path)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()
