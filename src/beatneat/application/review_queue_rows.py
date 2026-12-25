"""Review's queue rows of a few tracks, read after a write (0.8.36, part RA).

After a write, an Undo or a decision, Review read its whole queue again and held every decision
and write until the rows arrived (``ReviewQueueController.review_refresh_holds``): 92 s and more
than 120 s at 200,000 rows, 24-51 s on production's 81,000. The write knows which files it
changed; :func:`read_queue_rows` reads the queue rows of only those tracks (the queue's own
projection, ``IdentificationReviewRepository.get_queue_item``, an indexed read per track), so
Review patches them into the rows it shows (``ui.review_queue_index.patched``) and lifts the
hold in a moment; the whole queue is still read again in the background, without holding.

A track is named by a path it had before the change or has after it (a rename names both) or
by its inventory record id. Read-only.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel
from beatneat.db.review_repository import (
    IdentificationReviewRepository,
    review_candidate_keys,
)
from beatneat.domain.identification import ReviewQueueItem

# More tracks than this are read as the whole queue (a batch of writes is at most 256 files).
MAX_ROWS: int = 2_000
_CHUNK: Final = 500


@dataclass(frozen=True, slots=True)
class QueueRows:
    """The queue rows of the tracks asked for (``rows``, queue order not implied) and the
    inventory record ids of those the queue no longer lists (``gone``)."""

    rows: tuple[ReviewQueueItem, ...]
    gone: tuple[int, ...]


def read_queue_rows(
    session: Session,
    *,
    record_ids: Iterable[int] = (),
    paths: Iterable[Path] = (),
) -> QueueRows:
    """The queue rows of the tracks with these inventory record ids or at these paths (see the
    module). Raises ``ValueError`` for more than :data:`MAX_ROWS` tracks."""

    ids = set(record_ids)
    keys = sorted({normalize_path(path) for path in paths})
    for start in range(0, len(keys), 500):
        ids.update(
            session.scalars(
                select(InventoryRecordModel.id).where(
                    InventoryRecordModel.normalized_path.in_(keys[start : start + 500])
                )
            )
        )
    if len(ids) > MAX_ROWS:
        raise ValueError("Too many tracks for a partial Review refresh.")
    located: dict[int, str] = {}
    ordered = sorted(ids)
    for start in range(0, len(ordered), 500):
        for record_id, path in session.execute(
            select(InventoryRecordModel.id, InventoryRecordModel.path).where(
                InventoryRecordModel.id.in_(ordered[start : start + 500])
            )
        ):
            located[record_id] = path
    repository = IdentificationReviewRepository(session)
    rows: list[ReviewQueueItem] = []
    gone: list[int] = []
    for record_id in ordered:
        located_path = located.get(record_id)
        item = None if located_path is None else repository.get_queue_item(Path(located_path))
        if item is None:
            gone.append(record_id)
        else:
            rows.append(item)
    return QueueRows(rows=tuple(rows), gone=tuple(gone))


def review_shows_any(session: Session, paths: Sequence[Path]) -> bool:
    """Whether Review lists one of the tracks at these paths, as stored now (0.9.9: the rows a
    window shows can be older)."""

    keys = sorted({normalize_path(path) for path in paths})
    for start in range(0, len(keys), _CHUNK):
        ids = tuple(
            session.scalars(
                select(InventoryRecordModel.id).where(
                    InventoryRecordModel.normalized_path.in_(keys[start : start + _CHUNK])
                )
            )
        )
        if ids and session.execute(review_candidate_keys(ids).limit(1)).first() is not None:
            return True
    return False


__all__ = ["MAX_ROWS", "QueueRows", "read_queue_rows", "review_shows_any"]
