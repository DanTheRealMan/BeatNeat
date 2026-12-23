"""Kodi album pictures stay local across HTTP, typed MCP and the generic CLI."""

from __future__ import annotations

import asyncio
import json
import socket
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from tests.unit.application.test_album_cover_plan import picture, saved_album

from beatneat.application.recovery_ledger import forget_recovery_ledger
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.cli import main
from beatneat.config import AppPaths
from beatneat.providers.media_server_kodi import KodiClient

_ROUTE = "/v1/media-servers/kodi/album-covers/"
_OPERATION = "media_servers.kodi.album_covers."
_TOOL = "media_servers_kodi_album_covers_"


@pytest.mark.allow_loopback
def test_group_http_preview_mcp_save_cli_check_and_http_undo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from tests.unit.automation.test_album_cover_groups import _more

    from beatneat.automation.runs import RUN_SPECS
    from beatneat.automation.service import AutomationService

    service, path, device, _ = saved_album(tmp_path)
    with closing(service), TestClient(create_api_app(service, api_token="synthetic")) as client:
        paths = service.paths
        tracks = _more(service, path)
        arguments = {"paths": list(map(str, tracks)), "device": device}
        route = _ROUTE + "group/"
        assert client.post(route + "preview", json=arguments).status_code in {401, 403}
        client.headers["Authorization"] = "Bearer synthetic"
        assert (
            client.post(route + "preview", json=arguments | {"replace_existing": True}).status_code
            == 422
        )
        response = client.post(route + "preview", json=arguments)
        assert response.status_code == 200
        preview = response.json()

        async def exercise() -> None:
            async with Client(create_mcp_server(service)) as peer:
                names = {tool.name for tool in (await peer.list_tools()).tools}
                for suffix in ("preview", "execute", "undo.preview", "undo.execute"):
                    assert _TOOL + "group_" + suffix.replace(".", "_") in names
                    assert _OPERATION + "group." + suffix in RUN_SPECS
                result = await peer.call_tool(
                    _TOOL + "group_execute", {"confirmation_id": preview["confirmation_id"]}
                )
                assert not result.is_error and result.structured_content["done_count"] == 2

        asyncio.run(exercise())
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    capsys.readouterr()
    assert (
        main(
            [
                "automation",
                "call",
                _OPERATION + "group.undo.preview",
                "--input",
                json.dumps({"group_id": preview["group_id"]}),
            ]
        )
        == 0
    )
    review = json.loads(capsys.readouterr().out)
    # each `automation call` is its own process: this one's closed recovery figures go with it
    forget_recovery_ledger()
    with (
        closing(AutomationService.open(paths)) as reopened,
        TestClient(create_api_app(reopened, api_token="synthetic")) as client,
    ):
        client.headers["Authorization"] = "Bearer synthetic"
        consent = {"confirmation_id": review["confirmation_id"]}
        assert client.post(route + "undo/execute", json=consent).json()["done_count"] == 2
        assert client.post(route + "undo/execute", json=consent).status_code == 400
        assert not any(track.with_name("folder.jpg").exists() for track in tracks)


@pytest.fixture(autouse=True)
def offline(monkeypatch: pytest.MonkeyPatch) -> None:
    # In-process ASGI and MCP use asyncio's local wake-up sockets on Windows.
    def unexpected(*_args: Any, **_kwargs: Any) -> None:
        pytest.fail("An album picture operation tried to contact a server.")

    monkeypatch.setattr(socket, "create_connection", unexpected)
    monkeypatch.setattr(KodiClient, "call", unexpected)


