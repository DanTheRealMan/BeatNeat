"""Review's facts beyond its queue (0.8.58). Read-only.

* :func:`read_review_list_facts`: how many tracks you kept as they are (the state segment's Kept:
  their proposals left the queue) and which tracks a hold you recorded keeps waiting (the rail's
  Held by you). One small read per queue read, never one per row.
* :func:`read_kept_tracks`: the kept tracks themselves, newest first (Kept's list).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Final

from sqlalchemy import and_, exists, func, select
from sqlalchemy.orm import Session

from beatneat.db.models import InventoryRecordModel, ReviewDecisionModel
from beatneat.db.reviewer_decision_repository import (
    reviewer_decision_events,
    reviewer_decisions,
)
from beatneat.domain.pipeline import ReviewState

# Kept's list shows at most this many tracks (the newest first).
KEPT_LIST_LIMIT: Final = 5_000


@dataclass(frozen=True, slots=True)
class ReviewListFacts:
    """``kept``: the tracks kept as they are; ``held``: the inventory record ids a hold you
    recorded keeps waiting (not superseded or revoked; a stale hold still holds)."""

    kept: int = 0
    held: frozenset[int] = frozenset()


@dataclass(frozen=True, slots=True)
class KeptTrack:
    """One track kept as it is: its file, its tags, why and when."""

    inventory_record_id: int
    path: str
    artist: str | None
    title: str | None
    album: str | None
    reason: str | None
    kept_at: datetime | None


def _kept_condition() -> object:
    return and_(
        InventoryRecordModel.review_state == ReviewState.REJECTED.value,
        InventoryRecordModel.status != "unavailable",
    )


def read_review_list_facts(session: Session) -> ReviewListFacts:
    """The Kept count and the held records (see the module)."""

    kept = session.scalar(
        select(func.count(InventoryRecordModel.id)).where(_kept_condition())  # type: ignore[arg-type]
    )
    decision = reviewer_decisions
    event = reviewer_decision_events
    held = session.scalars(
        select(decision.c.inventory_record_id).where(
            decision.c.kind == "hold",
            ~exists(
                select(event.c.sequence).where(
                    event.c.decision_id == decision.c.id,
                    event.c.event.in_(("superseded", "revoked")),
                )
            ),
        )
    ).all()
    return ReviewListFacts(int(kept or 0), frozenset(int(record) for record in held))


def read_kept_tracks(session: Session, *, limit: int = KEPT_LIST_LIMIT) -> list[KeptTrack]:
    """The kept tracks, the newest keep first (at most ``limit``)."""

    kept_at = (
        select(func.max(ReviewDecisionModel.decided_at))
        .where(
            ReviewDecisionModel.inventory_record_id == InventoryRecordModel.id,
            ReviewDecisionModel.decision == "kept_unresolved",
        )
        .scalar_subquery()
    )
    rows = session.execute(
        select(
            InventoryRecordModel.id,
            InventoryRecordModel.path,
            InventoryRecordModel.artist,
            InventoryRecordModel.title,
            InventoryRecordModel.album,
            InventoryRecordModel.unresolved_reason,
            kept_at.label("kept_at"),
        )
        .where(_kept_condition())  # type: ignore[arg-type]
        .order_by(kept_at.desc().nulls_last(), InventoryRecordModel.id.desc())
        .limit(max(1, limit))
    ).all()
    return [
        KeptTrack(
            inventory_record_id=int(row[0]),
            path=str(row[1]),
            artist=row[2],
            title=row[3],
            album=row[4],
            reason=row[5],
            kept_at=row[6],
        )
        for row in rows
    ]


__all__ = [
    "KEPT_LIST_LIMIT",
    "KeptTrack",
    "ReviewListFacts",
    "read_kept_tracks",
    "read_review_list_facts",
]
