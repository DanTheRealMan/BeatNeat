"""0.7.96 part A: the settings of rules (cv)-(dg), the contradictions
audit and follow-up f's finding 4 are read and written through HTTP, MCP, the generic call and the
terminal, named by ``system.capabilities``; the research ones reach Deep Research's album-choice
policy and its research stamp; ``library.track_totals.audit`` answers everywhere. The UAT sandbox
only; no network request.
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

from beatneat.application import rule_conflicts
from beatneat.application.provider_runtime import album_choice_policy
from beatneat.application.release_policy import (
    ALBUM_CHOICE_RESEARCH_FIELDS,
    DEFAULT_ALBUM_CHOICE_POLICY,
)
from beatneat.application.settings_profile import V0796A_PROFILE_FIELDS
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths, UserSettings

pytestmark = pytest.mark.allow_loopback

TOKEN = "settings-0796a-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
_CHANGED: dict[str, object] = {
    "album_choice_length_fingerprint_identity": "tags_and_folder",
    "album_choice_long_version_lp": "twelve_inch",
    "album_choice_near_match_remix_title": "not_remix",
    "album_choice_independent_debut": "major_label_album",
    "album_choice_reissue_soundtrack_song": "reissue_album",
    "album_choice_remaster_outtake_date": "edition_date",
    "album_title_original_edition": "chosen_release",
    "album_choice_implausible_musicbrainz_date": "musicbrainz",
    "album_choice_same_month_composer_soundtrack": "review",
    "album_artist_various_on_artist_album": "keep_current",
    "approved_contradictions_evidence": "tags",
    "approved_contradictions_identity": "linked",
    "approved_copy_album_rips": "rewrite",
    "approved_longer_copy_no_fingerprint": "hold",
    "approved_regional_twins": "original_edition",
    "duplicate_copies_quality_remaster": "off",
}
# UserSettings field -> AlbumChoicePolicy field (the research rules).
_POLICY_FIELDS: dict[str, str] = {
    "album_choice_length_fingerprint_identity": "length_fingerprint_identity",
    "album_choice_long_version_lp": "long_version_lp",
    "album_choice_near_match_remix_title": "near_match_remix_title",
    "album_choice_independent_debut": "independent_debut",
    "album_choice_reissue_soundtrack_song": "reissue_soundtrack_song",
    "album_choice_remaster_outtake_date": "remaster_outtake_date",
    "album_title_original_edition": "album_title_original_edition",
    "album_choice_implausible_musicbrainz_date": "implausible_musicbrainz_date",
    "album_choice_same_month_composer_soundtrack": "same_month_composer_soundtrack",
}


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0796a-settings")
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


def test_the_defaults_reach_the_research_policy_and_keep_the_stamp() -> None:
    settings = UserSettings()
    policy = album_choice_policy(settings)
    assert policy.research_stamp() == DEFAULT_ALBUM_CHOICE_POLICY.research_stamp() == ""
    assert set(_POLICY_FIELDS.values()) <= set(ALBUM_CHOICE_RESEARCH_FIELDS)
    for field, policy_field in _POLICY_FIELDS.items():
        assert getattr(policy, policy_field) == getattr(settings, field), field
        changed = album_choice_policy(UserSettings(**{field: _CHANGED[field]}))  # type: ignore[arg-type]
        assert getattr(changed, policy_field) == _CHANGED[field], field
        assert changed.research_stamp() != "", field


def test_every_interface_reads_and_writes_the_new_settings(service: AutomationService) -> None:
    assert set(_CHANGED) == set(V0796A_PROFILE_FIELDS)
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        current = client.get("/v1/settings", headers=HEADERS)
        assert current.status_code == 200
        assert current.json()["album_choice_length_fingerprint_identity"] == (
            "length_and_fingerprint"
        )
        assert current.json()["approved_contradictions_evidence"] == "release_facts"
        assert current.json()["duplicate_copies_quality_remaster"] == "after_measured"
        patched = client.patch(
            "/v1/settings",
            json={"changes": {"approved_copy_album_rips": "rewrite"}},
            headers=HEADERS,
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["approved_copy_album_rips"] == "rewrite"
        for invalid in (
            {"approved_regional_twins": "both"},
            {"album_choice_same_month_composer_soundtrack": "album"},
            {"duplicate_copies_quality_remaster": "first"},
        ):
            refused = client.patch("/v1/settings", json={"changes": invalid}, headers=HEADERS)
            assert refused.status_code == 400, invalid

    server = create_mcp_server(service)
    updated = _mcp(server, "settings_update", {"changes": {"album_choice_long_version_lp": "lp"}})
    assert not updated.is_error, updated
    assert '"album_choice_long_version_lp": "lp"' in _text(_mcp(server, "settings_get", {}))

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
    assert "library.track_totals.audit" in capabilities


def test_the_conflicts_report_names_the_ninth_set(service: AutomationService) -> None:
    report = service.invoke("settings.conflicts", {})
    assert {"title", "copies", "duplicates"} <= set(report["precedence"])
    pairs = json.dumps(report["conflicts"])
    # 0.8.36: the rules by name, never by code.
    for ruling in ("(cv)", "(cw)", "(da)", "(db)", "(dc)", "(dd)", "(df)", "(dg)"):
        assert json.dumps(rule_conflicts.rule_name(ruling)) in pairs, ruling
        assert ruling not in pairs, ruling
    assert report["unresolvable"] is False


def test_the_track_totals_audit_answers_on_every_interface(service: AutomationService) -> None:
    generic = service.invoke("library.track_totals.audit", {"limit": 50})
    assert {"items", "count", "summary", "tranche_items"} <= set(generic)
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        response = client.post(
            "/v1/library/track-totals/audit", json={"limit": 50}, headers=HEADERS
        )
        assert response.status_code == 200, response.text
        assert response.json()["count"] == generic["count"]
        refused = client.post("/v1/library/track-totals/audit", json={"limit": 0}, headers=HEADERS)
        assert refused.status_code in {400, 422}
    server = create_mcp_server(service)
    result = _mcp(server, "library_track_totals_audit", {"limit": 50})
    assert not result.is_error, result
    assert '"tranche_items"' in _text(result)


def test_the_terminal_reads_and_writes_the_new_settings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    request = tmp_path / "update.json"
    request.write_text(
        json.dumps({"changes": {"approved_regional_twins": "keep_written"}}), encoding="utf-8"
    )

    assert main(["automation", "call", "settings.update", "--input-file", str(request)]) == 0
    assert json.loads(capsys.readouterr().out)["approved_regional_twins"] == "keep_written"
    audit = tmp_path / "audit.json"
    audit.write_text(json.dumps({"limit": 5}), encoding="utf-8")
    assert (
        main(["automation", "call", "library.track_totals.audit", "--input-file", str(audit)]) == 0
    )
    assert "summary" in json.loads(capsys.readouterr().out)
