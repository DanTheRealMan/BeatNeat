"""Confirmed Approve all writes only the unchanged Review proposals."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from shutil import copyfile
from uuid import uuid4

import pytest
from sqlalchemy import func, select, update
from tests.unit.automation.test_rv1_probe_server_dates import _seed

from beatneat.application.release_policy import ORIGINAL_ALBUM_VERIFICATION_MARKER
from beatneat.automation import review_bulk_approval
from beatneat.automation.review_bulk_approval import ReviewBulkApproval
from beatneat.automation.runs import spec_of
from beatneat.automation.service import AutomationService
from beatneat.automation.writer_permit import WriterPermit
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.repositories import normalize_path
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateProposal


def _add_proposals(service: AutomationService, count: int) -> None:
    """Clone the synthetic proposal in the fixture's inventory. Approve all reads no audio."""
    with service.session_factory.begin() as session:
        track = InventoryRecordModel.__table__
        candidate = IdentificationCandidateModel.__table__
        row = session.execute(select(track)).mappings().one()
        original = session.execute(select(candidate)).mappings().one()
        inventory, choices = [], []
        for offset in range(1, count + 1):
            path = Path(row["path"]).with_name(f"Proposal {offset:04}.mp3")
            inventory_id = row["id"] + offset
            inventory.append(
                {
                    **row,
                    "id": inventory_id,
                    "path": str(path),
                    "normalized_path": normalize_path(path),
                    "filename": path.name,
                }
            )
            choices.append({**original, "id": str(uuid4()), "inventory_record_id": inventory_id})
        session.execute(track.insert(), inventory)
        session.execute(candidate.insert(), choices)


@pytest.mark.parametrize("action", ["cancel", "edit", "writer changed"])
def test_another_write_can_run_after_500_approvals_and_before_the_next_group(
    tmp_path: Path, action: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, service = _seed(
        tmp_path, "approval-groups", query_summary=ORIGINAL_ALBUM_VERIFICATION_MARKER
    )
    with closing(service):
        _add_proposals(service, 500)
        approvals = ReviewBulkApproval(service)
        preview = approvals.preview()
        assert preview["proposal_count"] == 501
        interrupted = False
        permitted = WriterPermit.holds_in
        checks = 0

        def holds_in(permit, session):
            nonlocal checks
            checks += 1
            return permitted(permit, session) and not (interrupted and action == "writer changed")

        monkeypatch.setattr(WriterPermit, "holds_in", holds_in)

        def progress(_message: str) -> None:
            nonlocal interrupted
            if interrupted:
                return
            with service.session_factory.begin() as session:
                candidates = IdentificationCandidateModel
                count = session.scalar(select(func.count()).where(candidates.status == "selected"))
                if count == 500:
                    interrupted = True
                    if action == "edit":
                        session.execute(
                            update(candidates)
                            .where(candidates.status == "proposed")
                            .values(title="Changed during approval")
                        )

        result = approvals.record(
            preview["confirmation_id"],
            progress=progress,
            is_cancelled=lambda: action == "cancel" and interrupted,
        )
        assert interrupted and result["approved"] == 500
        assert checks == (1 if action == "cancel" else 2)
        if action == "edit":
            assert result["status"] == "completed" and result["changed"] == 1
        else:
            assert result["status"] == "stopped" and "500" in result["message"]
        with service.session_factory() as session:
            proposed = select(func.count()).where(IdentificationCandidateModel.status == "proposed")
            assert session.scalar(proposed) == 1
        assert approvals.record(preview["confirmation_id"]) == {"status": "preview_expired"}
        assert spec_of("review.approve_all.confirmed").stop == "between_items"


def test_concurrent_confirmations_leave_changed_and_new_proposals_in_review(tmp_path: Path) -> None:
    seeded, service = _seed(
        tmp_path, "approve-confirmed-scope", query_summary=ORIGINAL_ALBUM_VERIFICATION_MARKER
    )
    changed = seeded.source_path
    original = changed.read_bytes()
    proposal = CandidateProposal(
        provider="musicbrainz-deep-research",
        provider_recording_id="12345678-1234-4234-9234-1234567890ab",
        provider_release_id=None,
        title="Verified synthetic replacement",
        artist="Synthetic Artist",
        album="Synthetic Album",
        release_group_id=None,
        release_date="1987",
        original_release_date="1987",
        edition=None,
        source_url=None,
        confidence_score=0.95,
        rank=1,
        query_summary=ORIGINAL_ALBUM_VERIFICATION_MARKER,
        retrieved_at=datetime.now(UTC),
    )

    def propose(name: str) -> Path:
        path = changed.with_name(name)
        copyfile(changed, path)
        service.scan(selected_files=[path])
        with service.session_factory.begin() as session:
            IdentificationReviewRepository(session).replace_candidates(
                path, (replace(proposal, title=f"Synthetic Source {path.stem}"),)
            )
        return path

    try:
        unchanged = propose("Unchanged.mp3")
        approvals = ReviewBulkApproval(service)
        first, second = approvals.preview(), approvals.preview()
        assert first["proposal_count"] == second["proposal_count"] == 2
        newly_proposed = propose("New.mp3")
        with service.session_factory.begin() as session:
            candidate = session.scalar(
                select(IdentificationCandidateModel).where(
                    IdentificationCandidateModel.id == seeded.candidate_id
                )
            )
            assert candidate is not None
            candidate.title = "Changed while the confirmation was open"

        with ThreadPoolExecutor(max_workers=2) as windows:
            results = list(
                windows.map(
                    approvals.record,
                    [
                        first["confirmation_id"],
                        second["confirmation_id"],
                    ],
                )
            )

        assert sum(result["approved"] for result in results) == 1
        assert all(str(changed) in result["changed_tracks"] for result in results)
        assert all(str(newly_proposed) not in result["changed_tracks"] for result in results)
        with service.session_factory() as session:
            repository = IdentificationReviewRepository(session)
            selected = repository.list_current_candidates(unchanged, limit=1)
            assert len(selected) == 1 and selected[0].status == "selected"
            for out_of_scope in (changed, newly_proposed):
                assert (
                    repository.list_current_candidates(out_of_scope, limit=1)[0].status
                    == "proposed"
                )
        assert all(path.read_bytes() == original for path in (changed, unchanged, newly_proposed))
        assert approvals.record(first["confirmation_id"]) == {"status": "preview_expired"}
    finally:
        service.close()


def test_approval_previews_are_bounded_and_do_not_survive_a_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seed(
        tmp_path, "approval-preview-lifetime", query_summary=ORIGINAL_ALBUM_VERIFICATION_MARKER
    )
    clock = 1.0
    monkeypatch.setattr(review_bulk_approval, "monotonic", lambda: clock)
    try:
        writer = ReviewBulkApproval(service)
        preview_ids = [writer.preview()["confirmation_id"] for _ in range(5)]
        assert writer.record(preview_ids[0]) == {"status": "preview_expired"}
        new_writer = ReviewBulkApproval(service)
        assert new_writer.record(preview_ids[-1]) == {"status": "preview_expired"}
        clock += 601
        assert writer.record(preview_ids[-1]) == {"status": "preview_expired"}
        with service.session_factory() as session:
            repository = IdentificationReviewRepository(session)
            assert repository.get_approved_decision(seeded.source_path, seeded.candidate_id) is None
    finally:
        service.close()
