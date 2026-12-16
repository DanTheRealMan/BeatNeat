"""0.7.91: every new setting is read and written through HTTP, MCP, the generic call and the
terminal (``beatneat automation call``), and named by ``system.capabilities``. The UAT sandbox
only."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat.application.settings_profile import V0791_PROFILE_FIELDS
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths

pytestmark = pytest.mark.allow_loopback

TOKEN = "curation-rules-0791-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
_CHANGED: dict[str, str] = {
    "album_choice_unordered_single_hits_collection": "review",
    "album_choice_later_main_edition_date": "edition_date",
    "album_choice_machine_renamed_file_name": "file_name",
    "album_choice_instrumental_file_name": "tags",
    "album_choice_credited_name": "performer",
    "album_choice_showcase_group_album": "various_artists",
    "album_choice_debut_edition_country": "review",
    "album_choice_new_mix_rerelease": "original_date",
    "album_choice_va_library_copy_evidence": "keep_with_copy",
    "album_choice_unordered_single_compilation": "review",
    "album_choice_debut_singles_collection": "collection",
    "album_choice_album_before_single": "review",
    "album_choice_reissue_only_catalog_date": "catalog_date",
    "album_artist_accompaniment_credit": "as_credited",
    "approved_copy_contradictions": "report_only",
    "album_choice_library_fingerprint_holds": "off",
    "album_choice_track_position_edition": "proposed_release",
    "approved_album_spelling": "as_researched",
    "album_title_source": "release_group_title",
    "album_choice_tag_year_original": "research_order",
    "album_choice_title_song_soundtrack": "composer",
    "album_choice_soundtrack_edit_single": "soundtrack",
    "album_choice_studio_cast_album": "release_credit",
    "album_choice_edit_b_side_parent": "soundtrack",
    "album_choice_long_version": "research_order",
    "album_choice_classical_va_copy": "keep_with_copy",
}


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0791-settings")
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
    assert set(_CHANGED) == set(V0791_PROFILE_FIELDS)
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        current = client.get("/v1/settings", headers=HEADERS)
        assert current.status_code == 200
        assert set(current.json()) >= V0791_PROFILE_FIELDS
        assert current.json()["album_choice_album_before_single"] == "album"
        patched = client.patch(
            "/v1/settings",
            json={"changes": {"album_choice_album_before_single": "single"}},
            headers=HEADERS,
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["album_choice_album_before_single"] == "single"
        invalid = client.patch(
            "/v1/settings",
            json={"changes": {"approved_album_spelling": "plex"}},
            headers=HEADERS,
        )
        assert invalid.status_code == 400

    server = create_mcp_server(service)
    updated = _mcp(
        server, "settings_update", {"changes": {"album_choice_credited_name": "performer"}}
    )
    assert not updated.is_error, updated
    read = _mcp(server, "settings_get", {})
    text = "".join(getattr(item, "text", "") for item in read.content)
    assert '"album_choice_credited_name": "performer"' in text
    refused = _mcp(
        server, "settings_update", {"changes": {"album_choice_library_fingerprint_holds": "x"}}
    )
    assert refused.is_error

    generic = service.invoke("settings.update", {"changes": _CHANGED})
    assert {field: generic[field] for field in _CHANGED} == _CHANGED
    with pytest.raises(ValueError):
        service.invoke("settings.update", {"changes": {"album_choice_new_mix_rerelease": "any"}})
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
        json.dumps({"changes": {"album_choice_debut_edition_country": "earliest_date"}}),
        encoding="utf-8",
    )

    assert main(["automation", "call", "settings.update", "--input-file", str(request)]) == 0
    assert json.loads(capsys.readouterr().out)["album_choice_debut_edition_country"] == (
        "earliest_date"
    )
    assert main(["automation", "call", "settings.get"]) == 0
    current = json.loads(capsys.readouterr().out)
    assert current["album_choice_debut_edition_country"] == "earliest_date"
    assert current["approved_copy_contradictions"] == "rewrite_follow_up"
    assert current["album_artist_accompaniment_credit"] == "plain_name"
