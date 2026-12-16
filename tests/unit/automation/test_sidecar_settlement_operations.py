"""One local settlement on every transport. No request to a player or image service."""

from __future__ import annotations

import asyncio
import base64
import json
from contextlib import closing
from io import BytesIO
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from PIL import Image
from tests.unit.application.test_album_cover_plan import saved_album
from tests.unit.application.test_sidecar_settlements import CURRENT, conflict
from tests.unit.automation.test_kodi_album_cover_files import _row
from tests.unit.automation.test_review_album_cover_recovery import OLD

from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.cli import main
from beatneat.config import AppPaths

OP = "history.sidecar_settlement."
URL = "/v1/history/sidecar-settlement/"
TOOL = "history_sidecar_settlement_"


@pytest.mark.parametrize(
    "earlier,current,labels",
    [
        (True, True, ["Keep the one in the folder", "Put the earlier one back"]),
        (False, True, ["Keep the picture in the folder", "Take it out again"]),
        (True, False, ["Keep the folder without it", "Put the earlier picture back"]),
        (False, False, ["Keep the folder without it"]),
    ],
)
def test_activity_offer_is_a_single_use_preview_and_never_direct_undo(
    tmp_path, monkeypatch, earlier, current, labels
):
    service, path, device, _ = saved_album(tmp_path)
    with closing(service):
        parent, plan = conflict(
            service, path, device, monkeypatch, earlier=earlier, current=current
        )
        row = _row(service, parent)
        assert row["undo_operation"] == OP + "preview"
        assert row["undo_operation_id"] == parent
        preview = service.invoke(row["undo_operation"], {"operation_id": parent})
        assert preview["operation_id"] == parent and preview["target"] == str(plan.target)
        assert [item["label"] for item in preview["choices"]] == labels
        for field, data in (
            ("current", CURRENT if current else None),
            ("earlier", OLD if earlier else None),
        ):
            state = preview[field]
            if data is None:
                assert state["state"] == "absent" and not state.get("sha256")
            else:
                assert state["name"] == plan.target.name
                assert state["size_bytes"] == len(data)
                assert state["modified_at"]
                assert len(state["sha256"]) == 64 and state["sha256"] in preview["details"]
                with (
                    Image.open(BytesIO(base64.b64decode(state["picture"]))) as thumb,
                    Image.open(BytesIO(data)) as expected,
                ):
                    assert thumb.convert("RGB").getpixel((0, 0)) == expected.getpixel((0, 0))
        token = preview["confirmation_id"]
        for args in (
            {"confirmation_id": token},
            {"confirmation_id": token, "choice": True},
            {"confirmation_id": parent, "choice": "restore"},
            {"confirmation_id": token, "choice": "other"},
        ):
            with pytest.raises(ValueError):
                service.invoke(OP + "execute", args)
        assert (plan.target.read_bytes() if plan.target.exists() else None) == (
            CURRENT if current else None
        )
        args = {"confirmation_id": token, "choice": "restore" if earlier or current else "keep"}
        reply = service.invoke(OP + "execute", args)
        assert reply["operation_id"] == token and reply["parent_operation_id"] == parent
        with pytest.raises(ValueError):
            service.invoke(OP + "execute", args)
        changed = _row(service, parent)
        assert changed["outcome"] == "done"
        detail = service.activity_row_detail(changed["key"])
        assert detail["steps"][-1]["operation_id"] == token
        assert service.history()["sidecar_settlements"][0]["operation_id"] == token
        if not earlier and not current:
            assert reply["status"] == "kept" and not changed["undo_operation"]
            assert not reply["media_changed"]
            return
        assert changed["undo_operation"] == OP + "undo" and changed["undo_operation_id"] == token
        assert reply["status"] == "settled" and reply["media_changed"]
        assert (plan.target.read_bytes() if plan.target.exists() else None) == (
            OLD if earlier else None
        )
        if current:
            assert (Path(reply["recovery_folder"]) / "saved-2.jpg").read_bytes() == CURRENT
        undone = service.invoke(OP + "undo", {"operation_id": token})
        assert undone["status"] == "undone"
        assert (plan.target.read_bytes() if plan.target.exists() else None) == (
            CURRENT if current else None
        )
        assert _row(service, parent)["outcome"] == "undone"
        assert not _row(service, parent)["undo_operation"]


def test_damaged_picture_gets_details_and_a_missing_backup_never_offers_removal(
    tmp_path, monkeypatch
):
    service, path, device, _ = saved_album(tmp_path)
    with closing(service):
        parent, plan = conflict(service, path, device, monkeypatch)
        plan.target.write_bytes(b"not readable as a picture")
        plan.backup_path(parent, "original").write_bytes(b"changed")
        preview = service.invoke(OP + "preview", {"operation_id": parent})
        assert preview["current"]["message"] == "This file can't be shown"
        assert preview["current"]["sha256"] in preview["details"]
        assert preview["earlier"]["state"] == "unverified"
        assert [item["choice"] for item in preview["choices"]] == ["keep"]
        args = {"confirmation_id": preview["confirmation_id"]}
        with pytest.raises(ValueError):
            service.invoke(OP + "execute", {**args, "choice": "restore"})
        service.invoke(OP + "execute", {**args, "choice": "keep"})
        assert plan.target.read_bytes() == b"not readable as a picture"
        assert not _row(service, parent)["undo_operation"]


@pytest.mark.allow_loopback
def test_http_and_typed_mcp_validate_choice_then_cli_undo_reopens_receipt(
    tmp_path, monkeypatch, capsys
):
    service, path, device, _ = saved_album(tmp_path)
    with closing(service), TestClient(create_api_app(service, api_token="synthetic")) as http:
        paths = service.paths
        parent, plan = conflict(service, path, device, monkeypatch)
        request = {"operation_id": parent}
        assert http.post(URL + "preview", json=request).status_code in (401, 403)
        http.headers["Authorization"] = "Bearer synthetic"
        preview = http.post(URL + "preview", json=request)
        assert preview.status_code == 200
        token = preview.json()["confirmation_id"]
        consent = {"confirmation_id": token}
        assert http.post(URL + "execute", json=consent).status_code == 422
        for invalid in ("false", False, 1, "delete", None):
            assert (
                http.post(URL + "execute", json={**consent, "choice": invalid}).status_code == 422
            )
        assert plan.target.read_bytes() == CURRENT

        async def exercise():
            async with Client(create_mcp_server(service)) as mcp:
                refused = await mcp.call_tool(TOOL + "execute", {**consent, "choice": True})
                assert refused.is_error
                result = await mcp.call_tool(TOOL + "execute", {**consent, "choice": "restore"})
                assert not result.is_error and result.structured_content["operation_id"] == token
                assert plan.target.read_bytes() == OLD
                again = await mcp.call_tool(TOOL + "preview", request)
                assert again.is_error

        asyncio.run(exercise())
        assert http.post(URL + "execute", json={**consent, "choice": "restore"}).status_code == 400
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    capsys.readouterr()
    code = main(["automation", "call", OP + "undo", "--input", json.dumps({"operation_id": token})])
    captured = capsys.readouterr()
    assert code == 0, captured.err
    assert json.loads(captured.out)["status"] == "undone"
    assert plan.target.read_bytes() == CURRENT
