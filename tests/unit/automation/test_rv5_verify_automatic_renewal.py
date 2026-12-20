"""Fourth verification (0.8.65, Review comparisons): an owner's Keep and an automatic renewal
of the same approval. The synthetic UAT seed only."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import select
from tests.unit.automation.test_rv1_probe_server_dates import _seed

from beatneat.db.models import InventoryRecordModel
from beatneat.db.review_repository import IdentificationReviewRepository


def test_an_owners_keep_survives_automatic_renewals_of_the_approval(tmp_path: Path) -> None:
    """The owner approves with Keep on the Title row. An automatic route then renews that
    approval, twice (two unattended passes). The owner's Keep is the owner's: the title stays
    the file's, and the marks stay on the approval, however often it is renewed."""

    seeded, service = _seed(tmp_path, "rv5-automatic-renewal")
    path = seeded.source_path
    try:
        with service.session_factory() as session:
            review = IdentificationReviewRepository(session)
            row = review.get_queue_item(path)
            inventory = session.scalar(
                select(InventoryRecordModel).where(InventoryRecordModel.path == str(path))
            )
        assert row is not None and inventory is not None
        assert row.proposed_title != inventory.title
        service.approve(path, row.top_candidate_id, lock_title=True)
        recorded = []
        for _ in range(2):
            service.approve(path, row.top_candidate_id, decision_origin="full_auto")
            with service.session_factory() as session:
                decision = IdentificationReviewRepository(session).get_approved_decision(
                    path, row.top_candidate_id
                )
            assert decision is not None
            assert decision.origin == "manual"
            recorded.append((decision.proposed_title, decision.keep_current_text_fields))
    finally:
        service.close()
    assert [title for title, _marks in recorded] == [inventory.title, inventory.title], recorded
    assert all(marks and "title" in marks for _title, marks in recorded), recorded


def test_automatic_renewal_keeps_the_owners_exact_date_choice(tmp_path: Path) -> None:
    chosen = "1987-12-05"
    seeded, service = _seed(
        tmp_path, "rv5-picked-date", release_date=chosen, original_release_date=chosen
    )
    try:
        path, candidate = seeded.source_path, seeded.candidate_id
        service.approve(path, candidate, date_choice=chosen)
        service.approve(path, candidate, decision_origin="full_auto", written_date="1987")
        with service.session_factory() as session:
            decision = IdentificationReviewRepository(session).get_approved_decision(
                path, candidate
            )
        assert decision is not None
        assert decision.origin == "manual"
        assert decision.proposed_date == decision.date_choice == chosen
    finally:
        service.close()
