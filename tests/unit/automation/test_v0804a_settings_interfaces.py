"""0.8.4 part A: the Row height and the Follow Windows theme are read and written through HTTP,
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

from beatneat.application.settings_profile import V0804A_PROFILE_FIELDS
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths, UserSettings

pytestmark = pytest.mark.allow_loopback

TOKEN = "appearance-0804a-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0804a-settings")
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


def test_the_field_set_and_the_defaults() -> None:
    assert set(V0804A_PROFILE_FIELDS) == {"table_row_height_mode"}
    defaults = UserSettings()
    assert defaults.table_row_height_mode == "standard"
    # A new installation follows Windows; Text size stays Medium.
    assert defaults.theme == "system"
    assert defaults.font_size == "medium"


def test_every_interface_reads_and_writes_the_appearance_settings(
    service: AutomationService,
) -> None:
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        current = client.get("/v1/settings", headers=HEADERS)
        assert current.status_code == 200
        assert current.json()["table_row_height_mode"] == "standard"
        patched = client.patch(
            "/v1/settings",
            json={"changes": {"table_row_height_mode": "comfortable", "theme": "system"}},
            headers=HEADERS,
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["table_row_height_mode"] == "comfortable"
        assert patched.json()["theme"] == "system"
        for invalid_change in (
            {"table_row_height_mode": "roomy"},
            {"table_row_height_mode": 28},
            {"theme": "follow_windows"},
        ):
            invalid = client.patch(
                "/v1/settings", json={"changes": invalid_change}, headers=HEADERS
            )
            assert invalid.status_code == 400, invalid_change

    server = create_mcp_server(service)
    updated = _mcp(server, "settings_update", {"changes": {"table_row_height_mode": "compact"}})
    assert not updated.is_error, updated
    read = _mcp(server, "settings_get", {})
    assert '"table_row_height_mode": "compact"' in _text(read)

    generic = service.invoke(
        "settings.update", {"changes": {"table_row_height_mode": "spacious", "theme": "light"}}
    )
    assert generic["table_row_height_mode"] == "spacious"
    assert generic["theme"] == "light"
    capabilities = {
        item["name"]: item for item in service.invoke("system.capabilities", {})["operations"]
    }
    summary = capabilities["settings.get"]["summary"]
    for field in ("theme", "font_size", "table_row_height_mode"):
        assert f"`{field}`" in summary, field
    assert re.search(r"0\.\d+\.\d+", summary) is None


def test_the_terminal_reads_and_writes_the_row_height(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    request = tmp_path / "update.json"
    request.write_text(
        json.dumps({"changes": {"table_row_height_mode": "comfortable"}}), encoding="utf-8"
    )

    assert main(["automation", "call", "settings.update", "--input-file", str(request)]) == 0
    assert json.loads(capsys.readouterr().out)["table_row_height_mode"] == "comfortable"
    assert main(["automation", "call", "settings.get"]) == 0
    assert json.loads(capsys.readouterr().out)["table_row_height_mode"] == "comfortable"
