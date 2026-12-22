"""Album move recovery through the authenticated API, typed tools and one-shot CLI."""

from __future__ import annotations

import asyncio
import json
from contextlib import closing
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths
from beatneat.db.writer_lease import live_holder_record, started_lease

KEEP = "history.recovery_attention.keep_album_move"
PREVIEW = KEEP + ".preview"
URL = "/v1/history/recovery-attention/keep-album-move"
TOOL = "history_recovery_attention_keep_album_move"
ENTRY = {"operation_id": "a" * 32}
CHOICE = {**ENTRY, "confirmation_id": "b" * 32}
CHECKED = {
    **CHOICE,
    "state": "RECOVERY_REQUIRED",
    "locations": [
        {
            "ordinal": 1,
            "kind": "song",
            "source": "old/song.mp3",
            "target": "new/song.mp3",
            "where": "destination",
            "message": "Song song.mp3 is at its new name.",
        }
    ],
    "media_changed": False,
}
KEPT = {**ENTRY, "outcome": "kept", "media_changed": False}
INVALID = (
    {},
    ENTRY,
    {**CHOICE, "operation_id": "A" * 32},
    {**CHOICE, "confirmation_id": "b" * 31},
    {**CHOICE, "confirmation_id": "x" * 32},
    {**CHOICE, "note": None},
    {**CHOICE, "note": "x" * 501},
    {**CHOICE, "statement": "Different decision"},
)


@pytest.mark.allow_loopback
def test_secured_posts_validate_input_and_report_refusals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    invoke = Mock()
    monkeypatch.setattr(AutomationService, "invoke", invoke)
    with (
        closing(AutomationService.open(AppPaths.from_base(tmp_path))) as service,
        TestClient(create_api_app(service, api_token="synthetic")) as http,
    ):
        preview = URL + "/preview"
        for path, body in ((preview, ENTRY), (URL, CHOICE)):
            assert http.post(path, json=body).status_code == 401
        http.headers["Authorization"] = "Bearer synthetic"
        for body in ({}, {"operation_id": "short"}, CHOICE):
            assert http.post(preview, json=body).status_code == 422
        for body in INVALID:
            assert http.post(URL, json=body).status_code == 422
        invoke.assert_not_called()
        invoke.return_value = CHECKED
        assert http.post(preview, json=ENTRY).json() == CHECKED
        invoke.assert_called_once_with(PREVIEW, ENTRY)
        invoke.return_value = KEPT
        for body in (CHOICE, {**CHOICE, "note": "x" * 500}):
            assert http.post(URL, json=body).json() == KEPT
            invoke.assert_called_with(KEEP, {"note": "", **body})
        invoke.side_effect = ValueError("Please check the files again.")
        for path, body in ((preview, ENTRY), (URL, CHOICE)):
            refused = http.post(path, json=body)
            assert refused.status_code == 400
            assert refused.json()["detail"] == "Please check the files again."


@pytest.mark.allow_loopback
@pytest.mark.ai_apps_default
def test_typed_tools_validate_before_dispatch_and_forward_the_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    invoke = Mock()
    monkeypatch.setattr(AutomationService, "invoke", invoke)

    async def exercise(service: AutomationService) -> None:
        async with Client(create_mcp_server(service)) as mcp:
            preview = TOOL + "_preview"
            for body in ({}, {"operation_id": "short"}, CHOICE):
                assert (await mcp.call_tool(preview, body)).is_error
            for name, values in (
                (TOOL, CHOICE),
                ("operation_call", {"operation": KEEP, "arguments": CHOICE}),
            ):
                blocked = await mcp.call_tool(name, values)
                assert blocked.is_error
                assert "Let them apply changes too" in blocked.content[0].text
            invoke.assert_not_called()
            invoke.return_value = CHECKED
            checked = await mcp.call_tool(preview, ENTRY)
            assert checked.structured_content == CHECKED
            service.update_ai_app_access(True)
            for body in INVALID:
                assert (await mcp.call_tool(TOOL, body)).is_error
            invoke.assert_called_once_with(PREVIEW, ENTRY)
            invoke.return_value = KEPT
            for body in (CHOICE, {**CHOICE, "note": "Checked both folders."}):
                kept = await mcp.call_tool(TOOL, body)
                assert kept.structured_content == KEPT
                invoke.assert_called_with(KEEP, {"note": "", **body})
            invoke.side_effect = ValueError("Please check the files again.")
            refused = await mcp.call_tool(TOOL, CHOICE)
            assert refused.is_error
            assert "Please check the files again." in refused.content[0].text

    with closing(AutomationService.open(AppPaths.from_base(tmp_path))) as service:
        asyncio.run(exercise(service))


@pytest.mark.parametrize(
    ("operation", "body", "result"),
    [(PREVIEW, ENTRY, CHECKED), (KEEP, {**CHOICE, "note": "Checked both folders."}, KEPT)],
)
def test_one_shot_call_holds_the_writer_while_delegating(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    operation: str,
    body: dict[str, str],
    result: dict[str, Any],
) -> None:
    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))

    def invoke(service: AutomationService, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        assert (name, arguments) == (operation, body)
        lease = started_lease(service.engine)
        assert lease is not None and lease is service.writer_lease and lease.held
        assert live_holder_record(paths.database_path).holder == lease.holder
        return result

    monkeypatch.setattr(AutomationService, "invoke", invoke)
    assert main(["automation", "call", operation, "--input", json.dumps(body)]) == 0
    assert json.loads(capsys.readouterr().out) == result
    assert live_holder_record(paths.database_path) is None
