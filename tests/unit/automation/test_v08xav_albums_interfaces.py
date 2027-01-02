"""The Albums view's interfaces: ``library.albums.list`` gains the cover state, the filters and the
sorts the view uses, and the two Albums settings are read and written through HTTP, MCP, the
generic call and the terminal, named by ``system.capabilities`` and carried by profiles v70 (v69
profiles import without them). The UAT sandbox only."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from tests.unit.automation.test_v08xi_assistant_reads import _add_tracks

from beatneat.application import settings_profile as _settings_profile
from beatneat.application.settings_profile import (
    PROFILE_SCHEMA,
    V08XAC_PROFILE_FIELDS,
    V08XAF_PROFILE_FIELDS,
    V08XAV_PROFILE_FIELDS,
    V08XC_PROFILE_FIELDS,
    V08XD_PROFILE_FIELDS,
    V08XF_PROFILE_FIELDS,
    V08XH_PROFILE_FIELDS,
    V08XK_PROFILE_FIELDS,
    V08XL_PROFILE_FIELDS,
    V08XP2_PROFILE_FIELDS,
    V08XP_PROFILE_FIELDS,
    V08XRC_PROFILE_FIELDS,
    V08XT_PROFILE_FIELDS,
    V08XY_PROFILE_FIELDS,
    V08XZ_PROFILE_FIELDS,
    V0836DQ_PROFILE_FIELDS,
    V0836LM_PROFILE_FIELDS,
    V0837_PROFILE_FIELDS,
    SettingsProfileService,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import UserSettings

pytestmark = pytest.mark.allow_loopback

TOKEN = "albums-view-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-albums-view")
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


def _albums(service: AutomationService) -> None:
    _add_tracks(
        service,
        [
            {"title": "One", "album": "Bare", "album_artist": "Band", "artwork_count": 0},
            {"title": "Two", "album": "Bare", "album_artist": "Band", "artwork_count": 0},
            {"title": "Three", "album": "Half", "album_artist": "Band", "artwork_count": 1},
            {"title": "Four", "album": "Half", "album_artist": "Band", "artwork_count": 0},
            {
                "title": "Live",
                "album": "Cornell, 1977-05-08",
                "album_artist": "Dead",
                "artwork_count": 1,
                "genre": "Live Performance",
            },
        ],
    )


def test_the_list_reports_cover_states_filters_and_sorts(service: AutomationService) -> None:
    _albums(service)

    every = service.invoke("library.albums.list", {})
    by_title = {album["album"]: album for album in every["albums"]}
    assert every["filter"] == "all" and every["sort"] == "album_artist"
    assert every["counts"]["no_cover"] == 1 and every["counts"]["some_missing"] == 1
    assert every["counts"]["small_cover"] == 0
    # No cover facts read yet (the sandbox's six tracks are in the Library scope).
    assert every["cover_facts"] == {
        "available": False,
        "tracks_with_facts": 0,
        "tracks_in_scope": 6,
        "last_read_at": None,
    }
    bare = by_title["Bare"]
    assert bare["cover_state"] == "no_cover" and bare["needs_attention"] is True
    assert bare["why"].startswith("None of its 2 tracks has a cover.")
    assert bare["check_cover"] == {"stand_in_tracks": 0, "waiting_tracks": 0}
    assert by_title["Half"]["cover_state"] == "some_missing"
    assert by_title["Cornell, 1977-05-08"]["live_show"] is True
    assert by_title["Cornell, 1977-05-08"]["one_track_title"] == "Live"
    # No picture sizes here: they are the cover facts' own operations.
    assert not {"short_side", "width", "height"} & set(bare)

    attention = service.invoke("library.albums.list", {"filter": "needs_attention"})
    assert {album["album"] for album in attention["albums"]} == {"Bare", "Half"}
    by_tracks = service.invoke(
        "library.albums.list", {"sort": "tracks", "descending": True, "filter": "all"}
    )
    counts = [album["tracks"] for album in by_tracks["albums"]]
    assert counts == sorted(counts, reverse=True)
    singles = service.invoke("library.albums.list", {"one_track": "singles"})
    assert all(album["tracks"] == 1 for album in singles["albums"])
    hidden = service.invoke("library.albums.list", {"one_track": "hide"})
    assert all(album["tracks"] > 1 for album in hidden["albums"])
    for bad in (
        {"filter": "blurry"},
        {"sort": "colour"},
        {"one_track": "maybe"},
        {"descending": "yes"},
    ):
        with pytest.raises(ValueError):
            service.invoke("library.albums.list", bad)

    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        response = client.post(
            "/v1/library/albums/list",
            json={"filter": "no_cover", "sort": "album", "descending": True},
            headers=HEADERS,
        )
        assert response.status_code == 200, response.text
        assert [album["album"] for album in response.json()["albums"]] == ["Bare"]
        refused = client.post("/v1/library/albums/list", json={"filter": "blurry"}, headers=HEADERS)
        assert refused.status_code == 422

    server = create_mcp_server(service)
    result = _mcp(server, "library_albums_list", {"filter": "some_missing", "sort": "year"})
    assert not result.is_error
    assert '"Half"' in _text(result) and '"some_missing"' in _text(result)

    capabilities = {
        item["name"]: item for item in service.invoke("system.capabilities", {})["operations"]
    }
    summary = capabilities["library.albums.list"]["summary"]
    for word in ("needs_attention", "one_track", "cover_state", "albums_small_cover_min_pixels"):
        assert word in summary
    assert re.search(r"0\.\d+\.\d+", summary) is None


def test_the_terminal_lists_albums_with_a_filter(
    service: AutomationService, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.config import AppPaths

    _albums(service)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: service.paths))
    arguments = ["automation", "call", "library.albums.list", "--input", '{"filter": "no_cover"}']
    assert main(arguments) == 0
    document = json.loads(capsys.readouterr().out)
    assert [album["album"] for album in document["albums"]] == ["Bare"]


def test_the_settings_on_every_interface(service: AutomationService) -> None:
    assert UserSettings().albums_small_cover_min_pixels == 300
    assert UserSettings().albums_live_show_detection == "genre"
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        current = client.get("/v1/settings", headers=HEADERS)
        assert current.json()["albums_small_cover_min_pixels"] == 300
        patched = client.patch(
            "/v1/settings",
            json={"changes": {"albums_small_cover_min_pixels": 500}},
            headers=HEADERS,
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["albums_small_cover_min_pixels"] == 500
        for bad in ({"albums_small_cover_min_pixels": 10}, {"albums_live_show_detection": "x"}):
            refused = client.patch("/v1/settings", json={"changes": bad}, headers=HEADERS)
            assert refused.status_code == 400

    server = create_mcp_server(service)
    updated = _mcp(server, "settings_update", {"changes": {"albums_live_show_detection": "either"}})
    assert not updated.is_error, updated
    assert '"albums_live_show_detection": "either"' in _text(_mcp(server, "settings_get", {}))
    generic = service.invoke(
        "settings.update", {"changes": {"albums_live_show_detection": "title_pattern"}}
    )
    assert generic["albums_live_show_detection"] == "title_pattern"
    # The operation reads the saved choice.
    _albums(service)
    listed = service.invoke("library.albums.list", {})
    assert listed["live_show_detection"] == "title_pattern"
    assert listed["small_cover_min_pixels"] == 500
    capabilities = {
        item["name"]: item for item in service.invoke("system.capabilities", {})["operations"]
    }
    summary = capabilities["settings.get"]["summary"]
    assert "albums_small_cover_min_pixels" in summary and "albums_live_show_detection" in summary


def test_profiles_v70_carry_them_and_v69_profiles_import_without(tmp_path: Path) -> None:
    # 0.8.15: v71 adds cover_facts_at_write above v70's sets.
    assert PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert set(V08XAV_PROFILE_FIELDS) == {
        "albums_small_cover_min_pixels",
        "albums_live_show_detection",
    }
    service = SettingsProfileService()
    target = tmp_path / "profile.json"
    service.export(
        UserSettings(albums_small_cover_min_pixels=600, albums_live_show_detection="off"), target
    )
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA
    assert document["settings"]["albums_small_cover_min_pixels"] == 600
    imported = service.preview_import(target, UserSettings())
    assert imported.settings.albums_live_show_detection == "off"

    # v69 (0.8.11 to 0.8.13) predates both of v70's sets: the Albums view's and the cover facts'.
    document["schema"] = "mp3-cleaner-settings-profile-v69"
    document["preserved_on_import"] = [  # before v101: no Mood review switch
        field for field in document["preserved_on_import"] if field != "mood_review_low_confidence"
    ]
    for field in (
        _settings_profile.V0838_PROFILE_FIELDS
        | _settings_profile.V0839_PROFILE_FIELDS
        | _settings_profile.V0840_PROFILE_FIELDS
        | _settings_profile.V0841CXQ_PROFILE_FIELDS
        | _settings_profile.V0842CXY_PROFILE_FIELDS
        | _settings_profile.V0843_PROFILE_FIELDS
        | _settings_profile.V0844_PROFILE_FIELDS
        | _settings_profile.V0845LV_PROFILE_FIELDS
        | _settings_profile.V0846TP_PROFILE_FIELDS
        | _settings_profile.V0846DW_PROFILE_FIELDS
        | _settings_profile.V0847GT_PROFILE_FIELDS
        | _settings_profile.V0849TK_PROFILE_FIELDS
        | _settings_profile.V0850PN_PROFILE_FIELDS
        | _settings_profile.V0851SS_PROFILE_FIELDS
        | _settings_profile.V0852_HOME_PROFILE_FIELDS
        | _settings_profile.V0852_TOOLS_PROFILE_FIELDS
        | _settings_profile.V0853_PROFILE_FIELDS
        | _settings_profile.V0854_PROFILE_FIELDS
        | _settings_profile.V0856_PROFILE_FIELDS
        | _settings_profile.V0858_PROFILE_FIELDS
        | _settings_profile.V0859_PROFILE_FIELDS
        | _settings_profile.V0860_PROFILE_FIELDS
        | _settings_profile.V0861_PROFILE_FIELDS
        | _settings_profile.V0862_PROFILE_FIELDS
        | _settings_profile.V0863_PROFILE_FIELDS
        | _settings_profile.V0864_PROFILE_FIELDS
        | _settings_profile.V0865_PLEX_FOLLOWUP_PROFILE_FIELDS
        | _settings_profile.V0910_PROFILE_FIELDS
        | _settings_profile.V0920_PROFILE_FIELDS
        | _settings_profile.V0940_PROFILE_FIELDS
        | _settings_profile.V0950_PROFILE_FIELDS
        | _settings_profile.V0960_PROFILE_FIELDS
        | _settings_profile.V0980_PROFILE_FIELDS
        | _settings_profile.V0990_PROFILE_FIELDS
        | _settings_profile.V09100_PROFILE_FIELDS
        | _settings_profile.V0911_PROFILE_FIELDS
        | _settings_profile.V0913_PROFILE_FIELDS
    ):
        document["settings"].pop(field)
    document["settings"]["duplicate_copies_analysis_workers"] = 3
    for field in (
        *V08XAV_PROFILE_FIELDS,
        *V08XAF_PROFILE_FIELDS,
        *V08XP_PROFILE_FIELDS,
        *V08XK_PROFILE_FIELDS,
        *V08XL_PROFILE_FIELDS,
        *V08XP2_PROFILE_FIELDS,
        *V08XT_PROFILE_FIELDS,
        *V08XF_PROFILE_FIELDS,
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
        del document["settings"][field]
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(albums_small_cover_min_pixels=450)
    kept = service.preview_import(target, current)
    assert kept.settings.albums_small_cover_min_pixels == 450
    assert not any(change.field in V08XAV_PROFILE_FIELDS for change in kept.changes)
