"""0.7.97 part A: the new settings are read and written through HTTP, MCP, the generic
call and the terminal, named by ``system.capabilities``; the new read-only operation
``library.title_repeats.audit`` and ``library.fingerprint.missing``'s new arguments answer on every
interface; the rule-conflict detector names the new rules. The UAT sandbox only."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat.application import rule_conflicts
from beatneat.application.settings_profile import V0797A_PROFILE_FIELDS
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths, UserSettings

pytestmark = pytest.mark.allow_loopback

TOKEN = "write-path-0797a-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
_CHANGED: dict[str, object] = {
    "manual_value_convergence": "record_substitution",
    "album_artist_convergence_scope": "album_title",
    "album_artist_convergence_spelling": "library_majority",
    "frames_only_backup": "backup_strategy",
    "title_repeat_suffix": "off",
    "tranche_source_checks": "refuse",
    "fingerprint_decode_fallback": "raw_only",
    "tranche_damaged_source_report": "list_only",
    "write_display_only_spelling": "never",
    "tranche_filename_collisions": "attention_only",
    "approval_conflict_seconds": 30,
    "album_date_film_premiere": "allow",
    "fingerprint_window_compare": "off",
    "stereo_rerecording_signal": "report",
    "stereo_era_first_year": 1964,
}


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0797a-settings")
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
    assert set(_CHANGED) == set(V0797A_PROFILE_FIELDS)
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        current = client.get("/v1/settings", headers=HEADERS)
        assert current.status_code == 200
        assert current.json()["manual_value_convergence"] == "write_as_given"
        assert current.json()["stereo_era_first_year"] == 1958
        patched = client.patch(
            "/v1/settings", json={"changes": {"title_repeat_suffix": "off"}}, headers=HEADERS
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["title_repeat_suffix"] == "off"
        for policy in ("number", "compare", "ask", "skip"):
            result = client.patch(
                "/v1/settings",
                json={"changes": {"tranche_filename_collisions": policy}},
                headers=HEADERS,
            )
            assert result.json()["tranche_filename_collisions"] == policy
        invalid = client.patch(
            "/v1/settings", json={"changes": {"approval_conflict_seconds": 0}}, headers=HEADERS
        )
        assert invalid.status_code == 400

    server = create_mcp_server(service)
    for policy in ("number", "compare", "ask", "skip"):
        saved = _mcp(
            server, "settings_update", {"changes": {"tranche_filename_collisions": policy}}
        )
        assert (
            not saved.is_error and service.get_settings()["tranche_filename_collisions"] == policy
        )
    updated = _mcp(server, "settings_update", {"changes": {"frames_only_backup": "retain"}})
    assert not updated.is_error, updated
    read = _mcp(server, "settings_get", {})
    text = "".join(getattr(item, "text", "") for item in read.content)
    assert '"frames_only_backup": "retain"' in text
    refused = _mcp(server, "settings_update", {"changes": {"stereo_era_first_year": 1990}})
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
    assert capabilities["library.title_repeats.audit"]["mutates_media"] is False
    assert capabilities["library.title_repeats.audit"]["mutates_database"] is False
    assert "deferred_stale" in capabilities["library.fingerprint.missing"]["summary"]


def test_the_new_operation_and_arguments_answer_on_every_interface(
    service: AutomationService,
) -> None:
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        audit = client.post("/v1/library/title-repeats/audit", json={}, headers=HEADERS)
        assert audit.status_code == 200, audit.text
        assert audit.json()["albums_total"] == 0
        # 0.8.36: the rule by its setting and name, no code.
        assert "ruling" not in audit.json()
        assert audit.json()["setting"] == "title_repeat_suffix"
        assert audit.json()["rule"] == "Repeated titles"
        bad = client.post("/v1/library/title-repeats/audit", json={"limit": 0}, headers=HEADERS)
        assert bad.status_code == 422
        counted = client.post(
            "/v1/library/fingerprint/missing",
            json={"deferred_stale": True, "va_first": True, "count_only": True},
            headers=HEADERS,
        )
        assert counted.status_code == 200, counted.text
        assert counted.json()["selected"] == 0 and counted.json()["deferred_stale"] is True
    server = create_mcp_server(service)
    called = _mcp(server, "library_title_repeats_audit", {"limit": 5})
    assert not called.is_error, called
    missing = _mcp(
        server, "library_fingerprint_missing", {"deferred_stale": True, "count_only": True}
    )
    assert not missing.is_error, missing
    generic = service.invoke("library.title_repeats.audit", {"limit": 5})
    assert generic["count"] == 0 and generic["tranche_items"] == []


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
                    "write_display_only_spelling": "never",
                    "tranche_filename_collisions": "ask",
                }
            }
        ),
        encoding="utf-8",
    )

    assert main(["automation", "call", "settings.update", "--input-file", str(request)]) == 0
    assert json.loads(capsys.readouterr().out)["write_display_only_spelling"] == "never"
    assert main(["automation", "call", "settings.get"]) == 0
    current = json.loads(capsys.readouterr().out)
    assert current["write_display_only_spelling"] == "never"
    assert current["tranche_filename_collisions"] == "ask"
    assert current["tranche_source_checks"] == "run_missing"
    assert main(["automation", "call", "library.title_repeats.audit"]) == 0
    assert json.loads(capsys.readouterr().out)["albums_total"] == 0


def test_the_rule_conflict_detector_names_the_new_rules() -> None:
    defaults = {conflict.id: conflict for conflict in rule_conflicts.detect(UserSettings())}
    assert defaults["repeated_title_over_reviewer_title"].winner == "(dh)"
    assert defaults["same_audio_name_is_a_duplicate"].winner == "Filename collisions"
    assert defaults["reviewer_value_over_album_spelling"].winner == "Reviewer values"
    assert defaults["stereo_rerecording_over_original_single"].winner == "Stereo re-recording"
    assert "library_majority_over_owner_order" not in defaults
    majority = {
        conflict.id: conflict
        for conflict in rule_conflicts.detect(
            UserSettings(album_artist_convergence_spelling="library_majority")
        )
    }
    assert majority["library_majority_over_owner_order"].winner == "Album spelling"
    off = {
        conflict.id
        for conflict in rule_conflicts.detect(
            UserSettings(title_repeat_suffix="off", stereo_rerecording_signal="off")
        )
    }
    assert "repeated_title_over_reviewer_title" not in off
    assert "stereo_rerecording_over_original_single" not in off
    assert rule_conflicts.RULES["(dh)"].setting == "title_repeat_suffix"
    assert [tier.name for tier in rule_conflicts.PRECEDENCE["title"]][-1] == "repeated title"
