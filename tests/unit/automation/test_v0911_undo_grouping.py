"""Activity groups only separate, committed changes to the same recorded release."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from tests.naming_fixtures import named_library
from tests.unit.automation.test_v08x_activity_interfaces import HEADERS, TOKEN, _mcp, _text
from tests.unit.automation.test_v0863_rolled_back_approvals import _copy, _library
from tests.unit.automation.test_v0867_activity_group_undo import apply_one, group_id

from beatneat.application import uat_seed
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService


def test_selected_rename_has_exact_album_receipts_not_synthetic_song_undos(tmp_path: Path) -> None:
    from beatneat.application.activity_feed import read_activity

    with named_library(tmp_path) as library:
        first = library.album("Intake/A", 2)
        second = library.album("Intake/B", 1, album="Wood")
        service = library.service
        plan = service.invoke(
            "library.rename.batch.preview", {"selected_paths": list(map(str, first + second))}
        )["result"]
        service.invoke(
            "library.rename.batch.execute",
            {"confirmation_id": plan["copy_confirmation_id"], "keep_copies": True},
        )
        row = next(
            e for e in read_activity(service.session_factory).entries if e.source == "whole_rename"
        )
        detail = service.activity_row_detail(row.key)
        assert not detail["undo_items"]
        assert [a["operation_id"] for a in detail["undo_albums"]] == list(row.operation_ids)
        album = next(a for a in detail["undo_albums"] if a["count"] == 2)
        arguments = {"operation_id": album["operation_id"]}
        checked = service.invoke(album["undo_operation"], arguments)
        assert set(checked["restored_paths"]) == set(map(str, first))
        service.invoke("library.rename.undo", arguments)
        assert all(p.exists() for p in first) and not second[0].exists()
        remaining = service.activity_row_detail(row.key)
        assert remaining["entry"]["undo_count"] == 1
        assert [a["count"] for a in remaining["undo_albums"]] == [1]


@pytest.mark.allow_loopback  # Windows asyncio's socket pair for the in-process clients only.
def test_album_scope_uses_release_not_title_and_cannot_expand(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = uat_seed.seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-editions")
    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings({"backup_directory": str(seeded.backup_directory)})
        songs = [(seeded.source_path, seeded.candidate_id), _copy(service, seeded, 1)]
        with monkeypatch.context() as patch:
            patch.setattr(uat_seed, "_RELEASE_ID", "11223344-4321-4321-8321-cba987654321")
            songs.append(_copy(service, seeded, 2))
        ids = []
        original = [path.read_bytes() for path, _ in songs]
        for path, candidate in songs:
            service.approve(path, candidate)
            ids.append(apply_one(service, {"path": str(path), "candidate_id": candidate}))
        written = [path.read_bytes() for path, _ in songs]
        batch = group_id(service, ids)
        detail = service.invoke("history.activity.detail", {"key": "file:" + ids[-1]})
        (album,) = detail["undo_albums"]
        with TestClient(create_api_app(service, api_token=TOKEN)) as client:
            args = {"key": detail["key"]}
            response = client.post("/v1/history/activity/detail", json=args, headers=HEADERS)
            assert response.json()["undo_albums"] == [album]
            tools = _mcp(create_mcp_server(service), "history_activity_detail", args)
            assert json.loads(_text(tools))["undo_albums"] == [album]
        assert album["count"] == 2 and album["title"] == "Synthetic Verified Album"
        assert album["operation_id"] != batch
        preview = service.invoke(album["undo_operation"], {"operation_id": album["operation_id"]})
        assert preview["ready_count"] == 2
        assert preview["group_members"] == ids[:2]
        confirmation = preview["confirmation_id"]
        with pytest.raises(ValueError):
            service.execute_stopped_batch_undo(batch, confirmation)
        with pytest.raises(ValueError):
            service.execute_stopped_batch_undo(
                album["operation_id"], confirmation, group_members=ids
            )
        assert [path.read_bytes() for path, _ in songs] == written
        result = service.execute_stopped_batch_undo(album["operation_id"], confirmation)
        assert [file["member_operation_id"] for file in result["undone"]] == ids[1::-1]
        assert [path.read_bytes() for path, _ in songs] == [*original[:2], written[2]]
        assert not service.activity_row_detail(detail["key"])["undo_albums"]
    finally:
        service.close()


def test_album_names_changed_files_and_never_adds_one_after_confirmation(tmp_path: Path) -> None:
    service, songs = _library(tmp_path, "album", 2)
    try:
        ids = [apply_one(service, item) for item in songs]
        (album,) = service.activity_row_detail("file:" + ids[-1])["undo_albums"]
        first = Path(songs[0]["path"])
        written = first.read_bytes()
        first.write_bytes(b"changed")
        preview = service.preview_stopped_batch_undo(album["operation_id"])
        assert preview["ready_count"] == 1
        assert preview["files"][1]["refused_reason"]
        assert preview["files"][1]["target"] == str(first)
        first.write_bytes(written)
        service.execute_stopped_batch_undo(album["operation_id"], preview["confirmation_id"])
        assert first.read_bytes() == written
    finally:
        service.close()
