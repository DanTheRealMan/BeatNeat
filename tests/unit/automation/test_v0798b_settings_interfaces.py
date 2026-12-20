"""0.7.98 part B: the new settings are read and written through HTTP, MCP, the
generic call and the terminal and named by ``system.capabilities``; the new operations answer on
every interface (``library.unsupported_audio.list``, ``library.manifest.*``,
``plex.artists.agent_mismatch.file_ids.*``). The UAT sandbox only."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat.application.settings_profile import (
    V0798B_MACHINE_LOCAL_FIELDS,
    V0798B_PROFILE_FIELDS,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths, UserSettings

pytestmark = pytest.mark.allow_loopback

TOKEN = "findings-0798b-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
_CHANGED: dict[str, object] = {
    "plex_agent_match_reviewer_override": "mismatch_only",
    "plex_agent_match_identity_check": "off",
    "plex_agent_match_file_ids": "flag_only",
    "scan_unsupported_audio": "skip",
    "zero_length_audio_report": "on_audit",
    "damaged_source_container": "off",
    "library_manifest_decoded_md5": "off",
    "library_manifest_scope": "audio_only",
    "duplicates_plex_outage": "refuse",
    "duplicate_copies_numbered_titles": "copy_marker",
    "replacement_copy_search": "library_only",
    "plex_database_backup_check": "off",
    "plex_database_backup_max_age_days": 10,
    "plex_outage_alert_minutes": 45,
    "plex_health_check_minutes": 0,
}
_LOCAL: dict[str, object] = {"plex_database_folder": "P:/Plex/Plug-in Support/Databases"}


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0798b-settings")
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
    assert set(_CHANGED) == set(V0798B_PROFILE_FIELDS)
    assert set(_LOCAL) == set(V0798B_MACHINE_LOCAL_FIELDS)
    defaults = UserSettings()
    assert defaults.plex_agent_match_reviewer_override == "with_confirmation"
    assert defaults.scan_unsupported_audio == "list"
    assert defaults.duplicates_plex_outage == "pause_and_resume"
    assert defaults.plex_database_backup_max_age_days == 7
    assert defaults.plex_health_check_minutes == 5
    with pytest.raises(ValueError):
        UserSettings(plex_outage_alert_minutes=0)
    with pytest.raises(ValueError):
        UserSettings(plex_health_check_minutes=121)
    with pytest.raises(ValueError):
        UserSettings(plex_database_folder="  ")


def test_every_interface_reads_and_writes_the_new_settings(service: AutomationService) -> None:
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        current = client.get("/v1/settings", headers=HEADERS)
        assert current.status_code == 200
        assert current.json()["replacement_copy_search"] == "library_recovery_and_recycle"
        patched = client.patch(
            "/v1/settings",
            json={"changes": {"plex_agent_match_file_ids": "off"}},
            headers=HEADERS,
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["plex_agent_match_file_ids"] == "off"
        invalid = client.patch(
            "/v1/settings", json={"changes": {"library_manifest_scope": "all"}}, headers=HEADERS
        )
        assert invalid.status_code == 400

    server = create_mcp_server(service)
    updated = _mcp(server, "settings_update", {"changes": {"plex_outage_alert_minutes": 90}})
    assert not updated.is_error, updated
    read = _mcp(server, "settings_get", {})
    text = "".join(getattr(item, "text", "") for item in read.content)
    assert '"plex_outage_alert_minutes": 90' in text

    generic = service.invoke("settings.update", {"changes": {**_CHANGED, **_LOCAL}})
    assert {field: generic[field] for field in _CHANGED} == _CHANGED
    assert {field: generic[field] for field in _LOCAL} == _LOCAL
    capabilities = {
        item["name"]: item for item in service.invoke("system.capabilities", {})["operations"]
    }
    summary = capabilities["settings.get"]["summary"]
    for field in (*_CHANGED, *_LOCAL):
        assert field in summary, field
    assert capabilities["plex.artists.agent_mismatch.file_ids.execute"]["mutates_media"] is True
    assert capabilities["plex.artists.agent_mismatch.file_ids.preview"]["mutates_media"] is False
    assert capabilities["library.unsupported_audio.list"]["mutates_database"] is False
    assert capabilities["library.manifest.verify"]["mutates_media"] is False


def test_the_new_operations_answer_on_every_interface(
    service: AutomationService, tmp_path: Path
) -> None:
    root = tmp_path / "library"
    root.mkdir()
    (root / "show.shn").write_bytes(b"")
    service.add_root(root)
    service.scan(roots=[root])
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        listed = client.post("/v1/library/unsupported-audio/list", json={}, headers=HEADERS)
        assert listed.status_code == 200, listed.text
        assert listed.json()["zero_length"] == 1
        exported = client.post(
            "/v1/library/manifest/export",
            json={"roots": [str(root)], "output_path": str(tmp_path / "m.jsonl")},
            headers=HEADERS,
        )
        assert exported.status_code == 200, exported.text
        verified = client.post(
            "/v1/library/manifest/verify",
            json={"manifest_path": str(tmp_path / "m.jsonl"), "depth": "sizes"},
            headers=HEADERS,
        )
        assert verified.status_code == 200 and verified.json()["ok"] is True
        bad = client.post(
            "/v1/plex/artists/agent-mismatch/file-ids/preview",
            json={"paths": [], "from_musicbrainz_ids": [], "to_musicbrainz_id": "x"},
            headers=HEADERS,
        )
        assert bad.status_code == 422
    server = create_mcp_server(service)
    mcp_listed = _mcp(server, "library_unsupported_audio_list", {"zero_length_only": True})
    assert not mcp_listed.is_error, mcp_listed
    refused = _mcp(server, "plex_artists_agent_mismatch_file_ids_undo", {"operation_id": "0" * 32})
    assert refused.is_error
    with pytest.raises(ValueError):
        service.invoke("library.manifest.verify", {"manifest_path": str(tmp_path / "none.jsonl")})


def test_the_terminal_reads_and_writes_the_new_settings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    request = tmp_path / "update.json"
    request.write_text(
        json.dumps({"changes": {"duplicates_plex_outage": "refuse"}}), encoding="utf-8"
    )

    assert main(["automation", "call", "settings.update", "--input-file", str(request)]) == 0
    assert json.loads(capsys.readouterr().out)["duplicates_plex_outage"] == "refuse"
    assert main(["automation", "call", "library.unsupported_audio.list"]) == 0
    assert json.loads(capsys.readouterr().out)["total"] == 0
