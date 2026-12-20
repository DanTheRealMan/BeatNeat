"""0.8.65: undo everything a stopped Bulk Apply wrote.

A Bulk Apply that stops at one file keeps the files it already wrote, each with its own Undo.
``review.stopped_batch_undo.*`` puts all of them back in one go, newest first, each through its
own Undo: a file changed since is refused and listed while the others are still put back, the
counts and reasons are recorded on the batch, and running it again changes nothing. A batch
that was fully written or fully put back offers nothing.

These tests stop real batches through the service (the batch keeps its written files, as Bulk
Apply does), then preview and run the batch Undo. Synthetic files only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3, TXXX
from tests.unit.application.test_v0865_stopped_batch import (
    _batch_that_stopped_while_putting_files_back,
)
from tests.unit.automation.test_v0863_rolled_back_approvals import _library

import beatneat.application.metadata_mutation as mutation_module
from beatneat.application import stopped_batch_undo as batch_undo
from beatneat.application.bulk_file_recovery import recover_bulk_file_transactions
from beatneat.application.bulk_metadata_mutation import BulkMetadataMutationExecutor
from beatneat.application.file_projection import FileProjectionService
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    MetadataMutationExecutor,
)
from beatneat.automation.service import AutomationService
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.recovery_resolution_fields import is_closed

PREVIEW = "review.stopped_batch_undo.preview"
EXECUTE = "review.stopped_batch_undo.execute"


def _stopped_batch(
    service: AutomationService,
    selections: list[dict[str, str]],
    monkeypatch: pytest.MonkeyPatch,
    *,
    failing: int,
    when_stopped: str = "keep_written",
) -> str:
    """A Bulk Apply refused at member ``failing`` (0-based) after writing the members before
    it; with ``keep_written`` (Bulk Apply's choice) they stay written. Returns its operation id."""

    original_file_apply = MetadataMutationExecutor.apply
    original_batch_apply = BulkMetadataMutationExecutor.apply
    calls = 0

    def refuse(self: MetadataMutationExecutor, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == failing + 1:
            raise MetadataMutationError("The writer refused the file.")
        return original_file_apply(self, **kwargs)

    def batch(self: BulkMetadataMutationExecutor, **kwargs: Any) -> Any:
        kwargs["when_stopped"] = when_stopped
        return original_batch_apply(self, **kwargs)

    preview = service.preview_bulk_review_apply(selections)
    with monkeypatch.context() as patch:
        patch.setattr(MetadataMutationExecutor, "apply", refuse)
        patch.setattr(BulkMetadataMutationExecutor, "apply", batch)
        with pytest.raises(Exception, match="Bulk Apply stopped") as raised:
            service.execute_bulk_review_apply(
                selections,
                confirmation_id=str(preview["confirmation_id"]),
                source_removal_confirmation_id=preview["source_removal_confirmation_id"],
                synchronize_plex=False,
            )
    operation_id = getattr(raised.value, "operation_id", None)
    assert isinstance(operation_id, str)
    return operation_id


def _completed_batch(service: AutomationService, selections: list[dict[str, str]]) -> str:
    preview = service.preview_bulk_review_apply(selections)
    result = service.execute_bulk_review_apply(
        selections,
        confirmation_id=str(preview["confirmation_id"]),
        source_removal_confirmation_id=preview["source_removal_confirmation_id"],
        synchronize_plex=False,
    )
    return str(result["operation_id"])


def _head(service: AutomationService, operation_id: str) -> Any:
    return BulkFileTransactionEventStore(service.session_factory).load_transaction(operation_id)[-1]


def _event_count(service: AutomationService, operation_id: str) -> int:
    store = BulkFileTransactionEventStore(service.session_factory)
    return len(store.load_transaction(operation_id))


def _originals(selections: list[dict[str, str]]) -> dict[str, bytes]:
    return {item["path"]: Path(item["path"]).read_bytes() for item in selections}


def test_every_file_a_stopped_batch_kept_is_put_back_newest_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, selections = _library(tmp_path, "all", 4)
    try:
        before = _originals(selections)
        operation_id = _stopped_batch(service, selections, monkeypatch, failing=3)
        # The three files written stay written: none holds its old bytes.
        assert all(
            not Path(item["path"]).exists() or Path(item["path"]).read_bytes() != before[path]
            for path, item in zip(before, selections[:3], strict=False)
        )

        preview = service.invoke(PREVIEW, {"operation_id": operation_id})
        assert preview["offered"] is True and preview["reason"] is None
        assert [item["member_position"] for item in preview["files"]] == [3, 2, 1]
        assert all(item["refused_reason"] is None for item in preview["files"])
        assert preview["not_started_count"] == 1 and preview["put_back_count"] == 0
        assert preview["left_out"] == []
        order: list[str] = []
        real_undo = service.undo_review_apply

        def recorded(member_operation_id: str, **kwargs: Any) -> dict[str, Any]:
            order.append(member_operation_id)
            return real_undo(member_operation_id, **kwargs)

        monkeypatch.setattr(service, "undo_review_apply", recorded)
        result = service.invoke(
            EXECUTE,
            {"operation_id": operation_id, "confirmation_id": preview["confirmation_id"]},
        )

        assert result["undone_count"] == 3
        assert result["refused_count"] == 0 and result["failed_count"] == 0
        assert order == [item["member_operation_id"] for item in preview["files"]]
        assert result["message"] == "3 put back."
        # Every file holds exactly its bytes from before the batch, at its old path.
        assert _originals(selections) == before
        head = _head(service, operation_id)
        run = head.payload["batch_undo"]
        assert run["state"] == "finished" and run["undone_count"] == 3
        assert run["undone_member_indexes"] == [2, 1, 0]
        assert head.payload["written_member_count"] == 0
        assert head.payload["put_back_member_count"] == 3
        assert head.payload["not_started_member_count"] == 1
        assert is_closed(head.payload, batch=True)
        assert result["settlement"] == "0 written, 3 put back, 1 not started"
    finally:
        service.close()


def test_a_file_changed_since_is_refused_and_listed_while_the_rest_are_put_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, selections = _library(tmp_path, "changed", 4)
    try:
        before = _originals(selections)
        operation_id = _stopped_batch(service, selections, monkeypatch, failing=3)
        first = service.invoke(PREVIEW, {"operation_id": operation_id})
        changed = next(item for item in first["files"] if item["member_position"] == 2)
        # Another program changes the second file after the batch wrote it.
        tags = ID3(changed["target"])
        tags.add(TXXX(encoding=3, desc="EDITED-ELSEWHERE", text=["yes"]))
        tags.save(changed["target"])
        edited = Path(changed["target"]).read_bytes()

        preview = service.invoke(PREVIEW, {"operation_id": operation_id})
        assert preview["offered"] is True
        # The confirmation binds the files the preview offered (0.8.65 review): the changed file
        # is no longer offered, so the earlier preview's confirmation is not this one.
        assert preview["confirmation_id"] != first["confirmation_id"]
        reasons = {item["member_position"]: item["refused_reason"] for item in preview["files"]}
        assert reasons[1] is None and reasons[3] is None
        assert reasons[2] is not None and "changed" in reasons[2]
        assert preview["changed_count"] == 1

        result = service.invoke(
            EXECUTE,
            {"operation_id": operation_id, "confirmation_id": preview["confirmation_id"]},
        )

        assert result["undone_count"] == 2 and result["failed_count"] == 0
        assert [note["member_position"] for note in result["refused"]] == [2]
        refused = result["refused"][0]
        assert refused["name"] == changed["name"] and "changed" in refused["reason"]
        assert result["message"] == "2 put back, 1 left as it is (changed since)."
        # The changed file is left exactly as the other program left it; the others are back.
        assert Path(changed["target"]).read_bytes() == edited
        for position in (1, 3):
            assert (
                Path(selections[position - 1]["path"]).read_bytes()
                == before[selections[position - 1]["path"]]
            )
        head = _head(service, operation_id)
        run = head.payload["batch_undo"]
        assert run["refused_count"] == 1 and run["undone_count"] == 2
        assert run["refused"][0]["member_position"] == 2
        assert "changed" in run["refused"][0]["reason"]
        assert head.payload["written_member_count"] == 1
        assert head.payload["put_back_member_count"] == 2
        # Afterwards the changed file is still offered, and still refused as it stands.
        after = service.invoke(PREVIEW, {"operation_id": operation_id})
        assert after["offered"] is False and after["file_count"] == 1
        assert after["reason"] == batch_undo.ONLY_CHANGED
    finally:
        service.close()


def test_running_it_twice_puts_back_nothing_more_and_records_nothing_more(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, selections = _library(tmp_path, "twice", 3)
    try:
        before = _originals(selections)
        operation_id = _stopped_batch(service, selections, monkeypatch, failing=2)
        preview = service.invoke(PREVIEW, {"operation_id": operation_id})
        arguments = {"operation_id": operation_id, "confirmation_id": preview["confirmation_id"]}
        first = service.invoke(EXECUTE, arguments)
        assert first["undone_count"] == 2
        events = _event_count(service, operation_id)

        second = service.invoke(EXECUTE, arguments)

        assert second["undone_count"] == 0 and second["refused_count"] == 0
        assert second["already_put_back_count"] == 2
        assert second["run_id"] is None
        assert second["message"] == "0 put back, 2 already put back."
        assert _event_count(service, operation_id) == events
        assert _originals(selections) == before
        again = service.invoke(PREVIEW, {"operation_id": operation_id})
        assert again["offered"] is False and again["reason"] == batch_undo.ALL_PUT_BACK
        assert again["put_back_count"] == 2
    finally:
        service.close()


def test_a_batch_fully_written_or_fully_put_back_offers_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, selections = _library(tmp_path, "nothing", 4)
    try:
        written = _completed_batch(service, selections[:2])
        preview = service.invoke(PREVIEW, {"operation_id": written})
        assert preview["offered"] is False and preview["confirmation_id"] is None
        assert preview["reason"] == batch_undo.FULLY_WRITTEN
        with pytest.raises(ValueError, match="its own Undo puts the whole batch back"):
            service.invoke(EXECUTE, {"operation_id": written, "confirmation_id": "0" * 64})

        put_back = _stopped_batch(
            service, selections[2:], monkeypatch, failing=1, when_stopped="put_back"
        )
        assert _head(service, put_back).event_type in {"ROLLED_BACK", "RECOVERED_ROLLED_BACK"}
        preview = service.invoke(PREVIEW, {"operation_id": put_back})
        assert preview["offered"] is False and preview["confirmation_id"] is None
        assert preview["reason"] == batch_undo.PUT_BACK

        missing = service.invoke(PREVIEW, {"operation_id": "f" * 32})
        assert missing["offered"] is False and missing["reason"] == batch_undo.NOT_A_BATCH
    finally:
        service.close()


def test_a_batch_whose_put_back_failed_is_left_to_check_and_resolve(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory, error = _batch_that_stopped_while_putting_files_back(tmp_path, monkeypatch)

    plan = batch_undo.plan_batch_undo(
        str(error.operation_id),
        bulk_store=BulkFileTransactionEventStore(session_factory),
        file_store=FileTransactionEventStore(session_factory),
    )

    assert plan.offered is False and plan.confirmation_id is None
    assert plan.reason == batch_undo.NOT_KEPT


def test_a_batch_that_wrote_nothing_offers_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, selections = _library(tmp_path, "none", 2)
    try:
        operation_id = _stopped_batch(service, selections, monkeypatch, failing=0)

        preview = service.invoke(PREVIEW, {"operation_id": operation_id})

        assert preview["offered"] is False and preview["reason"] == batch_undo.NOTHING_WRITTEN
        assert preview["confirmation_id"] is None
    finally:
        service.close()


def test_cancel_leaves_the_rest_for_continue_which_puts_them_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, selections = _library(tmp_path, "cancel", 4)
    try:
        before = _originals(selections)
        operation_id = _stopped_batch(service, selections, monkeypatch, failing=3)
        preview = service.invoke(PREVIEW, {"operation_id": operation_id})
        asked = {"count": 0}

        def after_the_first() -> bool:
            asked["count"] += 1
            return asked["count"] > 1

        progress: list[tuple[int, int]] = []
        result = service.execute_stopped_batch_undo(
            operation_id,
            str(preview["confirmation_id"]),
            is_cancelled=after_the_first,
            progress=lambda done, total, _path: progress.append((done, total)),
        )

        assert result["cancelled"] is True and result["undone_count"] == 1
        assert [item["member_position"] for item in result["not_attempted"]] == [2, 1]
        assert progress == [(0, 3), (1, 3)]
        head = _head(service, operation_id)
        assert head.payload["batch_undo"]["state"] == "cancelled"
        assert head.payload["batch_undo"]["not_attempted_count"] == 2
        assert head.payload["written_member_count"] == 2

        rest = service.invoke(
            EXECUTE,
            {"operation_id": operation_id, "confirmation_id": preview["confirmation_id"]},
        )

        assert rest["undone_count"] == 2 and rest["already_put_back_count"] == 1
        assert _originals(selections) == before
    finally:
        service.close()


def test_a_file_whose_undo_fails_part_way_is_listed_and_the_others_go_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, selections = _library(tmp_path, "failed", 3)
    try:
        operation_id = _stopped_batch(service, selections, monkeypatch, failing=2)
        preview = service.invoke(PREVIEW, {"operation_id": operation_id})
        newest = preview["files"][0]
        real_copy = mutation_module._durable_copy
        copies = {"count": 0}

        def no_room_for_the_first_undo(source: Path, destination: Path) -> None:
            copies["count"] += 1
            if copies["count"] == 2:  # the newest file's staged original
                raise OSError(28, "No space left on device")
            real_copy(source, destination)

        monkeypatch.setattr(mutation_module, "_durable_copy", no_room_for_the_first_undo)
        result = service.invoke(
            EXECUTE,
            {"operation_id": operation_id, "confirmation_id": preview["confirmation_id"]},
        )

        assert result["undone_count"] == 1 and result["refused_count"] == 0
        assert [note["member_position"] for note in result["failed"]] == [newest["member_position"]]
        assert result["failed"][0]["reason"] == "the file system refused a step of the write"
        head = _head(service, operation_id)
        assert head.payload["batch_undo"]["failed_count"] == 1
        assert head.payload["written_member_count"] == 1
    finally:
        service.close()


def test_start_up_closes_a_batch_undo_that_stopped_with_the_program(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, selections = _library(tmp_path, "interrupted", 3)
    try:
        operation_id = _stopped_batch(service, selections, monkeypatch, failing=2)
        bulk_store = BulkFileTransactionEventStore(service.session_factory)
        file_store = FileTransactionEventStore(service.session_factory)
        preview = service.invoke(PREVIEW, {"operation_id": operation_id})
        # The program stops after the first file's Undo: the batch still says running.
        service.undo_review_apply(preview["files"][0]["member_operation_id"])
        outcome = batch_undo.BatchUndoOutcome(operation_id=operation_id, run_id="a" * 32)
        batch_undo._record(
            bulk_store,
            operation_id,
            batch_undo._run_document(outcome, batch_undo.RUNNING, _now(), 2),
        )
        running = _head(service, operation_id)
        assert batch_undo.is_batch_undo_running(running.payload)
        assert not is_closed(running.payload, batch=True)

        summary = recover_bulk_file_transactions(
            event_store=bulk_store,
            file_event_store=file_store,
            project=FileProjectionService(session_factory=service.session_factory).project,
        )

        assert summary.settled == 1
        head = _head(service, operation_id)
        assert head.payload["batch_undo"]["state"] == "interrupted"
        assert head.payload["batch_undo"]["put_back_member_count"] == 1
        assert head.payload["written_member_count"] == 1
        assert head.payload["put_back_member_count"] == 1
        assert is_closed(head.payload, batch=True)
        # What is left can still be put back.
        again = service.invoke(PREVIEW, {"operation_id": operation_id})
        assert again["offered"] is True and again["file_count"] == 1
    finally:
        service.close()


def _now() -> Any:
    from datetime import UTC, datetime

    return datetime.now(UTC)
