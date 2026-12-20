"""0.8.65: a batch that stops says which file and why, and keeps what it had written.

Production, 2026-12-06: a Bulk Apply of 48 files stopped at its 37th. It began putting the 36
written files back, the seventh put-back failed without a recorded reason, and the batch closed
"recovery required" with 30 files written, 6 put back and 11 never started. Now a file that
cannot be put back is named with its reason, and a stopped Bulk Apply keeps the
files it wrote and sets only the problem file aside.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath
from uuid import NAMESPACE_URL, uuid5

import pytest
from mutagen.id3 import ID3, TIT2, TPE1
from sqlalchemy import select

import beatneat.application.metadata_mutation as mutation_module
from beatneat.application import apply_failure_text as text
from beatneat.application.bulk_file_recovery import recover_bulk_file_transactions
from beatneat.application.bulk_metadata_mutation import (
    BulkMetadataMutationError,
    BulkMetadataMutationExecutor,
    BulkMutationAuthorization,
    BulkMutationMember,
    BulkMutationPlan,
)
from beatneat.application.failure_detail import FAILURE_KEY
from beatneat.application.file_projection import FileProjectionService
from beatneat.application.file_recovery import recover_file_transactions
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    MetadataMutationExecutor,
)
from beatneat.application.mutation_plan import (
    MutationAuthorization,
    SourceIdentity,
    bind_mutation_playlists,
    build_mutation_manifest,
)
from beatneat.application.recovery_attention import (
    RecoveryAttentionReport,
    RecoveryAttentionService,
)
from beatneat.audio.id3_writer import ManagedID3Values
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import (
    IdentificationCandidateModel,
    InventoryRecordModel,
    ReviewDecisionModel,
)
from beatneat.db.review_execution_repository import ReviewExecutionSnapshotRepository
from beatneat.ui.job_surface_controller import transaction_detail

# --- D: a file that cannot be put back is named, with its Undo and the reason -------------


def test_a_put_back_that_fails_is_named_with_its_reason_in_both_journals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory, plan = _plan(tmp_path, count=3)
    file_store = FileTransactionEventStore(session_factory)
    bulk_store = BulkFileTransactionEventStore(session_factory)
    _fail_member(monkeypatch, 2, OSError(28, "No space left on device"))

    def no_room(_source: Path, _destination: Path) -> None:
        raise OSError(28, "No space left on device")

    # Putting a file back starts with a safety copy of the written file.
    monkeypatch.setattr(mutation_module, "_durable_copy", no_room)

    with pytest.raises(BulkMetadataMutationError) as raised:
        _executor(session_factory).apply(plan=plan, authorization=_authorize(plan))

    error = raised.value
    assert error.compensated is False and error.stopped is None
    sentence = (
        "File 2 of 3, song-1.mp3, could not be put back because the file system refused a "
        "step of the write."
    )
    assert str(error).endswith(sentence)
    terminal = bulk_store.load_transaction(str(error.operation_id))[-1]
    assert terminal.event_type == "RECOVERY_REQUIRED"
    assert terminal.payload["error_message"] == str(error)
    # Activity and Recent jobs show the batch's sentence, which names the put-back.
    assert transaction_detail(terminal.payload) == str(error)
    put_back = terminal.payload["put_back_failure"]
    assert isinstance(put_back, dict)
    compensation_ids = terminal.payload["compensation_operation_ids"]
    assert isinstance(compensation_ids, list)
    assert put_back["member_index"] == 1 and put_back["member_position"] == 2
    assert put_back["member_name"] == "song-1.mp3"
    assert put_back["undo_operation_id"] == compensation_ids[1]
    assert put_back["error_reason"] == "the file system refused a step of the write"
    detail = put_back["error_detail"]
    assert isinstance(detail, dict) and detail["step"] == "create_safety_copy"
    # The file's own Undo journal keeps the same reason.
    undo_events = file_store.load_transaction(str(put_back["undo_operation_id"]))
    assert undo_events[-1].event_type == "RECOVERED_NOT_PROMOTED"
    assert undo_events[-1].payload[FAILURE_KEY] == detail
    assert transaction_detail(undo_events[-1].payload) == (
        "The file system refused a step of the write."
    )


def test_a_bulk_undo_that_stops_names_the_file_and_the_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory, plan = _plan(tmp_path, count=3)
    executor = _executor(session_factory)
    receipt = executor.apply(plan=plan, authorization=_authorize(plan))
    real_copy = mutation_module._durable_copy
    copies = {"count": 0}

    def no_room_for_the_second_file(source: Path, destination: Path) -> None:
        copies["count"] += 1
        if copies["count"] > 2:  # each put-back makes two copies; the first file succeeds
            raise OSError(28, "No space left on device")
        real_copy(source, destination)

    monkeypatch.setattr(mutation_module, "_durable_copy", no_room_for_the_second_file)

    with pytest.raises(BulkMetadataMutationError) as raised:
        executor.undo(receipt)

    error = raised.value
    assert str(error) == (
        "Bulk Undo stopped; completed restores remain safe and recovery evidence was "
        "preserved. File 2 of 3, song-1.mp3, could not be put back because the file system "
        "refused a step of the write."
    )
    assert error.failed_member_index == 1 and error.failed_member_name == "song-1.mp3"
    terminal = BulkFileTransactionEventStore(session_factory).load_transaction(
        str(error.operation_id)
    )[-1]
    assert terminal.event_type == "RECOVERY_REQUIRED"
    assert terminal.payload["error_message"] == str(error)
    put_back = terminal.payload["put_back_failure"]
    assert isinstance(put_back, dict)
    assert put_back["member_operation_id"] == receipt.member_receipts[1].operation_id
    undo_ids = terminal.payload["undo_operation_ids"]
    assert isinstance(undo_ids, list) and put_back["undo_operation_id"] == undo_ids[1]


# --- G: a stopped batch keeps the written files and sets the problem file aside -----------


def test_a_stopped_batch_keeps_the_written_files_and_sets_one_aside(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory, plan = _plan(tmp_path, count=5, renamed=frozenset({0, 2}))
    originals = [member.manifest.source.path.read_bytes() for member in plan.members]
    file_store = FileTransactionEventStore(session_factory)
    bulk_store = BulkFileTransactionEventStore(session_factory)
    _fail_member(
        monkeypatch, 2, MetadataMutationError("The source changed.", kind=text.SOURCE_CHANGED)
    )

    with pytest.raises(BulkMetadataMutationError) as raised:
        _executor(session_factory).apply(
            plan=plan, authorization=_authorize(plan), when_stopped="keep_written"
        )

    error = raised.value
    stopped = error.stopped
    assert stopped is not None and stopped.operation_id == error.operation_id
    assert error.compensated is False and error.completed_members == 2
    assert error.approvals_to_renew == ()
    assert str(error) == (
        "Bulk Apply stopped at file 3 of 5, song-2.mp3: the file changed after the preview, "
        "so nothing was written for it. The 2 files already written stay written. Rescan it "
        "and approve it again. The 2 files after it were not started; their approvals stay, "
        "so they can be applied again."
    )
    assert text.is_plain_failure(str(error))

    # The files already written stay written, each under its new name, with its own Undo.
    first, second = stopped.kept
    assert [receipt.source_path for receipt in stopped.kept] == [
        plan.members[0].manifest.source.path,
        plan.members[1].manifest.source.path,
    ]
    assert first.target_path == plan.members[0].manifest.target_path
    assert first.target_path.name == "song-0 new.mp3" and first.target_path.is_file()
    assert not first.source_path.exists()
    assert second.target_path == second.source_path
    assert str(ID3(second.target_path)["TIT2"]) == "Reviewed title"
    assert stopped.kept_moves == ((first.source_path, first.target_path),)
    for receipt in stopped.kept:
        assert file_store.load_transaction(receipt.operation_id)[-1].event_type == "COMMITTED"
    assert _review_state(session_factory, first.target_path) not in {None, "approved"}

    # Only the problem file is set aside, with its reason; nothing was written for it.
    set_aside = stopped.set_aside
    assert (set_aside.index, set_aside.name, set_aside.state) == (2, "song-2.mp3", "unchanged")
    assert set_aside.reason == "the file changed after the preview"
    assert set_aside.source_path == plan.members[2].manifest.source.path
    assert set_aside.target_path == plan.members[2].manifest.target_path
    assert error.failed_member_index == 2 and error.failed_member_name == "song-2.mp3"
    assert error.failed_member_operation_id == set_aside.operation_id
    assert set_aside.source_path.read_bytes() == originals[2]
    assert not set_aside.target_path.exists()

    # The files after it were never started and stay approved.
    assert stopped.not_started == (3, 4)
    for index in (2, 3, 4):
        source = plan.members[index].manifest.source.path
        assert source.read_bytes() == originals[index]
        assert _review_state(session_factory, source) == "approved"

    # Nothing was put back, and the batch is closed at once with the right counts.
    events = bulk_store.load_transaction(str(error.operation_id))
    assert [event.event_type for event in events] == [
        "INTENT_RECORDED",
        "MEMBER_COMMITTED",
        "MEMBER_COMMITTED",
        "RECOVERY_REQUIRED",
    ]
    payload = events[-1].payload
    assert payload["recovery_resolution"] == "settled_partial"
    assert (
        payload["written_member_count"],
        payload["put_back_member_count"],
        payload["not_started_member_count"],
    ) == (2, 0, 3)
    assert payload["error_message"] == str(error)
    assert payload["stopped"] == {
        "mode": "keep_written",
        "set_aside": set_aside.document(),
        "kept_member_count": 2,
        "not_started_member_count": 2,
    }
    assert stopped.document()["set_aside"] == set_aside.document()
    assert all(
        event.transaction_kind == "file_apply" for event in file_store.list_recent(limit=100)
    )
    assert _attention(session_factory).items == ()

    # A kept file is undone by itself.
    MetadataMutationExecutor(event_store=file_store).undo(second)
    assert second.source_path.read_bytes() == originals[1]


def test_a_batch_stopped_at_its_first_file_wrote_nothing_and_says_so(
    tmp_path: Path,
) -> None:
    session_factory, plan = _plan(tmp_path, count=3)
    first = plan.members[0].manifest.source.path
    first.write_bytes(first.read_bytes() + b"changed after the preview")

    with pytest.raises(BulkMetadataMutationError) as raised:
        _executor(session_factory).apply(
            plan=plan, authorization=_authorize(plan), when_stopped="keep_written"
        )

    error = raised.value
    assert error.stopped is not None and error.stopped.kept == ()
    assert error.stopped.set_aside.state == "unchanged"
    assert error.stopped.not_started == (1, 2)
    assert str(error).startswith(
        "Nothing was written: Bulk Apply stopped at file 1 of 3, song-0.mp3, because the "
        "file changed after the preview."
    )
    head = BulkFileTransactionEventStore(session_factory).load_transaction(str(error.operation_id))[
        -1
    ]
    assert head.payload["recovery_resolution"] == "settled_partial"
    assert head.payload["written_member_count"] == 0
    assert _attention(session_factory).items == ()


def test_a_file_whose_own_write_was_rolled_back_is_set_aside_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory, plan = _plan(tmp_path, count=3, renamed=frozenset({1}))
    original = plan.members[1].manifest.source.path.read_bytes()
    _fail_commit_record_once(monkeypatch)

    with pytest.raises(BulkMetadataMutationError) as raised:
        _executor(session_factory, skip_commit_failures=1).apply(
            plan=plan, authorization=_authorize(plan), when_stopped="keep_written"
        )

    stopped = raised.value.stopped
    assert stopped is not None and len(stopped.kept) == 1
    assert stopped.set_aside.index == 1 and stopped.set_aside.state == "unchanged"
    file_store = FileTransactionEventStore(session_factory)
    member_events = file_store.load_transaction(stopped.set_aside.operation_id)
    assert member_events[-1].event_type == "RECOVERED_NOT_PROMOTED"
    assert stopped.set_aside.source_path.read_bytes() == original
    assert not stopped.set_aside.target_path.exists()
    assert _attention(session_factory).items == ()


def test_a_file_that_is_provably_finished_is_treated_as_written_and_the_batch_goes_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The 2026-12-06 shape: the new file holds the approved bytes, the original is gone
    and the backup holds the original, but the write raised and could not be rolled back."""

    session_factory, plan = _plan(tmp_path, count=3, renamed=frozenset({1}))
    _fail_commit_record_once(monkeypatch)
    monkeypatch.setattr(mutation_module, "_rollback_apply", lambda **_kwargs: False)

    receipt = _executor(session_factory, skip_commit_failures=1).apply(
        plan=plan, authorization=_authorize(plan), when_stopped="keep_written"
    )

    assert len(receipt.member_receipts) == 3
    renamed = receipt.member_receipts[1]
    assert renamed.target_path.is_file() and not renamed.source_path.exists()
    file_store = FileTransactionEventStore(session_factory)
    types = [event.event_type for event in file_store.load_transaction(renamed.operation_id)]
    assert "RECOVERY_REQUIRED" in types and types[-1] == "COMMITTED"
    batch = BulkFileTransactionEventStore(session_factory).load_transaction(receipt.operation_id)
    assert [event.event_type for event in batch] == [
        "INTENT_RECORDED",
        "MEMBER_COMMITTED",
        "MEMBER_COMMITTED",
        "MEMBER_COMMITTED",
        "COMMITTED",
    ]
    assert _attention(session_factory).items == ()


