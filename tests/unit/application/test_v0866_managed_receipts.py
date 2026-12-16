"""A managed path changes where we check the bytes, never what the receipt proves."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path, PureWindowsPath

import pytest
from tests.unit.application import test_artwork_mutation as covers
from tests.unit.application import test_metadata_mutation as tags

from beatneat import platform_paths
from beatneat.application import artwork_mutation, artwork_recovery, file_recovery
from beatneat.application import metadata_mutation as metadata
from beatneat.application.mutation_plan import MutationAuthorization, build_mutation_manifest
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.file_transaction_repository import FileTransactionEventStore


def _read_from_active_root(former: Path, current: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Stand in for the proof of identity checked at startup. No library is moved.
    def admitted(path: Path) -> Path:
        return current / path.relative_to(former) if path.is_relative_to(former) else path

    monkeypatch.setattr(platform_paths, "managed_path", admitted, raising=False)


def _only_current_backup(backup: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    former = backup.parent.parent
    current = former.with_name("current")
    physical = current / backup.relative_to(former)
    physical.parent.mkdir(parents=True)
    physical.write_bytes(backup.read_bytes())
    backup.unlink()
    backup.parent.rmdir()
    former.rmdir()
    former.write_text("Use the current folder", encoding="utf-8")
    _read_from_active_root(former, current, monkeypatch)
    return physical


def test_metadata_restart_and_undo_keep_manifest_and_parent_authority(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path.resolve()
    track = root / "library" / "song.mp3"
    tags._write_source(track)
    original = track.read_bytes()
    store = FileTransactionEventStore(create_session_factory(create_database(root / "events.db")))
    manifest = build_mutation_manifest(
        decision_id=tags._decision_id("decision-1"),
        source=tags._identity(track),
        managed_values=tags._managed_values(),
        library_root=track.parent,
        target_relative_path=PureWindowsPath(track.name),
        backup_root=root / "former",
    )
    tags._approve_manifest(store, manifest)
    executor = metadata.MetadataMutationExecutor(event_store=store)
    receipt = executor.apply(
        manifest=manifest,
        authorization=MutationAuthorization(manifest.manifest_id, True, False, "candidate-1"),
    )
    tags._complete_projection(store, receipt.operation_id)
    event = store.load_transaction(receipt.operation_id)[-1]
    physical = _only_current_backup(receipt.backup_path, monkeypatch)
    assert executor.latest_undoable_receipt() == receipt
    assert file_recovery._validated_payload(event)[2] == physical
    substituted = replace(event, payload={**event.payload, "backup": str(physical)})
    with pytest.raises(ValueError, match="immutable manifest"):
        file_recovery._validated_payload(substituted)
    with pytest.raises(metadata.MetadataMutationError, match="durable committed Apply evidence"):
        executor.undo(replace(receipt, backup_path=physical))
    physical.write_bytes(b"!" * len(original))
    with pytest.raises(metadata.MetadataMutationError, match="backup changed"):
        metadata.receipt_from_event(event)
    physical.write_bytes(original)
    undo = executor.undo(receipt)
    assert track.read_bytes() == original
    assert store.load_transaction(receipt.operation_id)[-1].payload == event.payload
    intent = store.load_transaction(undo.operation_id)[0].payload
    assert intent["backup"] == str(receipt.backup_path)
    assert Path(str(intent["undo_safety"])).parent == receipt.backup_path.parent
    assert (root / "former").is_file()


def test_artwork_restart_and_undo_preserve_evidence_and_reject_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path.resolve()
    track = covers._source_mp3(root / "library" / "song.mp3")
    original = track.read_bytes()
    executor, provenance, authorization, store = covers._authorized_executor(root, track)
    receipt = executor.apply(
        source=track,
        artwork=covers.EmbeddedArtwork(covers._PNG, "image/png"),
        backup_directory=root / "former",
        provenance=provenance,
        authorization=authorization,
    )
    covers._finalize_projection(store, receipt.operation_id)
    event = store.list_events(receipt.operation_id)[-1]
    physical = _only_current_backup(receipt.backup_path, monkeypatch)
    assert artwork_mutation.receipt_from_committed_event(event).backup_path == receipt.backup_path
    assert artwork_recovery._validated_payload(event)[1] == physical
    physical.write_bytes(b"!" * len(original))
    with pytest.raises(artwork_mutation.ArtworkMutationError, match="backup no longer matches"):
        artwork_mutation.receipt_from_committed_event(event)
    physical.write_bytes(original)
    undo_id = executor.undo(receipt.operation_id)
    assert track.read_bytes() == original
    assert store.list_events(receipt.operation_id)[-1].payload == event.payload
    intent = store.list_events(undo_id)[0].payload
    assert Path(str(intent["backup_path"])).parent.parent == receipt.backup_path.parent
    assert (root / "former").is_file()
