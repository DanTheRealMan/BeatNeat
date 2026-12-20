"""0.7.96 part C: the new settings are read and written through HTTP, MCP, the
generic call and the terminal, named by ``system.capabilities``; the new read-only operations
(``library.tranche.accuracy``, ``library.ruling_impact.preview``) answer on every interface. The
UAT sandbox only."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat.application.settings_profile import V0796C_PROFILE_FIELDS
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths

pytestmark = pytest.mark.allow_loopback

TOKEN = "group-processing-0796c-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
_CHANGED: dict[str, object] = {
    "tranche_plex_rechecks": "per_run",
    "plex_recheck_delay_seconds": 30,
    "plex_artist_wait": "flag",
    "plex_retry_kept_differences": "every_pass",
    "plex_poster_upload": "per_track",
    "full_auto_reviewed_cover_resolution": "discover_first",
    "research_skip_known_holds": "research_again",
    "artwork_discover_cooldown": "wait",
    "research_lane_conflict": "refuse",
    "processing_lanes_deep_research": 12,
}


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0796c-settings")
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
    assert set(_CHANGED) == set(V0796C_PROFILE_FIELDS)
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        current = client.get("/v1/settings", headers=HEADERS)
        assert current.status_code == 200
        assert current.json()["tranche_plex_rechecks"] == "plex_step"
        assert current.json()["processing_lanes_deep_research"] == 6
        patched = client.patch(
            "/v1/settings", json={"changes": {"plex_artist_wait": "flag"}}, headers=HEADERS
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["plex_artist_wait"] == "flag"
        invalid = client.patch(
            "/v1/settings", json={"changes": {"plex_recheck_delay_seconds": 5}}, headers=HEADERS
        )
        assert invalid.status_code == 400

    server = create_mcp_server(service)
    updated = _mcp(server, "settings_update", {"changes": {"plex_poster_upload": "per_track"}})
    assert not updated.is_error, updated
    read = _mcp(server, "settings_get", {})
    text = "".join(getattr(item, "text", "") for item in read.content)
    assert '"plex_poster_upload": "per_track"' in text
    refused = _mcp(server, "settings_update", {"changes": {"research_lane_conflict": "x"}})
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
    assert capabilities["library.tranche.accuracy"]["mutates_database"] is False
    assert capabilities["library.ruling_impact.preview"]["mutates_media"] is False
    # The lane policy takes research_lane_conflict at once.
    assert service.activity.lanes is not None
    assert service.activity.lanes.skip_conflicting is False


def test_the_new_operations_answer_on_every_interface(service: AutomationService) -> None:
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        impact = client.post(
            "/v1/library/ruling-impact/preview",
            json={"setting": "album_choice_edition_recording", "value": "ruled_edition"},
            headers=HEADERS,
        )
        assert impact.status_code == 200, impact.text
        assert impact.json()["count"] == 0 and impact.json()["subject"]["value"] == "ruled_edition"
        # 0.8.36: no ruling argument; the setting names the rule.
        refused = client.post(
            "/v1/library/ruling-impact/preview", json={"ruling": "(ch)"}, headers=HEADERS
        )
        assert refused.status_code == 422
        unknown = client.post(
            "/v1/library/tranche/accuracy",
            json={"tranche_id": "0" * 32, "plan": {"items": []}},
            headers=HEADERS,
        )
        assert unknown.status_code == 400
    server = create_mcp_server(service)
    called = _mcp(server, "library_ruling_impact_preview", {"question": "Q7"})
    assert not called.is_error, called
    generic = service.invoke(
        "library.ruling_impact.preview", {"setting": "artist_name_release_billing"}
    )
    assert generic["subject"]["setting"] == "artist_name_release_billing"
    assert "ruling" not in generic["subject"]
    with pytest.raises(ValueError, match="Name one of setting, question or decided_by"):
        service.invoke("library.ruling_impact.preview", {"ruling": "(cg)"})
    with pytest.raises(ValueError):
        service.invoke("library.tranche.accuracy", {"tranche_id": "0" * 32})


def test_the_terminal_reads_and_writes_the_new_settings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    request = tmp_path / "update.json"
    request.write_text(
        json.dumps({"changes": {"research_skip_known_holds": "research_again"}}), encoding="utf-8"
    )

    assert main(["automation", "call", "settings.update", "--input-file", str(request)]) == 0
    assert json.loads(capsys.readouterr().out)["research_skip_known_holds"] == "research_again"
    assert main(["automation", "call", "settings.get"]) == 0
    current = json.loads(capsys.readouterr().out)
    assert current["research_skip_known_holds"] == "research_again"
    assert current["tranche_plex_rechecks"] == "plex_step"
    impact = tmp_path / "impact.json"
    impact.write_text(json.dumps({"question": "Q7"}), encoding="utf-8")
    assert (
        main(["automation", "call", "library.ruling_impact.preview", "--input-file", str(impact)])
        == 0
    )
    assert json.loads(capsys.readouterr().out)["count"] == 0
