"""Review's facts beyond its queue (0.8.58). Read-only.

* :func:`read_review_list_facts`: how many tracks you kept as they are (the state segment's Kept:
  their proposals left the queue) and which tracks a hold you recorded keeps waiting (the rail's
  Held by you). One small read per queue read, never one per row.
* :func:`read_kept_tracks`: the kept tracks themselves, newest first (Kept's list).
* :func:`kept_track_ids`, :func:`count_kept_tracks`: all of them, or those a search finds
  (0.9.10). The database searches, so nothing is lost beyond the list's limit.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.sql.selectable import ScalarSelect

from beatneat.db.folded_text import contains_text
from beatneat.db.inventory_scope import library_files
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
    decision_id: str | None = None


def _kept(session: Session, terms: Sequence[str] = ()) -> list[ColumnElement[bool]]:
    """The Library's files whose proposal was kept out, and that hold every one of ``terms``."""

    record = InventoryRecordModel
    shown = (record.path, record.artist, record.title, record.album, record.unresolved_reason)
    return [
        record.review_state == ReviewState.REJECTED.value,
        *library_files(session),
        *(contains_text(term, shown) for term in terms),
    ]


def _kept_at() -> ScalarSelect[datetime]:
    return (
        select(func.max(ReviewDecisionModel.decided_at))
        .where(
            ReviewDecisionModel.inventory_record_id == InventoryRecordModel.id,
            ReviewDecisionModel.decision == "kept_unresolved",
        )
        .scalar_subquery()
    )


def count_kept_tracks(session: Session, terms: Sequence[str] = ()) -> int:
    kept = select(func.count(InventoryRecordModel.id)).where(*_kept(session, terms))
    return int(session.scalar(kept) or 0)


def kept_track_ids(session: Session, terms: Sequence[str] = ()) -> tuple[int, ...]:
    """The inventory ids of every kept track that ``terms`` find, the newest keep first."""

    record_id = InventoryRecordModel.id
    return tuple(
        session.scalars(
            select(record_id)
            .where(*_kept(session, terms))
            .order_by(_kept_at().desc().nulls_last(), record_id.desc())
        )
    )


def read_review_list_facts(session: Session) -> ReviewListFacts:
    """The Kept count and the held records (see the module)."""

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
    return ReviewListFacts(count_kept_tracks(session), frozenset(int(record) for record in held))


def read_kept_tracks(
    session: Session, *, limit: int = KEPT_LIST_LIMIT, ids: Sequence[int] | None = None
) -> list[KeptTrack]:
    """The kept tracks, the newest keep first (at most ``limit``); of ``ids`` only, if given."""

    kept_at = _kept_at()
    chosen = [] if ids is None else [InventoryRecordModel.id.in_(ids)]
    rows = session.execute(
        select(
            InventoryRecordModel.id,
            InventoryRecordModel.path,
            InventoryRecordModel.artist,
            InventoryRecordModel.title,
            InventoryRecordModel.album,
            InventoryRecordModel.unresolved_reason,
            kept_at.label("kept_at"),
            select(ReviewDecisionModel.id)
            .where(
                ReviewDecisionModel.inventory_record_id == InventoryRecordModel.id,
                ReviewDecisionModel.decision == "kept_unresolved",
                ReviewDecisionModel.origin == "manual",
            )
            .order_by(ReviewDecisionModel.sequence.desc())
            .limit(1)
            .scalar_subquery(),
        )
        .where(*_kept(session), *chosen)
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
            decision_id=row[7],
        )
        for row in rows
    ]


__all__ = [
    "KEPT_LIST_LIMIT",
    "KeptTrack",
    "ReviewListFacts",
    "count_kept_tracks",
    "kept_track_ids",
    "read_kept_tracks",
    "read_review_list_facts",
]
