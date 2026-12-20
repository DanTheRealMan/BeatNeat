"""Track numbers and rename following reach the same playback operation from every client."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.playback_bridge import TOOLS, run_tool
from beatneat.automation.playback_operations import PlaybackOperations
from beatneat.automation.playback_server import PlaybackOnlyService, create_playback_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths

pytestmark = pytest.mark.allow_loopback

OLD = r"M:\Music\Old.mp3"
PRESENT = r"M:\Music\Now.mp3"
RESULT = {"played_path": PRESENT, "track_id": 27, "renamed": True}
INVALID = [
    *({"track_id": value} for value in (True, 0, -1, 27.0, "27", 2**63)),
    *({"path": OLD, "follow_renames": value} for value in (None, 0, 1, "true", "false")),
]


def test_exported_bridge_advertises_and_forwards_both_options() -> None:
    client = Mock()
    client.call.return_value = RESULT
    tool = next(item for item in TOOLS if item["name"] == "library_play")
    properties = tool["inputSchema"]["properties"]
    assert properties["track_id"] == {"type": "integer", "minimum": 1, "maximum": 2**63 - 1}
    assert properties["follow_renames"] == {"type": "boolean", "default": False}
    for arguments in ({"track_id": 27}, {"path": OLD, "follow_renames": True}, *INVALID):
        # The API validates the raw values. The bridge must never coerce or drop them.
        assert run_tool(client, "library_play", arguments) == RESULT
        client.call.assert_called_with("POST", "/v1/library/play", arguments)


def test_http_only_passes_well_typed_playback_options() -> None:
    service = Mock(spec=AutomationService)
    service.play_library_track.return_value = RESULT
    app = create_api_app(service, api_token="test-token")
    with TestClient(app, headers={"Authorization": "Bearer test-token"}) as client:
        for arguments in ({"track_id": 27}, {"path": OLD, "follow_renames": True}):
            response = client.post("/v1/library/play", json=arguments)
            assert response.status_code == 200
            assert response.json() == RESULT
            assert arguments.items() <= service.play_library_track.call_args.kwargs.items()
        for bad in INVALID:
            assert client.post("/v1/library/play", json=bad).status_code == 422, bad
    assert service.play_library_track.call_count == 2


@pytest.mark.parametrize("playback_only", [False, True])
def test_both_mcp_schemas_use_strict_track_numbers_and_rename_flags(
    playback_only: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    play = Mock(return_value=RESULT)
    monkeypatch.setattr(PlaybackOperations, "play", play)
    paths = AppPaths.from_base(tmp_path / "app")
    if playback_only:
        service = PlaybackOnlyService(paths)
        server = create_playback_mcp_server(service)
    else:
        service = AutomationService.open(paths)
        server = create_mcp_server(service)

    async def exercise() -> None:
        async with Client(server) as client:
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            properties = tools["library_play"].input_schema["properties"]
            assert "track_id" in properties
            assert properties["follow_renames"]["default"] is False
            for arguments in ({"track_id": 27}, {"path": OLD, "follow_renames": True}):
                response = await client.call_tool("library_play", arguments)
                assert not response.is_error
                assert response.structured_content == RESULT
                assert arguments.items() <= play.call_args.kwargs.items()
            for bad in INVALID:
                assert (await client.call_tool("library_play", bad)).is_error, bad
            assert play.call_count == 2

    try:
        asyncio.run(exercise())
    finally:
        service.close()


def test_cli_and_generic_playback_forward_the_options_and_describe_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    paths = AppPaths.from_base(tmp_path / "app")
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    play = Mock(return_value=RESULT)
    monkeypatch.setattr(PlaybackOperations, "play", play)
    assert main(["automation", "call", "system.capabilities", "--input", "{}"]) == 0
    operations = json.loads(capsys.readouterr().out)["operations"]
    summary = next(item["summary"] for item in operations if item["name"] == "library.play")
    assert "track_id" in summary and "follow_renames" in summary
    service = PlaybackOnlyService(paths)
    try:
        for arguments in ({"track_id": 27}, {"path": OLD, "follow_renames": True}):
            assert (
                main(["automation", "call", "library.play", "--input", json.dumps(arguments)]) == 0
            )
            assert json.loads(capsys.readouterr().out) == RESULT
            assert arguments.items() <= play.call_args.kwargs.items()
            assert service.invoke("library.play", arguments) == RESULT
            assert arguments.items() <= play.call_args.kwargs.items()
    finally:
        service.close()
