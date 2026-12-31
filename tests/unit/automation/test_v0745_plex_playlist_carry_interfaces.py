"""0.7.45: every playlist carry operation is reachable through the API, MCP and CLI facades."""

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
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths

pytestmark = pytest.mark.allow_loopback

_METHODS = (
    "snapshot_plex_playlists",
    "plex_playlist_carries",
    "preview_plex_playlist_carry",
    "execute_plex_playlist_carry",
    "execute_library_delete",
    "execute_duplicate_recycle",
)
KEPT = {r"M:\Music\a-Copy(1).mp3": r"M:\Music\a.mp3"}


def _mock_service() -> Mock:
    service = Mock(spec=AutomationService)
    for name in _METHODS:
        getattr(service, name).return_value = {"method": name}
    return service


def test_plex_playlist_recovery_choice_reaches_both_shared_operations() -> None:
    service = _mock_service()
    app = create_api_app(service, api_token="test-token")
    headers = {"Authorization": "Bearer test-token"}
    with TestClient(app) as client:
        for step, method in (
            ("preview", service.preview_plex_playlist_carry),
            ("execute", service.execute_plex_playlist_carry),
        ):
            for choice in ("leave", "restore", "undo"):
                data = {"carry_ids": ["a" * 32], "settle": choice}
                if step == "execute":
                    data["confirmation_id"] = "checked"
                answer = client.post("/v1/plex/playlists/carry/" + step, json=data, headers=headers)
                assert answer.status_code == 200
                method.assert_called_with(**data, successors=None, dismiss=None)


def test_api_routes_delegate_to_the_shared_facade() -> None:
    service = _mock_service()
    app = create_api_app(service, api_token="test-token")
    headers = {"Authorization": "Bearer test-token"}
    run = {"successors": KEPT, "dismiss": ["d" * 32]}
    with TestClient(app) as client:
        assert client.post("/v1/plex/playlists/snapshot", json={}).status_code == 401
        calls = (
            ("/v1/plex/playlists/snapshot", None),
            ("/v1/plex/playlists/carry/list", {"states": ["FAILED"], "limit": 10}),
            ("/v1/plex/playlists/carry/preview", run),
            ("/v1/plex/playlists/carry/execute", {**run, "confirmation_id": "c"}),
            (
                "/v1/library/delete/execute",
                {
                    "paths": [r"M:\Music\a-Copy(1).mp3"],
                    "confirmation_id": "c",
                    "successor_paths": KEPT,
                },
            ),
            (
                "/v1/duplicates/recycle/execute",
                {
                    "fingerprint_digest": "f" * 64,
                    "path": r"M:\Music\a-Copy(1).mp3",
                    "confirmation_id": "c",
                    "playlist_successor": r"M:\Music\a.mp3",
                },
            ),
        )
        for route, body in calls:
            response = client.post(route, json=body, headers=headers)
            assert response.status_code == 200, (route, response.text)
        missing = client.post("/v1/plex/playlists/carry/execute", json=run, headers=headers)
        bad_state = client.post(
            "/v1/plex/playlists/carry/list", json={"states": ["DONE"]}, headers=headers
        )
        schema = client.get("/openapi.json").json()
    assert missing.status_code == 400
    assert bad_state.status_code == 422
    assert "/v1/plex/playlists/carry/execute" in schema["paths"]
    service.snapshot_plex_playlists.assert_called_once_with()
    service.plex_playlist_carries.assert_called_once_with(states=["FAILED"], limit=10)
    service.preview_plex_playlist_carry.assert_called_once_with(
        carry_ids=None, successors=KEPT, dismiss=["d" * 32], settle=None
    )
    service.execute_plex_playlist_carry.assert_called_once_with(
        confirmation_id="c", carry_ids=None, successors=KEPT, dismiss=["d" * 32], settle=None
    )
    ((_paths,), kwargs) = service.execute_library_delete.call_args
    assert kwargs["successor_paths"] == {Path(k): Path(v) for k, v in KEPT.items()}
    assert service.execute_duplicate_recycle.call_args.kwargs["playlist_successor"] == Path(
        r"M:\Music\a.mp3"
    )


def test_mcp_tools_delegate_with_safety_annotations() -> None:
    service = _mock_service()
    server = create_mcp_server(service)

    async def exercise() -> None:
        async with Client(server) as client:
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            assert tools["plex_playlists_snapshot"].annotations.read_only_hint is True
            assert tools["plex_playlists_carry_list"].annotations.read_only_hint is True
            assert tools["plex_playlists_carry_preview"].annotations.read_only_hint is True
            execute = tools["plex_playlists_carry_execute"].annotations
            assert execute.read_only_hint is False and execute.destructive_hint is False
            calls = {
                "plex_playlists_snapshot": {},
                "plex_playlists_carry_list": {"states": ["CARRIED"]},
                "plex_playlists_carry_preview": {"successors": KEPT},
                "plex_playlists_carry_execute": {"confirmation_id": "c", "dismiss": ["d" * 32]},
                "library_delete_execute": {
                    "paths": [r"M:\Music\a-Copy(1).mp3"],
                    "confirmation_id": "c",
                    "successor_paths": KEPT,
                },
                "duplicates_recycle_execute": {
                    "fingerprint_digest": "f" * 64,
                    "path": r"M:\Music\a-Copy(1).mp3",
                    "confirmation_id": "c",
                },
            }
            for name, arguments in calls.items():
                result = await client.call_tool(name, arguments)
                assert result.is_error is False, name

    asyncio.run(exercise())
    service.plex_playlist_carries.assert_called_once_with(states=["CARRIED"], limit=200)
    service.preview_plex_playlist_carry.assert_called_once_with(
        carry_ids=None, successors=KEPT, dismiss=None, settle=None
    )
    service.execute_plex_playlist_carry.assert_called_once_with(
        confirmation_id="c", carry_ids=None, successors=None, dismiss=["d" * 32], settle=None
    )
    assert service.execute_library_delete.call_args.kwargs["successor_paths"] == {
        Path(k): Path(v) for k, v in KEPT.items()
    }
    assert service.execute_duplicate_recycle.call_args.kwargs["playlist_successor"] is None


def test_cli_generic_call_lists_the_journal_and_reports_the_setting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        AppPaths, "from_platform", classmethod(lambda cls: AppPaths.from_base(tmp_path / "app"))
    )

    assert main(["automation", "call", "plex.playlists.carry.list", "--input", "{}"]) == 0
    listing = json.loads(capsys.readouterr().out)
    assert listing["open_count"] == 0 and listing["recent"] == []

    assert main(["automation", "call", "plex.playlists.snapshot", "--input", "{}"]) != 0
    assert "Enable Plex integration" in capsys.readouterr().err

    assert main(["automation", "call", "system.capabilities", "--input", "{}"]) == 0
    operations = {item["name"]: item for item in json.loads(capsys.readouterr().out)["operations"]}
    assert operations["plex.playlists.carry.execute"]["confirmation"] == "preview_id"
    assert operations["plex.playlists.carry.execute"]["mutates_media"] is False
    assert operations["plex.playlists.carry.list"]["uses_network"] is False
