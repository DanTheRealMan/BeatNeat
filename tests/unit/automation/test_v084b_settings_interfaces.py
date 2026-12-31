"""0.8.4 (unreleased, part B): the Windows notifications setting is read and written through HTTP,
MCP, the generic call and the terminal, and named by ``system.capabilities``. The UAT sandbox
only."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat.application.settings_profile import V0804B_PROFILE_FIELDS
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths, UserSettings

pytestmark = pytest.mark.allow_loopback

TOKEN = "notifications-0804b-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0804b-settings")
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


def _text(result: Any) -> str:
    return "".join(getattr(item, "text", "") for item in result.content)


def test_the_field_and_its_default() -> None:
    assert set(V0804B_PROFILE_FIELDS) == {"windows_notifications"}
    assert UserSettings().windows_notifications == "long_jobs"


def test_every_interface_reads_and_writes_the_setting(service: AutomationService) -> None:
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        current = client.get("/v1/settings", headers=HEADERS)
        assert current.status_code == 200
        assert current.json()["windows_notifications"] == "long_jobs"
        assert current.json()["notification_sounds"] == "attention"
        patched = client.patch(
            "/v1/settings",
            json={"changes": {"windows_notifications": "off", "notification_sounds": "warnings"}},
            headers=HEADERS,
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["windows_notifications"] == "off"
        assert patched.json()["notification_sounds"] == "attention"
        invalid = client.patch(
            "/v1/settings", json={"changes": {"windows_notifications": "always"}}, headers=HEADERS
        )
        assert invalid.status_code == 400

    server = create_mcp_server(service)
    updated = _mcp(server, "settings_update", {"changes": {"windows_notifications": "long_jobs"}})
    assert not updated.is_error, updated
    read = _mcp(server, "settings_get", {})
    assert '"windows_notifications": "long_jobs"' in _text(read)
    assert '"notification_sounds": "attention"' in _text(read)

    generic = service.invoke("settings.update", {"changes": {"windows_notifications": "off"}})
    assert generic["windows_notifications"] == "off"
    capabilities = {
        item["name"]: item for item in service.invoke("system.capabilities", {})["operations"]
    }
    summary = capabilities["settings.get"]["summary"]
    assert "windows_notifications" in summary
    assert "notification_sounds" in summary
    # The catalog describes current behaviour: no version labels.
    assert re.search(r"0\.\d+\.\d+", summary) is None


def test_the_terminal_reads_and_writes_the_setting(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    request = tmp_path / "update.json"
    request.write_text(
        json.dumps(
            {"changes": {"windows_notifications": "off", "notification_sounds": "warnings"}}
        ),
        encoding="utf-8",
    )

    assert main(["automation", "call", "settings.update", "--input-file", str(request)]) == 0
    assert json.loads(capsys.readouterr().out)["windows_notifications"] == "off"
    assert main(["automation", "call", "settings.get"]) == 0
    saved = json.loads(capsys.readouterr().out)
    assert saved["windows_notifications"] == "off"
    assert saved["notification_sounds"] == "attention"