def test_a_file_left_in_doubt_is_set_aside_for_recovery_and_the_batch_waits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory, plan = _plan(tmp_path, count=3)
    doubtful = plan.members[1].manifest.source.path
    _fail_commit_record_once(monkeypatch)

    def rollback_that_leaves_unknown_bytes(**_kwargs: object) -> bool:
        doubtful.write_bytes(b"neither the original nor the approved bytes")
        return False

    monkeypatch.setattr(mutation_module, "_rollback_apply", rollback_that_leaves_unknown_bytes)

    with pytest.raises(BulkMetadataMutationError) as raised:
        _executor(session_factory, skip_commit_failures=1).apply(
            plan=plan, authorization=_authorize(plan), when_stopped="keep_written"
        )

    error = raised.value
    stopped = error.stopped
    assert stopped is not None and len(stopped.kept) == 1
    assert stopped.set_aside.index == 1 and stopped.set_aside.state == "needs_recovery"
    assert "That file needs recovery" in str(error)
    assert "The file already written stays written." in str(error)
    head = BulkFileTransactionEventStore(session_factory).load_transaction(str(error.operation_id))[
        -1
    ]
    assert head.event_type == "RECOVERY_REQUIRED"
    assert "recovery_resolution" not in head.payload
    # Both the file and its batch are listed until the file is settled.
    listed = {item.operation_id for item in _attention(session_factory).items}
    assert listed == {stopped.set_aside.operation_id, str(error.operation_id)}


