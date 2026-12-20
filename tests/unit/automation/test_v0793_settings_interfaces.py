"""0.7.93: the storage-outage settings are read and written through HTTP, MCP, the generic call
and the terminal (``beatneat automation call``), and named by ``system.capabilities``. The UAT
sandbox only."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat.application.settings_profile import V0793_PROFILE_FIELDS
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths

pytestmark = pytest.mark.allow_loopback

TOKEN = "storage-outages-0793-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
_CHANGED: dict[str, object] = {
    "source_outage_wait_seconds": 600,
    "operation_runs_resume_after_outage": "manual",
}


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0793-settings")
    opened = AutomationService.open(seeded.app_paths)
    try:
        yield opened
    finally:
        opened.close()


def _mcp(server: Any, name: str, arguments: dict[str, Any]) -> Any:
    async def call() -> Any:
        async with Client(server) as client:
            return await client.call_tool(name, arguments)

    return asyncio.run(call())


def test_every_interface_reads_and_writes_the_new_settings(service: AutomationService) -> None:
    assert set(_CHANGED) == set(V0793_PROFILE_FIELDS)
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        current = client.get("/v1/settings", headers=HEADERS)
        assert current.status_code == 200
        assert current.json()["source_outage_wait_seconds"] == 120
        assert current.json()["operation_runs_resume_after_outage"] == "automatic"
        patched = client.patch(
            "/v1/settings",
            json={"changes": {"source_outage_wait_seconds": 0}},
            headers=HEADERS,
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["source_outage_wait_seconds"] == 0
        invalid = client.patch(
            "/v1/settings",
            json={"changes": {"source_outage_wait_seconds": 5000}},
            headers=HEADERS,
        )
        assert invalid.status_code == 400

    server = create_mcp_server(service)
    updated = _mcp(
        server, "settings_update", {"changes": {"operation_runs_resume_after_outage": "manual"}}
    )
    assert not updated.is_error, updated
    read = _mcp(server, "settings_get", {})
    text = "".join(getattr(item, "text", "") for item in read.content)
    assert '"operation_runs_resume_after_outage": "manual"' in text
    refused = _mcp(
        server, "settings_update", {"changes": {"operation_runs_resume_after_outage": "x"}}
    )
    assert refused.is_error

    generic = service.invoke("settings.update", {"changes": _CHANGED})
    assert {field: generic[field] for field in _CHANGED} == _CHANGED
    settings = service.invoke("settings.get", {})
    assert {field: settings[field] for field in _CHANGED} == _CHANGED
    capabilities = {
        item["name"]: item for item in service.invoke("system.capabilities", {})["operations"]
    }
    summary = capabilities["settings.get"]["summary"]
    for field in _CHANGED:
        assert field in summary, field
    assert "outage_resume" in capabilities["system.activity"]["summary"]
    assert "source_unreachable" in capabilities["library.tranche.execute"]["summary"]
    activity = service.invoke("system.activity", {})
    assert "outage_resume" in activity["runs"]


def test_the_terminal_reads_and_writes_the_new_settings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    request = tmp_path / "update.json"
    request.write_text(
        json.dumps({"changes": {"source_outage_wait_seconds": 45}}), encoding="utf-8"
    )

    assert main(["automation", "call", "settings.update", "--input-file", str(request)]) == 0
    assert json.loads(capsys.readouterr().out)["source_outage_wait_seconds"] == 45
    assert main(["automation", "call", "settings.get"]) == 0
    current = json.loads(capsys.readouterr().out)
    assert current["source_outage_wait_seconds"] == 45
    assert current["operation_runs_resume_after_outage"] == "automatic"


def test_the_recovery_usage_settings_on_every_interface(service: AutomationService) -> None:
    """0.7.93 (F1): read and written like any setting; system.activity shows the figures."""

    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        current = client.get("/v1/settings", headers=HEADERS).json()
        assert current["recovery_usage_check"] == "background_refresh"
        assert current["recovery_usage_refresh_minutes"] == 15
        assert current["recovery_usage_headroom_percent"] == 10
        patched = client.patch(
            "/v1/settings",
            json={"changes": {"recovery_usage_refresh_minutes": 30}},
            headers=HEADERS,
        )
        assert patched.status_code == 200 and patched.json()["recovery_usage_refresh_minutes"] == 30
        invalid = client.patch(
            "/v1/settings",
            json={"changes": {"recovery_usage_check": "never"}},
            headers=HEADERS,
        )
        assert invalid.status_code == 400
    server = create_mcp_server(service)
    updated = _mcp(server, "settings_update", {"changes": {"recovery_usage_headroom_percent": 25}})
    assert not updated.is_error
    assert service.invoke("settings.get", {})["recovery_usage_headroom_percent"] == 25
    usage = service.invoke("system.activity", {})["recovery_usage"]
    assert usage["check"] == "background_refresh" and isinstance(usage["folders"], list)
