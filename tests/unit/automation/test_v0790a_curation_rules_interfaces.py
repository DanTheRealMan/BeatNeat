"""0.7.90 (part A): rules (aa)-(an), the split-repair scope and the re-audit's skips
in Full Auto and on every interface.

The moderate marks of rulings aa, ah and an undecided ab hold a proposal for Review; the rulings
Full Auto reads when it writes (the charity ensemble's album artist, a duet credit's order, the
band's preferred spelling) work at write time and are bound into the Full Auto preview only when
not the default; and every new setting is read and written through HTTP, MCP, the generic call and
the terminal (``beatneat automation call``), and named by ``system.capabilities``. Synthetic
data and the UAT sandbox only.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from sqlalchemy import select
from tests.unit.automation.test_v0784_curation_rules_interfaces import _CONTEXT, _candidate

from beatneat.application.release_policy import (
    CHARITY_ENSEMBLE_MARKER,
    DATE_PRECISION_REFINED_MARKER,
    DEBUT_BEST_OF_ALBUM_MARKER,
    LIBRARY_FINGERPRINT_IDENTITY_MARKER,
    NAME_TAG_ARTIST_REVIEW_MARKER,
    NAME_TAG_LENGTH_EVIDENCE_MARKER,
    REGIONAL_TWIN_TITLE_MARKER,
    SAME_DAY_DUET_REVIEW_MARKER,
    SAME_DAY_DUET_SINGLE_CREDIT_MARKER,
    SOLOIST_CREDIT_MARKER,
    VA_SOUNDTRACK_LEAD_ACT_MARKER,
)
from beatneat.application.settings_profile import V0790A_PROFILE_FIELDS
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import (
    AutomationService,
    _full_auto_candidate_has_canonical_original_release,
)
from beatneat.cli import main
from beatneat.config import AppPaths
from beatneat.db.models import InventoryRecordModel

pytestmark = pytest.mark.allow_loopback


@pytest.mark.parametrize(
    "marker",
    [
        DEBUT_BEST_OF_ALBUM_MARKER,
        VA_SOUNDTRACK_LEAD_ACT_MARKER,
        NAME_TAG_ARTIST_REVIEW_MARKER,
        SOLOIST_CREDIT_MARKER,
        SAME_DAY_DUET_REVIEW_MARKER,
    ],
)
def test_the_rulings_review_markers_hold_the_proposal(marker: str) -> None:
    assert _full_auto_candidate_has_canonical_original_release(_candidate(), **_CONTEXT)
    assert not _full_auto_candidate_has_canonical_original_release(_candidate(marker), **_CONTEXT)


@pytest.mark.parametrize(
    "marker",
    [
        CHARITY_ENSEMBLE_MARKER,
        NAME_TAG_LENGTH_EVIDENCE_MARKER,
        SAME_DAY_DUET_SINGLE_CREDIT_MARKER,
        DATE_PRECISION_REFINED_MARKER,
        LIBRARY_FINGERPRINT_IDENTITY_MARKER,
        REGIONAL_TWIN_TITLE_MARKER,
    ],
)
def test_the_rulings_informational_markers_leave_the_usual_gates(marker: str) -> None:
    assert _full_auto_candidate_has_canonical_original_release(_candidate(marker), **_CONTEXT)


# ---- the UAT sandbox ---------------------------------------------------------------------------


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0790a-curation-rules")
    opened = AutomationService.open(seeded.app_paths)
    try:
        opened.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(seeded.backup_directory),
            }
        )
        yield opened
    finally:
        opened.close()


def _path(service: AutomationService) -> Path:
    with service.session_factory() as session:
        record = session.scalar(select(InventoryRecordModel))
        assert record is not None
        return Path(record.path)


def test_the_charity_ensemble_is_written_under_various_artists(service: AutomationService) -> None:
    def album_artist(artist: str) -> str | None:
        value, _locked = service._decision_album_artist(
            current_artist=artist,
            current_album_artist=artist,
            decision_album="We Are the World",
            researched=SimpleNamespace(album="We Are the World", album_artist=None),  # type: ignore[arg-type]
            artist=artist,
            finish=False,
        )
        return value

    assert album_artist("USA for Africa") == "Various Artists"
    assert album_artist("Band Aid") == "Various Artists"
    assert album_artist("Michael Jackson") == "Michael Jackson"
    service.update_settings({"album_choice_charity_ensemble": "ensemble"})
    assert album_artist("USA for Africa") == "USA for Africa"


def test_the_preferred_spelling_converges_writes(service: AutomationService) -> None:
    assert service._converged_artist_spelling("98 Degrees") == "98°"
    assert service._converged_artist_spelling("98 degrees") == "98°"
    assert service._artist_identity_has_canonical("98 Degrees", "98°")
    service.update_settings({"artist_name_preferred_spellings": ""})
    assert service._converged_artist_spelling("98 Degrees") == "98 Degrees"


def test_a_reordered_duet_credit_is_no_re_credit(service: AutomationService) -> None:
    path = _path(service)
    safe = service._full_auto_artist_is_safe(
        "George Michael & Elton John",
        "Elton John & George Michael",
        path,
        featured_artist_policy="primary_only",
    )
    assert safe
    service.update_settings({"album_choice_duet_credit_order": "tag_order"})
    assert not service._full_auto_artist_is_safe(
        "George Michael & Elton John",
        "Elton John & George Michael",
        path,
        featured_artist_policy="primary_only",
    )


def test_the_write_time_rulings_are_bound_into_the_full_auto_preview_only_when_changed(
    service: AutomationService,
) -> None:
    path = _path(service)
    settings = service.preview_full_auto([path])["preview"]["settings"]
    for field in (
        "album_choice_charity_ensemble",
        "album_choice_duet_credit_order",
        "artist_name_preferred_spellings",
    ):
        assert field not in settings, field
    service.update_settings(
        {
            "album_choice_charity_ensemble": "ensemble",
            "artist_name_preferred_spellings": "",
        }
    )
    changed = service.preview_full_auto([path])["preview"]["settings"]
    assert changed["album_choice_charity_ensemble"] == "ensemble"
    assert changed["artist_name_preferred_spellings"] == ""
    # Ruling as (a kept row's cover) is Full Auto's too, bound only when changed.
    assert "reviewed_cover_replace_on" not in settings
    service.update_settings({"reviewed_cover_replace_on": "also_small_or_foreign"})
    bound = service.preview_full_auto([path])["preview"]["settings"]
    assert bound["reviewed_cover_replace_on"] == "also_small_or_foreign"
    # The research rulings are research's: part of its stamp, not of the preview.
    service.update_settings({"album_choice_concept_album": "not_counted"})
    assert (
        "album_choice_concept_album"
        not in (service.preview_full_auto([path])["preview"]["settings"])
    )


# ---- every interface ----------------------------------------------------------------------------

TOKEN = "curation-rules-0790-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
_CHANGED: dict[str, Any] = {
    "album_choice_debut_best_of_album": "compilation",
    "album_choice_name_tag_artist_conflict": "review",
    "album_choice_duet_credit_order": "tag_order",
    "album_choice_regional_title": "rewrite_original",
    "album_choice_retitled_reissue": "group_title",
    "album_choice_charity_ensemble": "ensemble",
    "album_choice_charity_ensemble_names": "Northern Lights",
    "album_choice_va_soundtrack_lead_act": "various_artists",
    "album_choice_duet_credited_artist_album": "second_artist_only",
    "album_choice_va_original_album_edition": "original_editions_only",
    "album_choice_date_source_order": "catalog_consensus",
    "album_choice_unordered_single_soundtrack": "review",
    "album_choice_concept_album": "release_credit",
    "artist_name_preferred_spellings": "Three Dog Nite = Three Dog Night",
    "artwork_original_country_front": "any_country",
    "plex_various_artists_split_repair_scope": "all",
    "plex_various_artists_convention_albums": "Comedy",
    "duplicate_reaudit_skip_tie_break_swaps": False,
    "duplicate_reaudit_skip_truncated_frame_only": False,
    # Rules (ao)-(aw).
    "album_choice_same_day_duet_albums": "review",
    "album_choice_solo_single_band_tag": "band_tag",
    "album_choice_uncontradicted_precise_date": "first_source_precision",
    "album_choice_library_fingerprint_identity": "ignore",
    "album_choice_regional_twin_title": "never",
    "reviewed_cover_replace_on": "also_small_or_foreign",
}


def _mcp(server: Any, name: str, arguments: dict[str, Any]) -> Any:
    async def call() -> Any:
        async with Client(server) as client:
            return await client.call_tool(name, arguments)

    return asyncio.run(call())


def test_every_interface_reads_and_writes_the_new_settings(service: AutomationService) -> None:
    assert set(_CHANGED) == set(V0790A_PROFILE_FIELDS)
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        current = client.get("/v1/settings", headers=HEADERS)
        assert current.status_code == 200
        assert set(current.json()) >= V0790A_PROFILE_FIELDS
        assert current.json()["plex_various_artists_split_repair_scope"] == "decided_only"
        patched = client.patch(
            "/v1/settings",
            json={"changes": {"album_choice_concept_album": "not_counted"}},
            headers=HEADERS,
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["album_choice_concept_album"] == "not_counted"
        invalid = client.patch(
            "/v1/settings",
            json={"changes": {"album_choice_date_source_order": "musicbrainz, allmusic"}},
            headers=HEADERS,
        )
        assert invalid.status_code == 400

    server = create_mcp_server(service)
    updated = _mcp(
        server, "settings_update", {"changes": {"artwork_original_country_front": "any_country"}}
    )
    assert not updated.is_error, updated
    read = _mcp(server, "settings_get", {})
    assert not read.is_error, read
    text = "".join(getattr(item, "text", "") for item in read.content)
    assert '"artwork_original_country_front": "any_country"' in text
    refused = _mcp(
        server, "settings_update", {"changes": {"plex_various_artists_split_repair_scope": "x"}}
    )
    assert refused.is_error

    generic = service.invoke("settings.update", {"changes": _CHANGED})
    assert {field: generic[field] for field in _CHANGED} == _CHANGED
    with pytest.raises(ValueError):
        service.invoke("settings.update", {"changes": {"album_choice_concept_album": "any"}})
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
        json.dumps({"changes": {"album_choice_unordered_single_soundtrack": "review"}}),
        encoding="utf-8",
    )

    assert main(["automation", "call", "settings.update", "--input-file", str(request)]) == 0
    assert json.loads(capsys.readouterr().out)["album_choice_unordered_single_soundtrack"] == (
        "review"
    )
    assert main(["automation", "call", "settings.get"]) == 0
    current = json.loads(capsys.readouterr().out)
    assert current["album_choice_unordered_single_soundtrack"] == "review"
    assert current["album_choice_debut_best_of_album"] == "artist_album"
    assert current["artist_name_preferred_spellings"] == "98 Degrees = 98°"
