"""The authority of one genre repair write (0.8.21; ruling dm).

A repair (``library.genres.repair.execute``) writes only a file's genre through the unchanged
metadata transaction. Like a release-identity repair (0.7.50) it records, per file, one approved
Review decision with exactly the values the manifest writes (every other managed value is the
file's own), of provider ``genre-repair`` and a candidate id ``genre-repair:<uuid>``. The decision
is immutable Review history and authorizes exactly one file Apply. It names no research
candidate: the file's candidates, Review state and latest Review decision are unchanged.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from sqlalchemy import distinct, func, select
from sqlalchemy.orm import Session, aliased

from beatneat.audio.id3_writer import ManagedID3Values
from beatneat.db.models import (
    FileTransactionEventModel,
    InventoryRecordModel,
    ReviewDecisionModel,
)
from beatneat.db.repositories import normalize_path
from beatneat.domain.identification import GENRE_REPAIR_PROVIDER
from beatneat.domain.not_in_library import not_in_library

GENRE_REPAIR_CANDIDATE_PREFIX: Final = "genre-repair:"
# How a write of a file ends when it is written, or when the file is as it was.
_SETTLED: Final = (
    "COMMITTED",
    "RECOVERED_COMMITTED",
    "ABORTED",
    "ROLLED_BACK",
    "RECOVERED_NOT_PROMOTED",
)


@dataclass(frozen=True, slots=True)
class GenreRepairDecision:
    decision_id: str
    candidate_id: str
    inventory_record_id: int


def record_genre_repair_decision(
    session: Session,
    *,
    path: Path,
    values: ManagedID3Values,
    batch_id: str,
    decision_id: str | None = None,
    candidate_id: str | None = None,
) -> GenreRepairDecision:
    """Record the approved ``genre-repair`` decision that authorizes one repair write."""

    inventory = session.scalar(
        select(InventoryRecordModel).where(
            InventoryRecordModel.normalized_path == normalize_path(path)
        )
    )
    if inventory is None:
        raise ValueError(not_in_library(path))
    if not values.title or not values.artist:
        raise ValueError("A genre repair needs the file's title and artist.")
    candidate = candidate_id or f"{GENRE_REPAIR_CANDIDATE_PREFIX}{uuid.uuid4()}"
    if not candidate.startswith(GENRE_REPAIR_CANDIDATE_PREFIX) or len(candidate) > 200:
        raise ValueError("A genre repair decision's candidate id starts with 'genre-repair:'.")
    decision = ReviewDecisionModel(
        id=str(uuid.UUID(decision_id)) if decision_id else str(uuid.uuid4()),
        batch_id=str(uuid.UUID(batch_id)),
        inventory_record_id=inventory.id,
        candidate_id=candidate,
        path=inventory.path,
        decision="approved",
        reason=None,
        provider=GENRE_REPAIR_PROVIDER,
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
    return GenreRepairDecision(
        decision_id=decision.id, candidate_id=candidate, inventory_record_id=inventory.id
    )


def is_genre_repair_candidate(candidate_id: str | None) -> bool:
    return bool(candidate_id) and str(candidate_id).startswith(GENRE_REPAIR_CANDIDATE_PREFIX)


def latest_genre_repair_decision(session: Session, record_id: int) -> str | None:
    """Look up one song's last repair decision for reporting a continued run."""

    return session.scalar(
        select(ReviewDecisionModel.id)
        .where(
            ReviewDecisionModel.inventory_record_id == record_id,
            ReviewDecisionModel.provider == GENRE_REPAIR_PROVIDER,
        )
        .order_by(ReviewDecisionModel.sequence.desc())
        .limit(1)
    )


def genre_repair_decision_ids(session: Session, decision_ids: list[str]) -> set[str]:
    """Which of ``decision_ids`` are ``genre-repair`` decisions."""

    if not decision_ids:
        return set()
    return {
        str(value)
        for value in session.scalars(
            select(ReviewDecisionModel.id).where(
                ReviewDecisionModel.id.in_(decision_ids),
                ReviewDecisionModel.provider == GENRE_REPAIR_PROVIDER,
            )
        )
    }


def genre_repair_writes_since(session: Session, since: datetime) -> int:
    """How many files the journal says a genre repair wrote from ``since`` on and nothing put
    back (0.9.9): what a page can say of a repair that broke off without an answer. A batch that
    fails restores its own files."""

    event, back = FileTransactionEventModel, aliased(FileTransactionEventModel)
    put_back = select(back.parent_operation_id).where(
        back.occurred_at >= since,
        back.transaction_kind == "file_undo",
        back.event_type.in_(("COMMITTED", "RECOVERED_COMMITTED")),
        back.parent_operation_id.is_not(None),
    )
    return int(
        session.scalar(
            select(func.count(distinct(event.operation_id)))
            .join(ReviewDecisionModel, ReviewDecisionModel.id == event.manifest_decision_id)
            .where(
                event.occurred_at >= since,
                event.transaction_kind == "file_apply",
                event.event_type.in_(("COMMITTED", "RECOVERED_COMMITTED")),
                event.operation_id.not_in(put_back),
                ReviewDecisionModel.provider == GENRE_REPAIR_PROVIDER,
            )
        )
        or 0
    )


def genre_repair_open_writes_since(session: Session, since: datetime) -> tuple[int, int]:
    """The files that a genre repair began to write from ``since`` on, and that are neither written
    nor put back (0.9.9): how many need recovery, and how many are still on their way."""

    event = FileTransactionEventModel
    newest = (
        select(func.max(event.sequence))
        .join(ReviewDecisionModel, ReviewDecisionModel.id == event.manifest_decision_id)
        .where(
            event.occurred_at >= since,
            event.transaction_kind == "file_apply",
            ReviewDecisionModel.provider == GENRE_REPAIR_PROVIDER,
        )
        .group_by(event.operation_id)
    )
    states = session.scalars(
        select(event.event_type).where(
            event.sequence.in_(newest), event.event_type.not_in(_SETTLED)
        )
    ).all()
    broken = sum(state == "RECOVERY_REQUIRED" for state in states)
    return broken, len(states) - broken


__all__ = [
    "GENRE_REPAIR_CANDIDATE_PREFIX",
    "GenreRepairDecision",
    "genre_repair_decision_ids",
    "genre_repair_open_writes_since",
    "genre_repair_writes_since",
    "is_genre_repair_candidate",
    "latest_genre_repair_decision",
    "record_genre_repair_decision",
]
