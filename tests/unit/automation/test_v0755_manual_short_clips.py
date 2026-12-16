"""v0.7.55: a manually approved, untagged, unfingerprintable short clip passes Full Auto's gate.

Example: two 0.5-second test-tone FLACs ("Chirp_-3dBFS_lin.flac",
"ChirpLogarithmic_-3dBFS.flac") had reviewer-supplied values (``review.approve_values``), inventory
status ``no_tags``, a current structural audit "attention: very short audio" and fpcalc's "Empty
fingerprint" (the 0.7.18 "unavailable" anchor). Full Auto refused both as
``source_recovery_required`` with the only signal "fingerprint failed": the 0.7.19 manual-approval
exception demanded inventory status ``ok`` instead of the 0.7.53 readable-source rule.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import select

from beatneat.application.audio_integrity import AUDIT_VERSION
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import InventoryRecordModel, ReviewDecisionModel
from beatneat.db.repositories import InventoryRepository

NOTE = "Test tone from a calibration CD; values supplied by hand."


def _short_untagged_unfingerprintable(
    service: AutomationService, seeded: UatSeedResult, *, status: str, audit: str | None
) -> None:
    """The test-tone state: untagged, 0.5 s, an "unavailable" anchor, an audit."""

    stat_result = seeded.source_path.stat()
    with service.session_factory.begin() as session:
        model = session.scalar(select(InventoryRecordModel))
        assert model is not None
        model.duration_seconds = 0.5
        model.fingerprint_state = "running"
        session.flush()
        assert IdentificationWorkRepository(session).attach_unavailable_fingerprint(
            inventory_record_id=model.id,
            duration_seconds=0.5,
            reason="ERROR: Empty fingerprint",
            generated_at=datetime.now(UTC),
            expected_size_bytes=model.size_bytes,
            expected_modified_time_ns=model.modified_time_ns,
        )
        session.flush()
        session.expire(model)
        model.status = status
        if audit is not None:
            InventoryRepository(session).save_audio_integrity_if_current(
                inventory_record_id=model.id,
                expected_size_bytes=stat_result.st_size,
                expected_modified_time_ns=stat_result.st_mtime_ns,
                state=audit,
                summary=f"{audit} - Audio duration is only 0.5 seconds.",
                findings_document=json.dumps(
                    [
                        {
                            "code": "very_short_audio",
                            "severity": "attention",
                            "summary": "Audio duration is only 0.5 seconds.",
                        }
                    ]
                ),
                audit_version=AUDIT_VERSION,
                checked_at=datetime.now(UTC),
            )


@pytest.fixture
def seeded_service(tmp_path: Path):  # type: ignore[no-untyped-def]
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-short-clip")
    service = AutomationService.open(seeded.app_paths)
    try:
        yield seeded, service
    finally:
        service.close()


@pytest.mark.parametrize(
    ("status", "audit"),
    [("no_tags", "attention"), ("no_id3", "attention"), ("no_id3", "pass"), ("ok", None)],
)
def test_reviewer_values_on_an_untagged_unfingerprintable_clip_pass_the_gate(
    seeded_service,  # type: ignore[no-untyped-def]
    status: str,
    audit: str | None,
) -> None:
    seeded, service = seeded_service
    _short_untagged_unfingerprintable(service, seeded, status=status, audit=audit)
    service.approve_values(
        seeded.source_path, album="Test Tones", genre="Test Tone", evidence_note=NOTE
    )

    assert service._full_auto_source_health_outcome(seeded.source_path) is None


def test_a_manual_approval_of_the_clip_passes_too(seeded_service) -> None:  # type: ignore[no-untyped-def]
    seeded, service = seeded_service
    service.approve(seeded.source_path, seeded.candidate_id)
    _short_untagged_unfingerprintable(service, seeded, status="no_tags", audit="attention")
    # The anchor reset the projection; approve the anchored run's values again.
    service.approve_values(seeded.source_path, album="Test Tones", evidence_note=NOTE)

    assert service._full_auto_source_health_outcome(seeded.source_path) is None


def test_an_automatic_approval_of_the_clip_stays_blocked(seeded_service) -> None:  # type: ignore[no-untyped-def]
    seeded, service = seeded_service
    _short_untagged_unfingerprintable(service, seeded, status="no_tags", audit="attention")
    service.approve_values(seeded.source_path, album="Test Tones", evidence_note=NOTE)
    with service.session_factory.begin() as session:
        # Review decisions are append-only: append a copy that is an automatic approval.
        latest = session.scalar(
            select(ReviewDecisionModel).order_by(ReviewDecisionModel.sequence.desc()).limit(1)
        )
        assert latest is not None
        values = {
            column.name: getattr(latest, column.name)
            for column in ReviewDecisionModel.__table__.columns
            if column.name not in {"sequence", "id"}
        }
        values.update(id=str(uuid4()), origin="full_auto")
        session.add(ReviewDecisionModel(**values))

    outcome = service._full_auto_source_health_outcome(seeded.source_path)
    assert outcome is not None
    assert outcome["outcome"] == "source_recovery_required"
    assert outcome["classification"]["signals"] == ["fingerprint failed"]


@pytest.mark.parametrize("audit", [None, "fail"])
def test_an_untagged_clip_without_a_sound_current_audit_stays_blocked(
    seeded_service,  # type: ignore[no-untyped-def]
    audit: str | None,
) -> None:
    seeded, service = seeded_service
    _short_untagged_unfingerprintable(service, seeded, status="no_tags", audit=audit)
    service.approve_values(seeded.source_path, album="Test Tones", evidence_note=NOTE)

    outcome = service._full_auto_source_health_outcome(seeded.source_path)
    assert outcome is not None
    assert outcome["outcome"] == "source_recovery_required"
    assert "fingerprint failed" in outcome["classification"]["signals"]
    assert len(outcome["classification"]["signals"]) >= 2


def test_a_stale_audit_of_the_clip_stays_blocked(seeded_service) -> None:  # type: ignore[no-untyped-def]
    seeded, service = seeded_service
    _short_untagged_unfingerprintable(service, seeded, status="no_tags", audit="attention")
    service.approve_values(seeded.source_path, album="Test Tones", evidence_note=NOTE)
    with service.session_factory.begin() as session:
        model = session.scalar(select(InventoryRecordModel))
        assert model is not None
        model.audio_integrity_version = "older-audit"

    outcome = service._full_auto_source_health_outcome(seeded.source_path)
    assert outcome is not None
    assert "inventory source unreadable" in outcome["classification"]["signals"]
