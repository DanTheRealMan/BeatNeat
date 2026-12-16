"""Review probe (0.8.65, Review comparisons): the automation server's approval and the date.

The desktop sends a single-row Approve to the server when the server holds the writer, Review in
a browser approves through the same call, and Full Auto uses it with no person in front. The
Review row these callers show comes from the repository's projection, which keeps the file's
fuller date. The approval the server records must carry the same date. Synthetic UAT seed only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3, TDRC
from sqlalchemy import select

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.review_repository import IdentificationReviewRepository

_FILE_DATE = "1987-11-01"
_OWNER_CASES = (
    ("1987", _FILE_DATE),
    ("1987-11", _FILE_DATE),
    ("1988", "1988"),
    ("1987-12", "1987-12"),
    ("1987-11-05", "1987-11-05"),
)


def _seed(tmp_path: Path, name: str, **candidate_values: object) -> tuple[Any, AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-{name}")
    service = AutomationService.open(seeded.app_paths)
    path = seeded.source_path
    tags = ID3(path)
    tags.setall("TDRC", [TDRC(encoding=3, text=[_FILE_DATE])])
    tags.save(path)
    stat = path.stat()
    with service.session_factory.begin() as session:
        inventory = session.scalar(
            select(InventoryRecordModel).where(InventoryRecordModel.path == str(path))
        )
        candidate = session.scalar(select(IdentificationCandidateModel))
        assert inventory is not None and candidate is not None
        inventory.size_bytes = stat.st_size
        inventory.modified_time_ns = stat.st_mtime_ns
        inventory.date = _FILE_DATE
        inventory.review_state = "required"
        candidate.provider = "musicbrainz-deep-research"
        candidate.status = "proposed"
        candidate.release_date = "1987"
        candidate.original_release_date = "1987"
        for field, value in candidate_values.items():
            setattr(candidate, field, value)
    return seeded, service


def _shown_and_recorded(
    service: AutomationService, path: Path, **approval: object
) -> tuple[str | None, str | None]:
    with service.session_factory() as session:
        row = IdentificationReviewRepository(session).get_queue_item(path)
    assert row is not None
    service.invoke(
        "review.approve", {"path": str(path), "candidate_id": row.top_candidate_id, **approval}
    )
    with service.session_factory() as session:
        decision = IdentificationReviewRepository(session).get_approved_decision(
            path, row.top_candidate_id
        )
    assert decision is not None
    return row.proposed_date, decision.proposed_date


@pytest.mark.parametrize(("proposed", "expected"), _OWNER_CASES)
def test_server_approval_records_the_date_the_review_row_shows(
    tmp_path: Path, proposed: str, expected: str
) -> None:
    seeded, service = _seed(
        tmp_path, "rv1-server-date", release_date=proposed, original_release_date=proposed
    )
    try:
        shown, recorded = _shown_and_recorded(service, seeded.source_path)
    finally:
        service.close()
    assert shown == expected
    assert recorded == expected


def test_a_standing_release_decision_uses_the_reviewed_file_date(tmp_path: Path) -> None:
    from uuid import uuid4

    release_id = str(uuid4())
    seeded, service = _seed(tmp_path, "standing-release-date", provider_release_id=release_id)
    try:
        service.record_reviewer_decision(
            seeded.source_path,
            kind="candidate",
            release_id=release_id,
            note="The release matches the reviewed track.",
        )
        with service.session_factory() as session:
            repository = IdentificationReviewRepository(session)
            row = repository.get_queue_item(seeded.source_path)
            assert row is not None
            decision = repository.get_approved_decision(seeded.source_path, row.top_candidate_id)
            assert decision is not None and decision.proposed_date == _FILE_DATE
    finally:
        service.close()


def test_full_auto_approval_keeps_the_fuller_file_date(tmp_path: Path) -> None:
    seeded, service = _seed(tmp_path, "rv1-full-auto-date")
    try:
        with service.session_factory() as session:
            row = IdentificationReviewRepository(session).get_queue_item(seeded.source_path)
        assert row is not None
        service.approve(seeded.source_path, row.top_candidate_id, decision_origin="full_auto")
        with service.session_factory() as session:
            decision = IdentificationReviewRepository(session).get_approved_decision(
                seeded.source_path, row.top_candidate_id
            )
    finally:
        service.close()
    assert decision is not None
    assert decision.proposed_date == _FILE_DATE


@pytest.mark.parametrize(("proposed", "expected"), _OWNER_CASES)
def test_server_approval_batch_records_the_date_the_review_row_shows(
    tmp_path: Path, proposed: str, expected: str
) -> None:
    """Approve & Apply through the server records its approvals in a batch."""

    from beatneat.automation.approval_batch import ApprovalBatchPreview, ApprovalBatchRecord

    seeded, service = _seed(
        tmp_path, "rv1-batch-date", release_date=proposed, original_release_date=proposed
    )
    try:
        with service.session_factory() as session:
            row = IdentificationReviewRepository(session).get_queue_item(seeded.source_path)
        assert row is not None and row.proposed_date == expected
        selections = [
            {
                "path": str(seeded.source_path),
                "candidate_id": row.top_candidate_id,
                "needs_approval": True,
            }
        ]
        preview = service.preview_review_approval_batch(
            ApprovalBatchPreview.model_validate({"selections": selections})
        )
        service.record_review_approval_batch(
            ApprovalBatchRecord.model_validate(
                {"selections": selections, "confirmation_id": preview["confirmation_id"]}
            )
        )
        with service.session_factory() as session:
            decision = IdentificationReviewRepository(session).get_approved_decision(
                seeded.source_path, row.top_candidate_id
            )
    finally:
        service.close()
    assert decision is not None
    assert decision.proposed_date == expected


@pytest.mark.parametrize(
    ("selected", "expected"),
    [(None, "1987-12-05"), (_FILE_DATE, _FILE_DATE), ("1987-12-05", "1987-12-05")],
    ids=["default", "keep the file's date", "choose the sourced date"],
)
def test_approval_uses_only_the_offered_current_or_conflicting_date(
    tmp_path: Path, selected: str | None, expected: str
) -> None:
    seeded, service = _seed(tmp_path, "choose-date", release_date="1987-12-05")
    try:
        options = {} if selected is None else {"date_choice": selected}
        shown, recorded = _shown_and_recorded(service, seeded.source_path, **options)
    finally:
        service.close()
    assert shown == "1987-12-05"
    assert recorded == expected


def test_a_date_outside_the_choices_does_not_record_an_approval(tmp_path: Path) -> None:
    seeded, service = _seed(tmp_path, "refuse-other-date", release_date="1987-12-05")
    try:
        with service.session_factory() as session:
            row = IdentificationReviewRepository(session).get_queue_item(seeded.source_path)
        assert row is not None
        with pytest.raises(ValueError, match="date is no longer offered"):
            service.approve(seeded.source_path, row.top_candidate_id, date_choice="1987-02-03")
        with service.session_factory() as session:
            decision = IdentificationReviewRepository(session).get_approved_decision(
                seeded.source_path, row.top_candidate_id
            )
        assert decision is None
    finally:
        service.close()
