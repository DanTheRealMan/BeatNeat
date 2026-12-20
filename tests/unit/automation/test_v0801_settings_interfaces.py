"""0.8.1 (unreleased): the new settings are read and written through HTTP, MCP, the generic call
and the terminal and named by ``system.capabilities``; ``library.riff_wrapped_mp3.candidates``
reports the RIFF-wrapped MP3 repair's setting on every interface. The UAT sandbox only."""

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

from beatneat.application.settings_profile import V0801_PROFILE_FIELDS
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths, UserSettings

pytestmark = pytest.mark.allow_loopback

TOKEN = "findings-0801-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
_CHANGED: dict[str, object] = {
    "plex_check_unfetchable_poster": "presence_only",
    "plex_check_poster_size": "ignore",
    "plex_poster_upload_max_pixels": 1600,
    "plex_poster_upload_jpeg_quality": 70,
    "plex_poster_audit_workers": 1,
    "plex_poster_repair_cover_choice": "plurality",
    "plex_poster_misidentified_check": "placeholders_only",
    "plex_regroup_shared_containers": "refuse",
    "plex_database_backup_fallback": "off",
    "plex_database_backup_log_hours": 168,
    "riff_wrapped_mp3_repair": "off",
    "joint_credit_non_act_tails": "split",
    "joint_credit_single_artist_check": "off",
}


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0801-settings")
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
    assert set(_CHANGED) == set(V0801_PROFILE_FIELDS)
    defaults = UserSettings()
    assert defaults.plex_check_unfetchable_poster == "poster_missing"
    assert defaults.plex_check_poster_size == "smaller_is_different"
    assert defaults.plex_poster_upload_max_pixels == 3000
    assert defaults.plex_poster_upload_jpeg_quality == 90
    assert defaults.plex_poster_audit_workers == 4
    assert defaults.plex_poster_repair_cover_choice == "strict_majority"
    assert defaults.plex_poster_misidentified_check == "folder_and_placeholders"
    assert defaults.plex_regroup_shared_containers == "move_tracks"
    assert defaults.plex_database_backup_fallback == "plex_logs"
    assert defaults.plex_database_backup_log_hours == 12
    assert defaults.riff_wrapped_mp3_repair == "offer"
    assert defaults.joint_credit_non_act_tails == "not_acts"
    assert defaults.joint_credit_single_artist_check == "artist_search"


def test_every_interface_reads_and_writes_the_new_settings(service: AutomationService) -> None:
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        current = client.get("/v1/settings", headers=HEADERS)
        assert current.status_code == 200
        assert current.json()["plex_check_unfetchable_poster"] == "poster_missing"
        assert current.json()["plex_poster_upload_max_pixels"] == 3000
        patched = client.patch(
            "/v1/settings",
            json={"changes": {"plex_regroup_shared_containers": "refuse"}},
            headers=HEADERS,
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["plex_regroup_shared_containers"] == "refuse"
        for invalid_change in (
            {"plex_poster_upload_max_pixels": 599},
            {"plex_poster_audit_workers": 17},
            {"plex_poster_misidentified_check": "folder"},
        ):
            invalid = client.patch(
                "/v1/settings", json={"changes": invalid_change}, headers=HEADERS
            )
            assert invalid.status_code == 400, invalid_change

    server = create_mcp_server(service)
    updated = _mcp(server, "settings_update", {"changes": {"plex_database_backup_log_hours": 36}})
    assert not updated.is_error, updated
    read = _mcp(server, "settings_get", {})
    assert '"plex_database_backup_log_hours": 36' in _text(read)

    generic = service.invoke("settings.update", {"changes": dict(_CHANGED)})
    assert {field: generic[field] for field in _CHANGED} == _CHANGED
    capabilities = {
        item["name"]: item for item in service.invoke("system.capabilities", {})["operations"]
    }
    summary = capabilities["settings.get"]["summary"]
    for field in _CHANGED:
        assert field in summary, field
    # The catalog describes current behaviour: no version labels.
    assert re.search(r"\b0\.\d+\.\d+", summary) is None


def test_the_riff_candidates_report_the_setting_on_every_interface(
    service: AutomationService,
) -> None:
    offered = service.invoke("library.riff_wrapped_mp3.candidates", {"limit": 5})
    assert offered["settings"] == {"riff_wrapped_mp3_repair": "offer"}
    service.invoke("settings.update", {"changes": {"riff_wrapped_mp3_repair": "off"}})
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        listed = client.post(
            "/v1/library/riff-wrapped-mp3/candidates", json={"limit": 5}, headers=HEADERS
        )
        assert listed.status_code == 200, listed.text
        assert listed.json()["settings"] == {"riff_wrapped_mp3_repair": "off"}
        assert listed.json()["offer"] is None
    server = create_mcp_server(service)
    mcp_listed = _mcp(server, "library_riff_wrapped_mp3_candidates", {"limit": 5})
    assert not mcp_listed.is_error, mcp_listed
    assert json.loads(_text(mcp_listed))["settings"] == {"riff_wrapped_mp3_repair": "off"}


def test_the_terminal_reads_and_writes_the_new_settings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    request = tmp_path / "update.json"
    request.write_text(
        json.dumps(
            {
                "changes": {
                    "joint_credit_single_artist_check": "off",
                    "plex_poster_upload_jpeg_quality": 60,
                }
            }
        ),
        encoding="utf-8",
    )

    assert main(["automation", "call", "settings.update", "--input-file", str(request)]) == 0
    updated = json.loads(capsys.readouterr().out)
    assert updated["joint_credit_single_artist_check"] == "off"
    assert updated["plex_poster_upload_jpeg_quality"] == 60
    assert main(["automation", "call", "settings.get"]) == 0
    read = json.loads(capsys.readouterr().out)
    assert read["joint_credit_single_artist_check"] == "off"
    assert read["plex_poster_upload_jpeg_quality"] == 60
