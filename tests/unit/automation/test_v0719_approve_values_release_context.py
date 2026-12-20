"""0.7.19: review.approve_values can keep a researched candidate's release context.

Without release ids a manual-values candidate could not be offered Cover Art Archive images, and
4 of 11 values approvals in tranche 18 ended without a cover.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat.application.artwork_service import ArtworkDiscovery
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths
from beatneat.db.models import IdentificationCandidateModel
from beatneat.domain.identification import MANUAL_VALUES_PROVIDER

NOTE = "Label discography: the 1972 LP is the song's first album release."
RELEASE_ID = "87654321-4321-4321-8321-cba987654321"
RELEASE_GROUP_ID = "bbbbbbbb-cccc-4ddd-8eee-ffffffffffff"
RECORDING_ID = "12345678-1234-4234-9234-123456789abc"


def test_values_keep_the_release_context_of_a_researched_candidate(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-values-release-context")
    service = AutomationService.open(seeded.app_paths)
    try:
        result = service.approve_values(
            seeded.source_path,
            album="Back Stabbers",
            date="1972-08-01",
            evidence_note=NOTE,
            release_candidate_id=seeded.candidate_id,
        )

        context = result["release_context"]
        assert context["candidate_id"] == seeded.candidate_id
        assert context["provider"] != MANUAL_VALUES_PROVIDER
        assert context["provider_release_id"] == RELEASE_ID
        assert context["release_group_id"] == RELEASE_GROUP_ID
        assert context["provider_recording_id"] == RECORDING_ID
        with service.session_factory() as session:
            manual = session.get(IdentificationCandidateModel, result["candidate_id"])
            assert manual is not None
            assert manual.provider == MANUAL_VALUES_PROVIDER
            assert manual.provider_release_id == RELEASE_ID
            assert manual.release_group_id == RELEASE_GROUP_ID
            assert manual.provider_recording_id == RECORDING_ID
            # The supplied values still win for every written field.
            assert manual.album == "Back Stabbers"
            assert manual.release_date == manual.original_release_date == "1972-08-01"
            assert seeded.candidate_id in manual.query_summary
        preview = service.preview_review_apply(seeded.source_path, result["candidate_id"])
        assert preview["manifest"]["managed_values"]["album"] == "Back Stabbers"
        assert preview["manifest"]["managed_values"]["date"] == "1972-08-01"
    finally:
        service.close()


def test_artwork_discovery_for_the_manual_candidate_uses_the_kept_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-values-release-artwork")
    service = AutomationService.open(seeded.app_paths)
    calls: list[dict[str, Any]] = []

    class RecordingDiscovery:
        def discover(self, release_id: str | None, **kwargs: Any) -> ArtworkDiscovery:
            calls.append({"release_id": release_id, **kwargs})
            return ArtworkDiscovery(release=None, candidates=(), context_id=kwargs["context_id"])

    monkeypatch.setattr(
        "beatneat.automation.service.create_artwork_discovery_service",
        lambda *_args, **_kwargs: RecordingDiscovery(),
    )
    try:
        plain = service.approve_values(seeded.source_path, album="Other Album", evidence_note=NOTE)
        service.discover_artwork(seeded.source_path, plain["candidate_id"])
        kept = service.approve_values(
            seeded.source_path,
            album="Back Stabbers",
            evidence_note=NOTE,
            release_candidate_id=seeded.candidate_id,
        )
        document = service.discover_artwork(seeded.source_path, kept["candidate_id"])
    finally:
        service.close()

    assert calls[0]["release_id"] is None and calls[0]["release_group_id"] is None
    assert calls[1]["release_id"] == RELEASE_ID
    assert calls[1]["release_group_id"] == RELEASE_GROUP_ID
    assert calls[1]["album"] == "Back Stabbers"
    assert document["recommended_candidate"] is None


def test_release_candidate_must_belong_to_the_track_and_its_current_run(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-values-release-validation")
    service = AutomationService.open(seeded.app_paths)
    try:
        with pytest.raises(ValueError, match="not a current researched candidate"):
            service.approve_values(
                seeded.source_path,
                album="Back Stabbers",
                evidence_note=NOTE,
                release_candidate_id="00000000-0000-4000-8000-000000000000",
            )
        with pytest.raises(ValueError, match="release_candidate_id must be"):
            service.approve_values(
                seeded.source_path,
                album="Back Stabbers",
                evidence_note=NOTE,
                release_candidate_id="   ",
            )
        # A candidate of an earlier identification run is not current.
        with service.session_factory.begin() as session:
            research = session.get(IdentificationCandidateModel, seeded.candidate_id)
            assert research is not None
            research.identification_run_id = None
        with pytest.raises(ValueError, match="not a current researched candidate"):
            service.approve_values(
                seeded.source_path,
                album="Back Stabbers",
                evidence_note=NOTE,
                release_candidate_id=seeded.candidate_id,
            )
    finally:
        service.close()


def test_release_candidate_without_musicbrainz_release_context_is_refused(
    tmp_path: Path,
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-values-release-apple")
    service = AutomationService.open(seeded.app_paths)
    try:
        with service.session_factory.begin() as session:
            research = session.get(IdentificationCandidateModel, seeded.candidate_id)
            assert research is not None
            research.provider_release_id = "itunes-collection-1307232667"
            research.release_group_id = None
        with pytest.raises(ValueError, match="no MusicBrainz release"):
            service.approve_values(
                seeded.source_path,
                album="Back Stabbers",
                evidence_note=NOTE,
                release_candidate_id=seeded.candidate_id,
            )
    finally:
        service.close()


@pytest.mark.allow_loopback
def test_release_candidate_is_reachable_through_invoke_api_mcp_and_cli(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-values-release-surfaces")
    service = AutomationService.open(seeded.app_paths)
    try:
        capability = {item["name"]: item for item in service.capabilities()["operations"]}[
            "review.approve_values"
        ]
        assert "release_candidate_id" in capability["summary"]
        with pytest.raises(ValueError, match="release_candidate_id must be a non-empty string"):
            service.invoke(
                "review.approve_values",
                {
                    "path": str(seeded.source_path),
                    "album": "Back Stabbers",
                    "evidence_note": NOTE,
                    "release_candidate_id": 7,
                },
            )
        app = create_api_app(service, api_token="test-token")
        with TestClient(app) as client:
            schema = client.get("/openapi.json").json()
            properties = schema["components"]["schemas"]["ReviewApproveValuesRequest"]["properties"]
            assert "release_candidate_id" in properties
            response = client.post(
                "/v1/review/approve-values",
                json={
                    "path": str(seeded.source_path),
                    "album": "Back Stabbers",
                    "evidence_note": NOTE,
                    "release_candidate_id": seeded.candidate_id,
                },
                headers={"Authorization": "Bearer test-token"},
            )
            assert response.status_code == 200, response.text
            assert response.json()["release_context"]["provider_release_id"] == RELEASE_ID
    finally:
        service.close()

    mcp_service = AutomationService.open(seeded.app_paths)
    try:
        server = create_mcp_server(mcp_service)

        async def tool_properties() -> dict[str, Any]:
            async with Client(server) as client:
                tools = await client.list_tools()
                tool = next(item for item in tools.tools if item.name == "review_approve_values")
                return dict(tool.input_schema["properties"])

        assert "release_candidate_id" in asyncio.run(tool_properties())
    finally:
        mcp_service.close()

    # The CLI reaches the same operation. The research candidate was rejected by the earlier
    # approval but still belongs to the current identification run.
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: seeded.app_paths))
    request = tmp_path / "approve-values.json"
    request.write_text(
        json.dumps(
            {
                "path": str(seeded.source_path),
                "album": "Back Stabbers",
                "evidence_note": NOTE,
                "release_candidate_id": seeded.candidate_id,
            }
        ),
        encoding="utf-8",
    )
    assert main(["automation", "call", "review.approve_values", "--input-file", str(request)]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["release_context"]["release_group_id"] == RELEASE_GROUP_ID