def test_a_file_written_but_not_yet_in_the_library_is_kept_and_named(
    tmp_path: Path,
) -> None:
    session_factory, plan = _plan(tmp_path, count=3, renamed=frozenset({1}))
    projection = FileProjectionService(session_factory=session_factory)
    calls = {"count": 0}

    def library_busy_for_the_second_file(operation_id: str) -> None:
        calls["count"] += 1
        if calls["count"] == 2:
            raise RuntimeError("The Library could not be updated.")
        projection.project(operation_id)

    executor = BulkMetadataMutationExecutor(
        event_store=BulkFileTransactionEventStore(session_factory),
        file_event_store=FileTransactionEventStore(session_factory),
        project=library_busy_for_the_second_file,
    )

    with pytest.raises(BulkMetadataMutationError) as raised:
        executor.apply(plan=plan, authorization=_authorize(plan), when_stopped="keep_written")

    error = raised.value
    stopped = error.stopped
    assert stopped is not None and len(stopped.kept) == 2
    assert stopped.set_aside.state == "written"
    assert stopped.kept[-1].operation_id == stopped.set_aside.operation_id
    assert stopped.kept[-1].target_path.is_file()
    assert stopped.kept_moves == ((stopped.kept[-1].source_path, stopped.kept[-1].target_path),)
    assert stopped.not_started == (2,)
    assert str(error).startswith("Bulk Apply stopped after writing file 2 of 3, song-1.mp3: ")
    assert "The 2 files written stay written." in str(error)
    head = BulkFileTransactionEventStore(session_factory).load_transaction(str(error.operation_id))[
        -1
    ]
    assert "recovery_resolution" not in head.payload


