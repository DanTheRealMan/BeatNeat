"""0.7.94 part B: the settings of rules (bz)-(cf), A1, A2, A7-A9 and the
contradictions audit's second fix are read and written through HTTP, MCP, the generic call and the
terminal (``beatneat automation call``), named by ``system.capabilities``, and the research
ones reach Deep Research's album-choice policy and its research stamp. The UAT sandbox only."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat.application.provider_runtime import album_choice_policy
from beatneat.application.release_policy import (
    ALBUM_CHOICE_RESEARCH_FIELDS,
    DEFAULT_ALBUM_CHOICE_POLICY,
)
from beatneat.application.settings_profile import V0794B_PROFILE_FIELDS
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths, UserSettings

pytestmark = pytest.mark.allow_loopback

TOKEN = "settings-0794b-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
_CHANGED: dict[str, object] = {
    "album_choice_demo_album": "always_album",
    "album_choice_score_cue_soundtrack": "score_album",
    "album_choice_bbc_session_soundtrack": "soundtrack",
    "album_choice_remix_album": "single",
    "album_choice_radio_edit_collection": "single",
    "album_choice_foreign_edition_album": "keep_va_original",
    "album_choice_bonus_disc_b_side": "b_sides_collection",
    "album_choice_twin_decision_lead": "off",
    "album_choice_twin_precise_date": "off",
    "album_artist_joint_track_credit": "track_credit",
    "album_choice_track_position_ambiguous": "first_edition",
    "identity_fingerprint_conflict": "tags",
    "fingerprint_alignment_max_seconds": 10,
    "deep_research_complete_deferred": "off",
    "deep_research_completion_wait_seconds": 0,
    "deep_research_outage_wait_seconds": 30,
    "musicbrainz_503_backoff": "breaker",
    "breaker_failure_threshold": 3,
    "breaker_max_cooldown_seconds": 600,
    "approved_contradictions_spelling": "library_majority",
    "approved_contradictions_va_authority": "dated_original",
    "spelling_splits_authority": "plex_spelling",
    "artwork_discogs_various_artists_master": "another_act",
}
# UserSettings field -> AlbumChoicePolicy field (the research rules).
_POLICY_FIELDS: dict[str, str] = {
    "album_choice_demo_album": "demo_album",
    "album_choice_score_cue_soundtrack": "score_cue_soundtrack",
    "album_choice_bbc_session_soundtrack": "bbc_session_soundtrack",
    "album_choice_remix_album": "remix_album",
    "album_choice_radio_edit_collection": "radio_edit_collection",
    "album_choice_foreign_edition_album": "foreign_edition_album",
    "album_choice_bonus_disc_b_side": "bonus_disc_b_side",
    "album_choice_twin_decision_lead": "twin_decision_lead",
    "album_choice_twin_precise_date": "twin_precise_date",
    "album_artist_joint_track_credit": "joint_track_credit",
    "album_choice_track_position_ambiguous": "track_position_ambiguous",
    "identity_fingerprint_conflict": "identity_fingerprint_conflict",
    "fingerprint_alignment_max_seconds": "fingerprint_alignment_seconds",
}


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0794b-settings")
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
    assert set(_CHANGED) == set(V0794B_PROFILE_FIELDS)
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        current = client.get("/v1/settings", headers=HEADERS)
        assert current.status_code == 200
        assert current.json()["album_choice_demo_album"] == "album_unless_replaced"
        assert current.json()["fingerprint_alignment_max_seconds"] == 60
        patched = client.patch(
            "/v1/settings",
            json={"changes": {"breaker_failure_threshold": 5}},
            headers=HEADERS,
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["breaker_failure_threshold"] == 5
        for invalid in (
            {"breaker_failure_threshold": 11},
            {"fingerprint_alignment_max_seconds": 5},
            {"album_choice_remix_album": "compilation"},
        ):
            refused = client.patch("/v1/settings", json={"changes": invalid}, headers=HEADERS)
            assert refused.status_code == 400, invalid

    server = create_mcp_server(service)
    updated = _mcp(
        server, "settings_update", {"changes": {"identity_fingerprint_conflict": "tags"}}
    )
    assert not updated.is_error, updated
    read = _mcp(server, "settings_get", {})
    text = "".join(getattr(item, "text", "") for item in read.content)
    assert '"identity_fingerprint_conflict": "tags"' in text
    refused = _mcp(server, "settings_update", {"changes": {"musicbrainz_503_backoff": "never"}})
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


def test_the_terminal_reads_and_writes_the_new_settings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    request = tmp_path / "update.json"
    request.write_text(
        json.dumps({"changes": {"album_choice_bonus_disc_b_side": "b_sides_collection"}}),
        encoding="utf-8",
    )

    assert main(["automation", "call", "settings.update", "--input-file", str(request)]) == 0
    assert json.loads(capsys.readouterr().out)["album_choice_bonus_disc_b_side"] == (
        "b_sides_collection"
    )
    assert main(["automation", "call", "settings.get"]) == 0
    current = json.loads(capsys.readouterr().out)
    assert current["album_choice_bonus_disc_b_side"] == "b_sides_collection"
    assert current["deep_research_complete_deferred"] == "retry_once"
