"""Approvals that wrote other values than their candidate (0.8.x, unreleased; part C).

Example: an automatic approval was recorded against the right candidate (the
original album) but wrote the file's own compilation values, and Apply marked the candidate
applied, so the album never reached Review. Since then such an approval is a ``kept-release``
decision, Apply leaves its candidate a proposal, ``review.approval_divergence.audit`` lists the
approvals of before, the reopen sends the genuine ones back to Review (undoable) and
``kept_release_follow_up`` = ``review`` does so right after Full Auto's identity-only writes.
"""

from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3, TALB, TDRC, TIT2, TPE2
from sqlalchemy import select

import beatneat.automation.service as module
from beatneat.application.approval_divergence import REOPEN_COMPILATION_REASON
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.automation.approval_divergence_operations import REOPEN_EVIDENCE_KIND
from beatneat.automation.service import AutomationService
from beatneat.db.models import (
    CandidateEvidenceModel,
    IdentificationCandidateModel,
    IdentificationRunModel,
    InventoryRecordModel,
    ReviewDecisionModel,
)
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import KEPT_RELEASE_PROVIDER

_SUMMARY = (
    "Deep Research used canonical recording data and original-release chronology "
    "(original-album verification v18; precision-guards policy v1). "
    "Human review remains required."
)
_COMPILATION = "Heartbreakers, Vol. 2"
_ORIGINAL = "There Is a Kind of Hush All Over the World"


def _seed(tmp_path: Path, name: str) -> tuple[UatSeedResult, AutomationService]:
    """The UAT seed retagged as the reported case: a Various Artists compilation (1997) under the
    act's folder, research proposing the act's original album (1967). The inventory and the
    research run are moved to the retagged bytes, as a scan would record them."""

    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-{name}")
    tags = ID3(seeded.source_path)
    tags.setall("TALB", [TALB(encoding=3, text=[_COMPILATION])])
    tags.setall("TPE2", [TPE2(encoding=3, text=["Various Artists"])])
    tags.setall("TDRC", [TDRC(encoding=3, text=["1997"])])
    tags.setall("TIT2", [TIT2(encoding=3, text=["Synthetic Sourse"])])
    tags.save(seeded.source_path, v2_version=3)
    stat = os.stat(seeded.source_path)
    service = AutomationService.open(seeded.app_paths)
    with service.session_factory.begin() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        candidate = session.scalar(select(IdentificationCandidateModel))
        assert inventory is not None and candidate is not None
        inventory.size_bytes = stat.st_size
        inventory.modified_time_ns = stat.st_mtime_ns
        inventory.album = _COMPILATION
        inventory.album_artist = "Various Artists"
        inventory.date = "1997"
        inventory.title = "Synthetic Sourse"
        run = session.get(IdentificationRunModel, candidate.identification_run_id)
        assert run is not None
        run.source_size_bytes = stat.st_size
        run.source_modified_time_ns = stat.st_mtime_ns
        candidate.provider = "musicbrainz-deep-research"
        candidate.provider_recording_id = "recording-id"
        candidate.provider_release_id = "release-id"
        candidate.release_group_id = "release-group-id"
        candidate.title = "Synthetic Source"
        candidate.artist = inventory.artist
        candidate.album = _ORIGINAL
        candidate.album_artist = None
        candidate.release_date = "1967"
        candidate.original_release_date = "1967"
        candidate.recording_confidence_score = 0.99
        candidate.release_confidence_score = 0.49
        candidate.confidence_score = 0.99
        candidate.query_summary = _SUMMARY
        candidate.status = "proposed"
        inventory.review_state = "required"
        inventory.current_identification_run_id = candidate.identification_run_id
    return seeded, service


def _kept_release_approval(service: AutomationService, seeded: UatSeedResult) -> dict[str, Any]:
    """Full Auto's identity-only approval: the release fields locked (the route's locks)."""

    return service.approve(
        seeded.source_path,
        seeded.candidate_id,
        lock_filename=True,
        lock_album=True,
        lock_date=True,
        lock_genre=True,
        lock_producer=True,
        lock_publisher=True,
        decision_origin="full_auto",
    )


def _latest_decision(service: AutomationService) -> ReviewDecisionModel:
    with service.session_factory() as session:
        decision = session.scalar(
            select(ReviewDecisionModel).order_by(ReviewDecisionModel.sequence.desc()).limit(1)
        )
        assert decision is not None
        session.expunge(decision)
        return decision


def _candidate_status(service: AutomationService, candidate_id: str) -> str:
    with service.session_factory() as session:
        candidate = session.get(IdentificationCandidateModel, candidate_id)
        assert candidate is not None
        return candidate.status


