"""Every temporary publication in metadata Undo and rollback preserves other files."""

import os
from pathlib import Path

import pytest
from tests.unit.application.test_v0865_apply_safety import (
    _apply,
    _complete_projection,
    _identity,
    _in_place_manifest,
)

from beatneat.application import metadata_mutation as mutation
from beatneat.application.file_recovery import rollback_copy_path
from beatneat.application.mutation_plan import undo_staging_path

OPERATION = "a" * 32
OTHER = b"someone else's bytes"


@pytest.mark.parametrize(
    "mode", ["original", "current", "restored", "changed", "race", "last", "link"]
)
def test_start_checks_a_closed_undo_copy_and_recovery_names_what_stays(tmp_path, monkeypatch, mode):
    from tests.unit.application.test_v0727_undo_stage_cleanup import _fail_undo_promotion

    from beatneat.application import exact_files
    from beatneat.application.file_recovery import recover_file_transactions
    from beatneat.application.recovery_attention import RecoveryAttentionService
    from beatneat.application.recovery_check import RecoveryCheckError, RecoveryCheckService
    from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
    from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore

    store, manifest, source = _in_place_manifest(tmp_path, "closed-undo")
    original = source.read_bytes()
    receipt = _apply(store, manifest)
    _complete_projection(store, receipt.operation_id)
    executor = mutation.MetadataMutationExecutor(event_store=store)
    staged = undo_staging_path(source, OPERATION, source.suffix)
    with monkeypatch.context() as held:
        _fail_undo_promotion(held)
        held.setattr(mutation, "_discard_own_copy", lambda *_: False)
        with pytest.raises(mutation.MetadataMutationError):
            executor.undo(receipt, operation_id=OPERATION)
    events = store.load_transaction(OPERATION)
    assert events[-1].event_type == "RECOVERED_NOT_PROMOTED"
    assert staged.read_bytes() == original
    if mode == "current":
        staged.write_bytes(source.read_bytes())
    if mode == "restored":
        executor.undo(receipt)
        assert source.read_bytes() == original
    if mode == "changed":
        staged.write_bytes(b"?" * len(original))
    if mode == "last":
        receipt.backup_path.unlink()
    if mode == "link":
        (tmp_path / "other.mp3").hardlink_to(staged)
    if mode == "race":
        retire = exact_files.retire

        def compete(path, *args, **kwargs):
            path.rename(tmp_path / "reserved.mp3")
            path.write_bytes(original)
            return retire(path, *args, **kwargs)

        monkeypatch.setattr(exact_files, "retire", compete)
    neighbor = undo_staging_path(source, "b" * 32, source.suffix)
    neighbor.write_bytes(original)
    song = source.read_bytes()
    recovery = RecoveryAttentionService(
        file_store=store,
        artwork_store=ArtworkTransactionEventStore(store.session_factory),
        bulk_store=BulkFileTransactionEventStore(store.session_factory),
    )
    recover_file_transactions(store)
    assert source.read_bytes() == song and neighbor.read_bytes() == original
    assert store.load_transaction(OPERATION) == events
    if mode in {"original", "current", "restored"}:
        assert not staged.exists() and recovery.inspect_one(OPERATION) is None
    else:
        assert staged.read_bytes() == (b"?" * len(original) if mode == "changed" else original)
        if mode == "race":
            assert (tmp_path / "reserved.mp3").exists()
        notice = recovery.inspect_one(OPERATION)
        assert notice is not None and notice.path == str(staged)
        assert notice in recovery.inspect().items and notice.journal_settles
        assert not notice.resolution_options
        with pytest.raises(RecoveryCheckError, match="hidden file"):
            RecoveryCheckService(store.session_factory).check(OPERATION)


def _occupy(monkeypatch: pytest.MonkeyPatch, path: Path, *, race: bool, copy_from: Path) -> None:
    if not race:
        path.write_bytes(OTHER)
        return
    copy = mutation._copy_from_stable_handle

    def compete(source: Path, temporary: Path, **kwargs) -> None:
        copy(source, temporary, **kwargs)
        if source == copy_from:
            path.write_bytes(OTHER)

    monkeypatch.setattr(mutation, "_copy_from_stable_handle", compete)