def test_a_batch_whose_files_need_the_whole_batch_s_undo_still_puts_them_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory, plan = _plan(tmp_path, count=3)
    originals = [member.manifest.source.path.read_bytes() for member in plan.members]
    _fail_member(
        monkeypatch, 2, MetadataMutationError("The source changed.", kind=text.SOURCE_CHANGED)
    )
    monkeypatch.setattr(
        BulkMetadataMutationExecutor, "_has_its_own_undo", lambda _self, _receipt: False
    )

    with pytest.raises(BulkMetadataMutationError) as raised:
        _executor(session_factory).apply(
            plan=plan, authorization=_authorize(plan), when_stopped="keep_written"
        )

    error = raised.value
    assert error.stopped is None and error.compensated is True
    assert "were put back from their verified backups" in str(error)
    for member, original in zip(plan.members, originals, strict=True):
        assert member.manifest.source.path.read_bytes() == original


def test_a_file_whose_playlist_update_is_shared_has_no_undo_of_its_own(
    tmp_path: Path,
) -> None:
    session_factory, plan = _plan(tmp_path, count=2, renamed=frozenset({0}))
    executor = _executor(session_factory)
    member = plan.members[0]
    receipt = MetadataMutationExecutor(
        event_store=FileTransactionEventStore(session_factory)
    ).apply(
        manifest=member.manifest,
        authorization=MutationAuthorization(
            member.manifest.manifest_id, True, True, member.review_candidate_id
        ),
    )

    assert executor._has_its_own_undo(receipt) is True
    shared = replace(
        receipt, manifest=bind_mutation_playlists(receipt.manifest, (), bulk_undo=True)
    )
    assert shared.manifest.playlist_bulk_undo is True
    assert executor._has_its_own_undo(shared) is False


