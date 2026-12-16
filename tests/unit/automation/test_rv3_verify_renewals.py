"""Second verification (0.8.65, Review comparisons): approving an approved row again, and a
row's album artist against Apply. The synthetic UAT seed only."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import select
from tests.unit.automation.test_rv1_probe_server_dates import _FILE_DATE, _seed

from beatneat.application.review_rows import review_field_pairs
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.review_repository import IdentificationReviewRepository

_OTHER_DAY = "1987-12-05"


def _approved(service: AutomationService, path: Path, candidate_id: str):  # type: ignore[no-untyped-def]
    with service.session_factory() as session:
        decision = IdentificationReviewRepository(session).get_approved_decision(path, candidate_id)
    assert decision is not None
    return decision


def test_ticking_keep_on_the_date_after_picking_another_day_records_the_files_date(
    tmp_path: Path,
) -> None:
    """The owner picked the other day and approved. Then the owner ticks Keep on the Date row
    of the approved row and approves again: the row shows the file's date as what stays, and
    the approval must record it."""

    seeded, service = _seed(tmp_path, "rv3-keep-after-pick", release_date=_OTHER_DAY)
    path = seeded.source_path
    try:
        with service.session_factory() as session:
            row = IdentificationReviewRepository(session).get_queue_item(path)
        assert row is not None
        service.approve(path, row.top_candidate_id, date_choice=_OTHER_DAY)
        assert _approved(service, path, row.top_candidate_id).proposed_date == _OTHER_DAY
        service.approve(path, row.top_candidate_id, lock_date=True)
        again = _approved(service, path, row.top_candidate_id)
    finally:
        service.close()
    assert again.proposed_date == _FILE_DATE


def test_unticking_keep_and_approving_again_records_the_proposed_title(tmp_path: Path) -> None:
    """The owner approved with Keep on the Title row, then changes their mind: unticks Keep on
    the approved row and approves again. The row shows the proposed title; the approval must
    record it, not silently keep the old choice."""

    seeded, service = _seed(tmp_path, "rv3-untick-keep")
    path = seeded.source_path
    try:
        with service.session_factory() as session:
            row = IdentificationReviewRepository(session).get_queue_item(path)
            inventory = session.scalar(
                select(InventoryRecordModel).where(InventoryRecordModel.path == str(path))
            )
        assert row is not None and inventory is not None
        assert row.proposed_title != inventory.title
        service.approve(path, row.top_candidate_id, lock_title=True)
        assert _approved(service, path, row.top_candidate_id).proposed_title == inventory.title
        service.approve(path, row.top_candidate_id)
        again = _approved(service, path, row.top_candidate_id)
    finally:
        service.close()
    assert again.proposed_title == row.proposed_title


def test_the_row_shows_the_album_artist_apply_writes_for_a_various_artists_original(
    tmp_path: Path,
) -> None:
    """Nothing is kept. Research took the original, a compilation credited to Various Artists,
    and the proposal carries no album artist of its own: Apply writes Various Artists. The
    Album artist row must show what Apply writes."""

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-rv3-va-original")
    service = AutomationService.open(seeded.app_paths)
    path = seeded.source_path
    try:
        with service.session_factory.begin() as session:
            candidate = session.get(IdentificationCandidateModel, seeded.candidate_id)
            assert candidate is not None
            candidate.album_artist = None
            # No artist-album catalog evidence that would credit the act instead.
            candidate.provider_release_id = None
            candidate.query_summary = (candidate.query_summary or "").rstrip(
                "."
            ) + '; took the original with album artist "Various Artists".'
        service.approve(path, seeded.candidate_id, lock_filename=True)
        approved = service._review_queue_item(path)
        assert approved is not None
        shown = {name: (before, after) for name, before, after in review_field_pairs(approved)}
        preview = service.preview_review_apply(path, seeded.candidate_id)
    finally:
        service.close()
    before, after = shown["album_artist"]
    written = preview["manifest"]["managed_values"]["album_artist"]
    # The row: (now, proposed). Apply: what it writes.
    assert written == after, (before, after, written)
