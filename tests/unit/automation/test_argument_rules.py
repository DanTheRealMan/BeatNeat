"""A wrong name or a wrong kind of value is refused on every way in, for every operation."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Iterator, Mapping
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from mcp.server.mcpserver.exceptions import ToolError

from beatneat.automation import interface_map
from beatneat.automation.api import create_api_app
from beatneat.automation.argument_rules import (
    FREE_FORM,
    OWN_CHECK,
    ArgumentRefused,
    argument_document,
    check_arguments,
    free_form_places,
    known_arguments,
)
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import _CAPABILITIES, AutomationService

# asyncio opens a pair of local sockets on Windows.
pytestmark = pytest.mark.allow_loopback

OPERATIONS = [item.name for item in _CAPABILITIES]
WRONG = "zz_not_known"
TOKEN = "argument-rules-test"


class _Untouched:
    """A service that reaches nothing: whoever asks it for more than its check fails the test."""

    interface_version = AutomationService.interface_version
    activity = None
    writer_lease = None
    writer_readiness = None
    operation_runs = SimpleNamespace(resume=lambda _run_id, _arguments: pytest.fail("continued"))

    def invoke(self, operation: str, arguments: Any = None, **more: Any) -> Any:
        return AutomationService.invoke(self, operation, arguments, **more)  # type: ignore[arg-type]

    def submit_operation_run(self, operation: str, arguments: Any = None, **more: Any) -> Any:
        return AutomationService.submit_operation_run(self, operation, arguments, **more)  # type: ignore[arg-type]

    def ai_app_refusal(self, _operation: str | None, _arguments: object) -> None:
        return None

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"the service was asked for {name}")


@pytest.fixture(scope="module")
def client() -> Iterator[TestClient]:
    app = create_api_app(_Untouched(), api_token=TOKEN)  # type: ignore[arg-type]
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as opened:
        yield opened


@pytest.fixture(scope="module")
def tools() -> Any:
    return create_mcp_server(_Untouched())._tool_manager  # type: ignore[arg-type]


def _call(tools: Any, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    with pytest.raises(ToolError) as refused:
        asyncio.run(tools.call_tool(name, arguments, None))
    found: dict[str, Any] = json.loads(str(refused.value).partition(": ")[2])
    return found


def test_the_rules_know_every_operation() -> None:
    assert set(argument_document()["operations"]) == set(OPERATIONS)


def test_every_operation_refuses_an_unknown_name_in_the_service() -> None:
    for operation in set(OPERATIONS) - OWN_CHECK:
        with pytest.raises(ArgumentRefused, match=WRONG):
            _Untouched().invoke(operation, {WRONG: 1})
        with pytest.raises(ArgumentRefused, match=WRONG):
            _Untouched().submit_operation_run(operation, {WRONG: 1})


def test_every_operation_refuses_an_unknown_name_on_the_generic_route(client: TestClient) -> None:
    for operation in set(OPERATIONS) - OWN_CHECK:
        answer = client.post(f"/v1/operations/{operation}", json={"arguments": {WRONG: 1}})
        assert answer.status_code == 422, operation
        detail = answer.json()["detail"][0]
        assert detail["loc"] == ["body", "arguments", WRONG], operation
        assert (detail["error"], detail["argument"]) == ("unknown_argument", WRONG)
    sent = {"operation": "history.activity", "arguments": {"limitt": 5}}
    answer = client.post("/v1/operations/runs/submit", json=sent)
    assert answer.status_code == 422
    assert answer.json()["detail"][0]["loc"] == ["body", "arguments", "limitt"]


def _filled(path: str) -> str:
    return re.sub(r"\{[^}]*\}", "1", path)


def test_every_dedicated_route_refuses_an_unknown_name(client: TestClient) -> None:
    checked = 0
    for route in client.app.routes:  # type: ignore[attr-defined]
        if not isinstance(route, APIRoute) or not route.include_in_schema:
            continue
        if route.path == "/health":
            continue  # A probe asks it without a token, and may add a number against caches.
        for method in route.methods:
            operation = interface_map.route_operation(method, route.path, OPERATIONS)
            answer = client.request(method, _filled(route.path), params={WRONG: "1"})
            assert answer.status_code == 422, (method, route.path)
            if operation in OWN_CHECK:
                assert WRONG not in answer.text
            else:
                assert answer.json()["detail"][0]["loc"] == ["query", WRONG], route.path
            if route.body_field is None:
                continue
            answer = client.request(method, _filled(route.path), json={WRONG: 1})
            assert answer.status_code == 422, (method, route.path)
            if operation in OWN_CHECK:
                assert WRONG not in answer.text
            else:
                places = [item["loc"][-1] for item in answer.json()["detail"]]
                assert WRONG in places, route.path
            checked += 1
    assert checked > 400


def test_every_tool_refuses_an_unknown_name(tools: Any) -> None:
    for tool in tools.list_tools():
        assert tool.parameters["additionalProperties"] is False
        operation = interface_map.tool_operation(tool.name, OPERATIONS)
        if operation in OWN_CHECK:
            with pytest.raises(ToolError) as refused:
                asyncio.run(tools.call_tool(tool.name, {WRONG: 1}, None))
            assert WRONG not in str(refused.value)
            continue
        found = _call(tools, tool.name, {WRONG: 1})
        assert (found["status"], found["error"], found["argument"]) == (
            422,
            "unknown_argument",
            WRONG,
        ), tool.name
    for operation in set(OPERATIONS) - OWN_CHECK:
        sent = {"operation": operation, "arguments": {WRONG: 1}}
        assert _call(tools, "operation_call", sent)["argument"] == WRONG, operation


def test_free_objects_are_listed_with_their_reason() -> None:
    assert set(free_form_places()) == set(FREE_FORM)
    assert all(reason.strip() for reason in FREE_FORM.values())


def test_folder_choices_accept_resets_only_for_the_individual_folder_settings() -> None:
    from beatneat.domain.inbox import FOLDER_CHOICES

    operation = "library.intake.folders.update"
    document = argument_document()
    ref = document["operations"][operation]["choices"]["$ref"]
    assert set(document["models"][ref]["properties"]) == FOLDER_CHOICES
    check_arguments(operation, {"choices": dict.fromkeys(FOLDER_CHOICES)})
    check_arguments(operation, {"choices": {"tags": False, "playlist_ids": [["plex", "12"]]}})


CASES: tuple[tuple[str, dict[str, Any], str, str | None], ...] = (
    ("library.selection.summary", {"filter": {"gernre": "Rock"}}, "filter.gernre", "genre"),
    ("library.selection.summary", {"filter": {"year": True}}, "filter.year", None),
    (
        "library.intake.folders.update",
        {"folder": "Incoming", "choices": {"copise": "new"}},
        "choices.copise",
        "copies",
    ),
    (
        "library.intake.folders.update",
        {"folder": "Incoming", "choices": {"tags": 1}},
        "choices.tags",
        None,
    ),
    ("history.activity", {"limitt": 5}, "limitt", "limit"),
    ("library.sound.copies.update", {"original": ["C:/Music/a.mp3"]}, "original", "originals"),
    ("library.sound.preview", {"check_run_id": "x", "choosen": {}}, "choosen", "chosen"),
    (
        "library.playlists.arrange.preview",
        {"playlists": ["file:C:/Music/Drive.m3u8"], "copy_name": "Drive 2"},
        "copy_name",
        "playlists[].copy_name",
    ),
    (
        "library.sound.check",
        {"request": {"scope": {}, "chain": {"steps": [{"step": "loudness", "tarcget": 1}]}}},
        "request.chain.steps[0].tarcget",
        "target_lufs",
    ),
    ("library.playlists.export.execute", {"replace": "yes"}, "replace", None),
    ("library.playlists.export.execute", {"replace": 1}, "replace", None),
    ("library.playlists.arrange.preview", {"keep": []}, "keep", None),
    ("library.sound.rows", {"check_run_id": "x", "limit": True}, "limit", None),
    ("library.sound.copies.update", {"originals": [""]}, "originals[0]", None),
    ("library.duplicates.remove.preview", {"remove_own_copies": False}, "remove_own_copies", None),
    ("library.duplicates.remove.preview", {"remove_own_copies": {}}, "remove_own_copies", None),
    (
        "library.moved_folder.takeover.preview",
        {"move_id": "0" * 32, "old_folder_is_gone": 1},
        "old_folder_is_gone",
        None,
    ),
    (
        "library.moved_folder.compare",
        {"old_folder": "D:/Music", "new_folderr": "E:/Music"},
        "new_folderr",
        "new_folder",
    ),
)


@pytest.mark.parametrize(("operation", "arguments", "argument", "nearest"), CASES)
def test_the_same_request_gets_the_same_refusal(
    client: TestClient,
    tools: Any,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    operation: str,
    arguments: dict[str, Any],
    argument: str,
    nearest: str | None,
) -> None:
    with pytest.raises(ArgumentRefused) as refused:
        check_arguments(operation, arguments)
    said = str(refused.value)
    assert said.endswith("Nothing was started.")
    routes = interface_map.http_routes_by_operation()[operation]
    names = interface_map.mcp_tools_by_operation()[operation]
    assert routes and names
    answers = [client.post(f"/v1/operations/{operation}", json={"arguments": arguments})]
    answers += [client.post(route.removeprefix("POST "), json=arguments) for route in routes]
    for answer in answers:
        assert answer.status_code == 422
        detail = answer.json()["detail"][0]
        assert (detail["argument"], detail["nearest"], detail["msg"]) == (argument, nearest, said)
    calls = [(name, arguments) for name in names]
    calls.append(("operation_call", {"operation": operation, "arguments": arguments}))
    for name, sent in calls:
        found = _call(tools, name, sent)
        assert (found["argument"], found["nearest"], found["message"]) == (argument, nearest, said)

    from beatneat import cli

    monkeypatch.setattr(
        AutomationService, "open", classmethod(lambda _cls, **_more: SimpleNamespace(close=int))
    )
    for command in (["call"], ["runs", "submit"]):
        code = cli.main(["automation", *command, operation, "--input", json.dumps(arguments)])
        assert code == 2
        assert said in capsys.readouterr().err


def test_a_text_with_json_from_a_tool_client_is_read_first(tools: Any) -> None:
    """Some MCP clients can only send a list as a text."""

    with pytest.raises(ToolError) as refused:
        asyncio.run(tools.call_tool("plex_sync_preview", {"paths": '["C:/Music/a.mp3"]'}, None))
    assert "unknown_argument" not in str(refused.value)
    assert "wrong_argument_type" not in str(refused.value)


def test_a_run_goes_on_with_what_it_was_submitted_with() -> None:
    from beatneat.automation.runs import _RunState

    run = _RunState.__new__(_RunState)
    with pytest.raises(AssertionError, match="was asked for"):
        _Untouched().invoke("library.sound.check", {"_beatneats_own_note": 1}, controls=run)


def test_an_old_saved_view_may_still_name_its_sort_column() -> None:
    layout: Mapping[str, Any] = {"source": "tracks", "sort_column": 2}
    assert "layout" in (known_arguments("library.saved_views.list_page") or {"layout": {}})
    check_arguments("library.saved_views.export", {"target": "C:/x.csv", "layout": layout})


def test_a_large_selection_is_checked_quickly() -> None:
    check_arguments("plex.sync.preview", {"paths": [f"C:/Music/{n}.mp3" for n in range(100_000)]})
