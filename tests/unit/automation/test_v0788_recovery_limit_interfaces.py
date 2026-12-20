"""0.7.88 part A: the recovery-limit proposal on every interface.

``settings.update`` (and a profile import) saves a limit above the proposal and returns the
warning, never a refusal; ``settings.recovery_limit`` reports the measurement, the proposal, its
explanation and the warnings for saved or unsaved values through the catalog, the dispatch, HTTP,
MCP and the CLI (which prints the warnings); ``maintenance.backups.status`` carries the proposal;
a write refused at the limit names the need, the limit and the proposal. The test disk
(conftest) is 1 TiB with 512 GiB free, so the default 5 % reserve leaves 460.8 GiB of headroom
and the proposal at 50 % is about 230 GiB.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat import cli
from beatneat.application.recovery_capacity import clear_recovery_usage_cache
from beatneat.application.settings_profile import SettingsProfileService
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import _CAPABILITIES, AutomationService
from beatneat.config import AppPaths, UserSettings

pytestmark = pytest.mark.allow_loopback

TOKEN = "recovery-limit-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
GIB = 1024**3
TIB = 1024**4


@pytest.fixture
def paths(tmp_path: Path) -> AppPaths:
    return AppPaths.from_base(tmp_path / "app")


@pytest.fixture
def service(paths: AppPaths, tmp_path: Path) -> Iterator[AutomationService]:
    clear_recovery_usage_cache()
    opened = AutomationService.open(paths)
    recovery = tmp_path / "recovery"
    recovery.mkdir()
    (recovery / "kept.mp3").write_bytes(b"k" * 2048)
    opened.update_settings({"backup_directory": str(recovery)})
    try:
        yield opened
    finally:
        opened.close()
        clear_recovery_usage_cache()


def _mcp(server: Any, name: str, arguments: dict[str, Any]) -> Any:
    async def call() -> Any:
        async with Client(server) as client:
            return await client.call_tool(name, arguments)

    return asyncio.run(call())


def test_the_catalog_declares_the_read_only_report() -> None:
    catalog = {item.name: item for item in _CAPABILITIES}
    report = catalog["settings.recovery_limit"]
    assert not (report.mutates_database or report.mutates_media or report.uses_network)
    assert "warnings" in catalog["settings.update"].summary


def test_a_limit_above_the_proposal_is_saved_with_a_warning(service: AutomationService) -> None:
    updated = service.update_settings({"recovery_max_bytes": 300 * GIB})

    assert updated["recovery_max_bytes"] == 300 * GIB
    assert service.get_settings()["recovery_max_bytes"] == 300 * GIB
    (warning,) = updated["warnings"]
    assert "above the proposal" in warning and "Proposed: 230 GiB" in warning
    report = updated["recovery_limit"]
    assert report["proposal"]["proposed_bytes"] == 230 * GIB
    assert [item["code"] for item in report["warnings"]] == ["above_proposal"]


def test_a_limit_beyond_the_volume_is_saved_with_a_strong_warning(
    service: AutomationService,
) -> None:
    updated = service.update_settings({"recovery_max_bytes": 2 * TIB})
    assert updated["recovery_max_bytes"] == 2 * TIB
    (warning,) = updated["warnings"]
    assert "could fill the disk" in warning
    assert updated["recovery_limit"]["warnings"][0]["level"] == "strong"


def test_other_changes_and_limits_below_the_proposal_have_no_warning(
    service: AutomationService,
) -> None:
    unrelated = service.update_settings({"cache_ttl_days": 30})
    assert unrelated["warnings"] == [] and "recovery_limit" not in unrelated
    below = service.update_settings({"recovery_max_bytes": 100 * GIB})
    assert below["warnings"] == []
    following = service.update_settings(
        {"recovery_max_bytes": 2 * TIB, "recovery_limit_sizing": "follow_proposal"}
    )
    assert following["warnings"] == []
    assert following["recovery_limit"]["effective_maximum_bytes"] == 230 * GIB


def test_the_report_on_every_interface(
    service: AutomationService,
    paths: AppPaths,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    direct = service.recovery_limit_report()
    assert direct["read_only"] and direct["saved"] and direct["measured"]
    assert direct["current_file_count"] == 1 and direct["current_bytes"] == 2048
    assert direct["proposal"]["summary"].startswith("Proposed: 230 GiB (based on 512.0 GiB free")
    assert direct["warnings"] == []

    # Unsaved values are judged as if saved, and nothing is saved.
    unsaved = service.invoke(
        "settings.recovery_limit", {"changes": {"recovery_max_bytes": 300 * GIB}}
    )
    assert not unsaved["saved"] and unsaved["changes"] == {"recovery_max_bytes": 300 * GIB}
    assert [item["code"] for item in unsaved["warnings"]] == ["above_proposal"]
    assert service.get_settings()["recovery_max_bytes"] == 5 * GIB
    with pytest.raises(ValueError, match="recovery-limit settings"):
        service.invoke("settings.recovery_limit", {"changes": {"cache_ttl_days": 3}})

    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        response = client.post(
            "/v1/settings/recovery-limit",
            json={"changes": {"recovery_max_bytes": 300 * GIB}},
            headers=HEADERS,
        )
        assert response.status_code == 200
        assert response.json()["warnings"][0]["code"] == "above_proposal"
        refused = client.post(
            "/v1/settings/recovery-limit",
            json={"changes": {"recovery_limit_proposal_share_percent": 95}},
            headers=HEADERS,
        )
        assert refused.status_code == 400
        patched = client.patch(
            "/v1/settings", json={"changes": {"recovery_max_bytes": 300 * GIB}}, headers=HEADERS
        )
        assert patched.status_code == 200 and len(patched.json()["warnings"]) == 1

    server = create_mcp_server(service)
    tool = _mcp(server, "settings_recovery_limit", {"refresh": True})
    assert not tool.is_error
    assert tool.structured_content["proposal"]["proposed_bytes"] == 230 * GIB
    updated = _mcp(server, "settings_update", {"changes": {"recovery_max_bytes": 2 * TIB}})
    assert "could fill the disk" in updated.structured_content["warnings"][0]

    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    assert (
        cli.main(
            [
                "automation",
                "call",
                "settings.update",
                "--input",
                json.dumps({"changes": {"recovery_max_bytes": 3 * TIB}}),
            ]
        )
        == 0
    )
    printed = capsys.readouterr()
    assert json.loads(printed.out)["recovery_max_bytes"] == 3 * TIB
    assert "automation call: warning: Maximum recovery space 3,072 GiB" in printed.err
    assert cli.main(["automation", "call", "settings.recovery_limit"]) == 0
    report = capsys.readouterr()
    assert json.loads(report.out)["proposal"]["code"] == "proposed"
    assert "warning:" in report.err


def test_backup_status_carries_the_proposal(service: AutomationService) -> None:
    service.update_settings({"recovery_max_bytes": 300 * GIB})
    status = service.invoke("maintenance.backups.status", {})
    assert status["assessment"]["proposal"]["proposed_bytes"] == 230 * GIB
    assert len(status["warnings"]) == 1


def test_a_profile_import_returns_the_warnings(service: AutomationService, tmp_path: Path) -> None:
    profile = tmp_path / "profile.json"
    SettingsProfileService().export(UserSettings(recovery_max_bytes=2 * TIB), profile)
    preview = service.preview_settings_import(profile)
    assert any("could fill the disk" in warning for warning in preview["warnings"])
    applied = service.apply_settings_import(profile, confirmation_id=preview["preview_id"])
    assert applied["recovery_max_bytes"] == 2 * TIB
    assert any("could fill the disk" in warning for warning in applied["warnings"])


def test_a_write_refused_at_the_limit_names_the_proposal(service: AutomationService) -> None:
    service.update_settings({"recovery_limit_mode": "disk_space", "recovery_max_bytes": 4096})
    settings = service._settings()
    assessment = service._recovery_capacity(
        Path(str(settings.backup_directory)), planned_file_count=1, planned_bytes=4096
    )
    assert not assessment.allowed
    assert "This action needs 4.0 KiB" in assessment.message
    assert "Proposed limit for this volume: 230 GiB" in assessment.message
    with pytest.raises(ValueError, match="Recovery location limit reached: The recovery disk"):
        service._require_recovery_capacity(assessment)
    service.update_settings({"recovery_limit_sizing": "follow_proposal"})
    clear_recovery_usage_cache()
    allowed = service._recovery_capacity(
        Path(str(settings.backup_directory)), planned_file_count=1, planned_bytes=4096
    )
    assert allowed.allowed and allowed.limit_source == "proposal"
