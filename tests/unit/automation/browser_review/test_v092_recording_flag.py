"""The browser's queue and details come from the same marked proposal."""

import pytest

from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.pipeline import PROPOSAL_CHECK_PENDING

from .conftest import Review


@pytest.mark.allow_loopback
def test_queue_and_detail_show_the_check_without_revealing_the_record_path(review: Review) -> None:
    with review.service.session_factory.begin() as session:
        record = InventoryRepository(session).get_by_path(review.seeded.source_path)
        assert record is not None
        row = session.get(InventoryRecordModel, record.id)
        assert row is not None
        row.unresolved_reason = PROPOSAL_CHECK_PENDING
    cookie, proof = review.sign_in()
    entry = review.get("/review/api/queue?state=decide", cookie, proof).json()["rows"][0]
    detail = review.get(f"/review/api/rows/{entry['ref']}", cookie, proof).json()
    for result in (entry, detail):
        assert result["recording_check_pending"] is True
        assert "path" not in result and "_path" not in result
        assert "unresolved_reason" not in result


@pytest.mark.allow_loopback
def test_kept_track_has_no_pending_check_for_a_similar_listener_note(review: Review) -> None:
    seed = review.seeded
    review.service.reject(seed.source_path, seed.candidate_id, reason="Check the recording.")
    cookie, proof = review.sign_in()
    kept = review.get("/review/api/queue?state=kept", cookie, proof).json()["rows"]
    assert kept[0]["recording_check_pending"] is False
