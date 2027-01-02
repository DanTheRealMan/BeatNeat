"""The four entry points use the same offline comparison."""

import json
import time
from pathlib import Path

import pytest
from fastapi.routing import APIRoute
from tests.unit.automation.test_v08xav_albums_interfaces import TOKEN, _albums
from tests.unit.automation.test_v08xav_albums_interfaces import service as service

from beatneat.automation.api import AlbumSplitRequest, create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths


def test_only_exact_recent_plex_parents(tmp_path: Path) -> None:
    from beatneat.automation import plex_sync_catalog as catalog
    from beatneat.config import UserSettings
    from beatneat.db.settings_repository import (
        plex_configuration_digest,
        plex_configuration_signature,
    )

    settings = UserSettings.model_construct(
        plex_windows_root=str(tmp_path),
        plex_server_root="/music",
        plex_server_url="https://player.invalid",
        plex_credential_ref="test",
        plex_library_key="1",
    )
    digest = plex_configuration_digest(plex_configuration_signature(settings))
    now = time.time()
    entries = {}
    paths = {}
    for i in range(1, 6):
        paths[i] = tmp_path / f"{i}.mp3"
        path = f"/music/{i}.mp3"
        entries[path] = catalog.Identity(
            now + (-1 if i == 3 else 200),
            digest if i != 4 else "other",
            path,
            path if i != 5 else "/music/other.mp3",
            str(i),
            str(i + 10),
        )
    catalog.save(tmp_path / "plex-path-identities-v1.json", entries, now - 100)
    assert catalog.saved_albums(tmp_path, settings, paths) == {1: "11", 2: "12"}
    from threading import Event

    cancel = Event()
    cancel.set()
    assert catalog.saved_albums(tmp_path, settings, paths, cancel=cancel) == {}


def test_interfaces(
    service: AutomationService, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _albums(service)
    operation = "library.albums.why_split"
    args = {"title": "Half"}
    result = service.invoke(operation, args)
    assert len(result["songs"]) == 2
    # The rows of this library have no files, so the values of the last scan are used and named.
    assert result["saved"] == [song["id"] for song in result["songs"]]
    assert result["splits"] == [] and result["suggestion"] is None
    for bad in ({"title": True}, {"title": " "}, {"title": "Half", "write": True}):
        with pytest.raises(ValueError):
            service.invoke(operation, bad)
    # Call the registered handlers directly. Even asyncio's wakeup pipe uses TCP on Windows.
    app = create_api_app(service, api_token=TOKEN)
    route = next(
        route
        for route in app.routes
        if isinstance(route, APIRoute) and route.path == "/v1/library/albums/why-split"
    )
    assert route.endpoint(AlbumSplitRequest(**args)) == result
    tool = create_mcp_server(service)._tool_manager.get_tool("library_albums_why_split")
    assert tool is not None and tool.fn(**args) == result
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: service.paths))
    assert main(["automation", "call", operation, "--input", json.dumps(args)]) == 0
    assert json.loads(capsys.readouterr().out) == result
