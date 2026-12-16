"""0.7.92: every new setting is read and written through HTTP, MCP, the generic call and the
terminal (``beatneat automation call``), and named by ``system.capabilities``. The UAT sandbox
only."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat.application.settings_profile import V0792_PROFILE_FIELDS
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths

pytestmark = pytest.mark.allow_loopback

TOKEN = "curation-rules-0792-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
_CHANGED: dict[str, str] = {
    "album_choice_near_match_mix": "own_release",
    "album_choice_themes_collection": "compilation",
    "album_artist_split_single": "various_artists",
    "album_choice_hits_bonus_disc": "review",
    "album_choice_soundtrack_rerecording": "review",
    "duration_mismatch_hold": "decoded_length",
    "operation_runs_resume_after_restart": "manual",
    # Finding 5: re-encoded and unavailable reviewed covers.
    "reviewed_cover_reencoded_pin": "exact_bytes",
    "reviewed_cover_caa_rendition_fallback": "pinned_url_only",
}


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0792-settings")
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
    assert set(_CHANGED) == set(V0792_PROFILE_FIELDS)
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        current = client.get("/v1/settings", headers=HEADERS)
        assert current.status_code == 200
        assert set(current.json()) >= V0792_PROFILE_FIELDS
        assert current.json()["album_artist_split_single"] == "track_act"
        patched = client.patch(
            "/v1/settings",
            json={"changes": {"album_artist_split_single": "a_side_act"}},
            headers=HEADERS,
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["album_artist_split_single"] == "a_side_act"
        invalid = client.patch(
            "/v1/settings",
            json={"changes": {"duration_mismatch_hold": "plex"}},
            headers=HEADERS,
        )
        assert invalid.status_code == 400

    server = create_mcp_server(service)
    updated = _mcp(
        server, "settings_update", {"changes": {"album_choice_near_match_mix": "review"}}
    )
    assert not updated.is_error, updated
    read = _mcp(server, "settings_get", {})
    text = "".join(getattr(item, "text", "") for item in read.content)
    assert '"album_choice_near_match_mix": "review"' in text
    refused = _mcp(server, "settings_update", {"changes": {"album_choice_hits_bonus_disc": "x"}})
    assert refused.is_error

    generic = service.invoke("settings.update", {"changes": _CHANGED})
    assert {field: generic[field] for field in _CHANGED} == _CHANGED
    with pytest.raises(ValueError):
        service.invoke("settings.update", {"changes": {"album_choice_themes_collection": "any"}})
    settings = service.invoke("settings.get", {})
    assert {field: settings[field] for field in _CHANGED} == _CHANGED
    capabilities = {
        item["name"]: item for item in service.invoke("system.capabilities", {})["operations"]
    }
    summary = capabilities["settings.get"]["summary"]
    for field in _CHANGED:
        assert field in summary, field


def test_the_terminal_reads_and_writes_the_new_settings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    request = tmp_path / "update.json"
    request.write_text(
        json.dumps({"changes": {"album_choice_soundtrack_rerecording": "soundtrack"}}),
        encoding="utf-8",
    )

    assert main(["automation", "call", "settings.update", "--input-file", str(request)]) == 0
    assert json.loads(capsys.readouterr().out)["album_choice_soundtrack_rerecording"] == (
        "soundtrack"
    )
    assert main(["automation", "call", "settings.get"]) == 0
    current = json.loads(capsys.readouterr().out)
    assert current["album_choice_soundtrack_rerecording"] == "soundtrack"
    assert current["duration_mismatch_hold"] == "hold_for_listen"
    assert current["album_choice_near_match_mix"] == "closest_album"
