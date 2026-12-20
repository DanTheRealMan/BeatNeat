"""0.8.65: the cover an approval in Review saves, as its reviewer decision records it.

The decision names the picture, the approved proposal (``approved_with``) and what the reviewer
saw (``picture``). It waits for the Apply of that proposal, is settled by the write that embeds
it and is revoked when the approval is undone. The desktop's side is in
``tests/ui/test_v0865_review_saved_covers.py``. Invented names only.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

from beatneat.application.review_rows import review_state_word_pair
from beatneat.application.saved_covers import (
    cover_document,
    covers_waiting_after_apply,
    picture_document,
    save_approved_cover,
    saved_cover_for,
    settle_embedded,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.review_repository import IdentificationReviewRepository, ReviewDecisionTarget
from beatneat.db.reviewer_decision_repository import (
    APPROVED_WITH_KEY,
    EMBEDDED_BY_KEY,
    ReviewerDecisionRepository,
)
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.providers.coverartarchive import CoverArtImage
from beatneat.ui.design_system import review_state_parts

_IMAGE = CoverArtImage(
    image_id=41,
    image_url="https://coverartarchive.org/release/invented/front",
    thumbnail_urls=(),
    types=("Front",),
    front=True,
    back=False,
    approved=True,
    comment=None,
)
_PICTURE = ArtworkImageBytes(
    url=_IMAGE.image_url,
    content_type="image/png",
    data=b"invented picture bytes",
    width=600,
    height=600,
    final_url=_IMAGE.image_url,
)


@pytest.fixture
def seeded(tmp_path: Path) -> Any:
    return seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0865-saved-covers")


@pytest.fixture
def service(seeded: Any) -> Iterator[AutomationService]:
    opened = AutomationService.open(seeded.app_paths)
    try:
        yield opened
    finally:
        opened.close()


def _approve_with_cover(service: AutomationService, seeded: Any) -> str:
    """Approve the seeded proposal with the invented cover, in one transaction."""

    with service.session_factory.begin() as session:
        IdentificationReviewRepository(session).approve_candidates(
            (ReviewDecisionTarget(seeded.source_path, seeded.candidate_id),)
        )
        return save_approved_cover(
            session,
            path=seeded.source_path,
            candidate_id=seeded.candidate_id,
            image=_IMAGE,
            payload=_PICTURE,
        )


def _decision(service: AutomationService, decision_id: str) -> Any:
    with service.session_factory() as session:
        return ReviewerDecisionRepository(session).get(decision_id)


def test_an_approval_saves_its_cover_as_a_decision_bound_to_the_proposal(
    service: AutomationService, seeded: Any
) -> None:
    decision_id = _approve_with_cover(service, seeded)

    decision = _decision(service, decision_id)
    assert decision.kind == "cover" and decision.status == "active"
    assert decision.document[APPROVED_WITH_KEY] == {"candidate_id": seeded.candidate_id}
    assert decision.document["cover"] == cover_document(_IMAGE, _PICTURE)
    assert decision.document["picture"] == picture_document(_IMAGE, _PICTURE)
    assert decision.document["picture"]["bytes"] == len(_PICTURE.data)
    # Automation reports the same facts (review.decisions).
    view = decision.document_view()
    assert view[APPROVED_WITH_KEY] == {"candidate_id": seeded.candidate_id}
    assert view["picture"]["width"] == 600
    with service.session_factory() as session:
        saved = saved_cover_for(session, seeded.source_path, candidate_id=seeded.candidate_id)
        assert saved is not None and saved.decision_id == decision_id
        assert saved.byte_count == len(_PICTURE.data)
        assert saved.provenance().context_id == seeded.candidate_id
        assert saved.image().image_url == _IMAGE.image_url
        # Another proposal's approval did not choose it.
        assert saved_cover_for(session, seeded.source_path, candidate_id="another") is None


def test_the_review_queue_marks_the_row_and_its_state_names_the_cover(
    service: AutomationService, seeded: Any
) -> None:
    with service.session_factory() as session:
        before = IdentificationReviewRepository(session).get_queue_item(seeded.source_path)
    assert before is not None and not before.saved_cover

    _approve_with_cover(service, seeded)

    with service.session_factory() as session:
        row = IdentificationReviewRepository(session).get_queue_item(seeded.source_path)
    assert row is not None and row.saved_cover
    assert review_state_word_pair(row, has_metadata_changes=True, artwork_updated=False) == (
        "Approved · Cover",
        "Approved · Cover",
    )
    # No tag changes: it read "No Changes" (shown as Up to date) before 0.8.65.
    assert review_state_word_pair(row, has_metadata_changes=False, artwork_updated=False) == (
        "Approved · Cover only",
        "Approved · Cover",
    )
    plain = replace(row, saved_cover=False)
    assert review_state_word_pair(plain, has_metadata_changes=False, artwork_updated=False) == (
        "No Changes",
        "Approved",
    )
    state, own_words, detail = review_state_parts("Approved · Cover only")
    assert (state.word, own_words, detail) == ("Approved", None, "Cover only")


def test_undoing_the_approval_revokes_the_saved_cover(
    service: AutomationService, seeded: Any
) -> None:
    decision_id = _approve_with_cover(service, seeded)

    with service.session_factory.begin() as session:
        assert IdentificationReviewRepository(session).withdraw_approval(seeded.source_path)

    assert _decision(service, decision_id).status == "revoked"
    with service.session_factory() as session:
        assert saved_cover_for(session, seeded.source_path) is None
        row = IdentificationReviewRepository(session).get_queue_item(seeded.source_path)
    assert row is not None and not row.saved_cover


def test_keeping_the_track_unresolved_after_its_approval_revokes_the_saved_cover(
    service: AutomationService, seeded: Any
) -> None:
    decision_id = _approve_with_cover(service, seeded)
    with service.session_factory.begin() as session:
        # The row waits for a decision again, as it does once the approval no longer stands.
        inventory = session.scalar(select(InventoryRecordModel))
        candidate = session.get(IdentificationCandidateModel, seeded.candidate_id)
        assert inventory is not None and candidate is not None
        inventory.review_state = "required"
        candidate.status = "proposed"

    with service.session_factory.begin() as session:
        IdentificationReviewRepository(session).keep_unresolved_candidates(
            (ReviewDecisionTarget(seeded.source_path, seeded.candidate_id),),
            reason="The reviewer kept the track as it is after all.",
        )

    assert _decision(service, decision_id).status == "revoked"


def test_a_saved_cover_waits_only_once_its_tags_are_applied_and_a_write_settles_it(
    service: AutomationService, seeded: Any
) -> None:
    decision_id = _approve_with_cover(service, seeded)
    with service.session_factory() as session:
        # Approved, not applied: a Bulk Apply owes it nothing yet.
        assert covers_waiting_after_apply(session, (seeded.source_path,)) == []

    # 0.8.65 verification: a committed Apply of the tags (journaled; embedding off, so the
    # cover is left owed). Owed means the file is that Apply's result.
    service.update_settings({"backup_directory": str(seeded.backup_directory)})
    service.update_settings({"embed_artwork": False})
    preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
    applied = service.execute_review_apply(
        seeded.source_path,
        seeded.candidate_id,
        confirmation_id=str(preview["confirmation_id"]),
        source_removal_confirmation_id=preview["source_removal_confirmation_id"],
    )
    service.update_settings({"embed_artwork": True})
    target = Path(applied["target_path"])
    with service.session_factory() as session:
        candidate = session.get(IdentificationCandidateModel, seeded.candidate_id)
        assert candidate is not None and candidate.status == "applied"
        (waiting,) = covers_waiting_after_apply(session, (seeded.source_path, target))
    assert waiting.decision_id == decision_id and waiting.candidate_id == seeded.candidate_id
    assert waiting.apply_operation_id == applied["operation_id"] and not waiting.sealed

    with service.session_factory.begin() as session:
        # A write of another picture settles nothing.
        assert not settle_embedded(session, path=target, sha256="0" * 64, operation_id="op-0")
        assert settle_embedded(
            session, path=target, sha256=waiting.sha256, operation_id="operation-1"
        )

    assert _decision(service, decision_id).status == "superseded"
    with service.session_factory() as session:
        assert covers_waiting_after_apply(session, (target,)) == []
        inventory = session.scalar(select(InventoryRecordModel))
        assert inventory is not None
        cover = ReviewerDecisionRepository(session).track(inventory.id).cover
    # It stays the track's reviewed cover, naming the write that embedded it.
    assert cover is not None and APPROVED_WITH_KEY not in cover.document
    assert cover.document[EMBEDDED_BY_KEY] == {
        "operation_id": "operation-1",
        "candidate_id": seeded.candidate_id,
    }
    assert cover.document["cover"] == cover_document(_IMAGE, _PICTURE)


def test_a_new_cover_approval_replaces_the_earlier_saved_cover(
    service: AutomationService, seeded: Any
) -> None:
    first = _approve_with_cover(service, seeded)
    other = replace(_PICTURE, data=b"another invented picture")
    with service.session_factory.begin() as session:
        second = save_approved_cover(
            session,
            path=seeded.source_path,
            candidate_id=seeded.candidate_id,
            image=_IMAGE,
            payload=other,
        )

    assert _decision(service, first).status == "superseded"
    with service.session_factory() as session:
        saved = saved_cover_for(session, seeded.source_path)
    assert saved is not None and saved.decision_id == second
    assert saved.byte_count == len(other.data)
