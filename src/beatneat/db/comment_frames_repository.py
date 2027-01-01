"""The authority of one copied-comment-frame repair write (0.7.57).

A repair (``library.comment_frames.repair.execute``) removes from a file only the ID3v2 frame
``COMM:ID3v1 Comment:eng`` an earlier write of the tool copied from the ID3v1 trailer (and, when
an earlier save emptied the trailer's comment, writes that comment back into the trailer), through
the unchanged metadata transaction. Like the credits repair (0.7.54) it records, per file, one
approved Review decision with exactly the values the manifest writes (every other managed value is
the file's own), of provider ``comment-frames`` and a candidate id ``comment-frames:<uuid>``. The
decision is immutable Review history and authorizes exactly one file Apply
(``trg_file_apply_single_live_decision``). It names no research candidate: the file's candidates,
Review state and latest Review decision (``get_latest_decision`` skips the transaction-only
providers) are unchanged.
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
from beatneat.domain.identification import COMMENT_FRAMES_PROVIDER
from beatneat.domain.not_in_library import not_in_library

COMMENT_FRAMES_CANDIDATE_PREFIX: Final = "comment-frames:"


@dataclass(frozen=True, slots=True)
class CommentFramesDecision:
    decision_id: str
    candidate_id: str
    inventory_record_id: int


def record_comment_frames_decision(
    session: Session,
    *,
    path: Path,
    values: ManagedID3Values,
    batch_id: str,
    decision_id: str | None = None,
    candidate_id: str | None = None,
) -> CommentFramesDecision:
    """Record the approved ``comment-frames`` decision that authorizes one repair write."""

    inventory = session.scalar(
        select(InventoryRecordModel).where(
            InventoryRecordModel.normalized_path == normalize_path(path)
        )
    )
    if inventory is None:
        raise ValueError(not_in_library(path))
    if not values.title or not values.artist:
        raise ValueError("A comment-frame repair needs the file's title and artist.")
    if values.remove_copied_v1_comment is None:
        raise ValueError("A comment-frame repair removes exactly one copied comment frame.")
    candidate = candidate_id or f"{COMMENT_FRAMES_CANDIDATE_PREFIX}{uuid.uuid4()}"
    if not candidate.startswith(COMMENT_FRAMES_CANDIDATE_PREFIX) or len(candidate) > 200:
        raise ValueError("A comment-frame decision's candidate id starts with 'comment-frames:'.")
    decision = ReviewDecisionModel(
        id=str(uuid.UUID(decision_id)) if decision_id else str(uuid.uuid4()),
        batch_id=str(uuid.UUID(batch_id)),
        inventory_record_id=inventory.id,
        candidate_id=candidate,
        path=inventory.path,
        decision="approved",
        reason=None,
        provider=COMMENT_FRAMES_PROVIDER,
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
    return CommentFramesDecision(
        decision_id=decision.id, candidate_id=candidate, inventory_record_id=inventory.id
    )


def comment_frames_decision_ids(session: Session, decision_ids: list[str]) -> set[str]:
    """Which of ``decision_ids`` are ``comment-frames`` decisions."""

    if not decision_ids:
        return set()
    return {
        str(value)
        for value in session.scalars(
            select(ReviewDecisionModel.id).where(
                ReviewDecisionModel.id.in_(decision_ids),
                ReviewDecisionModel.provider == COMMENT_FRAMES_PROVIDER,
            )
        )
    }


__all__ = [
    "COMMENT_FRAMES_CANDIDATE_PREFIX",
    "CommentFramesDecision",
    "comment_frames_decision_ids",
    "record_comment_frames_decision",
]
