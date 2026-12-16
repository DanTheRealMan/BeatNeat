"""0.7.94 (part A): the group-processing settings are read and written through HTTP, MCP, the
generic call and the terminal (``beatneat automation call``), and named by
``system.capabilities``. The UAT sandbox only."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat.application.settings_profile import V0794A_PROFILE_FIELDS
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths

pytestmark = pytest.mark.allow_loopback

TOKEN = "group-processing-0794a-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
_CHANGED: dict[str, object] = {
    "tranche_gate_counts": "all_problems",
    "tranche_pilot_auto_continue": "when_clean",
    "tranche_plex_outage": "fail",
    "tranche_post_write_audits": "off",
    "tranche_retry_round": "off",
    "full_auto_plex_tail": "blocking",
    "full_auto_preview_identity_reuse": "rehash",
    "reviewed_cover_caa_large_original": "drop",
    "cover_retry_verification": "off",
}


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0794a-settings")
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
    assert set(_CHANGED) == set(V0794A_PROFILE_FIELDS)
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        current = client.get("/v1/settings", headers=HEADERS)
        assert current.status_code == 200
        assert current.json()["full_auto_plex_tail"] == "overlap_next_batch"
        assert current.json()["tranche_gate_counts"] == "write_failures"
        patched = client.patch(
            "/v1/settings", json={"changes": {"tranche_retry_round": "off"}}, headers=HEADERS
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["tranche_retry_round"] == "off"
        invalid = client.patch(
            "/v1/settings", json={"changes": {"tranche_retry_round": "twice"}}, headers=HEADERS
        )
        assert invalid.status_code == 400

    server = create_mcp_server(service)
    updated = _mcp(server, "settings_update", {"changes": {"full_auto_plex_tail": "blocking"}})
    assert not updated.is_error, updated
    read = _mcp(server, "settings_get", {})
    text = "".join(getattr(item, "text", "") for item in read.content)
    assert '"full_auto_plex_tail": "blocking"' in text
    refused = _mcp(server, "settings_update", {"changes": {"cover_retry_verification": "x"}})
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
    assert "blocking_phase" in capabilities["operations.runs.get"]["summary"]
    assert "continue_after_gate" in capabilities["operations.runs.resume"]["summary"]
    assert "plex_unreachable" in capabilities["library.tranche.execute"]["summary"]
    assert "plex_tail" in capabilities["library.full_auto.batches.execute"]["summary"]
    assert "verification_mismatch_count" in capabilities["artwork.cover_retries.execute"]["summary"]
    assert "database_statistics" in capabilities["system.activity"]["summary"]
    activity = service.invoke("system.activity", {})
    assert "database_statistics" in activity


def test_the_terminal_reads_and_writes_the_new_settings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    request = tmp_path / "update.json"
    request.write_text(
        json.dumps({"changes": {"tranche_pilot_auto_continue": "when_clean"}}), encoding="utf-8"
    )

    assert main(["automation", "call", "settings.update", "--input-file", str(request)]) == 0
    assert json.loads(capsys.readouterr().out)["tranche_pilot_auto_continue"] == "when_clean"
    assert main(["automation", "call", "settings.get"]) == 0
    current = json.loads(capsys.readouterr().out)
    assert current["tranche_pilot_auto_continue"] == "when_clean"
    assert current["reviewed_cover_caa_large_original"] == "pinned_rendition"
