"""The Assistant's settings through HTTP, MCP, the generic call and the terminal, named by
``system.capabilities``; each has a reference row and an informational. The UAT sandbox only."""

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

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths
from beatneat.ui.assistant_settings import ROW_LABELS
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.setting_details import SETTING_DETAILS

pytestmark = pytest.mark.allow_loopback

TOKEN = "assistant-settings-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
FIELDS = (
    "assistant_enabled",
    "assistant_provider",
    "assistant_claude_model",
    "assistant_model",
    "assistant_endpoint_url",
    "assistant_privacy",
    "assistant_send_full_folder_paths",
)


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-assistant-settings")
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


def test_every_setting_has_a_row_a_reference_and_details() -> None:
    assert set(ROW_LABELS) == set(FIELDS)
    for field in FIELDS:
        reference = SETTINGS_BY_FIELD[field]
        assert reference.tab == "providers"
        assert reference.label == ROW_LABELS[field]
        assert reference.governs.strip()
        details = SETTING_DETAILS[field]
        for text in details.texts():
            assert re.search(r"\([a-z]{1,2}\)", text) is None, (field, text)


def test_every_interface_reads_and_writes_the_settings(service: AutomationService) -> None:
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        current = client.get("/v1/settings", headers=HEADERS).json()
        assert current["assistant_provider"] == "none"
        assert current["assistant_privacy"] == "tags"
        patched = client.patch(
            "/v1/settings",
            json={"changes": {"assistant_provider": "ollama", "assistant_model": "llama3.1"}},
            headers=HEADERS,
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["assistant_model"] == "llama3.1"
        refused = client.patch(
            "/v1/settings",
            json={"changes": {"assistant_endpoint_url": "http://192.0.2.10:11434"}},
            headers=HEADERS,
        )
        assert refused.status_code == 400

    server = create_mcp_server(service)
    updated = _mcp(server, "settings_update", {"changes": {"assistant_privacy": "tags_and_paths"}})
    assert not updated.is_error, updated
    assert '"assistant_privacy": "tags_and_paths"' in _text(_mcp(server, "settings_get", {}))

    generic = service.invoke("settings.update", {"changes": {"assistant_enabled": False}})
    assert generic["assistant_enabled"] is False
    capabilities = service.invoke("system.capabilities", {})
    summary = {item["name"]: item for item in capabilities["operations"]}["settings.get"]["summary"]
    for field in FIELDS:
        assert field in summary, field
    # The chat itself is a desktop interaction, declared as such.
    names = {item["name"] for item in capabilities["desktop_only_interactions"]}
    assert "assistant.chat" in names


def test_the_terminal_reads_and_writes_them(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    request = tmp_path / "update.json"
    request.write_text(
        json.dumps({"changes": {"assistant_claude_model": "claude-haiku-5-5"}}), encoding="utf-8"
    )
    assert main(["automation", "call", "settings.update", "--input-file", str(request)]) == 0
    assert json.loads(capsys.readouterr().out)["assistant_claude_model"] == "claude-haiku-5-5"
