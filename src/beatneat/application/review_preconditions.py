"""The precondition a Review decision may carry (0.8.62, T0913: Review in a browser).

Two views can decide the same proposal: the desktop and a browser, or two browsers. A rendered
decision carries an opaque **precondition**: a digest of the record, its current research run,
the candidate, the exact values shown (now and proposed), the Review and candidate states and
the record's latest decision. The decision transaction recomputes it inside the writer
transaction, just before it records anything, and refuses with :class:`ReviewChanged` when it
differs: the first valid commit wins, the second records nothing and its view reads the
current proposal again. A caller that sends no precondition keeps the earlier behaviour.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from beatneat.db.models import InventoryRecordModel, ReviewDecisionModel
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import ReviewQueueItem

PRECONDITION_PREFIX: Final = "p1."
REVIEW_CHANGED_MESSAGE: Final = (
    "This proposal changed while you were reviewing it. Read the updated proposal before deciding."
)
_SHOWN: Final = (
    "inventory_record_id",
    "path",
    "top_candidate_id",
    "review_state",
    "candidate_status",
    "effective_change_state",
    "current_title",
    "current_artist",
    "current_album",
    "current_album_artist",
    "current_date",
    "current_genre",
    "current_composer",
    "current_producer",
    "current_publisher",
    "current_track_number",
    "current_track_total",
    "current_disc_number",
    "current_disc_total",
    "proposed_title",
    "proposed_artist",
    "proposed_album",
    "proposed_date",
    "proposed_genre",
    "proposed_composer",
    "proposed_producer",
    "proposed_publisher",
    "confidence_score",
    "damaged_source",
    "field_policy_hold",
)


class ReviewChanged(RuntimeError):
    """The proposal changed since it was shown; nothing was recorded."""

    code: Final = "review_changed"

    def __init__(self, message: str = REVIEW_CHANGED_MESSAGE) -> None:
        super().__init__(message)

    def document(self) -> dict[str, str]:
        return {"error": self.code, "message": str(self)}


def review_precondition(item: ReviewQueueItem, *, run_id: str | None, latest: int) -> str:
    """The opaque precondition of ``item`` as shown (see the module)."""

    values = [getattr(item, name, None) for name in _SHOWN]
    document = json.dumps(
        [values, run_id, int(latest)], ensure_ascii=False, separators=(",", ":"), default=str
    )
    return PRECONDITION_PREFIX + hashlib.sha256(document.encode("utf-8")).hexdigest()[:40]


def _record_facts(session: Session, record_id: int) -> tuple[str | None, int]:
    run_id = session.scalar(
        select(InventoryRecordModel.current_identification_run_id).where(
            InventoryRecordModel.id == record_id
        )
    )
    latest = session.scalar(
        select(func.max(ReviewDecisionModel.sequence)).where(
            ReviewDecisionModel.inventory_record_id == record_id
        )
    )
    return run_id, int(latest or 0)


def precondition_of(session: Session, item: ReviewQueueItem) -> str:
    """The precondition of ``item`` read now in ``session``."""

    run_id, latest = _record_facts(session, item.inventory_record_id)
    return review_precondition(item, run_id=run_id, latest=latest)


def preconditions_of(session: Session, items: Sequence[ReviewQueueItem]) -> dict[int, str]:
    """The preconditions of a page of rows, in two indexed reads (by inventory record id)."""

    ids = sorted({item.inventory_record_id for item in items})
    if not ids:
        return {}
    runs = {
        int(record): run
        for record, run in session.execute(
            select(
                InventoryRecordModel.id, InventoryRecordModel.current_identification_run_id
            ).where(InventoryRecordModel.id.in_(ids))
        ).all()
    }
    latest = {
        int(record): int(sequence or 0)
        for record, sequence in session.execute(
            select(ReviewDecisionModel.inventory_record_id, func.max(ReviewDecisionModel.sequence))
            .where(ReviewDecisionModel.inventory_record_id.in_(ids))
            .group_by(ReviewDecisionModel.inventory_record_id)
        ).all()
    }
    return {
        item.inventory_record_id: review_precondition(
            item,
            run_id=runs.get(item.inventory_record_id),
            latest=latest.get(item.inventory_record_id, 0),
        )
        for item in items
    }


def current_precondition(session: Session, path: Path) -> str | None:
    """The precondition of the track's current Review row, or None when it has none."""

    item = IdentificationReviewRepository(session).get_queue_item(path)
    return None if item is None else precondition_of(session, item)


def valid_precondition(value: object) -> str | None:
    """``value`` when it is a well-formed precondition (None: none sent)."""

    if value is None:
        return None
    if (
        not isinstance(value, str)
        or not value.startswith(PRECONDITION_PREFIX)
        or len(value) != len(PRECONDITION_PREFIX) + 40
        or any(char not in "0123456789abcdef" for char in value[len(PRECONDITION_PREFIX) :])
    ):
        raise ValueError("precondition must be the value Review returned for the proposal.")
    return value


def check_review_precondition(session: Session, path: Path, expected: str | None) -> None:
    """Refuse with :class:`ReviewChanged` unless the track's row still has ``expected``.

    Call it inside the decision's writer transaction, before anything is recorded.
    """

    wanted = valid_precondition(expected)
    if wanted is None:
        return
    current = current_precondition(session, path)
    if current is None or not hmac.compare_digest(current, wanted):
        raise ReviewChanged()


__all__ = [
    "PRECONDITION_PREFIX",
    "REVIEW_CHANGED_MESSAGE",
    "ReviewChanged",
    "check_review_precondition",
    "current_precondition",
    "precondition_of",
    "preconditions_of",
    "review_precondition",
    "valid_precondition",
]
