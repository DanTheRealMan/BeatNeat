"""One library-wide scope, a bounded preview and an explicit copy choice on every surface."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from tests.unit.automation.test_v0769_interface_surfaces import HEADERS, TOKEN, _service

from beatneat import cli
from beatneat.automation import call_client
from beatneat.automation.ai_app_limits import looks_or_prepares
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import _CAPABILITIES, AutomationService
from beatneat.config import AppPaths
from beatneat.db import writer_lease

# In-process clients. The Windows event loop opens a socket pair.
pytestmark = pytest.mark.allow_loopback

_FAMILY = "library.rename.batch."
_ROUTE = "/v1/library/rename/batch/"
_PAGE = {"preview_id": "a" * 64}
_CONFIRM = {"confirmation_id": "b" * 64}
_CALLS: tuple[tuple[str, dict[str, Any]], ...] = (
    ("preview", {}),
    ("items", {**_PAGE, "kind": "playlists", "offset": 500, "limit": 500}),
    ("execute", {**_CONFIRM, "keep_copies": True}),
    ("execute", {**_CONFIRM, "keep_copies": False}),
)
_INVALID = (
    ("items", {**_PAGE, "kind": "other"}),
    ("items", {**_PAGE, "offset": -1}),
    ("items", {**_PAGE, "limit": 501}),
    ("items", {**_PAGE, "limit": True}),
    ("items", {"preview_id": "a" * 63}),
    ("execute", {"confirmation_id": "x" * 64}),
    ("execute", {**_CONFIRM, "keep_copies": 1}),
    ("execute", {**_CONFIRM, "keep_copies": "false"}),
    ("execute", {**_CONFIRM, "keep_copies": None}),
    ("execute", {"keep_copies": False}),
)


def test_only_confirmed_execution_can_change_media() -> None:
    capabilities = {cap.name: cap for cap in _CAPABILITIES}
    preview = capabilities[_FAMILY + "preview"]
    assert preview.mutates_database and not preview.mutates_media
    page = capabilities[_FAMILY + "items"]
    assert not page.mutates_database and not page.mutates_media
    execute = capabilities[_FAMILY + "execute"]
    assert execute.mutates_media and execute.mutates_database
    assert execute.uses_network  # The configured music servers may follow moves.
    # preview_id reads pages only. Catalog-driven clients must send confirmation_id.
    assert execute.confirmation == "confirmation_id"


def test_apps_limited_to_preparation_can_page_but_never_start_moves() -> None:
    assert looks_or_prepares(_FAMILY + "preview", {})
    assert looks_or_prepares(_FAMILY + "items", _PAGE)
    assert not looks_or_prepares(_FAMILY + "execute", _CONFIRM)


def test_http_keeps_the_whole_scope_and_copy_choice() -> None:
    service = _service()
    with TestClient(create_api_app(service, api_token=TOKEN)) as http:
        for suffix, body in _CALLS:
            assert http.post(_ROUTE + suffix, json=body).status_code == 401
            reply = http.post(_ROUTE + suffix, headers=HEADERS, json=body)
            assert reply.status_code == 200, reply.text
            assert reply.json() == {"ok": "invoke"}
            service.invoke.assert_called_once_with(_FAMILY + suffix, body)
            service.reset_mock()
        reply = http.post(_ROUTE + "execute", headers=HEADERS, json=_CONFIRM)
        assert reply.status_code == 200
        service.invoke.assert_called_once_with(
            _FAMILY + "execute", {**_CONFIRM, "keep_copies": False}
        )
        service.reset_mock()
        for suffix, body in (
            *_INVALID,
            ("preview", {"paths": []}),
            ("preview", {"keep_copies": False}),
            ("execute", {**_CONFIRM, "paths": ["new.mp3"]}),
        ):
            assert http.post(_ROUTE + suffix, headers=HEADERS, json=body).status_code == 422
        service.invoke.assert_not_called()


def test_typed_tools_keep_the_whole_scope_and_copy_choice() -> None:
    service = _service()

    async def exercise() -> None:
        async with Client(create_mcp_server(service)) as mcp:
            for suffix, body in _CALLS:
                reply = await mcp.call_tool("library_rename_batch_" + suffix, body)
                assert not reply.is_error, reply.content
                assert reply.structured_content == {"ok": "invoke"}
                service.invoke.assert_called_once_with(_FAMILY + suffix, body)
                service.reset_mock()
            reply = await mcp.call_tool("library_rename_batch_execute", _CONFIRM)
            assert not reply.is_error, reply.content
            service.invoke.assert_called_once_with(
                _FAMILY + "execute", {**_CONFIRM, "keep_copies": False}
            )
            service.reset_mock()
            for suffix, body in _INVALID:
                reply = await mcp.call_tool("library_rename_batch_" + suffix, body)
                assert reply.is_error, (suffix, body)
            service.invoke.assert_not_called()

    asyncio.run(exercise())


def test_mcp_cannot_silently_widen_a_selection_into_a_whole_library() -> None:
    service = _service()

    async def exercise() -> None:
        async with Client(create_mcp_server(service)) as mcp:
            for suffix, body in (("preview", {}), ("execute", _CONFIRM)):
                reply = await mcp.call_tool(
                    "library_rename_batch_" + suffix, {**body, "paths": ["one.mp3"]}
                )
                assert reply.is_error, reply.content
                service.invoke.assert_not_called()

    asyncio.run(exercise())


def test_terminal_delegates_to_the_same_three_operations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    service = _service()
    monkeypatch.setattr(AppPaths, "from_platform", lambda: AppPaths.from_base(tmp_path / "app"))
    monkeypatch.setattr(AutomationService, "open", Mock(return_value=service))
    service.engine = Mock()
    lease = Mock()
    monkeypatch.setattr(writer_lease, "WriterLease", lease)
    monkeypatch.setattr(call_client, "call_server", Mock(return_value=None))
    for suffix, body in _CALLS:
        operation = _FAMILY + suffix
        assert cli.main(["automation", "call", operation, "--input", json.dumps(body)]) == 0
        service.invoke.assert_called_once_with(operation, body)
        assert lease.return_value.start.call_count == (0 if suffix == "items" else 1)
        lease.reset_mock()
        assert json.loads(capsys.readouterr().out) == {"ok": "invoke"}
        service.reset_mock()
