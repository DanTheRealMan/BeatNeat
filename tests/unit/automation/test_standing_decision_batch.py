"""Synthetic exact-scope and rollback checks for standing Review decisions."""

import asyncio
import json
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from PIL import Image
from sqlalchemy import select

from beatneat.application.fingerprint_service import FingerprintService
from beatneat.application.identification_service import IdentificationService
from beatneat.application.uat_seed import (
    _FIXED_TIME,
    _SyntheticAcoustId,
    _SyntheticFingerprintAdapter,
    _SyntheticMusicBrainz,
    seed_synthetic_uat,
)
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.review_repository import IdentificationReviewRepository

_PREVIEW = "review.decisions.batch.preview"
_RECORD = "review.decisions.batch.record"


@pytest.fixture
def selected(tmp_path: Path) -> Iterator[tuple[AutomationService, list[dict[str, Any]]]]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-review-batch")
    second = seeded.source_path.with_name("Second Synthetic Track.mp3")
    copyfile(seeded.source_path, second)
    service = AutomationService.open(seeded.app_paths)
    try:
        service.scan(selected_files=[second])
        FingerprintService(
            service.session_factory, _SyntheticFingerprintAdapter(second)
        ).fingerprint_file(second)
        IdentificationService(
            session_factory=service.session_factory,
            acoustid=_SyntheticAcoustId(),
            musicbrainz=_SyntheticMusicBrainz(),
            now=lambda: _FIXED_TIME,
        ).identify(second)
        with service.session_factory() as session:
            repository = IdentificationReviewRepository(session)
            tracks = []
            for path in (seeded.source_path, second):
                inventory_id = session.scalar(
                    select(InventoryRecordModel.id).where(InventoryRecordModel.path == str(path))
                )
                assert inventory_id is not None
                (candidate,) = repository.list_current_candidates(path, limit=2)
                tracks.append(
                    {"path": str(path), "inventory_id": inventory_id, "candidate_id": candidate.id}
                )
        yield service, tracks
    finally:
        service.close()


def _prepare(service: AutomationService, tracks: list[dict[str, Any]], kind: str) -> dict[str, Any]:
    arguments: dict[str, Any] = {"tracks": tracks, "kind": kind, "note": "Checked both."}
    if kind == "cover":
        arguments["cover"] = {"keep_current": True}
    preview = service.invoke(_PREVIEW, arguments)
    assert [item["candidate_id"] for item in preview["items"]] == [
        track["candidate_id"] for track in tracks
    ]
    assert service.list_reviewer_decisions()["items"] == []
    return {
        **arguments,
        "scope_id": preview["scope_id"],
        "selection_id": preview["selection_id"],
    }


def test_stale_approval_refuses_all_selected_standing_decisions(selected) -> None:
    service, tracks = selected
    arguments = _prepare(service, tracks, "hold")
    second = tracks[1]
    service.approve(Path(second["path"]), second["candidate_id"])

    with pytest.raises(ValueError, match="changed"):
        service.invoke(_RECORD, arguments)

    assert service.list_reviewer_decisions()["items"] == []


@pytest.mark.parametrize(
    "title, expected",
    [
        (
            "Synthetic Verified Title (Live)",
            "The selected Review proposals changed. Preview the batch again.",
        ),
        ("Revised proposal title", "Review this track on its own before approving it."),
    ],
)
def test_candidate_values_change_without_a_new_id_still_refuses_the_scope(
    selected, title, expected
) -> None:
    service, tracks = selected
    arguments = _prepare(service, tracks, "candidate")
    with service.session_factory.begin() as session:
        candidate = session.get(IdentificationCandidateModel, tracks[1]["candidate_id"])
        assert candidate is not None
        candidate.title = title

    with pytest.raises(ValueError) as refused:
        service.invoke(_RECORD, arguments)

    assert str(refused.value) == expected
    assert service.list_reviewer_decisions()["items"] == []


def test_candidate_batch_records_exact_approvals_once_and_writes_no_media(selected) -> None:
    service, tracks = selected
    original = [Path(track["path"]).read_bytes() for track in tracks]
    arguments = _prepare(service, tracks, "candidate")
    result = service.invoke(_RECORD, arguments)

    assert len(result["results"]) == len(tracks)
    assert [
        item["result"]["materialized"]["approval"]["candidate_id"] for item in result["results"]
    ] == [track["candidate_id"] for track in tracks]
    assert all(item["result"]["materialized"]["action"] == "approved" for item in result["results"])
    with pytest.raises(ValueError, match="changed"):
        service.invoke(_RECORD, arguments)

    assert len(service.list_reviewer_decisions()["items"]) == len(tracks)
    assert [Path(track["path"]).read_bytes() for track in tracks] == original


