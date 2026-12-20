"""0.7.41: the supported-format catalog is reachable through every automation interface."""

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


def _real_service(tmp_path: Path) -> AutomationService:
    return AutomationService.open(AppPaths.from_base(tmp_path))


def test_service_describes_every_registry_format(tmp_path: Path) -> None:
    service = _real_service(tmp_path)
    try:
        formats = service.media_formats()
    finally:
        service.close()
    assert formats["count"] == len(formats["items"])
    by_key = {item["key"]: item for item in formats["items"]}
    assert by_key["mp3"]["combined_tag_and_cover_rewrite"] is True
    assert by_key["mp3"]["artwork_types"] == ["image/jpeg", "image/png", "image/webp"]
    assert by_key["mp4"]["extensions"] == [".m4a", ".mp4"]
    assert by_key["ogg"]["tag_format"] == "Vorbis comments"
    assert "Shorten" in formats["unsupported_note"]


def test_api_route_and_generic_operation_return_the_catalog(tmp_path: Path) -> None:
    service = _real_service(tmp_path)
    try:
        app = create_api_app(service, api_token="test-token")
        headers = {"Authorization": "Bearer test-token"}
        with TestClient(app) as client:
            assert client.get("/v1/system/media-formats").status_code == 401
            route = client.get("/v1/system/media-formats", headers=headers)
            generic = client.post(
                "/v1/operations/system.media_formats", headers=headers, json={"arguments": {}}
            )
            schema = client.get("/openapi.json").json()
        assert route.status_code == 200 and generic.status_code == 200
        assert route.json() == generic.json() == service.media_formats()
        assert "/v1/system/media-formats" in schema["paths"]
    finally:
        service.close()


def test_mcp_tool_delegates_to_the_shared_facade() -> None:
    service = Mock(spec=AutomationService)
    service.media_formats.return_value = {"items": [{"key": "flac"}], "count": 1}
    server = create_mcp_server(service)

    async def exercise() -> None:
        async with Client(server) as client:
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            assert "system_media_formats" in tools
            assert tools["system_media_formats"].annotations.read_only_hint is True
            result = await client.call_tool("system_media_formats", {})
            assert result.is_error is False
            assert result.structured_content == {"items": [{"key": "flac"}], "count": 1}

    asyncio.run(exercise())
    service.media_formats.assert_called_once_with()


def test_cli_generic_call_reaches_the_catalog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        AppPaths, "from_platform", classmethod(lambda cls: AppPaths.from_base(tmp_path))
    )

    assert main(["automation", "call", "system.media_formats", "--input", "{}"]) == 0

    document = json.loads(capsys.readouterr().out)
    keys = [item["key"] for item in document["items"]]
    assert {"mp3", "mp4", "flac", "ogg"} <= set(keys)