@pytest.mark.parametrize("race", [False, True])
@pytest.mark.parametrize("safety", [False, True])
def test_undo_keeps_occupied_names(tmp_path: Path, monkeypatch, safety: bool, race: bool) -> None:
    store, manifest, source = _in_place_manifest(tmp_path, "occupied")
    original = source.read_bytes()
    receipt = _apply(store, manifest)
    _complete_projection(store, receipt.operation_id)
    written = source.read_bytes()
    path = (
        receipt.backup_path.parent / f"{OPERATION}.undo-safety.mp3"
        if safety
        else undo_staging_path(source, OPERATION, source.suffix)
    )
    _occupy(monkeypatch, path, race=race, copy_from=source if safety else receipt.backup_path)
    executor = mutation.MetadataMutationExecutor(event_store=store)
    if safety and not race:
        executor.undo(receipt, operation_id=OPERATION)
        events = store.load_transaction(OPERATION)
        spare = Path(str(events[0].payload["undo_safety"]))
        assert spare != path and spare.parent == path.parent and OPERATION in spare.name
        assert spare.read_bytes() == written
        assert source.read_bytes() == original
    else:
        with pytest.raises(mutation.MetadataMutationError) as failed:
            executor.undo(receipt, operation_id=OPERATION)
        assert str(path) in str(failed.value)
        assert source.read_bytes() == written
        assert executor.latest_undoable_receipt() == receipt
    assert path.read_bytes() == OTHER


@pytest.mark.parametrize("race", [False, True])
@pytest.mark.parametrize("mode", ["apply", "in-place", "moved", "companion"])
def test_rollback_keeps_occupied_names(tmp_path: Path, monkeypatch, mode: str, race: bool) -> None:
    source, safety = tmp_path / "song.mp3", tmp_path / "copy.mp3"
    moved = mode in {"moved", "companion"}
    target = tmp_path / "new.mp3" if moved else source
    target.write_bytes(b"the written file")
    before = _identity(target)
    safety.write_bytes(target.read_bytes())
    if moved:
        target.unlink()
    source.write_bytes(b"the restored file")
    after = _identity(source)
    destinations = {
        "apply": rollback_copy_path(source),
        "in-place": source.parent
        / mutation.bounded_marked_name(
            name=source.name, marker="undo-rollback", parent=source.parent
        ),
        "moved": target,
        "companion": undo_staging_path(target, OPERATION, target.suffix),
    }
    path = destinations[mode]
    _occupy(monkeypatch, path, race=race, copy_from=safety)
    if mode == "apply":
        restored = mutation._restore_from_backup(
            source=source, backup=safety, before=before, current=after
        )
    else:
        restored = mutation._rollback_undo(
            source=source,
            target=target,
            safety=safety,
            before=before,
            after=after,
            moved=moved,
            companion_operation_id=OPERATION if mode == "companion" else None,
        )
    assert not restored
    assert path.read_bytes() == OTHER
    assert source.read_bytes() == b"the restored file"
    assert safety.read_bytes() == b"the written file"


@pytest.mark.parametrize("changed", [False, True])
def test_reuse_checks_the_live_file_after_intent(tmp_path, monkeypatch, changed):
    store, manifest, source = _in_place_manifest(tmp_path, "reuse")
    receipt = _apply(store, manifest)
    _complete_projection(store, receipt.operation_id)
    safety = receipt.backup_path.parent / f"{OPERATION}.undo-safety.mp3"
    written = source.read_bytes()
    safety.write_bytes(written)
    occupied = safety.stat()
    executor = mutation.MetadataMutationExecutor(event_store=store)
    record = executor._record

    def after_intent(*args, **kwargs):
        record(*args, **kwargs)
        if changed and args[2] == "INTENT_RECORDED":
            source.write_bytes(OTHER)

    monkeypatch.setattr(executor, "_record", after_intent)
    if changed:
        with pytest.raises(mutation.MetadataMutationError, match="changed"):
            executor.undo(receipt, operation_id=OPERATION)
        assert source.read_bytes() == OTHER
    else:
        executor.undo(receipt, operation_id=OPERATION)
        assert source.read_bytes() == receipt.backup_path.read_bytes()
    assert os.path.samestat(occupied, safety.stat())
    assert safety.read_bytes() == written


