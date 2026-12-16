"""Audio leveling transports validate and delegate the same operation arguments."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import Mock, call

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat.automation.api import create_api_app
from beatneat.automation.audio_leveling_operations import LevelingRequest
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths

pytestmark = pytest.mark.allow_loopback

_REQUEST = {"scope": {"library": True}, "method": "tags", "mode": "track", "target_lufs": -23}
_CALLS: dict[str, dict[str, object]] = {
    "plan": {"request": _REQUEST},
    "measure": {"request": _REQUEST},
    "preview": {"measurement_run_id": "a" * 32},
    "execute": {"confirmation_id": "b" * 64},
    "undo": {"operation_id": "c" * 32},
}
_NORMALIZED = {
    name: {
        "request": LevelingRequest.model_validate(_REQUEST).model_dump(
            mode="json", exclude_none=True
        )
    }
    if "request" in arguments
    else arguments
    for name, arguments in _CALLS.items()
}


def _recording_service() -> Mock:
    service = Mock(spec=AutomationService)
    service.invoke.return_value = {"recorded": True}
    return service


def test_http_leveling_routes_validate_arguments_and_pass_the_exact_ids() -> None:
    service = _recording_service()
    headers = {"Authorization": "Bearer test-token"}
    with TestClient(create_api_app(service, api_token="test-token")) as http:
        assert http.post("/v1/library/leveling/plan", json=_CALLS["plan"]).status_code == 401
        for name, arguments in _CALLS.items():
            response = http.post(f"/v1/library/leveling/{name}", json=arguments, headers=headers)
            assert response.status_code == 200, (name, response.text)
            assert response.json() == {"recorded": True}
        for name, arguments in (
            ("plan", {"request": {"scope": {"library": True}, "target_lufs": -17}}),
            ("measure", {"request": {"scope": {}}}),
            ("preview", {"measurement_run_id": "wrong length"}),
            ("execute", {"preview_id": "b" * 64}),
            ("undo", {"operation_id": "short"}),
        ):
            response = http.post(f"/v1/library/leveling/{name}", json=arguments, headers=headers)
            assert response.status_code == 422, (name, response.text)
    assert service.invoke.call_args_list == [
        call(f"library.leveling.{name}", arguments) for name, arguments in _NORMALIZED.items()
    ]


def test_mcp_leveling_tools_delegate_and_label_side_effects() -> None:
    service = _recording_service()

    async def exercise() -> None:
        async with Client(create_mcp_server(service)) as mcp:
            tools = {tool.name: tool for tool in (await mcp.list_tools()).tools}
            for name, arguments in _CALLS.items():
                tool = tools[f"library_leveling_{name}"]
                assert tool.annotations is not None
                assert tool.annotations.read_only_hint is (name == "plan")
                if name != "plan":
                    assert tool.annotations.destructive_hint is (name in {"execute", "undo"})
                result = await mcp.call_tool(tool.name, arguments)
                assert result.is_error is False, name
            invalid = await mcp.call_tool("library_leveling_execute", {"confirmation_id": "short"})
            assert invalid.is_error

    asyncio.run(exercise())
    assert service.invoke.call_args_list == [
        call(f"library.leveling.{name}", arguments) for name, arguments in _NORMALIZED.items()
    ]


def test_cli_generic_calls_leveling_plan_with_the_same_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        AppPaths, "from_platform", classmethod(lambda cls: AppPaths.from_base(tmp_path / "app"))
    )
    assert (
        main(["automation", "call", "library.leveling.plan", "--input", json.dumps(_CALLS["plan"])])
        == 0
    )
    result = json.loads(capsys.readouterr().out)
    assert result["total"] == result["potential_count"] == 0