def test_the_default_still_puts_every_written_file_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory, plan = _plan(tmp_path, count=3, renamed=frozenset({0}))
    originals = [member.manifest.source.path.read_bytes() for member in plan.members]
    _fail_member(
        monkeypatch, 2, MetadataMutationError("The source changed.", kind=text.SOURCE_CHANGED)
    )

    with pytest.raises(BulkMetadataMutationError) as raised:
        _executor(session_factory).apply(plan=plan, authorization=_authorize(plan))

    assert raised.value.stopped is None and raised.value.compensated is True
    for member, original in zip(plan.members, originals, strict=True):
        assert member.manifest.source.path.read_bytes() == original
        assert not (
            member.manifest.requires_source_removal and member.manifest.target_path.exists()
        )


def test_an_unknown_choice_for_a_stopped_batch_is_refused(tmp_path: Path) -> None:
    session_factory, plan = _plan(tmp_path, count=2)

    with pytest.raises(ValueError, match="put_back or keep_written"):
        _executor(session_factory).apply(
            plan=plan,
            authorization=_authorize(plan),
            when_stopped="keep_some",  # type: ignore[arg-type]
        )


# --- F: a stopped batch is settled, with the right counts ---------------------------------


def test_start_up_settles_a_stopped_batch_and_counts_what_became_of_each_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The 2026-12-06 batch in small: the file that stopped it was in fact finished, two
    files were put back, a third put-back failed, and the rest never started."""

    session_factory, error = _batch_that_stopped_while_putting_files_back(tmp_path, monkeypatch)
    file_store = FileTransactionEventStore(session_factory)
    bulk_store = BulkFileTransactionEventStore(session_factory)
    batch_id = str(error.operation_id)
    assert bulk_store.load_transaction(batch_id)[-1].event_type == "RECOVERY_REQUIRED"
    open_batch = next(
        item for item in _attention(session_factory).items if item.category == "batch"
    )
    assert open_batch.resolution_options == ("open_in_review",)
    projection = FileProjectionService(session_factory=session_factory)

    # A start: the two file records first, then what the library shows, then the batch.
    recover_file_transactions(file_store)
    projection.recover_pending()
    summary = recover_bulk_file_transactions(
        event_store=bulk_store, file_event_store=file_store, project=projection.project
    )

    assert summary.settled == 1
    head = bulk_store.load_transaction(batch_id)[-1]
    assert head.event_type == "RECOVERY_REQUIRED"
    assert head.payload["recovery_resolution"] == "settled_partial"
    assert (
        head.payload["written_member_count"],
        head.payload["put_back_member_count"],
        head.payload["not_started_member_count"],
    ) == (4, 2, 2)
    assert head.payload["committed_member_count"] == 4
    assert _attention(session_factory).items == ()

    # The next start finds nothing left to do.
    events_before = len(bulk_store.load_transaction(batch_id))
    again = recover_bulk_file_transactions(
        event_store=bulk_store, file_event_store=file_store, project=projection.project
    )
    assert again.settled == 0
    assert len(bulk_store.load_transaction(batch_id)) == events_before


def test_reconcile_inventory_settles_a_stopped_batch_selected_with_its_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory, error = _batch_that_stopped_while_putting_files_back(tmp_path, monkeypatch)
    batch_id = str(error.operation_id)
    service = RecoveryAttentionService(
        file_store=FileTransactionEventStore(session_factory),
        artwork_store=ArtworkTransactionEventStore(session_factory),
        bulk_store=BulkFileTransactionEventStore(session_factory),
    )
    projection = FileProjectionService(session_factory=session_factory)
    listed = [item.operation_id for item in service.inspect().items]
    assert batch_id in listed and len(listed) == 3

    # Alone, the batch waits for its files.
    alone = service.reconcile_inventory(
        (batch_id,), project_file=projection.project, project_artwork=lambda _id: None
    )
    assert alone.blocked == 1
    assert alone.items[0].detail.startswith("A file of this batch still needs recovery")

    # Selected with its files (the batch first), everything is closed in one go.
    together = service.reconcile_inventory(
        (batch_id, *(value for value in listed if value != batch_id)),
        project_file=projection.project,
        project_artwork=lambda _id: None,
    )

    assert together.reconciled == 3
    assert together.items[0].operation_id == batch_id
    assert together.items[0].resolution == "settled_partial"
    assert together.items[0].detail == (
        "The stopped batch was closed: 4 written, 2 put back, 2 not started. Each written "
        "file keeps its own Undo; no media file was written."
    )
    assert service.inspect().items == ()


def test_a_batch_waiting_for_the_library_is_settled_at_the_next_start(tmp_path: Path) -> None:
    session_factory, plan = _plan(tmp_path, count=3)
    projection = FileProjectionService(session_factory=session_factory)
    calls = {"count": 0}

    def library_busy_for_the_second_file(operation_id: str) -> None:
        calls["count"] += 1
        if calls["count"] == 2:
            raise RuntimeError("The Library could not be updated.")
        projection.project(operation_id)

    file_store = FileTransactionEventStore(session_factory)
    bulk_store = BulkFileTransactionEventStore(session_factory)
    with pytest.raises(BulkMetadataMutationError) as raised:
        BulkMetadataMutationExecutor(
            event_store=bulk_store,
            file_event_store=file_store,
            project=library_busy_for_the_second_file,
        ).apply(plan=plan, authorization=_authorize(plan), when_stopped="keep_written")
    batch_id = str(raised.value.operation_id)
    assert "recovery_resolution" not in bulk_store.load_transaction(batch_id)[-1].payload

    recover_file_transactions(file_store)
    projection.recover_pending()
    summary = recover_bulk_file_transactions(
        event_store=bulk_store, file_event_store=file_store, project=projection.project
    )

    assert summary.settled == 1
    head = bulk_store.load_transaction(batch_id)[-1]
    assert (
        head.payload["written_member_count"],
        head.payload["put_back_member_count"],
        head.payload["not_started_member_count"],
    ) == (2, 0, 1)
    # What stopped the batch stays on its record.
    assert isinstance(head.payload["stopped"], dict)
    assert _attention(session_factory).items == ()
    second = plan.members[1].manifest.source.path
    assert _review_state(session_factory, second) not in {None, "approved"}


def test_a_batch_with_a_file_still_in_doubt_is_left_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory, plan = _plan(tmp_path, count=3)
    doubtful = plan.members[1].manifest.source.path
    _fail_commit_record_once(monkeypatch)

    def rollback_that_leaves_unknown_bytes(**_kwargs: object) -> bool:
        doubtful.write_bytes(b"neither the original nor the approved bytes")
        return False

    monkeypatch.setattr(mutation_module, "_rollback_apply", rollback_that_leaves_unknown_bytes)
    with pytest.raises(BulkMetadataMutationError) as raised:
        _executor(session_factory, skip_commit_failures=1).apply(
            plan=plan, authorization=_authorize(plan), when_stopped="keep_written"
        )
    file_store = FileTransactionEventStore(session_factory)
    bulk_store = BulkFileTransactionEventStore(session_factory)
    projection = FileProjectionService(session_factory=session_factory)

    recover_file_transactions(file_store)
    projection.recover_pending()
    summary = recover_bulk_file_transactions(
        event_store=bulk_store, file_event_store=file_store, project=projection.project
    )

    assert summary.settled == 0
    head = bulk_store.load_transaction(str(raised.value.operation_id))[-1]
    assert "recovery_resolution" not in head.payload
    assert doubtful.read_bytes() == b"neither the original nor the approved bytes"


# --- helpers --------------------------------------------------------------------------------


def _executor(
    session_factory: SessionFactory, *, skip_commit_failures: int = 0
) -> BulkMetadataMutationExecutor:
    """A batch executor with the real Library projection. ``skip_commit_failures`` says how
    many files are written before ``_fail_commit_record_once`` strikes (it fails the next)."""

    _COMMIT_FAILURE["skip"] = skip_commit_failures
    return BulkMetadataMutationExecutor(
        event_store=BulkFileTransactionEventStore(session_factory),
        file_event_store=FileTransactionEventStore(session_factory),
        project=FileProjectionService(session_factory=session_factory).project,
    )


_COMMIT_FAILURE = {"skip": 0, "armed": 0}


def _fail_commit_record_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make recording one file's completed write fail, once (after the files to skip)."""

    real_append = FileTransactionEventStore.append
    _COMMIT_FAILURE["armed"] = 1

    def fail_once(self: FileTransactionEventStore, **kwargs):  # type: ignore[no-untyped-def]
        if (
            kwargs["transaction_kind"] == "file_apply"
            and kwargs["event_type"] == "FILESYSTEM_COMMITTED"
            and _COMMIT_FAILURE["armed"]
        ):
            if _COMMIT_FAILURE["skip"]:
                _COMMIT_FAILURE["skip"] -= 1
            else:
                _COMMIT_FAILURE["armed"] = 0
                raise RuntimeError("injected commit-record failure")
        return real_append(self, **kwargs)

    monkeypatch.setattr(FileTransactionEventStore, "append", fail_once)