def test_an_automatic_approval_that_keeps_the_album_is_recorded_as_kept_release(
    tmp_path: Path,
) -> None:
    seeded, service = _seed(tmp_path, "kept-record")
    try:
        result = _kept_release_approval(service, seeded)
        decision = _latest_decision(service)
        with service.session_factory.begin() as session:
            applied_as_research = IdentificationReviewRepository(session).mark_decision_applied(
                seeded.source_path, decision_id=decision.id
            )
        status_after_apply = _candidate_status(service, seeded.candidate_id)
    finally:
        service.close()

    assert result["kept_release"] is True
    # Recorded as what it is: the candidate whose identity it wrote, the file's own release.
    assert decision.provider == KEPT_RELEASE_PROVIDER
    assert decision.candidate_id == seeded.candidate_id
    assert decision.proposed_album == _COMPILATION
    assert decision.proposed_date == "1997"
    assert decision.origin == "full_auto"
    # Apply consumed no candidate album: the candidate stays a proposal, never "applied".
    assert applied_as_research is True
    assert status_after_apply == "proposed"


def test_a_full_approval_and_a_manual_keep_current_keep_the_candidates_provider(
    tmp_path: Path,
) -> None:
    seeded, service = _seed(tmp_path, "kept-not")
    try:
        full = service.approve(seeded.source_path, seeded.candidate_id, decision_origin="full_auto")
        first = _latest_decision(service)
    finally:
        service.close()
    seeded_manual, manual_service = _seed(tmp_path, "kept-manual")
    try:
        manual = manual_service.approve(
            seeded_manual.source_path,
            seeded_manual.candidate_id,
            lock_album=True,
            decision_origin="manual",
        )
        second = _latest_decision(manual_service)
    finally:
        manual_service.close()

    assert full["kept_release"] is False
    assert first.provider == "musicbrainz-deep-research"
    assert first.proposed_album == _ORIGINAL
    # A reviewer's Keep current stays the reviewer's own approval.
    assert manual["kept_release"] is False
    assert second.provider == "musicbrainz-deep-research"
    assert second.proposed_album == _COMPILATION


def test_a_renewal_keeps_the_kept_release_record(tmp_path: Path) -> None:
    seeded, service = _seed(tmp_path, "kept-renew")
    try:
        _kept_release_approval(service, seeded)
        with service.session_factory.begin() as session:
            from beatneat.db.review_repository import ReviewDecisionTarget

            IdentificationReviewRepository(session).renew_approved_candidates(
                (ReviewDecisionTarget(path=seeded.source_path, candidate_id=seeded.candidate_id),),
                origin="full_auto",
            )
        renewed = _latest_decision(service)
    finally:
        service.close()
    assert renewed.provider == KEPT_RELEASE_PROVIDER
    assert renewed.proposed_album == _COMPILATION


