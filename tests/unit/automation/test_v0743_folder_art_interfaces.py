"""0.7.43: every folder-art operation is reachable through the API, MCP and CLI facades."""

from __future__ import annotations

import asyncio
import json
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from tests.unit.application.test_v0743_folder_art import club_style

from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths

pytestmark = pytest.mark.allow_loopback

_METHODS = (
    "audit_folder_art",
    "preview_folder_art_quarantine",
    "execute_folder_art_quarantine",
    "restore_folder_art",
    "preview_plex_folder_art_repair",
    "execute_plex_folder_art_repair",
)


def _mock_service() -> Mock:
    service = Mock(spec=AutomationService)
    for name in _METHODS:
        getattr(service, name).return_value = {"method": name}
    return service


def test_api_routes_delegate_to_the_shared_facade() -> None:
    service = _mock_service()
    app = create_api_app(service, api_token="test-token")
    headers = {"Authorization": "Bearer test-token"}
    folder = {"folders": ["M:/Music/Main Library/Club Style"]}
    with TestClient(app) as client:
        assert client.post("/v1/library/folder-art/audit", json={}).status_code == 401
        calls = (
            ("/v1/library/folder-art/audit", {"roots": ["M:/Music/Main Library"]}),
            ("/v1/library/folder-art/quarantine/preview", folder),
            ("/v1/library/folder-art/quarantine/execute", {**folder, "confirmation_id": "c"}),
            ("/v1/library/folder-art/restore", {"operation_id": "a" * 32}),
            ("/v1/plex/folder-art/repair/preview", folder),
            ("/v1/plex/folder-art/repair/execute", {**folder, "confirmation_id": "c"}),
        )
        for route, body in calls:
            response = client.post(route, json=body, headers=headers)
            assert response.status_code == 200, (route, response.text)
        missing = client.post(
            "/v1/library/folder-art/quarantine/execute", json=folder, headers=headers
        )
        bad_id = client.post(
            "/v1/library/folder-art/restore", json={"operation_id": "x"}, headers=headers
        )
        schema = client.get("/openapi.json").json()
    assert missing.status_code == 400 and bad_id.status_code == 422
    assert "/v1/library/folder-art/audit" in schema["paths"]
    service.audit_folder_art.assert_called_once_with(
        None,
        roots=[Path("M:/Music/Main Library")],
        excluded_roots=[],
        classification="all",
        limit=500,
        offset=0,
    )
    service.execute_folder_art_quarantine.assert_called_once_with(
        [Path("M:/Music/Main Library/Club Style")], confirmation_id="c", excluded_roots=[]
    )
    service.restore_folder_art.assert_called_once_with("a" * 32)
    service.execute_plex_folder_art_repair.assert_called_once_with(
        [Path("M:/Music/Main Library/Club Style")], confirmation_id="c"
    )


def test_mcp_tools_delegate_with_safety_annotations() -> None:
    service = _mock_service()
    server = create_mcp_server(service)

    async def exercise() -> None:
        async with Client(server) as client:
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            assert tools["library_folder_art_audit"].annotations.read_only_hint is True
            assert tools["library_folder_art_quarantine_preview"].annotations.read_only_hint
            execute = tools["library_folder_art_quarantine_execute"].annotations
            assert execute.read_only_hint is False and execute.destructive_hint is True
            assert tools["plex_folder_art_repair_execute"].annotations.read_only_hint is False
            calls = {
                "library_folder_art_audit": {"paths": ["M:/Music/Main Library/Club Style"]},
                "library_folder_art_quarantine_preview": {"folders": ["M:/a"]},
                "library_folder_art_quarantine_execute": {
                    "folders": ["M:/a"],
                    "confirmation_id": "c",
                },
                "library_folder_art_restore": {"operation_id": "a" * 32},
                "plex_folder_art_repair_preview": {"folders": ["M:/a"]},
                "plex_folder_art_repair_execute": {"folders": ["M:/a"], "confirmation_id": "c"},
            }
            for name, arguments in calls.items():
                result = await client.call_tool(name, arguments)
                assert result.is_error is False, name

    asyncio.run(exercise())
    service.audit_folder_art.assert_called_once_with(
        [Path("M:/Music/Main Library/Club Style")],
        roots=None,
        excluded_roots=[],
        classification="all",
        limit=500,
        offset=0,
    )
    service.restore_folder_art.assert_called_once_with("a" * 32)


def test_cli_generic_call_audits_a_folder_read_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        AppPaths, "from_platform", classmethod(lambda cls: AppPaths.from_base(tmp_path / "app"))
    )
    folder = club_style(tmp_path / "Music" / "Incoming")
    before = sorted(path.name for path in folder.iterdir())

    arguments = json.dumps({"paths": [str(folder)]})
    assert main(["automation", "call", "library.folder_art.audit", "--input", arguments]) == 0

    document = json.loads(capsys.readouterr().out)
    assert document["read_only"] is True
    # No Intake folder is saved: no folder is held back, whatever its name.
    assert "intake_note" not in document
    assert document["items"][0]["manual_lane"] is False
    assert document["items"][0]["classification"] == "mixed_album"
    assert document["items"][0]["art_file_count"] == 3
    assert sorted(path.name for path in folder.iterdir()) == before


def test_api_and_mcp_hold_back_only_the_saved_intake_folders(tmp_path: Path) -> None:
    ordinary = club_style(tmp_path / "Music" / "Sorted")
    protected = club_style(tmp_path / "Music" / "Hand Sorted")
    selected = [str(ordinary), str(protected)]
    with closing(AutomationService.open(AppPaths.from_base(tmp_path / "app"))) as service:
        backup = tmp_path / "Recovery"
        backup.mkdir()
        service.update_settings(
            {"backup_directory": str(backup), "intake_folders": [str(protected)]}
        )
        app = create_api_app(service, api_token="test-token")
        headers = {"Authorization": "Bearer test-token"}
        with TestClient(app) as client:
            response = client.post(
                "/v1/library/folder-art/audit", json={"paths": selected}, headers=headers
            )
            assert response.status_code == 200, response.text
            audit = response.json()
            assert "intake_note" not in audit
            assert {item["folder"]: item["manual_lane"] for item in audit["items"]} == {
                str(ordinary): False,
                str(protected): True,
            }
            response = client.post(
                "/v1/library/folder-art/quarantine/preview",
                json={"folders": selected},
                headers=headers,
            )
            assert response.status_code == 200, response.text
            preview = response.json()
            assert "intake_note" not in preview
            assert [folder["folder"] for folder in preview["folders"]] == [str(ordinary)]

        async def exercise() -> None:
            async with Client(create_mcp_server(service)) as client:
                for name, key in (
                    ("library_folder_art_audit", "paths"),
                    ("library_folder_art_quarantine_preview", "folders"),
                ):
                    result = await client.call_tool(name, {key: selected})
                    assert not result.is_error
                    assert result.structured_content is not None
                    assert "intake_note" not in result.structured_content

        asyncio.run(exercise())
