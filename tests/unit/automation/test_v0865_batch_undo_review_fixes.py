"""0.8.65 review of the batch Undo and the Apply safety fixes: what each finding now proves.

The reviewer's probes (written against f828c78d7, where each failed), renamed to say what they
prove now; each passes from here. Synthetic files, temporary databases and the in-process fake
Plex only.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import cast
from uuid import uuid4

import pytest
from mutagen.id3 import ID3, TXXX
from tests.unit.automation.test_v0863_rolled_back_approvals import _library
from tests.unit.automation.test_v0865_plex_history_repair import (  # noqa: F401 - fixture
    _Library,
    library,
)
from tests.unit.automation.test_v0865_stopped_batch_undo import (
    EXECUTE,
    PREVIEW,
    _head,
    _stopped_batch,
)

import beatneat.application.metadata_mutation as mutation_module
from beatneat.application import repair_chain
from beatneat.application import stopped_batch_undo as batch_undo
from beatneat.application.activity_feed import read_activity
from beatneat.application.file_projection import FileProjectionService
from beatneat.application.file_recovery import recover_file_transactions
from beatneat.application.recovery_attention import RecoveryAttentionService
from beatneat.automation.plex_history_repair import repair_once
from beatneat.automation.service import AutomationService
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.recovery_resolution_fields import is_closed
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore


def _stopped_apply_row(
    service: AutomationService,
    selections: list[dict[str, str]],
    monkeypatch: pytest.MonkeyPatch,
    *,
    failing: int,
) -> str:
    """A desktop Bulk Apply that stopped: its own record (started, then failed) around the
    batch, as Review's Apply records it. Returns the batch's operation id."""

    store = WorkflowActivityEventStore(service.session_factory)
    workflow = uuid4().hex
    store.append(
        operation_kind="bulk_apply",
        event_type="STARTED",
        source_path="Approved selection",
        message="Bulk Apply started.",
        operation_id=workflow,
    )
    operation_id = _stopped_batch(service, selections, monkeypatch, failing=failing)
    store.append(
        operation_kind="bulk_apply",
        event_type="FAILED",
        source_path="Approved selection",
        message=(
            f"Bulk Apply stopped at file {failing + 1} of {len(selections)}: the writer refused "
            "the file. The files already written stay written."
        ),
        operation_id=workflow,
        occurred_at=datetime.now(UTC),
    )
    return operation_id


def _attention(service: AutomationService) -> RecoveryAttentionService:
    return RecoveryAttentionService(
        file_store=FileTransactionEventStore(service.session_factory),
        artwork_store=ArtworkTransactionEventStore(service.session_factory),
        bulk_store=BulkFileTransactionEventStore(service.session_factory),
    )


def test_a_look_that_could_not_reach_plex_is_tried_again_at_the_first_synchronization(
    library: _Library,  # noqa: F811
) -> None:
    """A server that starts before Plex answers (after a power cut, say) looks once, finds
    Plex away and changes nothing. Its first Plex synchronization then proves Plex answers,
    but the repair has used its one look for this start: the dropped history waits until the
    server is restarted. At 11cbe91fa the start-up look did not use up the one look."""

    old = library.song("Old Name.mp3", "201")
    new = library.stopped_batch(old, "Renamed/New Name.mp3")
    assert new is not None
    library.indexed("201", "305", new)

    library.plex.unavailable = True
    first = repair_once(library.service)  # what the server's start-up recovery calls
    assert first is not None and first["status"] == "plex_unreachable"

    library.plex.unavailable = False
    library.service._rename_user_data().apply_after_sync({"items": []})  # Plex answers now

    assert library.plex.user.get("305", {}).get("viewCount") == 5


def test_reconcile_inventory_closes_a_batch_whose_undo_is_no_longer_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A batch Undo that stopped with the program leaves the batch saying "running". Start-up
    closes it only when every file is settled at that moment. When a file was settled later
    (the share was away at start-up, then Reconcile inventory settled the file), nothing but
    another restart can close the batch: Reconcile inventory refuses it and blames a file."""

    service, selections = _library(tmp_path, "stale-running", 3)
    try:
        operation_id = _stopped_batch(service, selections, monkeypatch, failing=2)
        bulk_store = BulkFileTransactionEventStore(service.session_factory)
        preview = service.invoke(PREVIEW, {"operation_id": operation_id})
        service.undo_review_apply(preview["files"][0]["member_operation_id"])
        # The program stopped here; every file is settled, the batch still says "running".
        outcome = batch_undo.BatchUndoOutcome(operation_id=operation_id, run_id="b" * 32)
        batch_undo._record(
            bulk_store,
            operation_id,
            batch_undo._run_document(outcome, batch_undo.RUNNING, datetime.now(UTC), 2),
        )
        projection = FileProjectionService(session_factory=service.session_factory)

        result = _attention(service).reconcile_inventory(
            (operation_id,), project_file=projection.project, project_artwork=lambda _id: None
        )

        assert "file of this batch still needs recovery" not in result.items[0].detail
        assert result.reconciled == 1
        assert is_closed(bulk_store.load_transaction(operation_id)[-1].payload, batch=True)
    finally:
        service.close()


