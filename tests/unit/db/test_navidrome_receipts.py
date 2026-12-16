"""Read the changes that a whole scan and restored-date scan must cover."""

from pathlib import Path, PureWindowsPath

import pytest
from sqlalchemy import event
from tests.unit.application.test_artwork_mutation import _PNG, _authorized_executor, _source_mp3
from tests.unit.application.test_filename_rename import _seed_track
from tests.unit.application.test_metadata_mutation import (
    _approve_manifest,
    _complete_projection,
    _decision_id,
    _identity,
    _managed_values,
    _write_source,
)
from tests.unit.db.test_media_server_receipts import (
    ENTRY,
    RUN,
    _artwork_projected,
    _conversion,
    _record_removal,
    database,
)
from tests.unit.db.test_navidrome_scan_state import SCOPE, _settings

from beatneat.application.artwork_mutation import ArtworkMutationError
from beatneat.application.filename_rename import FilenameRenameService
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    MetadataMutationExecutor,
)
from beatneat.application.mutation_plan import MutationAuthorization, build_mutation_manifest
from beatneat.audio.id3_writer import EmbeddedArtwork
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.db.audio_leveling_repository import AudioLevelingStore
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.media_repair_journal import MP2_CONTAINER_SPEC
from beatneat.db.media_server_receipts import media_changes_for_operation
from beatneat.db.plex_repair_journal import NewJournalEvent, RepairJournal

__all__ = ["database"]


def _plan(database):
    from beatneat.db.navidrome_scan_state import read_verified_scan

    return read_verified_scan(database, SCOPE)


def test_a_proven_rename_and_undo_survive_even_if_the_write_notification_was_lost(
    database, tmp_path
):
    _settings(database)
    source = _seed_track(database, tmp_path / "Music")
    service = FilenameRenameService(database)
    preview = service.preview(
        (source,),
        naming_template="{title} - {artist}.mp3",
        include_disc_when_single=False,
        backup_root=tmp_path / "Recovery",
    )
    target = preview.plan.members[0].target_path
    applied = service.execute(preview.plan, confirmation_id=preview.plan.plan_id)
    undo = service.undo(applied.operation_id)
    assert not media_changes_for_operation(database, applied.operation_id)
    plan = _plan(database)
    assert [entry.operation_id for entry in plan.receipts] == [
        applied.operation_id,
        undo.operation_id,
    ]
    first, second = plan.receipts
    assert first.moves == ((str(source), str(target)),)
    assert second.moves == ((str(target), str(source)),)
    assert not (first.restored or second.restored or first.identity_paths or second.identity_paths)


def test_undo_before_a_scan_keeps_both_tags_and_the_restored_folder(database, tmp_path: Path):
    _settings(database)
    library = tmp_path / "Music"
    library.mkdir()
    source = library / "Track.mp3"
    _write_source(source)
    store = FileTransactionEventStore(database)
    manifest = build_mutation_manifest(
        decision_id=_decision_id("reviewed-track"),
        source=_identity(source),
        managed_values=_managed_values(),
        library_root=library,
        target_relative_path=PureWindowsPath(source.name),
        backup_root=tmp_path / "Recovery",
    )
    _approve_manifest(store, manifest)
    executor = MetadataMutationExecutor(event_store=store)
    receipt = executor.apply(
        manifest=manifest,
        authorization=MutationAuthorization(manifest.manifest_id, True, False, "candidate-1"),
    )
    assert not _plan(database).receipts
    _complete_projection(store, receipt.operation_id)
    undone = executor.undo(receipt)
    _complete_projection(store, undone.operation_id)
    assert not media_changes_for_operation(database, receipt.operation_id)
    first, second = _plan(database).receipts
    assert first.changes == second.changes == ((str(source), "modified"),)
    assert first.identity_paths == second.identity_paths == (str(source),)
    assert not first.restored and second.restored == (str(source),)


def test_cover_undo_keeps_its_original_date_without_a_tag_identity_change(database, tmp_path):
    _settings(database)
    source = _source_mp3(tmp_path / "Music" / "Track.mp3")
    store = ArtworkTransactionEventStore(database)
    executor, provenance, authorization, _ = _authorized_executor(tmp_path, source, store=store)
    apply = executor.apply(
        source=source,
        artwork=EmbeddedArtwork(_PNG, "image/png"),
        backup_directory=tmp_path / "Recovery",
        provenance=provenance,
        authorization=authorization,
    )
    _artwork_projected(store, apply.operation_id)
    undo_id = executor.undo(apply.operation_id)
    _artwork_projected(store, undo_id)
    applied, undone = _plan(database).receipts
    assert not applied.identity_paths and not undone.identity_paths
    assert not applied.restored and undone.restored == (str(source),)


