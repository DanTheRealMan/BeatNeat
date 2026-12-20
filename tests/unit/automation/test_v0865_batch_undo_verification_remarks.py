"""0.8.65 verification remarks on "Undo everything this batch wrote".

* A file whose backup is gone has "no backup to go back to". Why it went is not recorded (the
  backup setting, backup retention or a hand), so the words name no cause.
* A file whose backup folder does not answer (a share that is away) could not be reached: it is
  never called "changed since", and it is offered again once the folder answers.
* A real repair (a truncated final frame, trimmed by Apply before its tags) is undone through
  the batch Undo with its repairs, and kept without them: no stand-ins for the repair chain.

Synthetic files only.
"""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest
from tests.unit.automation.test_v0861_repair_on_apply import (
    _second_track,
    _seeded,
    _truncate_seeded,
)
from tests.unit.automation.test_v0863_rolled_back_approvals import _library
from tests.unit.automation.test_v0865_stopped_batch_undo import PREVIEW, _stopped_batch

from beatneat.application import stopped_batch_undo as batch_undo
from beatneat.application.backup_policy import release_committed_backup
from beatneat.application.truncated_frame_repair import locate_truncated_final_frame
from beatneat.audio.media import inspect_media
from beatneat.db.file_transaction_repository import FileTransactionEventStore


def _backups(service: object, preview: dict[str, object]) -> list[Path]:
    file_store = FileTransactionEventStore(service.session_factory)  # type: ignore[attr-defined]
    return [
        Path(str(file_store.load_transaction(item["member_operation_id"])[-1].payload["backup"]))
        for item in preview["files"]  # type: ignore[union-attr]
    ]


def test_no_backup_to_go_back_to_names_no_cause(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, selections = _library(tmp_path, "no-cause", 3)
    with closing(service):
        operation_id = _stopped_batch(service, selections, monkeypatch, failing=2)
        for backup in _backups(service, service.invoke(PREVIEW, {"operation_id": operation_id})):
            # as backup retention does
            release_committed_backup(backup, backup.parent.parent, still=lambda: True)

        preview = service.invoke(PREVIEW, {"operation_id": operation_id})

        assert preview["reason"] == batch_undo.NO_BACKUPS
        assert {item["refused_reason"] for item in preview["files"]} == {batch_undo.NO_BACKUP}
        said = " ".join([preview["reason"], *(item["refused_reason"] for item in preview["files"])])
        assert "no backup to go back to" in said
        assert "setting" not in said


def test_a_backup_folder_that_does_not_answer_is_not_called_changed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, selections = _library(tmp_path, "share-away", 3)
    with closing(service):
        operation_id = _stopped_batch(service, selections, monkeypatch, failing=2)
        offered = service.invoke(PREVIEW, {"operation_id": operation_id})
        root = _backups(service, offered)[0].parent.parent
        away = root.with_name(root.name + "-away")
        root.rename(away)  # the share stops answering
        try:
            preview = service.invoke(PREVIEW, {"operation_id": operation_id})
        finally:
            away.rename(root)

        assert preview["offered"] is False
        assert preview["reason"] == batch_undo.BACKUPS_AWAY
        assert {item["refused_kind"] for item in preview["files"]} == {"backup_unreachable"}
        assert {item["refused_reason"] for item in preview["files"]} == {batch_undo.BACKUP_AWAY}
        assert preview["backup_unreachable_count"] == len(preview["files"])
        said = " ".join([preview["reason"], *(item["refused_reason"] for item in preview["files"])])
        assert "changed since" not in said and "could not be reached" in said
        # Back again: the same files are offered.
        again = service.invoke(PREVIEW, {"operation_id": operation_id})
        assert again["offered"] is True
        assert again["confirmation_id"] == offered["confirmation_id"]


@pytest.mark.parametrize("with_repairs", [True, False], ids=["with-repairs", "repairs-kept"])
def test_a_real_repair_is_undone_through_the_batch_undo_or_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, with_repairs: bool
) -> None:
    seeded, service = _seeded(tmp_path, f"real-repair-{with_repairs}")
    with closing(service):
        healthy, healthy_candidate = _second_track(service, seeded, "Healthy.mp3", "Healthy")
        third, third_candidate = _second_track(service, seeded, "Third.mp3", "Third")
        damaged = _truncate_seeded(service, seeded)  # Apply trims its final frame first
        selections = [
            {"path": str(seeded.source_path), "candidate_id": seeded.candidate_id},
            {"path": str(healthy), "candidate_id": healthy_candidate},
            {"path": str(third), "candidate_id": third_candidate},
        ]
        healthy_before = healthy.read_bytes()
        operation_id = _stopped_batch(service, selections, monkeypatch, failing=2)
        assert locate_truncated_final_frame(seeded.source_path.read_bytes()) is None  # repaired

        preview = service.invoke(PREVIEW, {"operation_id": operation_id})
        assert preview["offered"] is True and preview["repair_count"] == 1
        assert preview["repairs_note"]
        result = service.execute_stopped_batch_undo(
            operation_id, str(preview["confirmation_id"]), with_repairs=with_repairs
        )

        assert len(result["undone"]) == 2 and not result["failed"] and not result["refused"]
        assert healthy.read_bytes() == healthy_before
        if with_repairs:
            assert result["repairs_undone_count"] == 1 and result["repair_problems"] == []
            assert seeded.source_path.read_bytes() == damaged  # exactly as before the batch
        else:
            assert result["repairs_undone_count"] == 0
            repaired = seeded.source_path.read_bytes()
            assert locate_truncated_final_frame(repaired) is None  # the repair stays
            assert inspect_media(seeded.source_path).metadata.title == "Synthetic Source"
