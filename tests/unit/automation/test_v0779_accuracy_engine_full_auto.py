"""0.7.79 (part A): Full Auto and the accuracy engine, and the engine's settings on every interface.

A release the engine moved up, a flagged proposal it routed, another version and an identity the
fingerprint and tags took over the file name wait for Review whatever route would approve them
(``accuracy_engine_review``); a reviewer's approval is never refused. Synthetic data and the UAT
sandbox only.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from sqlalchemy import select

import beatneat.automation.service as automation_module
from beatneat.application.release_policy import (
    EARLIEST_QUALIFYING_RELEASE_MARKER,
    EARLIEST_QUALIFYING_RELEASE_NOTE,
    FINGERPRINT_IDENTITY_MARKER,
    NEGATIVE_MARKER_ROUTED_MARKER,
    ORIGINAL_ALBUM_VERIFICATION_MARKER,
    OTHER_VERSION_MARKER,
    PRECISION_GUARDS_POLICY_MARKER,
)
from beatneat.application.settings_profile import V0779A_PROFILE_FIELDS
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import (
    AutomationService,
    _full_auto_candidate_has_canonical_original_release,
)
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel

pytestmark = pytest.mark.allow_loopback

_PROVEN = (
    "Deep Research used canonical recording data and original-release chronology "
    f"({ORIGINAL_ALBUM_VERIFICATION_MARKER}), canonical primary Album release context. Human "
    f"review remains required. {PRECISION_GUARDS_POLICY_MARKER}."
)
_CONTEXT = {
    "current_album": "Movie Hits of 1995",
    "current_album_artist": "Various Artists",
    "current_date": "1996",
}
_ENGINE_MARKERS = (
    EARLIEST_QUALIFYING_RELEASE_MARKER,
    NEGATIVE_MARKER_ROUTED_MARKER,
    OTHER_VERSION_MARKER,
    FINGERPRINT_IDENTITY_MARKER,
)


def _marked(marker: str) -> str:
    return _PROVEN.replace(". Human review", f"; {marker}. Human review")


def _candidate(summary: str = _PROVEN) -> Any:
    return SimpleNamespace(
        id="candidate",
        provider="musicbrainz-deep-research",
        provider_recording_id="recording",
        provider_release_id="release",
        release_group_id="group",
        title="Smile",
        artist="The Gufs",
        album="Empire Records",
        release_date="1995-08-22",
        original_release_date="1995-08-22",
        edition="Official",
        confidence_score=0.97,
        recording_confidence_score=0.97,
        release_confidence_score=0.49,
        query_summary=summary,
    )


@pytest.mark.parametrize("marker", _ENGINE_MARKERS)
def test_the_engines_moderate_markers_hold_the_release_proof(marker: str) -> None:
    assert _full_auto_candidate_has_canonical_original_release(_candidate(), **_CONTEXT)
    assert not _full_auto_candidate_has_canonical_original_release(
        _candidate(_marked(marker)), **_CONTEXT
    )


def test_the_informational_mark_of_normal_gates_holds_nothing() -> None:
    assert _full_auto_candidate_has_canonical_original_release(
        _candidate(_marked(EARLIEST_QUALIFYING_RELEASE_NOTE)), **_CONTEXT
    )


# ---- Full Auto on the UAT sandbox --------------------------------------------------------------


@pytest.fixture
def seeded(tmp_path: Path) -> Any:
    return seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0779-accuracy-engine")


@pytest.fixture
def service(seeded: Any) -> Iterator[AutomationService]:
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


def _set(service: AutomationService, **candidate: object) -> str:
    with service.session_factory.begin() as session:
        model = session.scalar(select(IdentificationCandidateModel))
        assert model is not None
        for field, value in candidate.items():
            setattr(model, field, value)
        return str(model.id)


@pytest.mark.parametrize("marker", _ENGINE_MARKERS)
def test_full_auto_approves_no_engine_lead_by_any_route(
    service: AutomationService, marker: str
) -> None:
    candidate_id = _set(service, query_summary=_marked(marker))
    for locks in ({}, {"lock_album": True}):
        with pytest.raises(automation_module._FullAutoExpectedOutcome) as held:
            service.approve(_path(service), candidate_id, decision_origin="full_auto", **locks)
        assert held.value.classification == {"reason": "accuracy_engine_review", "marker": marker}
        assert held.value.outcome == "manual_release_review"
    # A reviewer's approval is never refused.
    assert service.approve(_path(service), candidate_id)["approved"]


def test_the_informational_mark_does_not_hold_full_auto(service: AutomationService) -> None:
    candidate_id = _set(service, query_summary=_marked(EARLIEST_QUALIFYING_RELEASE_NOTE))
    assert service.approve(_path(service), candidate_id, decision_origin="full_auto")["approved"]


# ---- every interface ----------------------------------------------------------------------------

TOKEN = "accuracy-engine-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


def _mcp(server: Any, name: str, arguments: dict[str, Any]) -> Any:
    async def call() -> Any:
        async with Client(server) as client:
            return await client.call_tool(name, arguments)

    return asyncio.run(call())


def test_every_interface_reads_and_writes_the_engine_settings(service: AutomationService) -> None:
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        current = client.get("/v1/settings", headers=HEADERS)
        assert current.status_code == 200
        assert set(current.json()) >= V0779A_PROFILE_FIELDS
        assert current.json()["album_choice_earliest_release"] == "earliest_qualifying"
        assert current.json()["album_choice_earliest_release_lookups"] == 4
        patched = client.patch(
            "/v1/settings",
            json={"changes": {"album_choice_version_tolerance_seconds": 8}},
            headers=HEADERS,
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["album_choice_version_tolerance_seconds"] == 8
        invalid = client.patch(
            "/v1/settings",
            json={"changes": {"album_choice_earliest_release_lookups": 13}},
            headers=HEADERS,
        )
        assert invalid.status_code == 400

    server = create_mcp_server(service)
    updated = _mcp(
        server,
        "settings_update",
        {"changes": {"album_choice_negative_marker_routing": "including_date_marks"}},
    )
    assert not updated.is_error, updated
    refused = _mcp(
        server, "settings_update", {"changes": {"album_choice_version_identity": "sometimes"}}
    )
    assert refused.is_error

    generic = service.invoke(
        "settings.update", {"changes": {"album_choice_fingerprint_identity": "file_name_vetoes"}}
    )
    assert generic["album_choice_fingerprint_identity"] == "file_name_vetoes"
    with pytest.raises(ValueError):
        service.invoke("settings.update", {"changes": {"album_choice_earliest_release_lead": "x"}})
    settings = service.invoke("settings.get", {})
    assert (
        settings["album_choice_version_tolerance_seconds"],
        settings["album_choice_negative_marker_routing"],
        settings["album_choice_fingerprint_identity"],
    ) == (8, "including_date_marks", "file_name_vetoes")
    capabilities = {
        item["name"]: item for item in service.invoke("system.capabilities", {})["operations"]
    }
    summary = capabilities["settings.get"]["summary"]
    assert all(field in summary for field in V0779A_PROFILE_FIELDS)
