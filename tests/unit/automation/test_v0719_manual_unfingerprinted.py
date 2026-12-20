"""v0.7.19: a manually approved, readable track without a fingerprint passes Full Auto's gate.

v0.7.18 gives a track that fpcalc cannot decode (even from a complete-frame copy) a stand-in
"unavailable" fingerprint row so Deep Research can identify it from its tags; its fingerprint
state stays ``failed``. Full Auto's source-health gate set such tracks aside as
``source_recovery_required`` even after a reviewer approved them by hand.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import select

from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import InventoryRecordModel, ReviewDecisionModel


def _unfingerprinted(service: AutomationService, seeded: UatSeedResult) -> None:
    """Attach the 0.7.18 stand-in exactly as the fingerprint service does."""

    with service.session_factory.begin() as session:
        model = session.scalar(select(InventoryRecordModel))
        assert model is not None
        # The stand-in needs a positive media duration (the synthetic seed has none).
        model.duration_seconds = 180.0
        model.fingerprint_state = "running"
        session.flush()
        assert IdentificationWorkRepository(session).attach_unavailable_fingerprint(
            inventory_record_id=model.id,
            duration_seconds=180.0,
            reason="Error reading from the audio source (Invalid data found).",
            generated_at=datetime.now(UTC),
            expected_size_bytes=model.size_bytes,
            expected_modified_time_ns=model.modified_time_ns,
        )


def _append_decision(service: AutomationService, **changes: object) -> None:
    """Append a copy of the latest decision (Review decisions are append-only)."""

    with service.session_factory.begin() as session:
        latest = session.scalar(
            select(ReviewDecisionModel).order_by(ReviewDecisionModel.sequence.desc()).limit(1)
        )
        assert latest is not None
        values = {
            column.name: getattr(latest, column.name)
            for column in ReviewDecisionModel.__table__.columns
            if column.name not in {"sequence", "id"}
        }
        values.update(id=str(uuid4()), **changes)
        if values["decision"] != "approved" or values["origin"] == "full_auto":
            values["review_choices_json"] = None
        session.add(ReviewDecisionModel(**values))


def _outcome(service: AutomationService, seeded: UatSeedResult) -> dict[str, object] | None:
    return service._full_auto_source_health_outcome(seeded.source_path)


@pytest.fixture
def seeded_service(tmp_path: Path):  # type: ignore[no-untyped-def]
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-unfingerprinted")
    service = AutomationService.open(seeded.app_paths)
    try:
        yield seeded, service
    finally:
        service.close()


def test_manual_approval_lets_a_readable_unfingerprinted_track_through(seeded_service) -> None:  # type: ignore[no-untyped-def]
    seeded, service = seeded_service
    service.approve(seeded.source_path, seeded.candidate_id)
    _unfingerprinted(service, seeded)

    assert _outcome(service, seeded) is None


def test_automatic_approval_of_an_unfingerprinted_track_stays_blocked(seeded_service) -> None:  # type: ignore[no-untyped-def]
    seeded, service = seeded_service
    service.approve(seeded.source_path, seeded.candidate_id, decision_origin="full_auto")
    _unfingerprinted(service, seeded)

    outcome = _outcome(service, seeded)
    assert outcome is not None
    assert outcome["outcome"] == "source_recovery_required"
    assert outcome["classification"]["signals"] == ["fingerprint failed"]  # type: ignore[index]


@pytest.mark.parametrize(
    "latest",
    [
        {"origin": "full_auto"},
        {"decision": "kept_unresolved", "reason": "Wrong release."},
    ],
)
def test_only_a_latest_manual_approval_counts(seeded_service, latest) -> None:  # type: ignore[no-untyped-def]
    seeded, service = seeded_service
    service.approve(seeded.source_path, seeded.candidate_id)
    _unfingerprinted(service, seeded)
    _append_decision(service, **latest)

    outcome = _outcome(service, seeded)
    assert outcome is not None
    assert outcome["outcome"] == "source_recovery_required"


def test_no_approval_keeps_the_unfingerprinted_track_blocked(seeded_service) -> None:  # type: ignore[no-untyped-def]
    seeded, service = seeded_service
    _unfingerprinted(service, seeded)

    outcome = _outcome(service, seeded)
    assert outcome is not None
    assert outcome["outcome"] == "source_recovery_required"


@pytest.mark.parametrize(
    "damage",
    ["plain_fingerprint_failure", "blocked", "no_duration", "unreadable", "integrity"],
)
def test_a_manual_approval_never_clears_any_other_health_failure(seeded_service, damage) -> None:  # type: ignore[no-untyped-def]
    seeded, service = seeded_service
    service.approve(seeded.source_path, seeded.candidate_id)
    _unfingerprinted(service, seeded)
    with service.session_factory.begin() as session:
        model = session.scalar(select(InventoryRecordModel))
        assert model is not None
        if damage == "plain_fingerprint_failure":
            # A failed Chromaprint run without the stand-in row is not the 0.7.18 case.
            model.current_fingerprint_id = None
        elif damage == "blocked":
            model.fingerprint_state = "blocked"
        elif damage == "no_duration":
            model.duration_seconds = 0.0
        elif damage == "unreadable":
            model.status = "error"
        else:
            model.audio_integrity_state = "fail"
            model.audio_integrity_findings = json.dumps(
                [{"code": "decode_error", "severity": "fail", "message": "Broken frames."}]
            )

    outcome = _outcome(service, seeded)
    assert outcome is not None
    assert outcome["outcome"] == "source_recovery_required"


@pytest.mark.parametrize("origin", ["manual", "full_auto"])
def test_full_auto_preflight_keeps_only_the_manually_approved_track(
    seeded_service,  # type: ignore[no-untyped-def]
    monkeypatch: pytest.MonkeyPatch,
    origin: str,
) -> None:
    seeded, service = seeded_service
    service.update_settings(
        {
            "full_auto_processing_enabled": True,
            "online_lookup_enabled": True,
            "embed_artwork": True,
            "backup_directory": str(seeded.backup_directory),
            "path_update_mode": "keep_current",
        }
    )
    service.approve(seeded.source_path, seeded.candidate_id, decision_origin=origin)
    _unfingerprinted(service, seeded)
    researched: list[list[Path]] = []
    monkeypatch.setattr(
        service,
        "process_library",
        lambda paths, **_kwargs: researched.append(list(paths)) or {},
    )
    monkeypatch.setattr(service, "_full_auto_review_selection", lambda _path: (None, False))
    monkeypatch.setattr(
        service,
        "_full_auto_expected_outcome",
        lambda _path: {
            "outcome": "no_changes",
            "requires_attention": False,
            "message": "Current values are already supported.",
        },
    )
    preview = service.preview_full_auto([seeded.source_path])
    result = service.execute_full_auto(
        [seeded.source_path], confirmation_id=str(preview["confirmation_id"])
    )

    (item,) = result["items"]
    if origin == "manual":
        assert result["source_recovery_preflight_count"] == 0
        assert item["outcome"] == "no_changes"
        assert researched == [[seeded.source_path.absolute()]]
    else:
        assert result["source_recovery_preflight_count"] == 1
        assert item["outcome"] == "source_recovery_required"
        assert researched == []
