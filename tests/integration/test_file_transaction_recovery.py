"""Crash recovery classification for managed-tag and standardized-path transactions."""

import os
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath
from uuid import NAMESPACE_URL, uuid5

import pytest
from mutagen.id3 import ID3, TIT2, TPE1
from sqlalchemy import select

from beatneat.application import file_recovery as recovery_module
from beatneat.application import metadata_mutation as mutation_module
from beatneat.application.file_recovery import (
    recover_file_transactions,
)
from beatneat.application.metadata_mutation import (
    MetadataMutationExecutor,
    build_collision_safe_mutation_manifest,
)
from beatneat.application.mutation_plan import (
    ManagedID3Values,
    MutationAuthorization,
    MutationManifest,
    SourceIdentity,
    build_mutation_manifest,
)
from beatneat.application.recovery_capacity import (
    assess_recovery_capacity_for,
    clear_recovery_usage_cache,
    measure_recovery_usage,
)
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.models import ReviewDecisionModel
from beatneat.db.review_execution_repository import ReviewExecutionSnapshotRepository
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.filesystem import path_identity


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


def test_keep_current_recovery_classifies_crash_after_promotion_idempotently(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = _source_mp3(tmp_path / "library" / "song.mp3")
    original = source.read_bytes()
    store = _store(tmp_path)
    executor = MetadataMutationExecutor(event_store=store)
    manifest = _manifest(tmp_path, source)
    real_fsync = mutation_module._fsync_file

    def crash_after_promotion(path: Path) -> None:
        if path.resolve() == source.resolve() and source.read_bytes() != original:
            raise SystemExit("simulated crash after promotion")
        real_fsync(path)

    monkeypatch.setattr(mutation_module, "_fsync_file", crash_after_promotion)
    with pytest.raises(SystemExit, match="after promotion"):
        executor.apply(
            manifest=manifest,
            authorization=_authorization(store, manifest, moved=False),
        )
    monkeypatch.setattr(mutation_module, "_fsync_file", real_fsync)

    assert store.list_incomplete()[0].event_type == "PROMOTION_INTENT"
    result = recover_file_transactions(store)

    assert result.recovered_committed == 1
    assert result.recovered_not_promoted == 0
    assert result.recovery_required == 0
    pending_projection = store.list_incomplete()[0]
    assert pending_projection.event_type == "FILESYSTEM_COMMITTED"
    _complete_projection(store, pending_projection.operation_id)
    assert store.list_incomplete() == ()
    assert store.list_recent(limit=1)[0].event_type == "COMMITTED"
    assert MetadataMutationExecutor(event_store=store).latest_undoable_receipt() is not None
    assert recover_file_transactions(store).examined == 0


@pytest.mark.skipif(os.name != "nt", reason="a second spelling for a local Windows folder")
def test_a_backup_alias_inside_the_library_is_refused_before_apply(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = _source_mp3(tmp_path / "library" / "song.mp3")
    approved = _manifest(tmp_path, source)
    drive_path = approved.library_root / "backups"
    alternate = Path("\\\\?\\" + str(drive_path))
    prefix = "\\\\?\\" + drive_path.anchor
    monkeypatch.setattr(
        path_identity, "mapped_drive_roots", lambda: ((prefix.casefold(), drive_path.anchor),)
    )

    with pytest.raises(ValueError, match="Backup root must be outside"):
        build_collision_safe_mutation_manifest(
            decision_id=approved.decision_id,
            source=approved.source,
            managed_values=approved.managed_values,
            library_root=approved.library_root,
            target_relative_path=approved.target_relative_path,
            backup_root=alternate,
            intake_folders=(),
        )
    assert not drive_path.exists()


@pytest.mark.skipif(os.name != "nt", reason="a second spelling for a local Windows folder")
def test_legacy_backup_spelling_still_supports_recovery_capacity_and_undo(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = _source_mp3(tmp_path / "library" / "song.mp3")
    original = source.read_bytes()
    store = _store(tmp_path)
    executor = MetadataMutationExecutor(event_store=store)
    drive = tmp_path / "planned-backups"
    # This prefix is an alias for the same synthetic local directory. No share is contacted.
    legacy = Path("\\\\?\\" + str(drive))
    prefix = "\\\\?\\" + drive.anchor
    monkeypatch.setattr(
        path_identity, "mapped_drive_roots", lambda: ((prefix.casefold(), drive.anchor),)
    )
    manifest = _manifest(tmp_path, source, backup_root=legacy)
    real_fsync = mutation_module._fsync_file

    def crash_after_promotion(path: Path) -> None:
        if path == source and source.read_bytes() != original:
            raise SystemExit("synthetic crash after promotion")
        real_fsync(path)

    with monkeypatch.context() as fault:
        fault.setattr(mutation_module, "_fsync_file", crash_after_promotion)
        with pytest.raises(SystemExit, match="after promotion"):
            executor.apply(
                manifest=manifest, authorization=_authorization(store, manifest, moved=False)
            )

    settings = UserSettings(backup_directory=str(drive), recovery_usage_check="background_refresh")
    with store._session_factory.begin() as session:
        UserSettingsRepository(session).save(settings)
    assert manifest.backup_path.read_bytes() == original
    clear_recovery_usage_cache()
    try:
        usage = measure_recovery_usage(legacy)
        assert usage.is_for(drive)
        capacity = assess_recovery_capacity_for(
            settings, drive, planned_file_count=1, planned_bytes=len(original)
        )
        assert capacity.allowed and capacity.current_file_count == usage.file_count == 1
        assert capacity.current_bytes == usage.total_bytes == len(original)
    finally:
        clear_recovery_usage_cache()

    result = recover_file_transactions(store)
    assert result.recovered_committed == 1 and result.recovery_required == 0
    pending = store.list_incomplete()[0]
    _complete_projection(store, pending.operation_id)
    durable = executor.latest_undoable_receipt()
    assert durable is not None and durable.backup_path == manifest.backup_path
    undo = executor.undo(durable)
    _complete_projection(store, undo.operation_id)
    assert source.read_bytes() == original


@pytest.mark.parametrize("occupied", [False, True])
@pytest.mark.parametrize("moved", [False, True])
def test_interrupted_undo_is_recovered_committed_after_bytes_complete(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    moved: bool,
    occupied: bool,
) -> None:
    library_root = tmp_path / "library"
    source = library_root / "song.mp3"
    _source_mp3(source)
    original = source.read_bytes()
    store = FileTransactionEventStore(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    manifest = _moved_manifest(tmp_path, source) if moved else _manifest(tmp_path, source)
    executor = MetadataMutationExecutor(event_store=store)
    receipt = executor.apply(
        manifest=manifest,
        authorization=_authorization(store, manifest, moved=moved),
    )
    _complete_projection(store, receipt.operation_id)
    real_append = store.append

    def crash_before_undo_commit(**kwargs):  # type: ignore[no-untyped-def]
        if (
            kwargs["transaction_kind"] == "file_undo"
            and kwargs["event_type"] == "FILESYSTEM_COMMITTED"
        ):
            raise SystemExit("crash before Undo commit")
        return real_append(**kwargs)

    monkeypatch.setattr(store, "append", crash_before_undo_commit)
    operation = "c" * 32
    primary = receipt.backup_path.parent / f"{operation}.undo-safety.mp3"
    if occupied:
        primary.write_bytes(b"preserve this unrelated file")
    with pytest.raises(SystemExit, match="Undo commit"):
        executor.undo(receipt, operation_id=operation)
    monkeypatch.setattr(store, "append", real_append)

    result = recover_file_transactions(store)

    assert result.recovered_committed == 1
    pending_projection = store.list_incomplete()[0]
    _complete_projection(store, pending_projection.operation_id)
    assert source.read_bytes() == original
    if moved:
        assert not receipt.target_path.exists()
    if occupied:
        assert primary.read_bytes() == b"preserve this unrelated file"
    else:
        assert not primary.exists()
    assert not tuple(receipt.backup_path.parent.glob("*.undo-spare.mp3"))
    assert executor.latest_undoable_receipt() is None
    assert recover_file_transactions(store).examined == 0


def test_keep_current_recovery_removes_verified_stage_when_not_promoted(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = _source_mp3(tmp_path / "library" / "song.mp3")
    original = source.read_bytes()
    store = _store(tmp_path)
    executor = MetadataMutationExecutor(event_store=store)
    manifest = _manifest(tmp_path, source)
    real_replace = mutation_module.exact_files.replace

    def crash_before_promotion(source_path: Path | str, destination: Path | str, **proof) -> None:
        if Path(destination).resolve() == source.resolve():
            raise SystemExit("simulated crash before promotion")
        real_replace(source_path, destination, **proof)

    monkeypatch.setattr(mutation_module.exact_files, "replace", crash_before_promotion)
    with pytest.raises(SystemExit, match="before promotion"):
        executor.apply(
            manifest=manifest,
            authorization=_authorization(store, manifest, moved=False),
        )
    monkeypatch.setattr(mutation_module.exact_files, "replace", real_replace)
    incomplete = store.list_incomplete()[0]
    staged = Path(str(incomplete.payload["staged"]))

    result = recover_file_transactions(store)

    assert result.recovered_not_promoted == 1
    assert source.read_bytes() == original
    assert not staged.exists()
    assert store.list_recent(limit=1)[0].event_type == "RECOVERED_NOT_PROMOTED"


def test_legacy_recovery_required_can_be_rechecked_after_timestamp_normalization(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = _source_mp3(tmp_path / "library" / "song.mp3")
    store = _store(tmp_path)
    executor = MetadataMutationExecutor(event_store=store)
    manifest = _manifest(tmp_path, source)
    real_replace = mutation_module.exact_files.replace

    def crash_before_promotion(source_path: Path | str, destination: Path | str, **proof) -> None:
        if Path(destination).resolve() == source.resolve():
            raise SystemExit("simulated legacy interruption")
        real_replace(source_path, destination, **proof)

    monkeypatch.setattr(mutation_module.exact_files, "replace", crash_before_promotion)
    with pytest.raises(SystemExit, match="legacy interruption"):
        executor.apply(
            manifest=manifest,
            authorization=_authorization(store, manifest, moved=False),
        )
    monkeypatch.setattr(mutation_module.exact_files, "replace", real_replace)
    interrupted = store.list_incomplete()[0]
    store.append(
        operation_id=interrupted.operation_id,
        transaction_kind=interrupted.transaction_kind,
        event_type="RECOVERY_INTENT",
        payload=interrupted.payload,
    )
    store.append(
        operation_id=interrupted.operation_id,
        transaction_kind=interrupted.transaction_kind,
        event_type="RECOVERY_REQUIRED",
        payload=interrupted.payload,
    )
    source_stat = source.stat()
    os.utime(source, ns=(source_stat.st_atime_ns, source_stat.st_mtime_ns + 1_000_000_000))

    with store._session_factory() as session:
        durable_decision_id = session.scalar(
            select(ReviewDecisionModel.id).where(ReviewDecisionModel.candidate_id == "candidate-1")
        )
    assert durable_decision_id is not None
    retry_manifest = build_mutation_manifest(
        decision_id=durable_decision_id,
        source=_identity(source),
        managed_values=manifest.managed_values,
        library_root=manifest.library_root,
        target_relative_path=PureWindowsPath("song.mp3"),
        backup_root=(tmp_path / "retry-backups").resolve(),
    )
    retry_authorization = MutationAuthorization(
        retry_manifest.manifest_id, True, False, "candidate-1"
    )
    with store._session_factory.begin() as session:
        ReviewExecutionSnapshotRepository(session).bind(retry_manifest, retry_authorization)
    receipt = executor.apply(manifest=retry_manifest, authorization=retry_authorization)

    assert store.load_transaction(interrupted.operation_id)[-1].event_type == (
        "RECOVERED_NOT_PROMOTED"
    )
    assert receipt.operation_id != interrupted.operation_id
    assert not manifest.staging_path.exists()
    assert str(ID3(source)["TIT2"]) == "Recovered Title"


def test_stage_cleanup_never_deletes_a_concurrent_path_replacement(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    staged = _source_mp3(tmp_path / "library" / "stage.mp3")
    expected = mutation_module._identity(staged)
    concurrent = b"unrelated concurrent replacement"
    real_identity = recovery_module._identity

    def replace_after_verification(path: Path) -> SourceIdentity:
        identity = real_identity(path)
        if path == staged:
            staged.unlink()
            staged.write_bytes(concurrent)
        return identity

    monkeypatch.setattr(recovery_module, "_identity", replace_after_verification)

    assert not recovery_module._remove_verified_stage(staged, expected)
    assert staged.read_bytes() == concurrent


def test_keep_current_recovery_never_overwrites_or_deletes_ambiguous_bytes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = _source_mp3(tmp_path / "library" / "song.mp3")
    store = _store(tmp_path)
    executor = MetadataMutationExecutor(event_store=store)
    manifest = _manifest(tmp_path, source)
    real_replace = mutation_module.exact_files.replace

    def crash_before_promotion(source_path: Path | str, destination: Path | str, **proof) -> None:
        if Path(destination).resolve() == source.resolve():
            raise SystemExit("simulated crash before promotion")
        real_replace(source_path, destination, **proof)

    monkeypatch.setattr(mutation_module.exact_files, "replace", crash_before_promotion)
    with pytest.raises(SystemExit):
        executor.apply(
            manifest=manifest,
            authorization=_authorization(store, manifest, moved=False),
        )
    monkeypatch.setattr(mutation_module.exact_files, "replace", real_replace)
    incomplete = store.list_incomplete()[0]
    staged = Path(str(incomplete.payload["staged"]))
    source.write_bytes(source.read_bytes() + b"unrelated-edit")
    ambiguous = source.read_bytes()

    result = recover_file_transactions(store)

    assert result.recovery_required == 1
    assert source.read_bytes() == ambiguous
    assert staged.exists()
    assert store.list_recent(limit=1)[0].event_type == "RECOVERY_REQUIRED"


def test_intent_only_recovery_before_backup_or_staging_is_not_promoted(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = _source_mp3(tmp_path / "library" / "song.mp3")
    original = source.read_bytes()
    store = _store(tmp_path)
    executor = MetadataMutationExecutor(event_store=store)
    manifest = _manifest(tmp_path, source)

    def crash_before_backup(_source: Path, _descriptor: int, _target: Path) -> None:
        raise SystemExit("simulated crash before backup")

    monkeypatch.setattr(mutation_module, "_copy_from_open_handle", crash_before_backup)
    with pytest.raises(SystemExit, match="before backup"):
        executor.apply(
            manifest=manifest,
            authorization=_authorization(store, manifest, moved=False),
        )
    assert store.list_incomplete()[0].event_type == "INTENT_RECORDED"

    result = recover_file_transactions(store)

    assert result.recovered_not_promoted == 1
    assert source.read_bytes() == original
    assert not manifest.staging_path.exists()
    assert not manifest.backup_path.exists()


def test_move_recovery_rolls_back_exact_promoted_target_before_source_removal(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = _source_mp3(tmp_path / "library" / "incoming" / "song.mp3")
    original = source.read_bytes()
    store = _store(tmp_path)
    executor = MetadataMutationExecutor(event_store=store)
    manifest = _moved_manifest(tmp_path, source)
    real_append = store.append

    def crash_before_target_checkpoint(**kwargs):  # type: ignore[no-untyped-def]
        if kwargs.get("event_type") == "TARGET_PROMOTED":
            raise SystemExit("simulated crash after target promotion")
        return real_append(**kwargs)

    monkeypatch.setattr(store, "append", crash_before_target_checkpoint)
    with pytest.raises(SystemExit, match="target promotion"):
        executor.apply(
            manifest=manifest,
            authorization=_authorization(store, manifest, moved=True),
        )
    monkeypatch.setattr(store, "append", real_append)
    target = manifest.target_path
    assert source.is_file() and target.is_file()

    result = recover_file_transactions(store)

    assert result.recovered_not_promoted == 1
    assert source.read_bytes() == original
    assert not target.exists()


def test_move_recovery_commits_when_removal_intent_completed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = _source_mp3(tmp_path / "library" / "incoming" / "song.mp3")
    store = _store(tmp_path)
    executor = MetadataMutationExecutor(event_store=store)
    manifest = _moved_manifest(tmp_path, source)
    real_append = store.append

    def crash_before_commit(**kwargs):  # type: ignore[no-untyped-def]
        if kwargs.get("event_type") == "FILESYSTEM_COMMITTED":
            raise SystemExit("simulated crash before commit")
        return real_append(**kwargs)

    monkeypatch.setattr(store, "append", crash_before_commit)
    with pytest.raises(SystemExit, match="before commit"):
        executor.apply(
            manifest=manifest,
            authorization=_authorization(store, manifest, moved=True),
        )
    monkeypatch.setattr(store, "append", real_append)
    assert not source.exists()
    assert manifest.target_path.is_file()

    result = recover_file_transactions(store)

    assert result.recovered_committed == 1
    pending_projection = store.list_incomplete()[0]
    _complete_projection(store, pending_projection.operation_id)
    assert MetadataMutationExecutor(event_store=store).latest_undoable_receipt() is not None


@pytest.mark.parametrize("changed", ["applied", "restored"])
def test_moved_undo_never_retires_a_replacement_or_the_only_good_song(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, changed: str
) -> None:
    source = _source_mp3(tmp_path / "library" / "incoming" / "song.mp3")
    store = _store(tmp_path)
    executor = MetadataMutationExecutor(event_store=store)
    manifest = _moved_manifest(tmp_path, source)
    original = source.read_bytes()
    receipt = executor.apply(
        manifest=manifest, authorization=_authorization(store, manifest, moved=True)
    )
    _complete_projection(store, receipt.operation_id)
    target = manifest.target_path
    applied = target.read_bytes()
    name = source if changed == "restored" else target
    saved = name.with_suffix(".saved")
    append = store.append

    def substitute(**kwargs):
        event = append(**kwargs)
        if event.event_type == "SOURCE_REMOVAL_INTENT":
            name.rename(saved)
            name.write_bytes(b"other song")
        return event

    monkeypatch.setattr(store, "append", substitute)
    with pytest.raises(mutation_module.MetadataMutationError):
        executor.undo(receipt)
    assert name.read_bytes() == b"other song"
    assert saved.read_bytes() == (original if changed == "restored" else applied)
    assert (target if changed == "restored" else source).read_bytes() == (
        applied if changed == "restored" else original
    )


def test_move_undo_recovery_discards_verified_stage_before_promotion(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = _source_mp3(tmp_path / "library" / "incoming" / "song.mp3")
    store = _store(tmp_path)
    executor = MetadataMutationExecutor(event_store=store)
    manifest = _moved_manifest(tmp_path, source)
    receipt = executor.apply(
        manifest=manifest,
        authorization=_authorization(store, manifest, moved=True),
    )
    _complete_projection(store, receipt.operation_id)
    committed = manifest.target_path.read_bytes()

    def crash_before_undo_promotion(_staged: Path, _target: Path) -> None:
        raise SystemExit("simulated crash before Undo promotion")

    monkeypatch.setattr(mutation_module, "_promote_without_replace", crash_before_undo_promotion)
    with pytest.raises(SystemExit, match="before Undo promotion"):
        executor.undo(receipt)

    result = recover_file_transactions(store)

    assert result.recovered_not_promoted == 1
    assert not source.exists()
    assert manifest.target_path.read_bytes() == committed
    assert MetadataMutationExecutor(event_store=store).latest_undoable_receipt() == receipt


def test_move_undo_recovery_removes_restored_source_before_target_checkpoint(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = _source_mp3(tmp_path / "library" / "incoming" / "song.mp3")
    store = _store(tmp_path)
    executor = MetadataMutationExecutor(event_store=store)
    manifest = _moved_manifest(tmp_path, source)
    receipt = executor.apply(
        manifest=manifest,
        authorization=_authorization(store, manifest, moved=True),
    )
    _complete_projection(store, receipt.operation_id)
    committed = manifest.target_path.read_bytes()
    real_append = store.append

    def crash_before_undo_target_checkpoint(**kwargs):  # type: ignore[no-untyped-def]
        if kwargs.get("event_type") == "TARGET_PROMOTED":
            raise SystemExit("simulated crash before Undo target checkpoint")
        return real_append(**kwargs)

    monkeypatch.setattr(store, "append", crash_before_undo_target_checkpoint)
    with pytest.raises(SystemExit, match="Undo target checkpoint"):
        executor.undo(receipt)
    monkeypatch.setattr(store, "append", real_append)
    assert source.is_file() and manifest.target_path.is_file()

    result = recover_file_transactions(store)

    assert result.recovered_not_promoted == 1
    assert not source.exists()
    assert manifest.target_path.read_bytes() == committed
    assert MetadataMutationExecutor(event_store=store).latest_undoable_receipt() == receipt


def test_move_undo_recovery_commits_after_standardized_target_removal(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = _source_mp3(tmp_path / "library" / "incoming" / "song.mp3")
    original = source.read_bytes()
    store = _store(tmp_path)
    executor = MetadataMutationExecutor(event_store=store)
    manifest = _moved_manifest(tmp_path, source)
    receipt = executor.apply(
        manifest=manifest,
        authorization=_authorization(store, manifest, moved=True),
    )
    _complete_projection(store, receipt.operation_id)
    real_append = store.append

    def crash_before_undo_commit(**kwargs):  # type: ignore[no-untyped-def]
        if kwargs.get("event_type") == "FILESYSTEM_COMMITTED":
            raise SystemExit("simulated crash before Undo commit")
        return real_append(**kwargs)

    monkeypatch.setattr(store, "append", crash_before_undo_commit)
    with pytest.raises(SystemExit, match="Undo commit"):
        executor.undo(receipt)
    monkeypatch.setattr(store, "append", real_append)
    assert source.read_bytes() == original
    assert not manifest.target_path.exists()

    result = recover_file_transactions(store)

    assert result.recovered_committed == 1
    pending_projection = store.list_incomplete()[0]
    _complete_projection(store, pending_projection.operation_id)
    assert source.read_bytes() == original
    assert MetadataMutationExecutor(event_store=store).latest_undoable_receipt() is None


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


def _decision_id(label: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"mp3-cleaner-recovery:{label}"))


def _authorization(
    store: FileTransactionEventStore,
    manifest,
    *,
    moved: bool,  # type: ignore[no-untyped-def]
) -> MutationAuthorization:
    authorization = MutationAuthorization(manifest.manifest_id, True, moved, "candidate-1")
    with store._session_factory.begin() as session:
        if session.get(ReviewDecisionModel, manifest.decision_id) is None:
            session.add(
                ReviewDecisionModel(
                    id=manifest.decision_id,
                    batch_id=_decision_id(f"batch:{manifest.decision_id}"),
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
                    decided_at=datetime(2026, 7, 31, tzinfo=UTC),
                )
            )
            session.flush()
        ReviewExecutionSnapshotRepository(session).bind(manifest, authorization)
    return authorization


def _store(tmp_path: Path) -> FileTransactionEventStore:
    return FileTransactionEventStore(
        create_session_factory(create_database(tmp_path / "transactions.sqlite3"))
    )


def _manifest(tmp_path: Path, source: Path, *, backup_root: Path | None = None) -> MutationManifest:
    return build_mutation_manifest(
        decision_id=_decision_id("decision-recovery"),
        source=_identity(source),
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
        target_relative_path=PureWindowsPath("song.mp3"),
        backup_root=backup_root or (tmp_path / "planned-backups").resolve(),
    )


def _moved_manifest(tmp_path: Path, source: Path):  # type: ignore[no-untyped-def]
    manifest = _manifest(tmp_path, source)
    return build_mutation_manifest(
        decision_id=_decision_id("decision-move-recovery"),
        source=manifest.source,
        managed_values=manifest.managed_values,
        library_root=manifest.library_root,
        target_relative_path=PureWindowsPath("Recovered Artist/Recovered Title.mp3"),
        backup_root=(tmp_path / "planned-backups").resolve(),
    )


def _identity(path: Path) -> SourceIdentity:
    import hashlib

    stat = path.stat()
    return SourceIdentity(
        path=path.resolve(),
        size_bytes=stat.st_size,
        modified_time_ns=stat.st_mtime_ns,
        sha256_hex=hashlib.sha256(path.read_bytes()).hexdigest(),
    )


def _source_mp3(path: Path) -> Path:
    path.parent.mkdir(parents=True)
    path.write_bytes(b"\xff\xfb\x90\x64" + b"audio-payload")
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Old Title"]))
    tags.add(TPE1(encoding=3, text=["Old Artist"]))
    tags.save(path)
    return path
