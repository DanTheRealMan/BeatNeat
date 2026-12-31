"""0.7.44: every duplicate-album operation is reachable through the API, MCP and CLI facades."""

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
    "audit_plex_album_duplicates",
    "preview_plex_album_consolidation",
    "execute_plex_album_consolidation",
    "plex_album_merge_journal",
)
GROUP = "10146:revolver"


def _mock_service() -> Mock:
    service = Mock(spec=AutomationService)
    for name in _METHODS:
        getattr(service, name).return_value = {"method": name}
    return service


def test_api_routes_delegate_to_the_shared_facade() -> None:
    service = _mock_service()
    app = create_api_app(service, api_token="test-token")
    headers = {"Authorization": "Bearer test-token"}
    groups = {"group_ids": [GROUP]}
    with TestClient(app) as client:
        assert client.post("/v1/plex/album-duplicates/audit", json={}).status_code == 401
        calls = (
            ("/v1/plex/album-duplicates/audit", {"artists": ["The Beatles"], "limit": 50}),
            ("/v1/plex/album-duplicates/consolidate/preview", groups),
            ("/v1/plex/album-duplicates/consolidate/execute", {**groups, "confirmation_id": "c"}),
            ("/v1/plex/album-duplicates/journal", {"limit": 10}),
        )
        for route, body in calls:
            response = client.post(route, json=body, headers=headers)
            assert response.status_code == 200, (route, response.text)
        missing = client.post(
            "/v1/plex/album-duplicates/consolidate/execute", json=groups, headers=headers
        )
        large = client.post(
            "/v1/plex/album-duplicates/consolidate/preview",
            json={"group_ids": [f"{index}:x" for index in range(257)]},
            headers=headers,
        )
        bad_status = client.post(
            "/v1/plex/album-duplicates/audit", json={"status": "merged"}, headers=headers
        )
        schema = client.get("/openapi.json").json()
    assert missing.status_code == 400
    assert large.status_code == 200 and bad_status.status_code == 422
    assert "/v1/plex/album-duplicates/consolidate/execute" in schema["paths"]
    service.audit_plex_album_duplicates.assert_called_once_with(
        artists=["The Beatles"],
        artist_rating_keys=None,
        status="all",
        limit=50,
        offset=0,
        details=True,
        max_tag_reads=2_000,
        refresh=False,
        report=False,
    )
    service.preview_plex_album_consolidation.assert_any_call([GROUP], scope="group")
    service.preview_plex_album_consolidation.assert_called_with(
        [f"{index}:x" for index in range(257)], scope="group"
    )
    service.execute_plex_album_consolidation.assert_called_once_with(
        [GROUP], confirmation_id="c", scope="group"
    )
    service.plex_album_merge_journal.assert_called_once_with(limit=10, group_id=None)


def test_mcp_tools_delegate_with_safety_annotations() -> None:
    service = _mock_service()
    server = create_mcp_server(service)

    async def exercise() -> None:
        async with Client(server) as client:
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            assert tools["plex_album_duplicates_audit"].annotations.read_only_hint is True
            assert tools["plex_album_duplicates_consolidate_preview"].annotations.read_only_hint
            execute = tools["plex_album_duplicates_consolidate_execute"].annotations
            assert execute.read_only_hint is False and execute.destructive_hint is True
            assert tools["plex_album_duplicates_journal"].annotations.read_only_hint is True
            calls = {
                "plex_album_duplicates_audit": {"report": True},
                "plex_album_duplicates_consolidate_preview": {"group_ids": [GROUP]},
                "plex_album_duplicates_consolidate_execute": {
                    "group_ids": [GROUP],
                    "confirmation_id": "c",
                },
                "plex_album_duplicates_journal": {"group_id": GROUP},
            }
            for name, arguments in calls.items():
                result = await client.call_tool(name, arguments)
                assert result.is_error is False, name

    asyncio.run(exercise())
    service.audit_plex_album_duplicates.assert_called_once_with(
        artists=None,
        artist_rating_keys=None,
        status="all",
        limit=100,
        offset=0,
        details=True,
        max_tag_reads=2_000,
        refresh=False,
        report=True,
    )
    service.execute_plex_album_consolidation.assert_called_once_with(
        [GROUP], confirmation_id="c", scope="group"
    )
    service.plex_album_merge_journal.assert_called_once_with(limit=100, group_id=GROUP)


def test_cli_generic_call_reads_the_journal_and_refuses_an_unconfigured_audit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        AppPaths, "from_platform", classmethod(lambda cls: AppPaths.from_base(tmp_path / "app"))
    )

    assert main(["automation", "call", "plex.album_duplicates.journal", "--input", "{}"]) == 0
    journal = json.loads(capsys.readouterr().out)
    assert journal["count"] == 0 and journal["undo"]["available"] is False

    assert main(["automation", "call", "plex.album_duplicates.audit", "--input", "{}"]) != 0
    assert "Enable Plex integration" in capsys.readouterr().err