def test_earlier_conversion_is_read_in_its_own_direction(database, tmp_path):
    _settings(database)
    source = tmp_path / "Music" / "Track.wav"
    target = source.with_suffix(".flac")
    journal = _conversion(database, source, target, tmp_path / "Recovery", retire_source=True)
    proof = {"size": 12, "sha256": "d" * 64}
    journal.append(NewJournalEvent(ENTRY, "UNDO_STARTED", RUN, str(source), "Undo started", proof))
    journal.append(NewJournalEvent(ENTRY, "UNDONE", RUN, str(source), "Original restored", proof))
    first, second = _plan(database).receipts
    assert first.moves == ((str(source), str(target)),)
    assert second.moves == ((str(target), str(source)),)
    assert not first.restored and second.restored == (str(source),)


def test_an_unverified_change_gives_only_restored_and_possible_identity_paths(database, tmp_path):
    _settings(database)
    source = tmp_path / "Music" / "Track.wav"
    _conversion(
        database,
        source,
        tmp_path / "Recovery" / "Track.flac",
        tmp_path / "Recovery",
        retire_source=True,
    )
    _record_removal(database, tmp_path / "Music" / "Good.mp3", operation_id=RUN)
    failed = next(entry for entry in _plan(database).receipts if entry.operation_id == ENTRY)
    assert failed.unverified and not (failed.changes or failed.moves)
    assert str(source) in failed.restored == failed.identity_paths
    assert len(_plan(database).receipts) == 2


def test_restores_keep_the_removal_and_the_same_path_once_per_commit(database, tmp_path):
    _settings(database)
    source = tmp_path / "Music" / "Track.mp3"
    store = _record_removal(database, source)
    for phase in ("STARTED", "COMPLETED"):
        store.append(
            operation_id=RUN,
            transaction_kind="duplicate_restore",
            event_type=phase,
            source_path=source,
            message="Restore.",
            details={"parent_operation_id": ENTRY} if phase == "COMPLETED" else None,
        )
    first, second = _plan(database).receipts
    assert first.changes == ((str(source), "deleted"),)
    assert second.changes == ((str(source), "created"),)


def test_later_commit_cannot_enter_the_interval_while_verifying_its_receipts(database, tmp_path):
    _settings(database)
    source = tmp_path / "Music" / "Track.wav"
    _conversion(
        database, source, source.with_suffix(".flac"), tmp_path / "Recovery", retire_source=True
    )
    wrote = False

    def later(connection, cursor, statement, parameters, context, many):
        nonlocal wrote
        if (
            not wrote
            and "format_conversion_events" in statement
            and "payload_document" in statement
        ):
            wrote = True
            _record_removal(database, tmp_path / "Music" / "Later.mp3", operation_id=RUN)

    engine = database.kw["bind"]
    event.listen(engine, "before_cursor_execute", later)
    try:
        first = _plan(database)
    finally:
        event.remove(engine, "before_cursor_execute", later)
    assert wrote
    assert [receipt.operation_id for receipt in first.receipts] == [ENTRY]
    assert dict(first.snapshot.positions)["duplicate_recovery_events"] == 0
    assert {entry.operation_id for entry in _plan(database).receipts} == {ENTRY, RUN}


def test_a_rename_wrapper_cannot_replace_missing_filename_proof(database, tmp_path):
    _settings(database)
    path = tmp_path / "Music" / "Track.mp3"
    store = RepairJournal(database, MP2_CONTAINER_SPEC)
    store.append(NewJournalEvent(ENTRY, "STARTED", RUN, str(path), "Starting", {}))
    details = {"target": str(path.with_suffix(".mp2")), "filename_operation_id": "d" * 32}
    store.append(NewJournalEvent(ENTRY, "RENAMED", RUN, str(path), "Renamed", details))
    (receipt,) = _plan(database).receipts
    assert receipt.unverified and not (receipt.changes or receipt.moves)
    assert str(path) in receipt.restored