def test_a_late_approval_failure_rolls_back_the_whole_batch(selected, monkeypatch) -> None:
    service, tracks = selected
    arguments = _prepare(service, tracks, "candidate")
    approve = service.approve

    def fail_second(path, candidate_id, **kwargs):
        if candidate_id == tracks[1]["candidate_id"]:
            raise ValueError("The second approval failed.")
        return approve(path, candidate_id, **kwargs)

    monkeypatch.setattr(service, "approve", fail_second)

    with pytest.raises(ValueError, match="second approval failed"):
        service.invoke(_RECORD, arguments)

    assert service.list_reviewer_decisions()["items"] == []
    with service.session_factory() as session:
        review = IdentificationReviewRepository(session)
        assert all(
            review.get_approved_decision(Path(track["path"]), track["candidate_id"]) is None
            for track in tracks
        )


def test_cover_batch_reuses_the_existing_reviewed_cover_choice(selected) -> None:
    service, tracks = selected
    original = [Path(track["path"]).read_bytes() for track in tracks]
    arguments = _prepare(service, tracks, "cover")
    result = service.invoke(_RECORD, {**arguments, "cover": {"keep_current": True}})

    assert [item["result"]["decision"]["cover"] for item in result["results"]] == [
        {"keep_current": True},
        {"keep_current": True},
    ]
    assert [Path(track["path"]).read_bytes() for track in tracks] == original


def test_only_one_concurrent_call_consumes_the_reviewed_scope(selected) -> None:
    service, tracks = selected
    arguments = _prepare(service, tracks, "hold")

    def record() -> str:
        try:
            service.invoke(_RECORD, arguments)
        except ValueError as exc:
            assert "changed" in str(exc)
            return "stale"
        return "recorded"

    with ThreadPoolExecutor(max_workers=2) as pool:
        requests = [pool.submit(record) for _ in range(2)]
        assert sorted(request.result() for request in requests) == ["recorded", "stale"]

    assert len(service.list_reviewer_decisions()["items"]) == len(tracks)


def test_batch_refuses_changed_note_and_changed_reviewed_cover(selected, tmp_path: Path) -> None:
    service, tracks = selected
    arguments = _prepare(service, tracks, "cover")

    with pytest.raises(ValueError, match="decision details changed"):
        service.invoke(_RECORD, {**arguments, "note": "Changed after review."})

    different_cover = tmp_path / "Different Synthetic Cover.jpg"
    Image.new("RGB", (800, 800), "blue").save(different_cover)
    payload = {
        "image_path": str(different_cover),
        "sha256": sha256(different_cover.read_bytes()).hexdigest(),
    }
    with pytest.raises(ValueError, match="decision details changed"):
        service.invoke(_RECORD, {**arguments, "cover": payload})

    assert service.list_reviewer_decisions()["items"] == []


@pytest.mark.allow_loopback
def test_typed_http_preview_records_through_the_typed_mcp_tool(selected) -> None:
    service, tracks = selected
    arguments = {"tracks": tracks, "kind": "hold", "note": "Reviewed the exact tracks."}
    synthetic = "synthetic-batch-automation"
    with TestClient(create_api_app(service, api_token=synthetic)) as client:
        response = client.post(
            "/v1/review/decisions/batch/preview",
            headers={"Authorization": f"Bearer {synthetic}"},
            json=arguments,
        )
        assert response.status_code == 200, response.text
    receipt = response.json()
    assert service.list_reviewer_decisions()["items"] == []

    async def record() -> dict[str, Any]:
        async with Client(create_mcp_server(service)) as client:
            result = await client.call_tool(
                "review_decisions_batch_record",
                {
                    **arguments,
                    "selection_id": receipt["selection_id"],
                    "scope_id": receipt["scope_id"],
                },
            )
            assert not result.is_error, result
            return json.loads(getattr(result.content[0], "text", ""))

    recorded = asyncio.run(record())
    assert [item["path"] for item in recorded["results"]] == [track["path"] for track in tracks]
