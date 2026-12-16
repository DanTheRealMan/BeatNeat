"""0.8.65: Review's Approve as is, as the database records it.

The track leaves Review as identified and up to date (never as rejected and unresolved), History
holds an approval equal to the file's tags, research leaves the track alone, and a change of a
confirmed tag sends it back to Review. The desktop's side is in
``tests/ui/test_v0865_review_approve_as_is.py``. Invented names only.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from tests.unit.automation.test_v0770_reviewer_decisions import _research_again

from beatneat.application.approve_as_is import approve_as_is
from beatneat.application.saved_covers import save_approved_cover, saved_cover_for
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.db.reviewer_decision_repository import (
    CONFIRMED_KEY,
    KEPT_AS_REVIEWED_REASON,
    ReviewerDecisionRepository,
)
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.providers.coverartarchive import CoverArtImage


@pytest.fixture
def seeded(tmp_path: Path) -> Any:
    return seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0865-approve-as-is")


@pytest.fixture
def service(seeded: Any) -> Iterator[AutomationService]:
    opened = AutomationService.open(seeded.app_paths)
    try:
        yield opened
    finally:
        opened.close()


def _approve_as_is(service: AutomationService, seeded: Any) -> str:
    with service.session_factory.begin() as session:
        return approve_as_is(session, path=seeded.source_path, candidate_id=seeded.candidate_id)


def _inventory(service: AutomationService) -> dict[str, Any]:
    with service.session_factory() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        assert inventory is not None
        return {
            name: getattr(inventory, name)
            for name in (
                "id",
                "review_state",
                "identification_state",
                "unresolved_reason",
                "confidence_score",
                "title",
                "artist",
                "album",
                "date",
                "genre",
            )
        }


def test_the_row_closes_as_confirmed_never_as_rejected_or_unresolved(
    service: AutomationService, seeded: Any
) -> None:
    before = _inventory(service)
    file_bytes = seeded.source_path.read_bytes()

    decision_id = _approve_as_is(service, seeded)

    after = _inventory(service)
    assert after["review_state"] == "not_ready"
    assert after["identification_state"] == "identified"
    assert after["confidence_score"] is not None  # the identification is kept
    assert str(after["unresolved_reason"]).startswith(KEPT_AS_REVIEWED_REASON)
    assert seeded.source_path.read_bytes() == file_bytes  # nothing is written
    with service.session_factory() as session:
        reviews = IdentificationReviewRepository(session)
        assert reviews.get_queue_item(seeded.source_path) is None  # it left Review
        decision = ReviewerDecisionRepository(session).get(decision_id)
        assert decision is not None
        candidate = session.get(IdentificationCandidateModel, seeded.candidate_id)
        assert candidate is not None and candidate.status == "selected"
        approval = reviews.get_latest_decision(seeded.source_path)
    assert decision.kind == "keep" and decision.status == "active"
    assert decision.document[CONFIRMED_KEY] is True
    assert decision.document["kept"]["title"] == before["title"]
    assert [event.event for event in decision.events] == ["closed"]
    # History: an approval whose values are the file's tags, with the file name kept.
    assert approval is not None and approval.decision == "approved"
    assert approval.candidate_id == seeded.candidate_id
    assert (approval.proposed_title, approval.proposed_artist, approval.proposed_album) == (
        before["title"],
        before["artist"],
        before["album"],
    )
    assert approval.keep_current_filename


def test_research_leaves_the_track_alone_and_a_new_run_stays_closed(
    service: AutomationService, seeded: Any
) -> None:
    decision_id = _approve_as_is(service, seeded)
    with service.session_factory() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        assert inventory is not None
        # What library processing asks before it researches a closed row again.
        assert ReviewerDecisionRepository(session).closes_research(inventory)

    _research_again(service, seeded)

    after = _inventory(service)
    assert after["review_state"] == "not_ready"
    assert after["identification_state"] == "identified"
    with service.session_factory() as session:
        assert IdentificationReviewRepository(session).get_queue_item(seeded.source_path) is None
        decision = ReviewerDecisionRepository(session).get(decision_id)
    assert decision is not None and decision.status == "active"
    assert [event.event for event in decision.events] == ["closed", "closed"]


@pytest.mark.parametrize("field", ["title", "artist", "album", "genre", "date"])
def test_a_tag_changed_outside_reopens_the_track(
    service: AutomationService, seeded: Any, field: str
) -> None:
    decision_id = _approve_as_is(service, seeded)
    with service.session_factory.begin() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        assert inventory is not None
        # Another program edited the tag; the next scan read it.
        setattr(inventory, field, "1961-03-04" if field == "date" else "Edited Elsewhere")

    with service.session_factory() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        assert inventory is not None
        repository = ReviewerDecisionRepository(session)
        decision = repository.get(decision_id)
        assert decision is not None
        fit = repository.evaluate(decision, inventory)
        assert (fit.state, fit.reason) == ("stale", "tags_changed")
        assert not repository.closes_research(inventory)  # research may run again

    _research_again(service, seeded)

    assert _inventory(service)["review_state"] == "required"
    with service.session_factory() as session:
        assert IdentificationReviewRepository(session).get_queue_item(seeded.source_path)
        decision = ReviewerDecisionRepository(session).get(decision_id)
    assert decision is not None and decision.status == "stale"


def test_a_different_spelling_of_the_same_tag_is_no_change(
    service: AutomationService, seeded: Any
) -> None:
    decision_id = _approve_as_is(service, seeded)
    title = str(_inventory(service)["title"])
    with service.session_factory.begin() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        assert inventory is not None
        inventory.title = f"  {title.upper()} "

    with service.session_factory() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        assert inventory is not None
        repository = ReviewerDecisionRepository(session)
        decision = repository.get(decision_id)
        assert decision is not None
        assert repository.evaluate(decision, inventory).state == "fits"


def test_a_file_changed_since_its_scan_is_refused_with_the_reason(
    service: AutomationService, seeded: Any
) -> None:
    with service.session_factory.begin() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        assert inventory is not None
        inventory.size_bytes = int(inventory.size_bytes) + 1

    with (
        pytest.raises(ValueError, match="changed since it was last scanned"),
        service.session_factory.begin() as session,
    ):
        approve_as_is(session, path=seeded.source_path, candidate_id=seeded.candidate_id)

    assert _inventory(service)["review_state"] == "required"  # nothing was recorded


def test_approving_as_is_withdraws_a_cover_an_earlier_approval_saved(
    service: AutomationService, seeded: Any
) -> None:
    image = CoverArtImage(
        image_id=5,
        image_url="https://coverartarchive.org/release/invented/front",
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
    )
    picture = ArtworkImageBytes(
        url=image.image_url,
        content_type="image/png",
        data=b"invented picture bytes",
        width=500,
        height=500,
        final_url=image.image_url,
    )
    with service.session_factory.begin() as session:
        save_approved_cover(
            session,
            path=seeded.source_path,
            candidate_id=seeded.candidate_id,
            image=image,
            payload=picture,
        )

    _approve_as_is(service, seeded)

    with service.session_factory() as session:
        assert saved_cover_for(session, seeded.source_path) is None


def test_a_row_closed_as_is_is_not_reopened_by_a_spelling_only_difference(
    service: AutomationService, seeded: Any
) -> None:
    """0.8.65 review: a song settled by Approve as is stays settled when Review's comparison
    becomes exact. A proposal that differs from the file only in its spelling (here capitals)
    reopens nothing: the approved proposal is no longer open, and research leaves the track
    alone."""

    _approve_as_is(service, seeded)
    with service.session_factory.begin() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        candidate = session.get(IdentificationCandidateModel, seeded.candidate_id)
        assert inventory is not None and candidate is not None
        assert candidate.status == "selected"  # the approval's, as History names it
        candidate.title = str(inventory.title).upper()

    with service.session_factory.begin() as session:
        repository = IdentificationReviewRepository(session)
        assert not repository.reconcile_current_candidate_review_state(seeded.source_path)
    _research_again(service, seeded)

    assert _inventory(service)["review_state"] == "not_ready"
    with service.session_factory() as session:
        assert IdentificationReviewRepository(session).get_queue_item(seeded.source_path) is None