def _batch_that_stopped_while_putting_files_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[SessionFactory, BulkMetadataMutationError]:
    """Eight files, written the way every batch was before 0.8.65 (files put back on a stop).

    File 6 (a rename) is finished on disk, but recording it failed and so did its rollback:
    it needs recovery. The batch puts files 5 and 4 back; putting file 3 back fails and that
    Undo needs recovery too. Files 1 to 3 stay written; files 7 and 8 never start.
    """

    session_factory, plan = _plan(tmp_path, count=8, renamed=frozenset({5}))
    with monkeypatch.context() as failing:
        _fail_commit_record_once(failing)
        failing.setattr(mutation_module, "_rollback_apply", lambda **_kwargs: False)
        failing.setattr(mutation_module, "_rollback_undo", lambda **_kwargs: False)
        real_copy = mutation_module._durable_copy
        copies = {"count": 0}

        def no_room_for_the_third_put_back(source: Path, destination: Path) -> None:
            copies["count"] += 1
            if copies["count"] > 4:  # two copies for each file put back
                raise OSError(28, "No space left on device")
            real_copy(source, destination)

        failing.setattr(mutation_module, "_durable_copy", no_room_for_the_third_put_back)
        with pytest.raises(BulkMetadataMutationError) as raised:
            _executor(session_factory, skip_commit_failures=5).apply(
                plan=plan, authorization=_authorize(plan)
            )
    error = raised.value
    assert error.compensated is False and error.failed_member_index == 5
    return session_factory, error


