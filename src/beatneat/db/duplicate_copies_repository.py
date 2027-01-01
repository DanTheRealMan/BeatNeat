"""The authority of one duplicate-copies metadata carry write (0.7.61).

Before ``library.duplicates.remove.execute`` removes the other copies of a proven duplicate group,
a kept copy whose tags were never reviewed is written the reviewed values of the copy being removed
(the managed values its last write journaled, or the tags a reviewer verified as is), through the
unchanged metadata transaction. Like the credits and comment-frame repairs it records, per file,
one approved Review decision with exactly the values the manifest writes, of provider
``duplicate-copies`` and a candidate id ``duplicate-copies:<uuid>``. The decision is immutable
Review history and authorizes exactly one file Apply (``trg_file_apply_single_live_decision``). It
names no research candidate: the kept copy's candidates, Review state and latest Review decision
(``get_latest_decision`` skips the transaction-only providers) are unchanged.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from beatneat.audio.id3_writer import ManagedID3Values
from beatneat.db.models import InventoryRecordModel, ReviewDecisionModel
from beatneat.db.repositories import normalize_path
from beatneat.domain.identification import DUPLICATE_COPIES_PROVIDER
from beatneat.domain.not_in_library import not_in_library

DUPLICATE_COPIES_CANDIDATE_PREFIX: Final = "duplicate-copies:"


@dataclass(frozen=True, slots=True)
class DuplicateCarryDecision:
    decision_id: str
    candidate_id: str
    inventory_record_id: int


def record_duplicate_carry_decision(
    session: Session,
    *,
    path: Path,
    values: ManagedID3Values,
    batch_id: str,
    decision_id: str | None = None,
    candidate_id: str | None = None,
    recording_id: str | None = None,
) -> DuplicateCarryDecision:
    """Record the approved ``duplicate-copies`` decision that authorizes one carry write."""

    inventory = session.scalar(
        select(InventoryRecordModel).where(
            InventoryRecordModel.normalized_path == normalize_path(path)
        )
    )
    if inventory is None:
        raise ValueError(not_in_library(path))
    if not values.title or not values.artist:
        raise ValueError("A metadata carry needs a title and an artist.")
    candidate = candidate_id or f"{DUPLICATE_COPIES_CANDIDATE_PREFIX}{uuid.uuid4()}"
    if not candidate.startswith(DUPLICATE_COPIES_CANDIDATE_PREFIX) or len(candidate) > 200:
        raise ValueError(
            "A duplicate-copies decision's candidate id starts with 'duplicate-copies:'."
        )
    decision = ReviewDecisionModel(
        id=str(uuid.UUID(decision_id)) if decision_id else str(uuid.uuid4()),
        batch_id=str(uuid.UUID(batch_id)),
        inventory_record_id=inventory.id,
        candidate_id=candidate,
        path=inventory.path,
        decision="approved",
        reason=None,
        provider=DUPLICATE_COPIES_PROVIDER,
        provider_recording_id=recording_id,
        provider_release_id=None,
        proposed_title=values.title,
        proposed_artist=values.artist,
        proposed_album=values.album,
        proposed_date=values.date,
        proposed_genre=values.genre,
        proposed_composer=values.composer,
        proposed_producer=values.producer,
        proposed_publisher=values.publisher,
        keep_current_filename=True,
        confidence_score=1.0,
        decided_at=datetime.now(UTC),
        origin="manual",
    )
    session.add(decision)
    session.flush()
    return DuplicateCarryDecision(
        decision_id=decision.id, candidate_id=candidate, inventory_record_id=inventory.id
    )


def duplicate_carry_decision_ids(session: Session, decision_ids: list[str]) -> set[str]:
    """Which of ``decision_ids`` are ``duplicate-copies`` decisions."""

    if not decision_ids:
        return set()
    return {
        str(value)
        for value in session.scalars(
            select(ReviewDecisionModel.id).where(
                ReviewDecisionModel.id.in_(decision_ids),
                ReviewDecisionModel.provider == DUPLICATE_COPIES_PROVIDER,
            )
        )
    }


__all__ = [
    "DUPLICATE_COPIES_CANDIDATE_PREFIX",
    "DuplicateCarryDecision",
    "duplicate_carry_decision_ids",
    "record_duplicate_carry_decision",
]
