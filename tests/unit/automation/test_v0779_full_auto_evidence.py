"""0.7.79 part B: Full Auto's routes for Discogs-only and credit-model proposals, and every
interface's settings.

A release only Discogs proves and a credit-model proposal are Review-only by default; settings
let Full Auto write a single whose Discogs proof is complete, or a performer credit with every
release field kept. Synthetic data and the UAT sandbox only.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from sqlalchemy import select

from beatneat.application.credit_model import (
    COMPOSER_AS_PERFORMER_MARKER,
    COMPOSER_CREDIT_MARKER,
)
from beatneat.application.discogs_proof import (
    DISCOGS_COMPLETE_PROOF_MARKER,
    DISCOGS_PROOF_PROVIDER,
    DISCOGS_PROOF_REVIEW_MARKER,
    DISCOGS_SINGLE_PROOF_MARKER,
    REVIEW_ONLY_SENTENCE,
)
from beatneat.application.release_policy import (
    ORIGINAL_ALBUM_VERIFICATION_MARKER,
    ORIGINAL_SINGLE_MARKER,
    RELEASE_RULES_POLICY_MARKER,
)
from beatneat.application.settings_profile import V0779B_PROFILE_FIELDS
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel

pytestmark = pytest.mark.allow_loopback


@pytest.fixture
def seeded(tmp_path: Path) -> Any:
    return seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0779-evidence")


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


def _record(service: AutomationService) -> InventoryRecordModel:
    with service.session_factory() as session:
        record = session.scalar(select(InventoryRecordModel))
        assert record is not None
        session.expunge(record)
        return record


def _set(service: AutomationService, **candidate: object) -> str:
    with service.session_factory.begin() as session:
        model = session.scalar(select(IdentificationCandidateModel))
        assert model is not None
        for field, value in candidate.items():
            setattr(model, field, value)
        return str(model.id)


def _discogs_single(service: AutomationService, *, complete: bool) -> str:
    record = _record(service)
    markers = [DISCOGS_SINGLE_PROOF_MARKER, ORIGINAL_SINGLE_MARKER]
    markers.append(DISCOGS_COMPLETE_PROOF_MARKER if complete else DISCOGS_PROOF_REVIEW_MARKER)
    summary = (
        f"Deep Research completed {ORIGINAL_ALBUM_VERIFICATION_MARKER}; "
        + "; ".join(markers)
        + ': Discogs 78 "A / B" by the act (1954) on Abbott 3001, side A at the file\'s '
        "length; MusicBrainz has no release of the song as early."
        + ("" if complete else f" {REVIEW_ONLY_SENTENCE}")
    )
    return _set(
        service,
        provider=DISCOGS_PROOF_PROVIDER,
        provider_recording_id=None,
        provider_release_id="discogs-release-123",
        release_group_id=None,
        title=record.title,
        artist=record.artist,
        album=f"{record.title} / Another Side",
        album_artist=record.artist,
        release_date="1954",
        original_release_date="1954",
        edition="Discogs 78 · Abbott 3001",
        query_summary=summary,
        release_confidence_score=0.45,
    )


def _route(service: AutomationService, candidate_id: str) -> tuple[Any, dict[str, Any] | None]:
    path = Path(_record(service).path)
    result = service._full_auto_evidence_route(path, candidate_id)
    decline = service._full_auto_decline_reasons().pop(
        str(path.expanduser().absolute()).casefold(), None
    )
    if decline is None:
        reasons = service._full_auto_decline_reasons()
        decline = next(iter(reasons.values()), None) if reasons else None
        reasons.clear()
    return result, decline


def test_a_discogs_only_proposal_is_review_only_by_default(service: AutomationService) -> None:
    candidate_id = _discogs_single(service, complete=True)

    result, decline = _route(service, candidate_id)

    assert result == (None, False)
    assert decline is not None and decline["reason"] == "discogs_release_proof_review_only"


def test_an_incomplete_proof_stays_in_review_even_when_automatic(
    service: AutomationService,
) -> None:
    service.update_settings({"discogs_release_proof_full_auto": "automatic"})
    candidate_id = _discogs_single(service, complete=False)

    _result, decline = _route(service, candidate_id)

    assert decline is not None and decline["reason"] == "discogs_release_proof_review_only"


def test_a_complete_proof_is_written_when_allowed(service: AutomationService) -> None:
    service.update_settings({"discogs_release_proof_full_auto": "automatic"})
    candidate_id = _discogs_single(service, complete=True)

    result, decline = _route(service, candidate_id)

    assert decline is None
    item, flag = result
    assert item is not None and item.review_state == "approved" and not flag
    with service.session_factory() as session:
        model = session.get(IdentificationCandidateModel, candidate_id)
        assert model is not None and model.status == "selected"


def test_a_discogs_single_after_the_single_only_year_waits(service: AutomationService) -> None:
    service.update_settings(
        {
            "discogs_release_proof_full_auto": "automatic",
            "full_auto_single_only_automatic_last_year": 1950,
        }
    )
    candidate_id = _discogs_single(service, complete=True)

    _result, decline = _route(service, candidate_id)

    assert decline is not None and decline["reason"] == "discogs_release_proof_single_year"


def _credited(service: AutomationService, marker: str, *, review_only: bool = True) -> str:
    summary = (
        "Deep Research used current tags and the fingerprint's recording. "
        f"{RELEASE_RULES_POLICY_MARKER}. {marker}."
        + (f" {REVIEW_ONLY_SENTENCE}" if review_only else "")
    )
    return _set(service, artist="Betty Noyes", composer="Frank Churchill", query_summary=summary)


def test_a_credit_model_proposal_is_review_only_by_default(service: AutomationService) -> None:
    candidate_id = _credited(service, COMPOSER_CREDIT_MARKER)

    result, decline = _route(service, candidate_id)

    assert result == (None, False)
    assert decline is not None and decline["reason"] == "credit_model_review_only"


def test_a_composer_credited_as_performer_always_waits(service: AutomationService) -> None:
    service.update_settings({"credit_model_full_auto": "automatic"})
    candidate_id = _credited(service, COMPOSER_AS_PERFORMER_MARKER)

    _result, decline = _route(service, candidate_id)

    assert decline is not None and decline["reason"] == "credit_model_composer_as_performer"


def test_an_automatic_credit_writes_the_performer_and_keeps_the_release(
    service: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    service.update_settings({"credit_model_full_auto": "automatic"})
    candidate_id = _credited(service, COMPOSER_CREDIT_MARKER, review_only=False)
    approvals: list[dict[str, Any]] = []

    def approve(_path: Path, approved: str, **kwargs: Any) -> dict[str, Any]:
        approvals.append({"candidate_id": approved, **kwargs})
        return {"approved": True}

    monkeypatch.setattr(service, "approve", approve)
    _result, decline = _route(service, candidate_id)

    assert decline is None
    assert approvals and approvals[0]["candidate_id"] == candidate_id
    assert all(
        approvals[0][lock]
        for lock in ("lock_album", "lock_date", "lock_genre", "lock_producer", "lock_publisher")
    )
    assert approvals[0]["decision_origin"] == "full_auto"


def test_other_proposals_take_the_usual_route(service: AutomationService) -> None:
    candidate_id = _set(service, query_summary="Deep Research used tags.")
    assert service._full_auto_evidence_route(Path(_record(service).path), candidate_id) is None


def test_the_full_auto_routes_are_bound_into_the_preview_only_when_changed(
    service: AutomationService,
) -> None:
    path = Path(_record(service).path)
    changed = {
        "discogs_release_proof_full_auto": "automatic",
        "credit_model_full_auto": "automatic",
    }
    default = service.preview_full_auto([path])["preview"]["settings"]
    assert not set(changed) & set(default)
    service.update_settings(changed)
    bound = service.preview_full_auto([path])["preview"]["settings"]
    assert {field: bound[field] for field in changed} == changed
    service.update_settings({"discogs_release_proof_last_year": 1969})
    assert (
        "discogs_release_proof_last_year"
        not in service.preview_full_auto([path])["preview"]["settings"]
    )


# ---- every interface ----------------------------------------------------------------------------

TOKEN = "accuracy-evidence-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


def _mcp(server: Any, name: str, arguments: dict[str, Any]) -> Any:
    async def call() -> Any:
        async with Client(server) as client:
            return await client.call_tool(name, arguments)

    return asyncio.run(call())


def test_every_interface_reads_and_writes_the_accuracy_evidence_settings(
    service: AutomationService,
) -> None:
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        current = client.get("/v1/settings", headers=HEADERS)
        assert current.status_code == 200
        assert set(current.json()) >= V0779B_PROFILE_FIELDS
        assert current.json()["discogs_release_proof"] == "propose"
        assert current.json()["credit_model_classical_artist"] == "performer"
        patched = client.patch(
            "/v1/settings",
            json={"changes": {"credit_model_classical_artist": "composer_performer"}},
            headers=HEADERS,
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["credit_model_classical_artist"] == "composer_performer"
        invalid = client.patch(
            "/v1/settings",
            json={"changes": {"discogs_release_proof_requests": 9}},
            headers=HEADERS,
        )
        assert invalid.status_code == 400

    server = create_mcp_server(service)
    updated = _mcp(
        server, "settings_update", {"changes": {"discogs_release_proof_albums": "singles_only"}}
    )
    assert not updated.is_error, updated
    refused = _mcp(server, "settings_update", {"changes": {"credit_model_full_auto": "always"}})
    assert refused.is_error

    generic = service.invoke(
        "settings.update", {"changes": {"credit_model_composer_names": "Leroy Anderson, Anderson"}}
    )
    assert generic["credit_model_composer_names"] == "Leroy Anderson, Anderson"
    with pytest.raises(ValueError):
        service.invoke(
            "settings.update", {"changes": {"credit_model_composer_names": "Bach, bach"}}
        )
    settings = service.invoke("settings.get", {})
    assert (
        settings["credit_model_classical_artist"],
        settings["discogs_release_proof_albums"],
    ) == ("composer_performer", "singles_only")
    capabilities = {
        item["name"]: item for item in service.invoke("system.capabilities", {})["operations"]
    }
    assert "discogs_release_proof_*" in capabilities["settings.get"]["summary"]
    assert "credit_model_*" in capabilities["library.deep_research"]["summary"]
    assert (
        "discogs_release_proof_review_only" in capabilities["library.full_auto.execute"]["summary"]
    )