def test_a_compensated_leveling_album_does_not_block_later_scans(database, tmp_path):
    _settings(database)
    album = AudioLevelingStore(database)
    path = tmp_path / "Music" / "Track.mp3"
    store = _conversion(
        database,
        path,
        path,
        tmp_path / "Recovery",
        retire_source=True,
        write_kind="audio_leveling",
        commit=False,
    )
    other, second_id = path.with_name("Next.mp3"), "e" * 32
    _conversion(
        database,
        other,
        other,
        tmp_path / "Recovery",
        retire_source=True,
        write_kind="audio_leveling",
        commit=False,
        operation_id=second_id,
    )
    album.register_album(ENTRY, RUN, (ENTRY, second_id))
    store.append(
        NewJournalEvent(
            ENTRY, "COMMITTED", RUN, str(path), "Leveled", {"size": 12, "sha256": "d" * 64}
        )
    )
    store.append(NewJournalEvent(second_id, "FAILED", RUN, str(other), "Failed", {}))
    album.advance_album(ENTRY, prior="pending", state="aborting")
    proof = {"size": 12, "sha256": "d" * 64, "leveling_album_compensation": ENTRY}
    store.append(NewJournalEvent(ENTRY, "UNDO_STARTED", RUN, str(path), "Undo started", proof))
    store.append(NewJournalEvent(ENTRY, "UNDONE", RUN, str(path), "Original restored", proof))
    assert all(receipt.unverified for receipt in _plan(database).receipts)
    album.advance_album(ENTRY, prior="aborting", state="aborted")
    first, second = _plan(database).receipts
    assert first.changes == second.changes == ((str(path), "modified"),)
    assert second.restored == (str(path),)
    assert not media_changes_for_operation(database, ENTRY)


def test_rolled_back_cover_needs_a_reread_after_possible_promotion(database, tmp_path, monkeypatch):
    _settings(database)
    source = _source_mp3(tmp_path / "Music" / "Track.mp3")
    store = ArtworkTransactionEventStore(database)
    executor, provenance, authorization, _ = _authorized_executor(tmp_path, source, store=store)
    append = store.append

    def interrupt(**kwargs):
        if kwargs["event_type"] == "FILESYSTEM_COMMITTED":
            raise ValueError("Stopped after promotion")
        return append(**kwargs)

    monkeypatch.setattr(store, "append", interrupt)
    with pytest.raises(ArtworkMutationError):
        executor.apply(
            source=source,
            artwork=EmbeddedArtwork(_PNG, "image/png"),
            backup_directory=tmp_path / "Recovery",
            provenance=provenance,
            authorization=authorization,
        )
    assert store.list_recent(limit=1)[0].event_type == "ROLLED_BACK"
    (receipt,) = _plan(database).receipts
    assert receipt.restored == (str(source),)
    assert not receipt.identity_paths


def test_a_rolled_back_undo_may_have_shown_the_old_tags(database, tmp_path, monkeypatch):
    _settings(database)
    library = tmp_path / "Music"
    library.mkdir()
    source = library / "Track.mp3"
    _write_source(source)
    store = FileTransactionEventStore(database)
    manifest = build_mutation_manifest(
        decision_id=_decision_id("reviewed-track"),
        source=_identity(source),
        managed_values=_managed_values(),
        library_root=library,
        target_relative_path=PureWindowsPath(source.name),
        backup_root=tmp_path / "Recovery",
    )
    _approve_manifest(store, manifest)
    executor = MetadataMutationExecutor(event_store=store)
    receipt = executor.apply(
        manifest=manifest,
        authorization=MutationAuthorization(manifest.manifest_id, True, False, "candidate-1"),
    )
    _complete_projection(store, receipt.operation_id)
    append = store.append

    def interrupt(**kwargs):
        if kwargs["event_type"] == "FILESYSTEM_COMMITTED":
            raise RuntimeError("Stopped after promotion")
        return append(**kwargs)

    monkeypatch.setattr(store, "append", interrupt)
    with pytest.raises(MetadataMutationError):
        executor.undo(receipt)
    assert store.list_recent(limit=1)[0].event_type == "RECOVERED_NOT_PROMOTED"
    _, undo = _plan(database).receipts
    assert undo.restored == undo.identity_paths == (str(source),)
