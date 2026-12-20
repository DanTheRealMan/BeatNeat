"""0.7.62: every Plex artist repair operation is reachable through the API, MCP and CLI."""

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
from beatneat.automation.service import _CAPABILITIES, AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths

pytestmark = pytest.mark.allow_loopback

_METHODS = (
    "audit_plex_artists",
    "preview_plex_artist_repair",
    "execute_plex_artist_repair",
    "undo_plex_artist_repair",
    "plex_artist_repair_journal",
)
OPERATION = "a" * 32


def _mock_service() -> Mock:
    service = Mock(spec=AutomationService)
    for name in _METHODS:
        getattr(service, name).return_value = {"method": name}
    return service


def test_the_capability_catalog_names_the_operations_and_their_confirmations() -> None:
    operations = {capability.name: capability for capability in _CAPABILITIES}
    assert operations["plex.artists.audit"].mutates_database is False
    assert operations["plex.artists.audit"].uses_network is True
    assert operations["plex.artists.repair.preview"].confirmation == "none"
    assert operations["plex.artists.repair.execute"].confirmation == "preview_id"
    assert operations["plex.artists.repair.execute"].mutates_media is False
    assert operations["plex.artists.repair.undo"].confirmation == "operation_id"
    assert operations["plex.artists.journal"].uses_network is False


def test_api_routes_delegate_to_the_shared_facade() -> None:
    service = _mock_service()
    app = create_api_app(service, api_token="test-token")
    headers = {"Authorization": "Bearer test-token"}
    keys = {"rating_keys": ["185471", "310614"]}
    with TestClient(app) as client:
        assert client.post("/v1/plex/artists/audit", json={}).status_code == 401
        calls = (
            (
                "/v1/plex/artists/audit",
                {"classes": ["title_differs"], "query": "jay", "limit": 50},
            ),
            ("/v1/plex/artists/repair/preview", keys),
            ("/v1/plex/artists/repair/execute", {**keys, "confirmation_id": "c"}),
            ("/v1/plex/artists/repair/undo", {"operation_id": OPERATION}),
            ("/v1/plex/artists/journal", {"limit": 10, "rating_key": "185471"}),
        )
        for route, body in calls:
            response = client.post(route, json=body, headers=headers)
            assert response.status_code == 200, (route, response.text)
        missing = client.post("/v1/plex/artists/repair/execute", json=keys, headers=headers)
        too_many = client.post(
            "/v1/plex/artists/repair/preview",
            json={"rating_keys": [str(index) for index in range(257)]},
            headers=headers,
        )
        bad_key = client.post(
            "/v1/plex/artists/repair/preview", json={"rating_keys": ["1/2"]}, headers=headers
        )
        bad_class = client.post(
            "/v1/plex/artists/audit", json={"classes": ["broken"]}, headers=headers
        )
        service.preview_plex_artist_repair.side_effect = ValueError("refused")
        refused = client.post("/v1/plex/artists/repair/preview", json=keys, headers=headers)
        schema = client.get("/openapi.json").json()
    assert missing.status_code == 400 and refused.status_code == 400
    assert {too_many.status_code, bad_key.status_code, bad_class.status_code} == {422}
    assert "/v1/plex/artists/repair/undo" in schema["paths"]
    service.audit_plex_artists.assert_called_once_with(
        classes=["title_differs"],
        query="jay",
        rating_keys=None,
        repairable_only=False,
        limit=50,
        offset=0,
        report=False,
        refresh=False,
    )
    service.execute_plex_artist_repair.assert_called_once_with(
        ["185471", "310614"], confirmation_id="c"
    )
    service.undo_plex_artist_repair.assert_called_once_with(OPERATION)
    service.plex_artist_repair_journal.assert_called_once_with(
        limit=10, rating_key="185471", batch_id=None
    )


def test_mcp_tools_delegate_with_safety_annotations() -> None:
    service = _mock_service()
    server = create_mcp_server(service)

    async def exercise() -> None:
        async with Client(server) as client:
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            assert tools["plex_artists_audit"].annotations.read_only_hint is True
            assert tools["plex_artists_repair_preview"].annotations.read_only_hint is True
            execute = tools["plex_artists_repair_execute"].annotations
            assert execute.read_only_hint is False and execute.destructive_hint is True
            assert tools["plex_artists_repair_undo"].annotations.read_only_hint is False
            assert tools["plex_artists_journal"].annotations.read_only_hint is True
            calls = {
                "plex_artists_audit": {"report": True, "repairable_only": True},
                "plex_artists_repair_preview": {"rating_keys": ["185471"]},
                "plex_artists_repair_execute": {
                    "rating_keys": ["185471"],
                    "confirmation_id": "c",
                },
                "plex_artists_repair_undo": {"operation_id": OPERATION},
                "plex_artists_journal": {"batch_id": OPERATION},
            }
            for name, arguments in calls.items():
                result = await client.call_tool(name, arguments)
                assert result.is_error is False, name

    asyncio.run(exercise())
    service.audit_plex_artists.assert_called_once_with(
        classes=None,
        query=None,
        rating_keys=None,
        repairable_only=True,
        limit=100,
        offset=0,
        report=True,
        refresh=False,
    )
    service.preview_plex_artist_repair.assert_called_once_with(["185471"])
    service.plex_artist_repair_journal.assert_called_once_with(
        limit=100, rating_key=None, batch_id=OPERATION
    )


def test_generic_invoke_maps_every_operation(tmp_path: Path) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    calls: dict[str, tuple[object, ...]] = {}
    try:
        for name in _METHODS:

            def record(*args: object, _name: str = name, **kwargs: object) -> dict[str, str]:
                calls[_name] = (*args, *sorted(kwargs.items()))
                return {"method": _name}

            setattr(service, name, record)
        service.invoke("plex.artists.audit", {"classes": ["mixed"], "rating_keys": ["7"]})
        service.invoke("plex.artists.repair.preview", {"rating_keys": ["7"]})
        service.invoke(
            "plex.artists.repair.execute", {"rating_keys": ["7"], "confirmation_id": "c"}
        )
        service.invoke("plex.artists.repair.undo", {"operation_id": OPERATION})
        service.invoke("plex.artists.journal", {"rating_key": "7"})
    finally:
        service.close()
    assert ("classes", ["mixed"]) in calls["audit_plex_artists"]
    assert ("rating_keys", ["7"]) in calls["audit_plex_artists"]
    assert calls["preview_plex_artist_repair"] == (["7"],)
    assert calls["execute_plex_artist_repair"] == (["7"], ("confirmation_id", "c"))
    assert calls["undo_plex_artist_repair"] == (OPERATION,)
    assert ("rating_key", "7") in calls["plex_artist_repair_journal"]


def test_cli_generic_call_reads_the_journal_and_refuses_an_unconfigured_audit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        AppPaths, "from_platform", classmethod(lambda cls: AppPaths.from_base(tmp_path / "app"))
    )

    assert main(["automation", "call", "plex.artists.journal", "--input", "{}"]) == 0
    journal = json.loads(capsys.readouterr().out)
    assert journal["count"] == 0 and journal["undo"]["available"] is True

    assert main(["automation", "call", "plex.artists.audit", "--input", "{}"]) != 0
    assert "Enable Plex integration" in capsys.readouterr().err