def _attention(session_factory: SessionFactory) -> RecoveryAttentionReport:
    return RecoveryAttentionService(
        file_store=FileTransactionEventStore(session_factory),
        artwork_store=ArtworkTransactionEventStore(session_factory),
        bulk_store=BulkFileTransactionEventStore(session_factory),
    ).inspect()


def _fail_member(monkeypatch: pytest.MonkeyPatch, index: int, error: Exception) -> None:
    """Make the Apply of the plan's member ``index`` (0-based) raise ``error`` untouched."""

    original_apply = MetadataMutationExecutor.apply
    calls = {"count": 0}

    def fail_one(self: MetadataMutationExecutor, **kwargs):  # type: ignore[no-untyped-def]
        calls["count"] += 1
        if calls["count"] == index + 1:
            raise error
        return original_apply(self, **kwargs)

    monkeypatch.setattr(MetadataMutationExecutor, "apply", fail_one)


def _authorize(plan: BulkMutationPlan) -> BulkMutationAuthorization:
    return BulkMutationAuthorization(
        plan_id=plan.plan_id,
        apply_authorized=True,
        manifest_ids=tuple(member.manifest.manifest_id for member in plan.members),
        source_removal_manifest_ids=tuple(
            member.manifest.manifest_id
            for member in plan.members
            if member.manifest.requires_source_removal
        ),
    )


