"""Verification probes (0.8.65, Review comparisons, after the fixes): the server's routes.

The server holds the writing role. The synthetic UAT seed only.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import select
from tests.unit.automation.test_rv1_probe_server_dates import _FILE_DATE, _OWNER_CASES, _seed

from beatneat.application.release_policy import ORIGINAL_ALBUM_VERIFICATION_MARKER
from beatneat.audio.media import inspect_media
from beatneat.db.models import (
    CandidateEvidenceModel,
    IdentificationCandidateModel,
    InventoryRecordModel,
    ReviewDecisionModel,
)
from beatneat.db.review_repository import (
    IdentificationReviewRepository,
    ReviewDecisionTarget,
    ReviewDecisionValues,
)
from beatneat.domain import review_dates

_OTHER_DAY = "1987-12-05"


@pytest.mark.parametrize(
    ("evidence", "expected"),
    [
        (("1987-11-05",), "1987-11-05"),
        (("1987-11-05", "1987-12-05"), "1987"),
        (("1987-11", "1987-11-05", "1987-11-06"), "1987-11"),
    ],
)
def test_manual_date_refines_only_with_agreeing_evidence(
    evidence: tuple[str, ...], expected: str
) -> None:
    assert review_dates.manual_review_date(None, "1987", evidence).proposed == expected


def test_approve_all_can_start_with_the_file_date(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(review_dates, "DEFAULT_REVIEW_DATE_CHOICE", "file")
    seeded, service = _seed(
        tmp_path,
        "bulk-default-file",
        release_date=_OTHER_DAY,
        original_release_date=_OTHER_DAY,
        query_summary=ORIGINAL_ALBUM_VERIFICATION_MARKER,
    )
    try:
        approved = service.approve_all()
        assert approved["approved"] == 1
        assert approved["date_choice"] == "file"
        assert approved["date_change_count"] == 1
        with service.session_factory() as session:
            decision = IdentificationReviewRepository(session).get_approved_decision(
                seeded.source_path, seeded.candidate_id
            )
        assert decision is not None and decision.proposed_date == _FILE_DATE
        assert decision.proposed_title != "Synthetic Source"
    finally:
        service.close()


def test_approving_again_through_the_server_keeps_the_date_the_owner_picked(
    tmp_path: Path,
) -> None:
    """The owner picks the other day and approves. The approved row now shows that day. When
    the owner approves the row again through the server (a Keep box changed), the desktop
    offers no date list for an approved row and sends none: the picked day must stay."""

    seeded, service = _seed(tmp_path, "rv2-renew-date", release_date=_OTHER_DAY)
    path = seeded.source_path
    try:
        with service.session_factory() as session:
            row = IdentificationReviewRepository(session).get_queue_item(path)
        assert row is not None
        service.approve(path, row.top_candidate_id, date_choice=_OTHER_DAY)
        with service.session_factory() as session:
            approved = IdentificationReviewRepository(session).get_queue_item(path)
        assert approved is not None and approved.proposed_date == _OTHER_DAY
        # What the desktop sends for an approved row: its Keep boxes, no date choice.
        service.approve(path, row.top_candidate_id, lock_filename=True)
        with service.session_factory() as session:
            again = IdentificationReviewRepository(session).get_approved_decision(
                path, row.top_candidate_id
            )
        assert again is not None and again.proposed_date == _OTHER_DAY
        service.approve(path, row.top_candidate_id, lock_date=True)
        service.approve(path, row.top_candidate_id, lock_filename=True)
        with service.session_factory() as session:
            kept = IdentificationReviewRepository(session).get_approved_decision(
                path, row.top_candidate_id
            )
    finally:
        service.close()
    assert kept is not None and kept.proposed_date == _FILE_DATE


@pytest.mark.parametrize(("proposed", "expected"), _OWNER_CASES)
def test_approve_all_includes_a_date_only_change(
    tmp_path: Path, proposed: str, expected: str
) -> None:
    """Approve All uses the proposed date even for a row with only that change."""

    seeded, service = _seed(
        tmp_path,
        "rv2-date-only",
        release_date=proposed,
        original_release_date=proposed,
    )
    path = seeded.source_path
    try:
        with service.session_factory.begin() as session:
            inventory = session.scalar(
                select(InventoryRecordModel).where(InventoryRecordModel.path == str(path))
            )
            candidate = session.scalar(select(IdentificationCandidateModel))
            assert inventory is not None and candidate is not None
            # Everything else already equals the file.
            candidate.title = inventory.title
            candidate.artist = inventory.artist
            candidate.album = inventory.album
            candidate.album_artist = inventory.album_artist
            candidate.genre = inventory.genre
            candidate.composer = candidate.producer = candidate.publisher = None
            candidate.release_track_number = candidate.release_track_total = None
            candidate.release_disc_number = candidate.release_disc_total = None
            candidate.query_summary = ORIGINAL_ALBUM_VERIFICATION_MARKER
            inventory.artwork_count = 1
        with service.session_factory() as session:
            row = IdentificationReviewRepository(session).get_queue_item(path)
        assert row is not None
        if proposed == "1987-11-05":
            pending, _release_kept = service._full_auto_review_selection(path)
            assert pending is None
        with service.session_factory() as session:
            assert (
                IdentificationReviewRepository(session).get_approved_decision(
                    path, row.top_candidate_id
                )
                is None
            )
        bulk = service.approve_all()
        changed = expected != _FILE_DATE
        assert bulk["approved"] == int(changed), bulk
        assert bulk["date_change_count"] == int(changed)
        assert bulk["date_choice"] == "proposed"
        assert ("proposed date" in bulk["message"]) is changed
        with service.session_factory() as session:
            recorded = IdentificationReviewRepository(session).get_approved_decision(
                path, row.top_candidate_id
            )
        if changed:
            assert recorded is not None and recorded.proposed_date == expected
        else:
            assert recorded is None
    finally:
        service.close()
    assert row is not None and row.current_date == _FILE_DATE
    assert row.proposed_date == expected
    assert row.effective_change_state == ("metadata_changes" if changed else "no_changes")


@pytest.mark.parametrize(
    ("choice", "expected"),
    [("proposed", _OTHER_DAY), ("keep", _FILE_DATE), ("automatic", _FILE_DATE)],
)
def test_title_and_date_changes_follow_the_approval_choice(
    tmp_path: Path, choice: str, expected: str
) -> None:
    seeded, service = _seed(tmp_path, "title-and-date", release_date=_OTHER_DAY)
    try:
        if choice == "automatic":
            with service.session_factory.begin() as session:
                IdentificationReviewRepository(session).approve_candidates(
                    (ReviewDecisionTarget(seeded.source_path, seeded.candidate_id),),
                    origin="full_auto",
                )
        else:
            service.approve(seeded.source_path, seeded.candidate_id, lock_date=choice == "keep")
        with service.session_factory() as session:
            decision = IdentificationReviewRepository(session).get_approved_decision(
                seeded.source_path, seeded.candidate_id
            )
        assert decision is not None
        assert decision.proposed_title == "Synthetic Verified Title"
        assert decision.proposed_date == expected
    finally:
        service.close()


def test_month_only_file_date_and_conflicting_evidence_agree_across_queue_and_bulk_approval(
    tmp_path: Path,
) -> None:
    seeded, service = _seed(
        tmp_path, "month-evidence", release_date="1987-11-03", original_release_date="1987-11-03"
    )
    song = seeded.source_path
    try:
        with service.session_factory.begin() as session:
            inventory = session.scalar(
                select(InventoryRecordModel).where(InventoryRecordModel.path == str(song))
            )
            assert inventory is not None
            inventory.date = "1987-11"
            session.add(
                CandidateEvidenceModel(
                    candidate_id=seeded.candidate_id,
                    source="Synthetic release catalog",
                    kind="original_release_date",
                    supports=True,
                    weight=0.5,
                    summary="Original release dated 1987-12-05.",
                    retrieved_at=datetime(2026, 11, 20, tzinfo=UTC),
                )
            )
        with service.session_factory.begin() as session:
            repository = IdentificationReviewRepository(session)
            item = repository.get_queue_item(song)
            assert item is not None and item.date_choices == (
                "1987-11",
                "1987-11-03",
                "1987-12-05",
            )
            assert item.proposed_date == "1987-11-03"
            repository.approve_candidates((ReviewDecisionTarget(song, seeded.candidate_id),))
            recorded = repository.get_approved_decision(song, seeded.candidate_id)
            assert recorded is not None and recorded.proposed_date == item.proposed_date
    finally:
        service.close()


def test_a_legacy_bare_year_approval_shows_and_writes_the_fuller_file_date(tmp_path: Path) -> None:
    seeded, service = _seed(tmp_path, "legacy-approval-year")
    path = seeded.source_path
    try:
        with service.session_factory.begin() as session:
            review = IdentificationReviewRepository(session)
            candidate = review.list_current_candidates(path, limit=1)[0]
            review.approve_candidates(
                (ReviewDecisionTarget(path, candidate.id),),
                values_by_candidate={
                    candidate.id: ReviewDecisionValues(
                        title=candidate.title,
                        artist=candidate.artist,
                        album=candidate.album,
                        date="1987",
                        genre=None,
                        composer=None,
                        producer=None,
                        publisher=None,
                        keep_current_filename=True,
                    ),
                },
            )
            legacy = review.get_approved_decision(path, candidate.id)
            assert legacy is not None and legacy.proposed_date == "1987"
            table = ReviewDecisionModel.__table__
            old_fields = dict(
                session.execute(select(table).where(table.c.id == legacy.id)).mappings().one()
            )
            old_fields.pop("sequence")
            session.execute(
                table.insert().values(
                    **{**old_fields, "id": str(uuid4()), "review_choices_json": None}
                )
            )
            row = review.get_queue_item(path)
            assert row is not None and row.proposed_date == _FILE_DATE
        preview = service.preview_review_apply(path, candidate.id)
        assert preview["manifest"]["managed_values"]["date"] == _FILE_DATE
        # The immutable legacy authority still holds only the year. Reapproval records
        # the effective value before the confirmation can authorize it for a write.
        service.approve(path, candidate.id, lock_filename=True)
        preview = service.preview_review_apply(path, candidate.id)
        service.execute_review_apply(
            path,
            candidate.id,
            confirmation_id=preview["confirmation_id"],
            synchronize_plex=False,
        )
        assert inspect_media(path).metadata.date == _FILE_DATE
    finally:
        service.close()
