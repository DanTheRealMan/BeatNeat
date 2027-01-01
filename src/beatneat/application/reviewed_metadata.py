"""When a fresh Full Auto proposal can follow a person's completed Review write."""

from typing import Literal

from sqlalchemy.orm import Session

from beatneat.application.review_rows import review_field_pairs
from beatneat.config import UserSettings
from beatneat.db.models import IdentificationCandidateModel
from beatneat.db.review_repository import ReviewDecisionRecord, decision_clears
from beatneat.db.reviewer_decision_repository import ReviewerDecisionRepository
from beatneat.db.undone_applies import decision_apply_undone
from beatneat.domain.identification import MANUAL_VALUES_PROVIDER, ReviewQueueItem


def reviewed_metadata_route(
    session: Session, settings: UserSettings, decision: ReviewDecisionRecord, item: ReviewQueueItem
) -> Literal["protect", "suggest", "automatic", "undone"]:
    """Only an ordinary, unlocked, written acceptance can yield to a new proposal.

    A missing choices record predates reliable Keep current information. A selected subset of
    genres is also a personal choice. Never infer permission from an old candidate or an Undo.
    """

    if decision.decision != "approved":
        return "protect"
    undone = decision_apply_undone(session, decision.id)
    if undone:
        return "undone"
    mode = settings.full_auto_reviewed_metadata
    if (
        mode == "protect"
        or undone is None
        or decision.candidate_id == item.top_candidate_id
        or decision.provider == MANUAL_VALUES_PROVIDER
        or item.own_edits
        or decision.keep_current_filename
        or decision.keep_current_text_fields != frozenset()
        or decision.kept_release_values
        or decision.date_choice is not None
        or decision_clears(session, decision.id)
    ):
        return "protect"
    if ReviewerDecisionRepository(session).track(decision.inventory_record_id).intent is not None:
        return "protect"
    prior = session.get(IdentificationCandidateModel, decision.candidate_id)
    if (
        prior is None
        or prior.inventory_record_id != decision.inventory_record_id
        or prior.genre != decision.proposed_genre
    ):
        return "protect"
    return mode


def suggestions(item: ReviewQueueItem) -> dict[str, dict[str, str | None]]:
    """Only concrete new values from the pending proposal, never a write plan."""

    return {
        field: {"current": current, "proposed": proposed}
        for field, current, proposed in review_field_pairs(item)
        if proposed != current
    }