def _plan(
    tmp_path: Path, *, count: int, renamed: frozenset[int] = frozenset()
) -> tuple[SessionFactory, BulkMutationPlan]:
    """Approved members with real Library records; those in ``renamed`` also get a new name
    ("song-N.mp3" becomes "Renamed\\song-N new.mp3")."""

    library = (tmp_path / "library").resolve()
    backup = (tmp_path / "backups").resolve()
    library.mkdir()
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    now = datetime(2026, 12, 6, tzinfo=UTC)
    members: list[BulkMutationMember] = []
    for index in range(count):
        source = library / f"song-{index}.mp3"
        _write_source(source, title=f"Old title {index}")
        identity = _identity(source)
        decision_id = str(uuid5(NAMESPACE_URL, f"0865-decision:{tmp_path}:{index}"))
        candidate_id = str(uuid5(NAMESPACE_URL, f"0865-candidate:{tmp_path}:{index}"))
        values = ManagedID3Values(
            title="Reviewed title",
            artist="Reviewed artist",
            album_artist="Reviewed artist",
            album="Reviewed album",
            track_number=index + 1,
            track_total=count,
            disc_number=1,
            disc_total=1,
            date="2026",
            genre="Test",
        )
        relative = (
            PureWindowsPath("Renamed") / f"song-{index} new.mp3"
            if index in renamed
            else PureWindowsPath(source.name)
        )
        manifest = build_mutation_manifest(
            decision_id=decision_id,
            source=identity,
            managed_values=values,
            library_root=library,
            target_relative_path=relative,
            backup_root=backup,
        )
        with session_factory.begin() as session:
            record = InventoryRecordModel(
                path=str(source),
                normalized_path=normalize_path(source),
                filename=source.name,
                size_bytes=identity.size_bytes,
                modified_time_ns=identity.modified_time_ns,
                status="ok",
                discovered_at=now,
                title=f"Old title {index}",
                artist="Old artist",
                artwork_count=0,
                identification_state="identified",
                review_state="approved",
                candidate_count=1,
                confidence_score=0.99,
            )
            session.add(record)
            session.flush()
            session.add(
                IdentificationCandidateModel(
                    id=candidate_id,
                    inventory_record_id=record.id,
                    provider="manual-values",
                    title=values.title,
                    artist=values.artist,
                    album=values.album,
                    genre=values.genre,
                    confidence_score=1.0,
                    rank=1,
                    status="selected",
                    query_summary=json.dumps({"synthetic": True}),
                    retrieved_at=now,
                )
            )
            session.add(
                ReviewDecisionModel(
                    id=decision_id,
                    batch_id=str(uuid5(NAMESPACE_URL, f"0865-batch:{decision_id}")),
                    inventory_record_id=record.id,
                    candidate_id=candidate_id,
                    path=str(source),
                    decision="approved",
                    reason=None,
                    provider="manual-values",
                    proposed_title=values.title,
                    proposed_artist=values.artist,
                    proposed_album=values.album,
                    proposed_date=values.date,
                    proposed_genre=values.genre,
                    confidence_score=1.0,
                    decided_at=now,
                    origin="manual",
                )
            )
            session.flush()
            ReviewExecutionSnapshotRepository(session).bind(
                manifest,
                MutationAuthorization(
                    manifest.manifest_id, True, manifest.requires_source_removal, candidate_id
                ),
            )
        members.append(BulkMutationMember(manifest, candidate_id))
    return session_factory, BulkMutationPlan.build(members)


def _review_state(session_factory: SessionFactory, path: Path) -> str | None:
    with session_factory() as session:
        return session.scalar(
            select(InventoryRecordModel.review_state).where(
                InventoryRecordModel.normalized_path == normalize_path(path)
            )
        )


def _write_source(path: Path, *, title: str) -> None:
    path.write_bytes(bytes([0xFF, 0xFB, 0x90, 0x64]) + b"invented-audio")
    tags = ID3()
    tags.add(TIT2(encoding=3, text=[title]))
    tags.add(TPE1(encoding=3, text=["Old artist"]))
    tags.save(path)


def _identity(path: Path) -> SourceIdentity:
    value = path.stat()
    return SourceIdentity(
        path=path.resolve(),
        size_bytes=value.st_size,
        modified_time_ns=value.st_mtime_ns,
        sha256_hex=hashlib.sha256(path.read_bytes()).hexdigest(),
    )
