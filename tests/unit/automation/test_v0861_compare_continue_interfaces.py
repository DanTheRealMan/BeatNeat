"""0.8.61: a paused Duplicates comparison through the HTTP API, MCP and the CLI.

``library.duplicates.audit`` takes ``from_checkpoint`` and ``max_groups`` with
``patterns: "compare"``, and ``patterns: "checkpoint"`` with ``control`` (``pause``, ``cancel``;
``stop`` is a deprecated alias of ``pause``).
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any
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


def _mock_service() -> Mock:
    service = Mock(spec=AutomationService)
    service.audit_duplicate_copies.return_value = {"checkpoint": {"exists": False}}
    return service


def _call(**overrides: Any) -> dict[str, Any]:
    """The facade call the interfaces make, with their defaults."""

    return {
        "paths": None,
        "statuses": None,
        "limit": 200,
        "offset": 0,
        "report": False,
        "patterns": None,
        "pattern": None,
        "search": "",
        "subsets": (),
        "skipped_groups": (),
        "from_checkpoint": "auto",
        "max_groups": None,
        "control": None,
        **overrides,
    }


def test_the_http_api_passes_the_checkpoint_arguments() -> None:
    service = _mock_service()
    app = create_api_app(service, api_token="test-token")
    headers = {"Authorization": "Bearer test-token"}
    route = "/v1/library/duplicates/audit"
    with TestClient(app) as client:
        bodies = (
            {"patterns": "compare", "from_checkpoint": "continue", "max_groups": 500},
            {"patterns": "checkpoint", "control": "stop"},
        )
        for body in bodies:
            response = client.post(route, json=body, headers=headers)
            assert response.status_code == 200, response.text
        refused = (
            {"patterns": "compare", "from_checkpoint": "restart"},
            {"patterns": "compare", "max_groups": 0},
            {"patterns": "checkpoint", "control": "restart"},
        )
        for body in refused:
            assert client.post(route, json=body, headers=headers).status_code == 422
    calls = service.audit_duplicate_copies.call_args_list
    first, second = calls[0].kwargs, calls[1].kwargs
    assert first["from_checkpoint"] == "continue" and first["max_groups"] == 500
    assert (second["patterns"], second["control"]) == ("checkpoint", "stop")


def test_mcp_passes_the_checkpoint_arguments() -> None:
    service = _mock_service()
    server = create_mcp_server(service)

    async def exercise() -> None:
        async with Client(server) as client:
            result = await client.call_tool(
                "library_duplicates_audit",
                {"patterns": "compare", "from_checkpoint": "start_over", "max_groups": 10},
            )
            assert result.is_error is False
            result = await client.call_tool(
                "library_duplicates_audit", {"patterns": "checkpoint", "control": "pause"}
            )
            assert result.is_error is False

    asyncio.run(exercise())
    calls = service.audit_duplicate_copies.call_args_list
    assert calls[0].kwargs == _call(patterns="compare", from_checkpoint="start_over", max_groups=10)
    assert calls[1].kwargs == _call(patterns="checkpoint", control="pause")


def test_the_cli_reads_and_cancels_the_paused_comparison(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        AppPaths, "from_platform", classmethod(lambda cls: AppPaths.from_base(tmp_path / "app"))
    )

    def call(arguments: dict[str, Any]) -> dict[str, Any]:
        assert (
            main(
                [
                    "automation",
                    "call",
                    "library.duplicates.audit",
                    "--input",
                    json.dumps(arguments),
                ]
            )
            == 0
        )
        found = json.loads(capsys.readouterr().out)
        return dict(found.get("result", found))

    status = call({"patterns": "checkpoint"})
    assert status["checkpoint"] == {"exists": False, "running": False, "can_continue": False}
    assert status["read_only"] is True
    # ``stop`` is the deprecated alias of ``pause``; nothing runs, so nothing is asked.
    stopped = call({"patterns": "checkpoint", "control": "stop"})
    assert stopped["control"] == "pause" and stopped["requested"] is False
    cancelled = call({"patterns": "checkpoint", "control": "cancel"})
    assert cancelled["discarded"] is False and cancelled["checkpoint"]["exists"] is False
    compared = call({"patterns": "compare", "max_groups": 1})
    assert compared["checkpoint"]["continued_from"] is None
