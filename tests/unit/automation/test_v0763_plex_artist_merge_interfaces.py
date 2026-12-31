"""0.7.63: the Plex artist merge is reachable through the API, MCP and CLI."""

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

_METHODS = ("preview_plex_artist_merge", "execute_plex_artist_merge")


def _mock_service() -> Mock:
    service = Mock(spec=AutomationService)
    for name in _METHODS:
        getattr(service, name).return_value = {"method": name}
    return service


def test_the_capability_catalog_names_the_merge_and_its_confirmation() -> None:
    operations = {capability.name: capability for capability in _CAPABILITIES}
    preview = operations["plex.artists.merge.preview"]
    execute = operations["plex.artists.merge.execute"]
    assert (preview.confirmation, preview.mutates_database, preview.uses_network) == (
        "none",
        False,
        True,
    )
    assert (execute.confirmation, execute.mutates_database, execute.mutates_media) == (
        "preview_id",
        True,
        False,
    )
    assert "Not undoable by the tool" in execute.summary


def test_api_routes_delegate_to_the_shared_facade() -> None:
    service = _mock_service()
    app = create_api_app(service, api_token="test-token")
    headers = {"Authorization": "Bearer test-token"}
    keys = {"rating_keys": ["310614"]}
    with TestClient(app) as client:
        assert client.post("/v1/plex/artists/merge/preview", json=keys).status_code == 401
        preview = client.post("/v1/plex/artists/merge/preview", json=keys, headers=headers)
        execute = client.post(
            "/v1/plex/artists/merge/execute",
            json={**keys, "confirmation_id": "c"},
            headers=headers,
        )
        missing = client.post("/v1/plex/artists/merge/execute", json=keys, headers=headers)
        too_many = client.post(
            "/v1/plex/artists/merge/preview",
            json={"rating_keys": [str(index) for index in range(257)]},
            headers=headers,
        )
        bad_key = client.post(
            "/v1/plex/artists/merge/preview", json={"rating_keys": ["1/2"]}, headers=headers
        )
        service.preview_plex_artist_merge.side_effect = ValueError("refused")
        refused = client.post("/v1/plex/artists/merge/preview", json=keys, headers=headers)
        schema = client.get("/openapi.json").json()
    assert preview.status_code == 200 and execute.status_code == 200
    assert missing.status_code == 400 and refused.status_code == 400
    assert {too_many.status_code, bad_key.status_code} == {422}
    assert "/v1/plex/artists/merge/execute" in schema["paths"]
    service.execute_plex_artist_merge.assert_called_once_with(["310614"], confirmation_id="c")


def test_mcp_tools_delegate_with_safety_annotations() -> None:
    service = _mock_service()
    server = create_mcp_server(service)

    async def exercise() -> None:
        async with Client(server) as client:
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            assert tools["plex_artists_merge_preview"].annotations.read_only_hint is True
            execute = tools["plex_artists_merge_execute"].annotations
            assert execute.read_only_hint is False and execute.destructive_hint is True
            for name, arguments in {
                "plex_artists_merge_preview": {"rating_keys": ["310614"]},
                "plex_artists_merge_execute": {
                    "rating_keys": ["310614"],
                    "confirmation_id": "c",
                },
            }.items():
                result = await client.call_tool(name, arguments)
                assert result.is_error is False, name

    asyncio.run(exercise())
    service.preview_plex_artist_merge.assert_called_once_with(["310614"])
    service.execute_plex_artist_merge.assert_called_once_with(["310614"], confirmation_id="c")


def test_generic_invoke_maps_the_merge(tmp_path: Path) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    calls: dict[str, tuple[object, ...]] = {}
    try:
        for name in _METHODS:

            def record(*args: object, _name: str = name, **kwargs: object) -> dict[str, str]:
                calls[_name] = (*args, *sorted(kwargs.items()))
                return {"method": _name}

            setattr(service, name, record)
        service.invoke("plex.artists.merge.preview", {"rating_keys": ["7"]})
        service.invoke("plex.artists.merge.execute", {"rating_keys": ["7"], "confirmation_id": "c"})
    finally:
        service.close()
    assert calls["preview_plex_artist_merge"] == (["7"],)
    assert calls["execute_plex_artist_merge"] == (["7"], ("confirmation_id", "c"))


def test_cli_generic_call_refuses_an_unconfigured_merge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        AppPaths, "from_platform", classmethod(lambda cls: AppPaths.from_base(tmp_path / "app"))
    )
    arguments = json.dumps({"rating_keys": ["310614"]})
    assert main(["automation", "call", "plex.artists.merge.preview", "--input", arguments]) != 0
    assert "Enable Plex integration" in capsys.readouterr().err
    assert main(["automation", "call", "plex.artists.journal", "--input", "{}"]) == 0
    journal = json.loads(capsys.readouterr().out)
    assert "The tool can't undo a merge" in journal["undo"]["merge_note"]