def test_a_batch_being_undone_does_not_ask_for_recovery_attention(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """While its Undo runs, the batch loses its closing record and is listed as "Recovery
    required: the latest filesystem state could not be classified safely", although nothing
    is wrong. Activity's recovery list and banner read exactly this list."""

    service, selections = _library(tmp_path, "attention", 3)
    try:
        operation_id = _stopped_batch(service, selections, monkeypatch, failing=2)
        preview = service.invoke(PREVIEW, {"operation_id": operation_id})
        attention = _attention(service)
        assert all(item.operation_id != operation_id for item in attention.inspect().items)
        seen: list[tuple[str, str]] = []
        real_undo = service.undo_review_apply

        def watching(member_operation_id: str, **kwargs: object) -> object:
            seen.extend(
                (item.stage, item.severity)
                for item in attention.inspect().items
                if item.operation_id == operation_id
            )
            return real_undo(member_operation_id, **kwargs)

        monkeypatch.setattr(service, "undo_review_apply", watching)
        service.invoke(
            EXECUTE,
            {"operation_id": operation_id, "confirmation_id": preview["confirmation_id"]},
        )

        assert seen == []
    finally:
        service.close()


def test_a_file_the_preview_listed_as_left_out_is_not_put_back_under_that_preview(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The confirmation binds the batch and every file it wrote, not the files the preview
    offered. A file the preview listed as left out ("an Undo of it is unfinished") becomes
    undoable once start-up recovers that Undo, and the same confirmation then puts it back:
    a file the owner confirmed as left out is undone."""

    service, selections = _library(tmp_path, "left-out", 3)
    try:
        operation_id = _stopped_batch(service, selections, monkeypatch, failing=2)
        first = service.invoke(PREVIEW, {"operation_id": operation_id})
        newest = first["files"][0]
        # An Undo of the newest file by hand fails and cannot be rolled back cleanly: it needs
        # recovery (the file itself still holds what the batch wrote).
        with monkeypatch.context() as failing:
            failing.setattr(mutation_module, "_rollback_undo", lambda **_kwargs: False)
            real_copy = mutation_module._durable_copy
            copies = {"count": 0}

            def no_room_for_the_staged_original(source: Path, destination: Path) -> None:
                copies["count"] += 1
                if copies["count"] == 2:
                    raise OSError(28, "No space left on device")
                real_copy(source, destination)

            failing.setattr(mutation_module, "_durable_copy", no_room_for_the_staged_original)
            with pytest.raises(Exception, match="Undo"):
                service.undo_review_apply(newest["member_operation_id"])

        preview = service.invoke(PREVIEW, {"operation_id": operation_id})
        assert [note["member_operation_id"] for note in preview["left_out"]] == [
            newest["member_operation_id"]
        ]
        offered = {item["member_operation_id"] for item in preview["files"]}
        assert newest["member_operation_id"] not in offered

        # A restart: recovery closes the unfinished Undo as not done.
        recover_file_transactions(FileTransactionEventStore(service.session_factory))

        result = service.invoke(
            EXECUTE,
            {"operation_id": operation_id, "confirmation_id": preview["confirmation_id"]},
        )

        undone = {item["member_operation_id"] for item in result["undone"]}
        assert undone <= offered
    finally:
        service.close()


def test_a_second_undo_run_of_the_same_batch_is_refused_while_one_is_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing stops a second run while the first is going (an agent that retries after a
    time-out, or two callers). Each file is still undone only once (its own journal refuses a
    second Undo), but the run that ends last writes the batch's record: here it says files
    failed although every file is back as it was before the batch."""

    service, selections = _library(tmp_path, "two-runs", 4)
    try:
        before = {item["path"]: Path(item["path"]).read_bytes() for item in selections}
        operation_id = _stopped_batch(service, selections, monkeypatch, failing=3)
        preview = service.invoke(PREVIEW, {"operation_id": operation_id})
        arguments = {"operation_id": operation_id, "confirmation_id": preview["confirmation_id"]}
        real_undo = service.undo_review_apply
        second: dict[str, object] = {}

        def a_second_caller_arrives(member_operation_id: str, **kwargs: object) -> object:
            if not second:
                second["started"] = True
                try:
                    second["result"] = service.invoke(EXECUTE, arguments)
                except ValueError as refused:
                    second["refused"] = str(refused)
            return real_undo(member_operation_id, **kwargs)

        monkeypatch.setattr(service, "undo_review_apply", a_second_caller_arrives)
        first = service.invoke(EXECUTE, arguments)

        assert {path: Path(path).read_bytes() for path in before} == before  # files are safe
        head = BulkFileTransactionEventStore(service.session_factory).load_transaction(
            operation_id
        )[-1]
        run = head.payload["batch_undo"]
        assert "refused" in second, (first["message"], run["failed_count"], run["refused_count"])
        assert run["failed_count"] == 0 and run["refused_count"] == 0
    finally:
        service.close()


def test_files_whose_backups_were_released_are_not_called_changed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the backup setting that keeps no file backups after a write, the Plex part's
    follow-through releases the kept files' backups, as a finished batch does. No file
    changed, yet the batch Undo says every file "has changed since"; the row still offers the
    button. The words must say what is true: these files have no backup to go back to."""

    from beatneat.application.backup_policy import release_committed_backup

    service, selections = _library(tmp_path, "released", 3)
    try:
        operation_id = _stopped_batch(service, selections, monkeypatch, failing=2)
        file_store = FileTransactionEventStore(service.session_factory)
        first = service.invoke(PREVIEW, {"operation_id": operation_id})
        for item in first["files"]:
            backup = Path(
                str(file_store.load_transaction(item["member_operation_id"])[-1].payload["backup"])
            )
            release_committed_backup(backup, backup.parent.parent, still=lambda: True)

        preview = service.invoke(PREVIEW, {"operation_id": operation_id})

        assert preview["offered"] is False
        said = " ".join(
            [str(preview["reason"]), *(str(item["refused_reason"]) for item in preview["files"])]
        )
        assert "backup" in said
        assert "changed since" not in str(preview["reason"])
    finally:
        service.close()


# -- More guarantees from the same review (each failed at f828c78d7) --------------------------


@dataclass(frozen=True)
class _Head:
    operation_id: str
    transaction_kind: str
    event_type: str
    payload: dict[str, object]


class _StillRunningBatch:
    """A batch journal whose last event is the Bulk Apply's intent: it has not finished."""

    def load_transaction(self, operation_id: str) -> list[_Head]:
        return [
            _Head(
                operation_id,
                "bulk_file_apply",
                "INTENT_RECORDED",
                {"member_operation_ids": ["a" * 32, "b" * 32]},
            )
        ]


def test_a_bulk_apply_still_running_offers_nothing_and_says_why() -> None:
    plan = batch_undo.plan_batch_undo(
        "c" * 32,
        bulk_store=cast(BulkFileTransactionEventStore, _StillRunningBatch()),
        file_store=cast(FileTransactionEventStore, None),
    )

    assert plan.offered is False and plan.confirmation_id is None
    assert plan.reason == batch_undo.STILL_RUNNING


def test_a_preview_while_the_batch_is_being_undone_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, selections = _library(tmp_path, "previewing", 3)
    try:
        operation_id = _stopped_batch(service, selections, monkeypatch, failing=2)
        preview = service.invoke(PREVIEW, {"operation_id": operation_id})
        seen: list[dict[str, object]] = []
        real_undo = service.undo_review_apply

        def looking(member_operation_id: str, **kwargs: object) -> object:
            if not seen:
                seen.append(service.invoke(PREVIEW, {"operation_id": operation_id}))
            return real_undo(member_operation_id, **kwargs)

        monkeypatch.setattr(service, "undo_review_apply", looking)
        service.invoke(
            EXECUTE,
            {"operation_id": operation_id, "confirmation_id": preview["confirmation_id"]},
        )

        assert seen[0]["offered"] is False
        assert seen[0]["reason"] == batch_undo.ALREADY_RUNNING
    finally:
        service.close()


def test_the_preview_counts_repairs_and_with_repairs_undoes_them_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The preview for "Undo everything this batch wrote" says what stays
    when the repairs Apply ran before the tags are not undone, and the run undoes them too when
    asked, as every other Undo of a repaired file offers. Before, the repairs were left and
    nothing said so."""

    service, selections = _library(tmp_path, "repairs", 3)
    try:
        operation_id = _stopped_batch(service, selections, monkeypatch, failing=2)
        first = service.invoke(PREVIEW, {"operation_id": operation_id})
        repaired = first["files"][0]["member_operation_id"]

        def one_repair(_factory: object, sources: dict[str, object]) -> dict[str, tuple[str]]:
            return {repaired: ("trim",)} if repaired in sources else {}

        monkeypatch.setattr(repair_chain, "repairs_before_writes", one_repair)
        preview = service.invoke(PREVIEW, {"operation_id": operation_id})

        counts = {item["member_operation_id"]: item["repair_count"] for item in preview["files"]}
        assert counts[repaired] == 1 and preview["repair_count"] == 1
        assert "1 file keeps the repair" in str(preview["repairs_note"])
        asked: list[bool] = []
        real_undo = service.undo_review_apply

        def undo(member_operation_id: str, *, with_repairs: bool = False) -> object:
            asked.append(with_repairs)
            result = real_undo(member_operation_id)
            if member_operation_id == repaired:
                result["repairs_undone"] = [{"kind": "trim"}]
            return result

        monkeypatch.setattr(service, "undo_review_apply", undo)
        result = service.invoke(
            EXECUTE,
            {
                "operation_id": operation_id,
                "confirmation_id": preview["confirmation_id"],
                "with_repairs": True,
            },
        )

        assert asked == [True, True]
        assert result["with_repairs"] is True and result["repairs_undone_count"] == 1
        assert result["message"] == "2 put back, 1 repair undone."
        run = _head(service, operation_id).payload["batch_undo"]
        assert run["with_repairs"] is True and run["repairs_undone_count"] == 1
    finally:
        service.close()


def test_the_preview_counts_each_file_it_checks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, selections = _library(tmp_path, "progress", 3)
    try:
        operation_id = _stopped_batch(service, selections, monkeypatch, failing=2)
        heard: list[tuple[int, int]] = []

        service.preview_stopped_batch_undo(
            operation_id, progress=lambda done, total, _path: heard.append((done, total))
        )

        assert heard == [(0, 2), (1, 2), (2, 2)]
    finally:
        service.close()


def test_the_bulk_apply_row_shows_what_the_undo_recorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After the run, the batch's row in Activity shows the counts and each file left with its
    reason, not only the notice. Before, nothing on the desktop showed them afterwards."""

    service, selections = _library(tmp_path, "recorded", 4)
    try:
        operation_id = _stopped_apply_row(service, selections, monkeypatch, failing=3)
        first = service.invoke(PREVIEW, {"operation_id": operation_id})
        changed = next(item for item in first["files"] if item["member_position"] == 2)
        tags = ID3(changed["target"])
        tags.add(TXXX(encoding=3, desc="EDITED-ELSEWHERE", text=["yes"]))
        tags.save(changed["target"])
        preview = service.invoke(PREVIEW, {"operation_id": operation_id})
        service.invoke(
            EXECUTE,
            {"operation_id": operation_id, "confirmation_id": preview["confirmation_id"]},
        )

        row = next(
            entry
            for entry in read_activity(service.session_factory).entries
            if entry.batch_undo_operation_id == operation_id
        )

        assert (
            "Undo everything this batch wrote: 2 put back, 1 left as it is (changed since)."
            in row.detail
        )
        # Still offered: the row reads no file's contents, and the preview names the changed one.
        assert row.batch_undo_blocked is None
        assert [track.title for track in row.tracks] == [changed["name"]]
        assert row.tracks[0].detail.startswith("Left as it is: ")
        assert "changed" in row.tracks[0].detail
    finally:
        service.close()


def test_a_bulk_apply_whose_backups_were_released_offers_no_undo_and_says_why(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.backup_policy import release_committed_backup

    service, selections = _library(tmp_path, "row-released", 3)
    try:
        operation_id = _stopped_apply_row(service, selections, monkeypatch, failing=2)
        file_store = FileTransactionEventStore(service.session_factory)
        preview = service.invoke(PREVIEW, {"operation_id": operation_id})
        for item in preview["files"]:
            backup = Path(
                str(file_store.load_transaction(item["member_operation_id"])[-1].payload["backup"])
            )
            release_committed_backup(backup, backup.parent.parent, still=lambda: True)

        row = next(
            entry
            for entry in read_activity(service.session_factory).entries
            if entry.batch_undo_operation_id == operation_id
        )

        assert row.batch_undo_blocked == batch_undo.NO_BACKUPS
        assert batch_undo.NO_BACKUPS in row.detail
    finally:
        service.close()
