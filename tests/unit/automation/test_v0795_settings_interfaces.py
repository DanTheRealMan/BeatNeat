"""0.7.95: the settings of rules (cg), (ch) and (cj)-(cm), the
rule-conflict detector and the bundled SQLite are read and written through HTTP, MCP, the generic
call and the terminal, named by ``system.capabilities``; the research ones reach Deep Research's
album-choice policy and its research stamp; ``settings.update`` refuses a change that leaves rules
without a winner on every interface; ``settings.conflicts`` and ``system.sqlite_status`` answer
everywhere. The UAT sandbox only; no network request.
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

from beatneat.application.provider_runtime import album_choice_policy
from beatneat.application.release_policy import (
    ALBUM_CHOICE_RESEARCH_FIELDS,
    DEFAULT_ALBUM_CHOICE_POLICY,
)
from beatneat.application.settings_profile import (
    V0795_MACHINE_LOCAL_FIELDS,
    V0795_PROFILE_FIELDS,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths, UserSettings
from beatneat.db import sqlite_library

pytestmark = pytest.mark.allow_loopback

TOKEN = "settings-0795-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
_CHANGED: dict[str, object] = {
    "artist_name_release_billing": "plex_name",
    "album_choice_edition_recording": "ruled_edition",
    "album_choice_radio_edit_recording": "collection_any_take",
    "album_artist_joint_album": "track_act",
    "album_write_original_frames": "preserve",
    "representative_cover_tie_in": "nearest_first",
    "rule_conflict_updates": "warn_only",
    "rule_conflict_evidence": "off",
    "sqlite_auto_update": "notify",
}
# UserSettings field -> AlbumChoicePolicy field (the research rules).
_POLICY_FIELDS: dict[str, str] = {
    "album_choice_edition_recording": "edition_recording",
    "album_choice_radio_edit_recording": "radio_edit_recording",
    "album_artist_joint_album": "joint_album",
}
_CYCLE = "98 Degrees = 98°\n98° = 98 Degrees"


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0795-settings")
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
    evidence = album_choice_policy(UserSettings(rule_conflict_evidence="off"))
    assert evidence.rule_conflict_evidence == "off"
    assert evidence.research_stamp() == ""  # evidence only: no new research


def test_every_interface_reads_and_writes_the_new_settings(service: AutomationService) -> None:
    assert set(_CHANGED) == set(V0795_PROFILE_FIELDS)
    assert {"sqlite_library"} == V0795_MACHINE_LOCAL_FIELDS
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        current = client.get("/v1/settings", headers=HEADERS)
        assert current.status_code == 200
        assert current.json()["album_choice_edition_recording"] == "recording_first_release"
        assert current.json()["album_write_original_frames"] == "align"
        assert current.json()["sqlite_library"] == "bundled"
        patched = client.patch(
            "/v1/settings",
            json={"changes": {"album_artist_joint_album": "track_act"}},
            headers=HEADERS,
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["album_artist_joint_album"] == "track_act"
        for invalid in (
            {"album_write_original_frames": "rewrite"},
            {"sqlite_library": "system"},
            {"rule_conflict_updates": "never"},
        ):
            refused = client.patch("/v1/settings", json={"changes": invalid}, headers=HEADERS)
            assert refused.status_code == 400, invalid

    server = create_mcp_server(service)
    updated = _mcp(
        server, "settings_update", {"changes": {"representative_cover_tie_in": "nearest_first"}}
    )
    assert not updated.is_error, updated
    assert '"representative_cover_tie_in": "nearest_first"' in _text(
        _mcp(server, "settings_get", {})
    )

    generic = service.invoke("settings.update", {"changes": _CHANGED})
    assert {field: generic[field] for field in _CHANGED} == _CHANGED
    settings = service.invoke("settings.get", {})
    assert {field: settings[field] for field in _CHANGED} == _CHANGED
    capabilities = {
        item["name"]: item for item in service.invoke("system.capabilities", {})["operations"]
    }
    summary = capabilities["settings.get"]["summary"]
    for field in (*_CHANGED, "sqlite_library"):
        assert field in summary, field
    for operation in ("settings.conflicts", "system.sqlite_status", "system.sqlite_update_check"):
        assert operation in capabilities, operation


def test_settings_update_refuses_rules_without_a_winner(service: AutomationService) -> None:
    change = {"artist_name_preferred_spellings": _CYCLE}
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        refused = client.patch("/v1/settings", json={"changes": change}, headers=HEADERS)
        assert refused.status_code == 400
        assert "without a winner" in refused.text
        conflicts = client.post("/v1/settings/conflicts", json={"changes": change}, headers=HEADERS)
        assert conflicts.status_code == 200, conflicts.text
        report = conflicts.json()
        assert [item["id"] for item in report["change"]["refused"]] == ["preferred_spelling_cycle"]
        assert report["counts"]["unresolvable"] == 1
        plain = client.post("/v1/settings/conflicts", json={}, headers=HEADERS)
        assert plain.status_code == 200 and plain.json()["counts"]["unresolvable"] == 0

    server = create_mcp_server(service)
    assert _mcp(server, "settings_update", {"changes": change}).is_error
    mcp_report = _mcp(server, "settings_conflicts", {"changes": change})
    assert not mcp_report.is_error and "preferred_spelling_cycle" in _text(mcp_report)
    with pytest.raises(ValueError, match="without a winner"):
        service.invoke("settings.update", {"changes": change})
    stored = UserSettings(artist_name_preferred_spellings=_CYCLE).artist_name_preferred_spellings
    assert service.invoke("settings.get", {})["artist_name_preferred_spellings"] != stored

    # warn_only saves it and lists what the change introduced.
    saved = service.invoke(
        "settings.update", {"changes": {**change, "rule_conflict_updates": "warn_only"}}
    )
    assert saved["artist_name_preferred_spellings"] == stored
    assert [item["id"] for item in saved["rule_conflicts"]["introduced"]] == [
        "preferred_spelling_cycle"
    ]
    assert service.invoke("settings.conflicts", {})["counts"]["unresolvable"] == 1


def test_the_sqlite_status_and_the_library_choice(service: AutomationService) -> None:
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        status = client.get("/v1/system/sqlite-status", headers=HEADERS)
        assert status.status_code == 200, status.text
        document = status.json()
        assert document["running"]["sqlite_version"] == sqlite_library.status().sqlite_version
        assert document["auto_update"] == "automatic"
        assert "network" in document
    server = create_mcp_server(service)
    assert "sqlite_version" in _text(_mcp(server, "system_sqlite_status", {}))
    assert "sqlite" in service.invoke("system.status", {})
    assert "sqlite_version" in service.invoke("system.capabilities", {})["sqlite"]

    saved = service.invoke("settings.update", {"changes": {"sqlite_library": "python"}})
    assert saved["sqlite"]["saved_for_next_start"] is True
    assert saved["sqlite"]["saved_choice"] == "python"
    bootstrap = sqlite_library.read_bootstrap(service.paths.database_path.parent)
    assert bootstrap.library == "python"


def test_the_terminal_reads_and_writes_the_new_settings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    request = tmp_path / "update.json"
    request.write_text(
        json.dumps({"changes": {"album_choice_radio_edit_recording": "collection_any_take"}}),
        encoding="utf-8",
    )

    assert main(["automation", "call", "settings.update", "--input-file", str(request)]) == 0
    assert json.loads(capsys.readouterr().out)["album_choice_radio_edit_recording"] == (
        "collection_any_take"
    )
    assert main(["automation", "call", "settings.conflicts"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert "radio_edit_recording_over_collection" in {item["id"] for item in report["conflicts"]}
    assert main(["update-check", "--sqlite", "--status"]) == 0
    status = json.loads(capsys.readouterr().out)
    assert status["running"]["sqlite_version"]


def test_a_profile_with_rules_without_a_winner_is_not_imported(
    service: AutomationService, tmp_path: Path
) -> None:
    exported = tmp_path / "profile.json"
    service.invoke("settings.profile.export", {"target": str(exported)})
    document = json.loads(exported.read_text(encoding="utf-8"))
    document["settings"]["artist_name_preferred_spellings"] = _CYCLE
    profile = tmp_path / "cycle.json"
    profile.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")

    preview = service.invoke("settings.profile.preview_import", {"source": str(profile)})
    assert [item["id"] for item in preview["rule_conflicts"]["refused"]] == [
        "preferred_spelling_cycle"
    ]
    with pytest.raises(ValueError, match="without a winner"):
        service.invoke(
            "settings.profile.apply_import",
            {"source": str(profile), "confirmation_id": preview["confirmation_id"]},
        )
    assert service.invoke("settings.conflicts", {})["counts"]["unresolvable"] == 0