@pytest.mark.allow_loopback
def test_http_requires_explicit_replacement_and_restores_the_exact_jpeg(tmp_path: Path) -> None:
    service, path, device, saved = saved_album(tmp_path)
    with closing(service), TestClient(create_api_app(service, api_token="synthetic")) as client:
        client.headers["Authorization"] = "Bearer synthetic"
        target = path.with_name("Cover.JPG")
        previous = picture("blue")
        target.write_bytes(previous)
        choice = {"path": str(path), "device": device}
        checked = client.post(_ROUTE + "check", json={"device": device})
        assert checked.status_code == 200
        assert checked.json()["items"][0]["state"] == "replace"
        assert checked.json()["count"] == checked.json()["total"] == 1
        assert checked.json()["cancelled"] is False
        for option in ({}, {"replace_existing": False}):
            assert client.post(_ROUTE + "preview", json=choice | option).status_code == 400
        for value in ("true", 1):
            invalid = client.post(_ROUTE + "preview", json=choice | {"replace_existing": value})
            assert invalid.status_code == 422
        assert not service.history()["album_cover_file_transactions"]
        preview = client.post(_ROUTE + "preview", json=choice | {"replace_existing": True})
        assert preview.status_code == 200 and preview.json()["target"] == str(target)
        assert target.read_bytes() == previous
        consent = {"confirmation_id": preview.json()["confirmation_id"]}
        written = client.post(_ROUTE + "execute", json=consent)
        assert written.status_code == 200 and target.read_bytes() == saved
        assert client.post(_ROUTE + "execute", json=consent).status_code == 400
        undone = client.post(_ROUTE + "undo", json={"operation_id": written.json()["operation_id"]})
        assert undone.status_code == 200 and target.read_bytes() == previous
        assert not path.with_name("folder.jpg").exists()


@pytest.mark.allow_loopback
def test_mcp_checks_consent_before_replacing_a_shared_album_picture(tmp_path: Path) -> None:
    service, path, device, saved = saved_album(tmp_path)
    target = path.with_name("folder.jpg")
    previous = picture("green")

    async def exercise() -> None:
        async with Client(create_mcp_server(service)) as client:
            choice = {"path": str(path), "device": device}
            checked = await client.call_tool(_TOOL + "check", {"device": device})
            assert not checked.is_error
            assert checked.structured_content["items"][0]["path"] == str(path)
            result = checked.structured_content
            assert result["count"] == result["total"] == 1 and result["cancelled"] is False
            for option in ({}, {"replace_existing": False}, {"replace_existing": "true"}):
                refused = await client.call_tool(_TOOL + "preview", choice | option)
                assert refused.is_error
            generic = await client.call_tool(
                "operation_call",
                {
                    "operation": _OPERATION + "preview",
                    "arguments": choice | {"replace_existing": "true"},
                },
            )
            assert generic.is_error
            assert not service.history()["album_cover_file_transactions"]
            preview = await client.call_tool(_TOOL + "preview", choice | {"replace_existing": True})
            assert not preview.is_error
            assert preview.structured_content["current_picture"]
            assert preview.structured_content["new_picture"]
            assert target.read_bytes() == previous
            written = await client.call_tool(
                _TOOL + "execute",
                {"confirmation_id": preview.structured_content["confirmation_id"]},
            )
            assert not written.is_error and target.read_bytes() == saved
            undone = await client.call_tool(
                _TOOL + "undo", {"operation_id": written.structured_content["operation_id"]}
            )
            assert not undone.is_error and target.read_bytes() == previous

    with closing(service):
        target.write_bytes(previous)
        asyncio.run(exercise())


def test_cli_reopens_the_local_preview_and_undo_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    service, path, device, saved = saved_album(tmp_path)
    with closing(service):
        paths = service.paths
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    target = path.with_name("folder.jpg")
    original = path.read_bytes()

    def call(step: str, **arguments: object) -> dict[str, Any]:
        code = main(["automation", "call", _OPERATION + step, "--input", json.dumps(arguments)])
        captured = capsys.readouterr()
        assert code == 0, captured.err
        return json.loads(captured.out)

    checked = call("check", device=device)
    assert checked["items"][0]["state"] == "new"
    assert checked["count"] == checked["total"] == 1 and checked["cancelled"] is False
    preview = call("preview", path=str(path), device=device)
    assert preview["target"] == str(target) and not target.exists()
    written = call("execute", confirmation_id=preview["confirmation_id"])
    assert target.read_bytes() == saved
    call("undo", operation_id=written["operation_id"])
    assert not target.exists() and path.read_bytes() == original
