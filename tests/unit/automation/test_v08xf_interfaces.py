"""0.8.x (unreleased), part F: the new settings and the rejected-key status on every interface.

``album_choice_fingerprint_edit``, ``musicbrainz_mirror_busy_retries`` and
``musicbrainz_browse_time_limit_seconds`` are read and written through HTTP, MCP, the generic
call and the terminal, carried by settings profiles from v75 and named by
``system.capabilities``; ``system.status`` reports ``provider_credentials`` (a rejected AcoustID
key) on HTTP and MCP. The UAT sandbox only.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat.application import settings_profile
from beatneat.application.settings_profile import (
    PROFILE_SCHEMA,
    V08XAC_PROFILE_FIELDS,
    V08XC_PROFILE_FIELDS,
    V08XD_PROFILE_FIELDS,
    V08XF_PROFILE_FIELDS,
    V08XH_PROFILE_FIELDS,
    V08XRC_PROFILE_FIELDS,
    V08XT_PROFILE_FIELDS,
    V08XY_PROFILE_FIELDS,
    V08XZ_PROFILE_FIELDS,
    V0836DQ_PROFILE_FIELDS,
    V0836LM_PROFILE_FIELDS,
    V0837_PROFILE_FIELDS,
    SettingsProfileError,
    SettingsProfileService,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths, UserSettings
from beatneat.providers import acoustid
from beatneat.providers.credential_health import CREDENTIALS
from beatneat.providers.credentials import ACOUSTID_USER_KEY_REFERENCE

pytestmark = pytest.mark.allow_loopback

TOKEN = "identification-fixes-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
_CHANGED: dict[str, object] = {
    "album_choice_fingerprint_edit": "review",
    "musicbrainz_mirror_busy_retries": 0,
    "musicbrainz_browse_time_limit_seconds": 120,
}


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v08xf")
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


def test_the_field_set_the_defaults_and_their_bounds() -> None:
    assert set(_CHANGED) == set(V08XF_PROFILE_FIELDS)
    defaults = UserSettings()
    assert defaults.album_choice_fingerprint_edit == "parent_album"
    assert defaults.musicbrainz_mirror_busy_retries == 3
    assert defaults.musicbrainz_browse_time_limit_seconds == 60
    with pytest.raises(ValueError):
        UserSettings(musicbrainz_mirror_busy_retries=9)
    with pytest.raises(ValueError):
        UserSettings(musicbrainz_browse_time_limit_seconds=5)
    assert not set(_CHANGED) & settings_profile._MACHINE_LOCAL_FIELDS


def test_a_v74_profile_predates_them_and_keeps_the_current_values(tmp_path: Path) -> None:
    target = tmp_path / "profile.json"
    SettingsProfileService().export(UserSettings(**_CHANGED), target)  # type: ignore[arg-type]
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert {field: document["settings"][field] for field in _CHANGED} == _CHANGED
    # As 0.8.21-0.8.23 wrote it: v74, without these settings (nor part T's, one v75, nor the
    # rename carry's v76).
    document["schema"] = "mp3-cleaner-settings-profile-v74"
    document["preserved_on_import"] = [  # before v101: no Mood review switch
        field for field in document["preserved_on_import"] if field != "mood_review_low_confidence"
    ]
    for field in (
        settings_profile.V0838_PROFILE_FIELDS
        | settings_profile.V0839_PROFILE_FIELDS
        | settings_profile.V0840_PROFILE_FIELDS
        | settings_profile.V0841CXQ_PROFILE_FIELDS
        | settings_profile.V0842CXY_PROFILE_FIELDS
        | settings_profile.V0843_PROFILE_FIELDS
        | settings_profile.V0844_PROFILE_FIELDS
        | settings_profile.V0845LV_PROFILE_FIELDS
        | settings_profile.V0846TP_PROFILE_FIELDS
        | settings_profile.V0846DW_PROFILE_FIELDS
        | settings_profile.V0847GT_PROFILE_FIELDS
        | settings_profile.V0849TK_PROFILE_FIELDS
        | settings_profile.V0850PN_PROFILE_FIELDS
        | settings_profile.V0851SS_PROFILE_FIELDS
        | settings_profile.V0852_HOME_PROFILE_FIELDS
        | settings_profile.V0852_TOOLS_PROFILE_FIELDS
        | settings_profile.V0853_PROFILE_FIELDS
        | settings_profile.V0854_PROFILE_FIELDS
        | settings_profile.V0856_PROFILE_FIELDS
        | settings_profile.V0858_PROFILE_FIELDS
        | settings_profile.V0859_PROFILE_FIELDS
        | settings_profile.V0860_PROFILE_FIELDS
        | settings_profile.V0861_PROFILE_FIELDS
        | settings_profile.V0862_PROFILE_FIELDS
        | settings_profile.V0863_PROFILE_FIELDS
        | settings_profile.V0864_PROFILE_FIELDS
        | settings_profile.V0865_PLEX_FOLLOWUP_PROFILE_FIELDS
        | settings_profile.V0910_PROFILE_FIELDS
        | settings_profile.V0920_PROFILE_FIELDS
        | settings_profile.V0940_PROFILE_FIELDS
        | settings_profile.V0950_PROFILE_FIELDS
        | settings_profile.V0960_PROFILE_FIELDS
        | settings_profile.V0980_PROFILE_FIELDS
        | settings_profile.V0990_PROFILE_FIELDS
        | settings_profile.V09100_PROFILE_FIELDS
        | settings_profile.V0911_PROFILE_FIELDS
        | settings_profile.V0913_PROFILE_FIELDS
    ):
        document["settings"].pop(field)
    document["settings"]["duplicate_copies_analysis_workers"] = 3
    for field in (
        *_CHANGED,
        *V08XT_PROFILE_FIELDS,
        *V08XRC_PROFILE_FIELDS,
        *V08XC_PROFILE_FIELDS,
        *V08XD_PROFILE_FIELDS,
        *V08XY_PROFILE_FIELDS,
        *V08XH_PROFILE_FIELDS,
        *V08XZ_PROFILE_FIELDS,
        *V08XAC_PROFILE_FIELDS,
        *V0836LM_PROFILE_FIELDS,
        *V0836DQ_PROFILE_FIELDS,
        *V0837_PROFILE_FIELDS,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(musicbrainz_mirror_busy_retries=5)
    imported = SettingsProfileService().preview_import(target, current)
    assert imported.settings.musicbrainz_mirror_busy_retries == 5
    assert imported.settings.album_choice_fingerprint_edit == "parent_album"
    # A v74 profile may not name them.
    document["settings"]["musicbrainz_mirror_busy_retries"] = 1
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())


def test_every_interface_reads_and_writes_them(service: AutomationService) -> None:
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        current = client.get("/v1/settings", headers=HEADERS)
        assert current.status_code == 200
        assert current.json()["album_choice_fingerprint_edit"] == "parent_album"
        patched = client.patch(
            "/v1/settings",
            json={"changes": {"musicbrainz_browse_time_limit_seconds": 90}},
            headers=HEADERS,
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["musicbrainz_browse_time_limit_seconds"] == 90
        invalid = client.patch(
            "/v1/settings",
            json={"changes": {"musicbrainz_mirror_busy_retries": -1}},
            headers=HEADERS,
        )
        assert invalid.status_code == 400
    server = create_mcp_server(service)
    updated = _mcp(server, "settings_update", {"changes": {"musicbrainz_mirror_busy_retries": 1}})
    assert not updated.is_error, updated
    read = _mcp(server, "settings_get", {})
    text = "".join(getattr(item, "text", "") for item in read.content)
    assert '"musicbrainz_mirror_busy_retries": 1' in text
    generic = service.invoke("settings.update", {"changes": dict(_CHANGED)})
    assert {field: generic[field] for field in _CHANGED} == _CHANGED
    capabilities = {
        item["name"]: item for item in service.invoke("system.capabilities", {})["operations"]
    }
    summary = capabilities["settings.get"]["summary"]
    for field in _CHANGED:
        assert field in summary, field
    assert "provider_credentials" in capabilities["system.status"]["summary"]


def test_status_reports_a_rejected_key_on_every_interface(service: AutomationService) -> None:
    assert service.system_status()["provider_credentials"]["rejected"] == []
    CREDENTIALS.rejected(
        "acoustid",
        secret="synthetic-key",
        reason="invalid API key (AcoustID error 4)",
        http_status=400,
        code=4,
    )
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        status = client.get("/v1/system/status", headers=HEADERS)
        assert status.status_code == 200
        document = status.json()["provider_credentials"]
    assert [item["provider"] for item in document["rejected"]] == ["acoustid"]
    assert document["rejected"][0]["provider_code"] == 4
    assert "AcoustID application API key > Change…" in document["attention"][0]
    assert "synthetic-key" not in json.dumps(document)
    server = create_mcp_server(service)
    result = _mcp(server, "system_status", {})
    text = "".join(getattr(item, "text", "") for item in result.content)
    assert "provider_credentials" in text and "invalid API key" in text


def test_personal_key_and_fpcalc_health_are_shared_across_status_interfaces(
    service: AutomationService,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from beatneat.automation import service as automation_service

    class Credentials:
        def resolve(self, reference: str) -> str | None:
            assert reference == ACOUSTID_USER_KEY_REFERENCE
            return "synthetic-personal-key"

    class VersionProbe:
        def status(self, executable: str) -> dict[str, Any]:
            assert executable == "fpcalc"
            return {
                "version": "1.6.0",
                "warning": "Update Chromaprint to 1.6.2 or later.",
                "upgrade_commands": ["winget upgrade AcoustID.Chromaprint"],
            }

    monkeypatch.setattr(acoustid, "SecureCredentialResolver", Credentials)
    monkeypatch.setattr(automation_service, "FPCALC_VERSION", VersionProbe())
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: service.paths))
    direct = service.system_status()
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        response = client.get("/v1/system/status", headers=HEADERS)
        assert response.status_code == 200
        http = response.json()
    result = _mcp(create_mcp_server(service), "system_status", {})
    assert not result.is_error
    mcp = json.loads("".join(getattr(item, "text", "") for item in result.content))
    assert main(["automation", "status", "--json"]) == 0
    cli = json.loads(capsys.readouterr().out)

    for status in (direct, http, mcp, cli):
        assert status["acoustid_user_key"] == direct["acoustid_user_key"]
        assert status["acoustid_user_key"]["state"] == "set"
        assert status["acoustid_user_key"]["get_key_url"] == "https://acoustid.org/api-key"
        assert status["fpcalc"] == direct["fpcalc"]
        assert status["fpcalc"]["version"] == "1.6.0"
        assert "synthetic-personal-key" not in json.dumps(status)
    assert main(["automation", "status"]) == 0
    human_status = capsys.readouterr().out
    assert "AcoustID user API key: set." in human_status
    assert "Chromaprint fpcalc: 1.6.0" in human_status
    assert "winget upgrade AcoustID.Chromaprint" in human_status


def test_missing_personal_key_health_uses_the_deadline_only_before_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Credentials:
        def resolve(self, reference: str) -> str | None:
            assert reference == ACOUSTID_USER_KEY_REFERENCE
            return None

    monkeypatch.setattr(acoustid, "SecureCredentialResolver", Credentials)
    before = acoustid.acoustid_user_key_status(now=datetime(2026, 12, 31, 23, 59, tzinfo=UTC))
    assert before["state"] == "missing"
    assert "will require" in before["message"] and "January 1, 2027" in before["message"]
    assert before["get_key_url"] in before["message"]
    after = acoustid.acoustid_user_key_status(now=datetime(2027, 1, 1, tzinfo=UTC))
    assert after["state"] == "missing"
    assert "requires" in after["message"] and "January 1, 2027" not in after["message"]


def test_the_terminal_reads_and_writes_them(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    request = tmp_path / "update.json"
    request.write_text(
        json.dumps({"changes": {"album_choice_fingerprint_edit": "review"}}), encoding="utf-8"
    )
    assert main(["automation", "call", "settings.update", "--input-file", str(request)]) == 0
    assert json.loads(capsys.readouterr().out)["album_choice_fingerprint_edit"] == "review"
    assert main(["automation", "call", "system.status"]) == 0
    assert "provider_credentials" in json.loads(capsys.readouterr().out)
