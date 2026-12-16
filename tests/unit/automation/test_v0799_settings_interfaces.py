"""0.7.99 (unreleased): the new settings are read and written through HTTP, MCP, the generic call
and the terminal and named by ``system.capabilities``; the new operations answer on every
interface (``library.joint_credit_ids.*``), and ``system.status`` reports the MusicBrainz mirror.
The UAT sandbox only."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat.application.settings_profile import V0799_PROFILE_FIELDS
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths, UserSettings

pytestmark = pytest.mark.allow_loopback

TOKEN = "findings-0799-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
_CHANGED: dict[str, object] = {
    "plex_agent_match_same_name_acts": "rewrite_all",
    "plex_agent_match_catalog_titles": "off",
    "album_frames_without_date": "skip",
    "musicbrainz_mirror_fallback": "fail",
    "musicbrainz_mirror_wait_seconds": 90,
    "musicbrainz_mirror_health_check_minutes": 0,
    "musicbrainz_mirror_alert_minutes": 30,
    "plex_check_joint_credit_ids": "diagnose_only",
    "joint_credit_ids_lookups": "cached_only",
    "duplicate_user_data_backup_cache": "off",
    "duplicate_user_data_restore_plan": "replan",
    "duplicate_user_data_live_lookup": "paths",
    "duplicate_user_data_read_workers": 4,
}


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0799-settings")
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


def test_the_field_sets_and_the_defaults() -> None:
    assert set(_CHANGED) == set(V0799_PROFILE_FIELDS)
    defaults = UserSettings()
    assert defaults.plex_agent_match_same_name_acts == "keep_apart"
    assert defaults.plex_agent_match_catalog_titles == "compare"
    assert defaults.album_frames_without_date == "clear_compilation_frames"
    assert defaults.musicbrainz_mirror_fallback == "public_rate_limited"
    assert defaults.musicbrainz_mirror_wait_seconds == 300
    assert defaults.musicbrainz_mirror_health_check_minutes == 5
    assert defaults.musicbrainz_mirror_alert_minutes == 10
    assert defaults.plex_check_joint_credit_ids == "diagnose_and_offer"
    assert defaults.joint_credit_ids_lookups == "cached_then_lookup"
    assert defaults.duplicate_user_data_backup_cache == "server_lifetime"
    assert defaults.duplicate_user_data_restore_plan == "reuse_preview"
    assert defaults.duplicate_user_data_live_lookup == "backup_keys_first"
    assert defaults.duplicate_user_data_read_workers == 8


def test_every_interface_reads_and_writes_the_new_settings(service: AutomationService) -> None:
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        current = client.get("/v1/settings", headers=HEADERS)
        assert current.status_code == 200
        assert current.json()["musicbrainz_mirror_fallback"] == "public_rate_limited"
        patched = client.patch(
            "/v1/settings",
            json={"changes": {"plex_check_joint_credit_ids": "off"}},
            headers=HEADERS,
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["plex_check_joint_credit_ids"] == "off"
        invalid = client.patch(
            "/v1/settings",
            json={"changes": {"duplicate_user_data_read_workers": 0}},
            headers=HEADERS,
        )
        assert invalid.status_code == 400
        status = client.get("/v1/system/status", headers=HEADERS)
        assert status.status_code == 200
        assert status.json()["musicbrainz_mirror"] == {"configured": False}

    server = create_mcp_server(service)
    updated = _mcp(server, "settings_update", {"changes": {"musicbrainz_mirror_alert_minutes": 25}})
    assert not updated.is_error, updated
    read = _mcp(server, "settings_get", {})
    text = "".join(getattr(item, "text", "") for item in read.content)
    assert '"musicbrainz_mirror_alert_minutes": 25' in text

    generic = service.invoke("settings.update", {"changes": dict(_CHANGED)})
    assert {field: generic[field] for field in _CHANGED} == _CHANGED
    capabilities = {
        item["name"]: item for item in service.invoke("system.capabilities", {})["operations"]
    }
    summary = capabilities["settings.get"]["summary"]
    for field in _CHANGED:
        assert field in summary, field
    assert "musicbrainz_mirror" in capabilities["system.status"]["summary"]
    assert capabilities["library.joint_credit_ids.execute"]["mutates_media"] is True
    assert capabilities["library.joint_credit_ids.preview"]["mutates_media"] is False
    assert capabilities["library.joint_credit_ids.audit"]["mutates_database"] is False
    assert capabilities["library.joint_credit_ids.undo"]["confirmation"] == "operation_id"


def test_the_joint_credit_operations_answer_on_every_interface(
    service: AutomationService,
) -> None:
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        audited = client.post("/v1/library/joint-credit-ids/audit", json={}, headers=HEADERS)
        assert audited.status_code == 200, audited.text
        assert audited.json()["read_only"] is True
        bad = client.post(
            "/v1/library/joint-credit-ids/preview", json={"paths": []}, headers=HEADERS
        )
        assert bad.status_code == 422
        unknown = client.post(
            "/v1/library/joint-credit-ids/audit",
            json={"statuses": ["nope"]},
            headers=HEADERS,
        )
        assert unknown.status_code == 422
    server = create_mcp_server(service)
    mcp_audit = _mcp(server, "library_joint_credit_ids_audit", {"limit": 5})
    assert not mcp_audit.is_error, mcp_audit
    refused = _mcp(server, "library_joint_credit_ids_undo", {"operation_id": "0" * 32})
    assert refused.is_error
    file_ids = _mcp(
        server,
        "plex_artists_agent_mismatch_file_ids_preview",
        {
            "paths": ["C:/none.mp3"],
            "from_musicbrainz_ids": ["11111111-2222-3333-4444-555555555555"],
            "to_musicbrainz_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
            "include_paths": ["C:/none.mp3"],
        },
    )
    # The path is no Library file: refused, and the include_paths argument is accepted.
    assert not file_ids.is_error, file_ids
    planned = json.loads("".join(getattr(item, "text", "") for item in file_ids.content))
    assert planned["file_count"] == 0 and planned["refused_count"] == 1
    assert planned["refused"][0]["reason"] == "not_current_inventory"


def test_the_terminal_reads_and_writes_the_new_settings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    request = tmp_path / "update.json"
    request.write_text(
        json.dumps({"changes": {"duplicate_user_data_restore_plan": "replan"}}), encoding="utf-8"
    )

    assert main(["automation", "call", "settings.update", "--input-file", str(request)]) == 0
    assert json.loads(capsys.readouterr().out)["duplicate_user_data_restore_plan"] == "replan"
    assert main(["automation", "call", "library.joint_credit_ids.audit"]) == 0
    assert json.loads(capsys.readouterr().out)["joint_credit_files"] == 0