def _apply_kept_release(
    service: AutomationService, seeded: UatSeedResult, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A kept-release approval applied as a pre-0.8.x write left it: the research candidate's
    own provider on the decision and the candidate marked applied (the rows such writes left)."""

    with monkeypatch.context() as patch:
        patch.setattr(module, "_approval_keeps_release", lambda *_a, **_k: False)
        _kept_release_approval(service, seeded)
    with service.session_factory.begin() as session:
        candidate = session.get(IdentificationCandidateModel, seeded.candidate_id)
        inventory = session.scalar(select(InventoryRecordModel))
        assert candidate is not None and inventory is not None
        candidate.status = "applied"
        # What a write's projection leaves: no current run, identified, not ready.
        inventory.current_identification_run_id = None
        inventory.review_state = "not_ready"
        inventory.identification_state = "identified"
        inventory.candidate_count = 0


def test_the_audit_lists_the_old_approval_as_genuine_and_reopen_sends_it_to_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seed(tmp_path, "audit-reopen")
    try:
        _apply_kept_release(service, seeded, monkeypatch)
        audit = service.invoke("review.approval_divergence.audit", {})
        preview = service.invoke("review.approval_divergence.reopen.preview", {})
        executed = service.invoke(
            "review.approval_divergence.reopen.execute",
            {"confirmation_id": preview["confirmation_id"]},
        )
        item = service._review_queue_item(seeded.source_path)
        why = service.get_review_why(path=seeded.source_path)
        again = service.invoke("review.approval_divergence.reopen.preview", {})
        with service.session_factory() as session:
            inventory = session.scalar(select(InventoryRecordModel))
            assert inventory is not None
            run = session.get(IdentificationRunModel, inventory.current_identification_run_id)
            journal = session.scalar(
                select(CandidateEvidenceModel).where(
                    CandidateEvidenceModel.kind == REOPEN_EVIDENCE_KIND
                )
            )
            state = (inventory.review_state, inventory.identification_state)
            run_version = None if run is None else run.resolver_version
        undone = service.invoke(
            "review.approval_divergence.reopen.undo", {"run_id": executed["run_id"]}
        )
        with service.session_factory() as session:
            inventory = session.scalar(select(InventoryRecordModel))
            assert inventory is not None
            after_undo = (
                inventory.review_state,
                inventory.current_identification_run_id,
                inventory.identification_state,
            )
        audit_after_undo = service.invoke("review.approval_divergence.audit", {})
    finally:
        service.close()

    assert audit["read_only"] is True
    assert audit["counts"]["genuine"] == 1
    listed = audit["items"][0]
    assert listed["class"] == "genuine"
    assert listed["reason"] == "written_compilation"
    assert listed["written"]["album"] == _COMPILATION
    assert listed["candidate"]["album"] == _ORIGINAL
    assert listed["candidate_id"] == seeded.candidate_id
    assert set(listed["fields"]) >= {"album", "album_artist", "date"}

    assert preview["file_count"] == 1 and preview["media_changed"] is False
    assert preview["files"][0]["reopen_reason"] == REOPEN_COMPILATION_REASON
    assert executed["file_count"] == 1 and executed["media_changed"] is False
    assert executed["undo"]["arguments"] == {"run_id": executed["run_id"]}

    # In Review: the candidate's values proposed, the reason in the Why area.
    assert state == ("required", "identified")
    assert run_version == "approval-divergence-v1"
    assert item is not None and item.review_state == "required"
    assert item.proposed_album == _ORIGINAL
    assert item.top_candidate_id != seeded.candidate_id
    reasons = [reason["text"] for reason in why["why"]["review"]["reasons"]]
    assert REOPEN_COMPILATION_REASON in reasons
    assert journal is not None and executed["run_id"] in journal.summary
    # Waiting in Review: not offered again.
    assert again["file_count"] == 0

    # Undo: the record as it was.
    assert undone["restored_count"] == 1
    assert after_undo == ("not_ready", None, "identified")
    assert audit_after_undo["counts"]["genuine"] == 1


def test_the_audit_counts_manual_approvals_without_listing_them(tmp_path: Path) -> None:
    seeded, service = _seed(tmp_path, "audit-manual")
    try:
        service.approve(
            seeded.source_path, seeded.candidate_id, lock_album=True, decision_origin="manual"
        )
        audit = service.invoke("review.approval_divergence.audit", {})
        preview = service.invoke(
            "review.approval_divergence.reopen.preview", {"paths": [str(seeded.source_path)]}
        )
    finally:
        service.close()
    assert audit["counts"]["owner_values"] == 1
    assert audit["counts"]["genuine"] == 0
    assert audit["items"] == []
    assert preview["file_count"] == 0
    assert preview["refused"][0]["reason"] == "class_owner_values"


def test_the_audit_validates_its_arguments(tmp_path: Path) -> None:
    _seeded, service = _seed(tmp_path, "audit-args")
    try:
        with pytest.raises(ValueError, match="Unknown class"):
            service.approval_divergence_audit(classes=["nonsense"])
        with pytest.raises(ValueError, match="limit"):
            service.approval_divergence_audit(limit=0)
        with pytest.raises(ValueError, match="run_id"):
            service.undo_approval_divergence_reopen("not-a-run")
        with pytest.raises(ValueError, match="confirmation"):
            service.execute_approval_divergence_reopen(confirmation_id="stale")
    finally:
        service.close()


@pytest.mark.parametrize("setting", ["review", "audit_only"])
def test_full_auto_sends_a_kept_album_back_to_review_after_its_identity_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, setting: str
) -> None:
    seeded, service = _seed(tmp_path, f"follow-up-{setting}")
    try:
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "backup_directory": str(seeded.backup_directory),
                "path_update_mode": "keep_current",
                "kept_release_follow_up": setting,
            }
        )

        def identity_route(source: Path) -> tuple[Any, bool]:
            _kept_release_approval(service, seeded)
            item = service._review_queue_item(source)
            assert item is not None
            return replace(item, reason="Supported identity fixture."), True

        monkeypatch.setattr(service, "process_library", lambda *_a, **_k: {"requested": 1})
        monkeypatch.setattr(service, "_full_auto_review_selection", identity_route)
        monkeypatch.setattr(module, "_full_auto_integrity_audit_is_current", lambda _: True)
        monkeypatch.setattr(
            service, "discover_artwork", lambda *_a, **_k: {"recommended_candidate": None}
        )
        preview = service.preview_full_auto([seeded.source_path])
        result = service.execute_full_auto(
            [seeded.source_path], confirmation_id=preview["confirmation_id"]
        )
        item = result["items"][0]
        target = Path(str(item.get("target_path") or item["path"]))
        written = ID3(target)
        queue = service._review_queue_item(target)
        status = _candidate_status(service, seeded.candidate_id)
    finally:
        service.close()

    assert item["outcome"] == "applied", item.get("message")
    assert str(written["TIT2"]) == "Synthetic Source"  # the identity was written
    assert str(written["TALB"]) == _COMPILATION  # the release was kept
    assert status == "proposed"  # the candidate's album was never consumed
    follow_up = result["kept_release_follow_up"]
    if setting == "audit_only":
        assert follow_up is None
        assert queue is None or queue.review_state != "required"
        return
    assert follow_up["reopened_count"] == 1, follow_up
    assert follow_up["classes"] == {"genuine": 1}
    assert queue is not None and queue.review_state == "required"
    assert queue.proposed_album == _ORIGINAL