@pytest.mark.parametrize("replace", [False, True])
def test_durable_copy_leaves_a_competing_temporary_file(tmp_path, monkeypatch, replace):
    source = tmp_path / "source.mp3"
    source.write_bytes(b"source")
    destination = tmp_path / "destination.mp3"
    copy = mutation._copy_from_stable_handle
    occupied = []

    def compete(source: Path, temporary: Path, **kwargs):
        if replace:
            copy(source, temporary, **kwargs)
            temporary.rename(tmp_path / "moved.tmp")
        temporary.write_bytes(OTHER)
        occupied.append(temporary)
        if not replace:
            copy(source, temporary, **kwargs)

    monkeypatch.setattr(mutation, "_copy_from_stable_handle", compete)
    with pytest.raises((FileExistsError, mutation.MetadataMutationError)):
        mutation._durable_copy(source, destination)
    assert not destination.exists()
    assert occupied[0].read_bytes() == OTHER


@pytest.mark.parametrize("replace", [False, True])
def test_undo_rechecks_stage_before_using_or_removing_it(tmp_path, monkeypatch, replace):
    store, manifest, source = _in_place_manifest(tmp_path, "changed-stage")
    receipt = _apply(store, manifest)
    _complete_projection(store, receipt.operation_id)
    written = source.read_bytes()
    staged = undo_staging_path(source, OPERATION, source.suffix)
    executor = mutation.MetadataMutationExecutor(event_store=store)
    record = executor._record

    def after_intent(*args, **kwargs):
        record(*args, **kwargs)
        if args[2] == "PROMOTION_INTENT":
            if replace:
                staged.rename(tmp_path / "moved.mp3")
            staged.write_bytes(OTHER)

    monkeypatch.setattr(executor, "_record", after_intent)
    with pytest.raises(mutation.MetadataMutationError):
        executor.undo(receipt, operation_id=OPERATION)
    assert staged.read_bytes() == OTHER
    assert source.read_bytes() == written


@pytest.mark.parametrize("mode", ["in-place", "companion"])
def test_rollback_of_an_undo_uses_its_own_exact_leftover(tmp_path: Path, mode: str) -> None:
    source, safety = tmp_path / "song.mp3", tmp_path / "copy.mp3"
    target = tmp_path / "new.mp3" if mode == "companion" else source
    target.write_bytes(b"the written file")
    before = _identity(target)
    safety.write_bytes(target.read_bytes())
    if mode == "companion":
        target.unlink()
        leftover = undo_staging_path(target, OPERATION, target.suffix)
    else:
        leftover = source.parent / mutation.bounded_marked_name(
            name=source.name, marker="undo-rollback", parent=source.parent
        )
    source.write_bytes(b"the restored file")
    after = _identity(source)
    leftover.write_bytes(safety.read_bytes())
    assert mutation._rollback_undo(
        source=source,
        target=target,
        safety=safety,
        before=before,
        after=after,
        moved=mode == "companion",
        companion_operation_id=OPERATION if mode == "companion" else None,
    )
    assert target.read_bytes() == b"the written file"
    assert not leftover.exists()


def test_a_put_back_says_that_another_file_has_its_name(tmp_path: Path) -> None:
    source, backup = tmp_path / "song.mp3", tmp_path / "backup.mp3"
    source.write_bytes(b"the original")
    before = _identity(source)
    backup.write_bytes(source.read_bytes())
    source.write_bytes(b"the written file")
    rollback_copy_path(source).write_bytes(OTHER)
    notes: list[str] = []
    assert not mutation._restore_from_backup(
        source=source, backup=backup, before=before, current=_identity(source), notes=notes
    )
    assert notes == [mutation.COPY_NAME_TAKEN]
    assert rollback_copy_path(source).read_bytes() == OTHER
