"""0.7.97 part B: the new settings are read and written through HTTP, MCP, the
generic call and the terminal and named by ``system.capabilities``; the new operations answer on
every interface (``library.content_speech.status``, ``library.mp2_in_mp3.*``,
``plex.artists.agent_mismatch.*``). The UAT sandbox only."""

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
    V0797B_MACHINE_LOCAL_FIELDS,
    V0797B_PROFILE_FIELDS,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths, UserSettings

pytestmark = pytest.mark.allow_loopback

TOKEN = "plex-operations-0797b-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
_CHANGED: dict[str, object] = {
    "plex_regroup_verify_attempts": 2,
    "plex_regroup_verify_delay_seconds": 10,
    "plex_album_consolidation_mixed_groups": "whole_group",
    "mp2_in_mp3_container": "rename_to_mp2",
    "mp2_conversion_bitrate": "match_source",
    "plex_agent_mismatch_detection": "off",
    "plex_agent_mismatch_fix": "report",
    "plex_agent_mismatch_min_files": 3,
}
_LOCAL: dict[str, object] = {
    "content_speech_device": "auto",
    "content_speech_compute_type": "int8_float16",
    "content_speech_cpu_threads": 4,
    "content_speech_model_download": "allow",
}


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0797b-settings")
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
    assert set(_CHANGED) == set(V0797B_PROFILE_FIELDS)
    assert set(_LOCAL) == set(V0797B_MACHINE_LOCAL_FIELDS)
    defaults = UserSettings()
    assert defaults.plex_regroup_verify_attempts == 4
    assert defaults.plex_regroup_verify_delay_seconds == 30
    assert defaults.plex_album_consolidation_mixed_groups == "same_folder_parts"
    assert defaults.stale_frames_rewrite_consolidate == "after_verify"
    assert defaults.mp2_in_mp3_container == "convert_to_mp3"
    assert defaults.content_speech_device == "cpu"
    assert defaults.content_speech_compute_type == "int8"
    assert defaults.content_speech_model_download == "never"
    with pytest.raises(ValueError):
        UserSettings(plex_regroup_verify_attempts=0)
    with pytest.raises(ValueError):
        UserSettings(content_speech_cpu_threads=65)


def test_every_interface_reads_and_writes_the_new_settings(service: AutomationService) -> None:
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        current = client.get("/v1/settings", headers=HEADERS)
        assert current.status_code == 200
        assert current.json()["mp2_in_mp3_container"] == "convert_to_mp3"
        patched = client.patch(
            "/v1/settings",
            json={"changes": {"plex_agent_mismatch_fix": "unmatch"}},
            headers=HEADERS,
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["plex_agent_mismatch_fix"] == "unmatch"
        invalid = client.patch(
            "/v1/settings", json={"changes": {"mp2_conversion_bitrate": "128k"}}, headers=HEADERS
        )
        assert invalid.status_code == 400
        status = client.get("/v1/library/content-speech/status", headers=HEADERS)
        assert status.status_code == 200, status.text
        assert status.json()["install_command"] == "uv sync --frozen --extra speech"

    server = create_mcp_server(service)
    updated = _mcp(server, "settings_update", {"changes": {"content_speech_device": "auto"}})
    assert not updated.is_error, updated
    read = _mcp(server, "settings_get", {})
    text = "".join(getattr(item, "text", "") for item in read.content)
    assert '"content_speech_device": "auto"' in text
    speech = _mcp(server, "library_content_speech_status", {})
    assert not speech.is_error, speech

    generic = service.invoke("settings.update", {"changes": {**_CHANGED, **_LOCAL}})
    assert {field: generic[field] for field in _CHANGED} == _CHANGED
    assert {field: generic[field] for field in _LOCAL} == _LOCAL
    capabilities = {
        item["name"]: item for item in service.invoke("system.capabilities", {})["operations"]
    }
    summary = capabilities["settings.get"]["summary"]
    for field in (*_CHANGED, *_LOCAL):
        assert field in summary, field
    assert capabilities["library.mp2_in_mp3.execute"]["mutates_media"] is True
    assert capabilities["library.mp2_in_mp3.preview"]["mutates_media"] is False
    assert capabilities["plex.artists.agent_mismatch.audit"]["mutates_database"] is False
    assert capabilities["plex.artists.agent_mismatch.execute"]["mutates_database"] is True


def test_the_new_operations_refuse_bad_requests_on_every_interface(
    service: AutomationService,
) -> None:
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        empty = client.post("/v1/library/mp2-in-mp3/preview", json={"paths": []}, headers=HEADERS)
        assert empty.status_code == 422
        journal = client.post("/v1/library/mp2-in-mp3/journal", json={}, headers=HEADERS)
        assert journal.status_code == 200, journal.text
        assert journal.json()["count"] == 0
        agent = client.post("/v1/plex/artists/agent-mismatch/journal", json={}, headers=HEADERS)
        assert agent.status_code == 200 and agent.json()["count"] == 0
        no_undo = client.post(
            "/v1/library/mp2-in-mp3/undo", json={"run_id": "0" * 32}, headers=HEADERS
        )
        assert no_undo.status_code == 400
    server = create_mcp_server(service)
    listed = _mcp(server, "library_mp2_in_mp3_journal", {})
    assert not listed.is_error, listed
    refused = _mcp(server, "plex_artists_agent_mismatch_undo", {})
    assert refused.is_error
    with pytest.raises(ValueError):
        service.invoke("plex.artists.agent_mismatch.undo", {"fix_ids": ["0" * 32]})


def test_the_terminal_reads_and_writes_the_new_settings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    request = tmp_path / "update.json"
    request.write_text(
        json.dumps({"changes": {"content_speech_recognition": "local_whisper"}}), encoding="utf-8"
    )

    assert main(["automation", "call", "settings.update", "--input-file", str(request)]) == 0
    assert json.loads(capsys.readouterr().out)["content_speech_recognition"] == "local_whisper"
    assert main(["automation", "call", "library.content_speech.status"]) == 0
    status = json.loads(capsys.readouterr().out)
    assert status["enabled"] is True and status["machine_local"] is True
    assert main(["automation", "call", "library.mp2_in_mp3.journal"]) == 0
    assert json.loads(capsys.readouterr().out)["count"] == 0
