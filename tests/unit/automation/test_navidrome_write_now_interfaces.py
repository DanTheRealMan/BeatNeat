"""Only an explicit boolean carries the decision to risk losing plays on unread moves."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from tests.unit.automation.test_tag_import import _request
from tests.unit.automation.test_v0769_interface_surfaces import HEADERS, TOKEN, _service

from beatneat import cli
from beatneat.automation import call_client
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db import writer_lease

# The Windows event loop uses a socket pair. Both clients call in-process services.
pytestmark = pytest.mark.allow_loopback

_FLAG = "navidrome_write_now"
_CONFIRM = {"confirmation_id": "a" * 64}
_INVALID = (1, "true", "false", None)


def _calls(root: Path) -> dict[str, dict[str, Any]]:
    song = str(root / "First.mp3")
    first = {"path": song, "candidate_id": "candidate-a"}
    second = {"path": str(root / "Second.mp3"), "candidate_id": "candidate-b"}
    album = {"path": song, "review_id": "the-album"}
    selections = {"selections": [first, second]}
    track = {"path": song, "inventory_id": 1}
    actions = [{"action": "case", "field": "title", "mode": "upper"}]
    # Permission to move *after* tags never grants permission to write *after* a move.
    move = {"navidrome_unread": "move"}
    return {
        "review.apply.preview": first,
        "review.apply.execute": {**first, **_CONFIRM, **move},
        "review.apply.bulk_preview": selections,
        "review.apply.bulk_execute": {**selections, **_CONFIRM, **move},
        "review.album.apply.preview": album,
        "review.album.apply.execute": {**album, **_CONFIRM},
        "library.tags.import.preview": _request((song, "New title")),
        "library.tags.preview": {"tracks": [{**track, "actions": actions}]},
        "library.tags.names.preview": {"tracks": [track]},
        "library.tags.apply": _CONFIRM,
        "library.tags.batch.preview": {"tracks": [track], "actions": actions},
        "library.tags.batch.apply": _CONFIRM,
    }


def _response(root: Path, write_now: bool) -> dict[str, Any]:
    return {
        "navidrome_unread_moves": [str(root / "First.mp3")],
        "navidrome_wait_note": "Navidrome hasn't read the move yet.",
        _FLAG: write_now,
    }


def _recording(root: Path) -> Mock:
    service = _service()
    service.invoke.side_effect = lambda name, body: _response(root, body.get(_FLAG, False))

    def single(*args: object, **options: Any) -> dict[str, Any]:
        return _response(root, options.get(_FLAG, False))

    service.preview_review_apply.side_effect = single
    service.execute_review_apply.side_effect = single
    return service


def _choices(body: dict[str, Any]) -> Iterator[tuple[dict[str, Any], bool]]:
    yield body, False
    yield {**body, _FLAG: True}, True
    yield {**body, _FLAG: False}, False


def _assert_forwarded(service: Mock, name: str, expected: dict[str, Any]) -> None:
    if name in {"review.apply.preview", "review.apply.execute"}:
        method = (
            service.preview_review_apply
            if name.endswith("preview")
            else service.execute_review_apply
        )
        assert method.call_count == 1
        args, body = method.call_args
        assert args == (Path(expected["path"]), expected["candidate_id"])
    else:
        assert service.invoke.call_count == 1
        operation, body = service.invoke.call_args.args
        assert operation == name
    assert body.get(_FLAG, False) is expected.get(_FLAG, False)
    for field in ("confirmation_id", "navidrome_unread", "selections"):
        if field in expected:
            assert body[field] == expected[field]
    service.reset_mock()


def _assert_not_called(service: Mock) -> None:
    service.invoke.assert_not_called()
    service.preview_review_apply.assert_not_called()
    service.execute_review_apply.assert_not_called()


@pytest.mark.parametrize("review", [True, False], ids=["review", "tags"])
def test_http_requires_a_boolean_before_delegating(tmp_path: Path, review: bool) -> None:
    service = _recording(tmp_path)
    with TestClient(create_api_app(service, api_token=TOKEN)) as http:
        for name, body in _calls(tmp_path).items():
            if name.startswith("review.") != review:
                continue
            route = "/v1/" + name.replace(".", "/").replace("bulk_", "bulk-")
            for arguments, decision in _choices(body):
                reply = http.post(route, headers=HEADERS, json=arguments)
                assert reply.status_code == 200, (name, reply.text)
                assert reply.json() == _response(tmp_path, decision)
                _assert_forwarded(service, name, arguments)
            for value in _INVALID:
                reply = http.post(route, headers=HEADERS, json={**body, _FLAG: value})
                assert reply.status_code == 422, (name, value)
                _assert_not_called(service)


def test_typed_tools_require_a_boolean_before_delegating(tmp_path: Path) -> None:
    service = _recording(tmp_path)

    async def exercise() -> None:
        async with Client(create_mcp_server(service)) as mcp:
            for name, body in _calls(tmp_path).items():
                tool = name.replace(".", "_")
                for arguments, decision in _choices(body):
                    reply = await mcp.call_tool(tool, arguments)
                    assert not reply.is_error, (name, reply.content)
                    assert reply.structured_content == _response(tmp_path, decision)
                    _assert_forwarded(service, name, arguments)
                for value in _INVALID:
                    reply = await mcp.call_tool(tool, {**body, _FLAG: value})
                    assert reply.is_error, (name, value)
                    _assert_not_called(service)

    asyncio.run(exercise())


def test_command_keeps_the_choice_and_returns_preview_facts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    service = _recording(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", lambda: AppPaths.from_base(tmp_path / "app"))
    monkeypatch.setattr(AutomationService, "open", Mock(return_value=service))
    # 0.9.1: a change asks who holds writing first. Nobody does here, and no server answers.
    service.engine = Mock()
    monkeypatch.setattr(writer_lease, "WriterLease", Mock())
    monkeypatch.setattr(call_client, "call_server", Mock(return_value=None))
    for name, body in _calls(tmp_path).items():
        for arguments, decision in _choices(body):
            assert cli.main(["automation", "call", name, "--input", json.dumps(arguments)]) == 0
            service.invoke.assert_called_once_with(name, arguments)
            assert json.loads(capsys.readouterr().out) == _response(tmp_path, decision)
            service.reset_mock()
