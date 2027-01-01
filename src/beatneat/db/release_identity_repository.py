"""The authority of one MusicBrainz release-identity repair write (0.7.50).

A repair (``library.release_ids.repair.execute``) writes only a file's MusicBrainz identifiers
through the unchanged metadata transaction. Like an artist-name unification (0.7.46) it records,
per file, one approved Review decision with exactly the values the manifest writes (every other
managed value is the file's own), of provider ``release-ids`` and a candidate id
``release-ids:<uuid>``. The decision is immutable Review history and authorizes exactly one file
Apply (``trg_file_apply_single_live_decision``). It names no research candidate: the file's
candidates, Review state and latest Review decision (``get_latest_decision`` skips the
transaction-only providers) are unchanged, and the human-decision protections ignore it.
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
from beatneat.domain.identification import RELEASE_IDS_PROVIDER
from beatneat.domain.not_in_library import not_in_library

RELEASE_IDS_CANDIDATE_PREFIX: Final = "release-ids:"


@dataclass(frozen=True, slots=True)
class ReleaseIdsDecision:
    decision_id: str
    candidate_id: str
    inventory_record_id: int


def record_release_ids_decision(
    session: Session,
    *,
    path: Path,
    values: ManagedID3Values,
    batch_id: str,
    decision_id: str | None = None,
    candidate_id: str | None = None,
) -> ReleaseIdsDecision:
    """Record the approved ``release-ids`` decision that authorizes one repair write."""

    inventory = session.scalar(
        select(InventoryRecordModel).where(
            InventoryRecordModel.normalized_path == normalize_path(path)
        )
    )
    if inventory is None:
        raise ValueError(not_in_library(path))
    if not values.title or not values.artist:
        raise ValueError("A release-identity repair needs the file's title and artist.")
    candidate = candidate_id or f"{RELEASE_IDS_CANDIDATE_PREFIX}{uuid.uuid4()}"
    if not candidate.startswith(RELEASE_IDS_CANDIDATE_PREFIX) or len(candidate) > 200:
        raise ValueError("A release-identity decision's candidate id starts with 'release-ids:'.")
    decision = ReviewDecisionModel(
        id=str(uuid.UUID(decision_id)) if decision_id else str(uuid.uuid4()),
        batch_id=str(uuid.UUID(batch_id)),
        inventory_record_id=inventory.id,
        candidate_id=candidate,
        path=inventory.path,
        decision="approved",
        reason=None,
        provider=RELEASE_IDS_PROVIDER,
        provider_recording_id=None,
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
    return ReleaseIdsDecision(
        decision_id=decision.id, candidate_id=candidate, inventory_record_id=inventory.id
    )


def is_release_ids_candidate(candidate_id: str | None) -> bool:
    return bool(candidate_id) and str(candidate_id).startswith(RELEASE_IDS_CANDIDATE_PREFIX)


def release_ids_decision_ids(session: Session, decision_ids: list[str]) -> set[str]:
    """Which of ``decision_ids`` are ``release-ids`` decisions."""

    if not decision_ids:
        return set()
    return {
        str(value)
        for value in session.scalars(
            select(ReviewDecisionModel.id).where(
                ReviewDecisionModel.id.in_(decision_ids),
                ReviewDecisionModel.provider == RELEASE_IDS_PROVIDER,
            )
        )
    }


__all__ = [
    "RELEASE_IDS_CANDIDATE_PREFIX",
    "ReleaseIdsDecision",
    "is_release_ids_candidate",
    "record_release_ids_decision",
    "release_ids_decision_ids",
]
