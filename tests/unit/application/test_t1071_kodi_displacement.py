"""A name contested before exclusive creation does not confer ownership."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.test_album_cover_plan import saved_album
from tests.unit.application.test_sidecar_settlements import CURRENT, conflict, settlements
from tests.unit.automation.test_kodi_album_cover_files import _execute, _preview, _row, _undo
from tests.unit.automation.test_review_album_cover_recovery import OLD

from beatneat.application import plex_nfo_transactions as files
from beatneat.application.album_cover_plan import AlbumCoverPlan
from beatneat.application.album_cover_transactions import AlbumCoverTransactions
from beatneat.application.transaction_recovery import recover_media_transactions


@pytest.mark.parametrize("action", ["replace", "undo", "settle", "undo settlement"])
def test_a_stage_the_writer_never_created_survives_even_with_matching_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    service, path, device, data = saved_album(tmp_path)
    with closing(service):
        target = path.parent / "folder.jpg"
        factory = service.session_factory
        if action in {"replace", "undo"}:
            target.write_bytes(OLD)
            op = _preview(service, path, device, True)["confirmation_id"]
            parent_id = op
            if action == "undo":
                _execute(service, op)
            parent = AlbumCoverTransactions(factory).store.transaction(op)[-1]
            plan = AlbumCoverPlan.deserialize(parent.plan_document)
            marker = "stage" if action == "replace" else f"restore-{parent.event_index + 1}"
            stage = files._stage_path(plan, op, marker)
            proposed, unchanged = (data, OLD) if action == "replace" else (OLD, data)
        else:
            parent_id, plan = conflict(service, path, device, monkeypatch)
            runner = settlements(service)
            op = runner.preview(parent_id).event.operation_id
            undo = action == "undo settlement"
            if undo:
                runner.execute(op, "restore")
            stage = target.parent / f".{op}.sidecar-{5 if undo else 2}"
            proposed, unchanged = (CURRENT, OLD) if undo else (OLD, CURRENT)

        write = files._write_new
        arrived = []

        def claim_first(destination: Path, payload: bytes, **kwargs: Any) -> Any:
            if destination == stage:
                # A sync client recreates a copy here after the name check. Our
                # subsequent exclusive create fails before writing one byte.
                assert payload == proposed and not stage.exists()
                stage.write_bytes(proposed)
                arrived.append(stage.stat().st_ino)
            return write(destination, payload, **kwargs)

        with monkeypatch.context() as patch, pytest.raises(ValueError) as refusal:
            patch.setattr(files, "_write_new", claim_first)
            if action == "replace":
                _execute(service, op)
            elif action == "undo":
                _undo(service, op)
            elif action == "settle":
                runner.execute(op, "restore")
            else:
                runner.undo(op)
        assert len(arrived) == 1
        assert stage.name in str(refusal.value)
        recover_media_transactions(factory)
        assert target.read_bytes() == unchanged
        assert stage.exists() and stage.stat().st_ino == arrived[0]
        assert stage.read_bytes() == proposed
        if action in {"replace", "undo"}:
            head = AlbumCoverTransactions(factory).store.transaction(op)[-1]
            assert head.phase == ("ABORTED" if action == "replace" else "UNDO_ABORTED")
        else:
            head = runner.store.transaction(op)[-1]
            assert head.phase == ("UNDO_ABORTED" if undo else "RECOVERY_REQUIRED")
        assert head.details.get("kept_stage") == str(stage)
        assert str(stage) in _row(service, parent_id)["tracks"][0]["detail"]
        if action == "undo":
            _undo(service, op)
            assert target.read_bytes() == OLD and stage.read_bytes() == proposed
