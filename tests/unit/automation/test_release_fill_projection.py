"""A proven addition to sort or disc fields cannot discard current Review evidence."""

from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from tests.unit.automation.test_release_fill_batches import apply, preview
from tests.unit.automation.test_release_fill_batches import finished as finished

from beatneat.automation.tag_editor import TagEditorOperations
from beatneat.db.models import (
    FingerprintModel,
    IdentificationCandidateModel,
    IdentificationRunModel,
    InventoryRecordModel,
)


def seed(service, track, mode):
    now = datetime.now(UTC)
    with service.session_factory.begin() as session:
        song = session.get(InventoryRecordModel, track["inventory_id"])
        mark = FingerprintModel(
            algorithm="chromaprint",
            algorithm_version="2",
            duration_ms=3000,
            fingerprint_payload="synthetic",
            fingerprint_digest=uuid4().hex,
            generated_at=now,
        )
        session.add(mark)
        session.flush()
        song.current_fingerprint_id = mark.id
        song.fingerprint_state = "ready"
        if mode == "fingerprint":
            return mark.id, None, None
        run = IdentificationRunModel(
            id=str(uuid4()),
            inventory_record_id=song.id,
            fingerprint_id=mark.id,
            source_size_bytes=song.size_bytes + int(mode == "stale"),
            source_modified_time_ns=song.modified_time_ns,
            resolver_version="40",
            scoring_policy_version="test",
            status="completed",
            final_disposition="review",
            created_at=now,
            completed_at=now,
        )
        session.add(run)
        session.flush()
        song.current_identification_run_id = run.id
        song.review_state = "approved" if mode == "approved" else "required"
        song.identification_state = "identified"
        song.confidence_score = 0.8
        song.candidate_count = 1
        candidate = IdentificationCandidateModel(
            id=str(uuid4()),
            inventory_record_id=song.id,
            identification_run_id=run.id,
            provider="musicbrainz-deep-research",
            provider_recording_id=str(uuid4()),
            provider_release_id=str(uuid4()),
            title="First light",
            artist="The River",
            album="Second garden",
            album_artist="The River",
            confidence_score=0.8,
            release_confidence_score=0.85,
            rank=1,
            status="proposed",
            query_summary="Synthetic research.",
            retrieved_at=now,
        )
        session.add(candidate)
        return mark.id, run.id, candidate.id


@pytest.mark.parametrize("mode", ["proposal", "fingerprint", "stale"])
def test_only_current_research_survives_both_fill_and_undo(finished, mode):
    service, tracks, _, _ = finished
    track = tracks[0]
    path = Path(track["path"])
    original = path.read_bytes()
    key, run_id, candidate_id = seed(service, track, mode)
    changed = apply(service, preview(service, tracks=[track]))
    assert changed["written"] == 1
    for undo in (False, True):
        if undo:
            service.invoke("library.tags.undo", {"operation_id": changed["operation_id"]})
            assert path.read_bytes() == original
        with service.session_factory() as session:
            song = session.get(InventoryRecordModel, track["inventory_id"])
            if mode == "stale":
                assert song.current_identification_run_id is None
                continue
            assert song.current_fingerprint_id == key and song.fingerprint_state == "ready"
            assert song.current_identification_run_id == run_id
            if run_id:
                run = session.get(IdentificationRunModel, run_id)
                candidate = session.get(IdentificationCandidateModel, candidate_id)
                assert song.review_state == "required" and song.candidate_count == 1
                assert candidate.status == "proposed"
                assert (run.source_size_bytes, run.source_modified_time_ns) == (
                    path.stat().st_size,
                    path.stat().st_mtime_ns,
                )


@pytest.mark.parametrize("when", ["preview", "confirmation", "binding"])
def test_waiting_approval_never_competes_with_fill(finished, monkeypatch, when):
    service, tracks, _, _ = finished
    track = tracks[0]
    path = Path(track["path"])
    original = path.read_bytes()
    if when == "preview":
        seed(service, track, "approved")
    plan = preview(service, tracks=[track])
    if when == "confirmation":
        seed(service, track, "approved")
    if when == "binding":
        real = TagEditorOperations._bind

        def intervene(self, *args, **kwargs):
            seed(service, track, "approved")
            return real(self, *args, **kwargs)

        monkeypatch.setattr(TagEditorOperations, "_bind", intervene)
    if when == "preview":
        assert plan["write_count"] == 0 and "confirmation_id" not in plan
        result = plan
    else:
        result = apply(service, plan)
        assert result["written"] == 0
    assert "has an approval that isn't applied yet" in result["left_out"][0]["reason"]
    assert path.read_bytes() == original
    with service.session_factory() as session:
        assert session.get(InventoryRecordModel, track["inventory_id"]).review_state == "approved"
