"""Narrow read-only inventory lookups for a playback request."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from beatneat.db.inventory_path_history import inventory_path_history
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel


@dataclass(frozen=True, slots=True)
class PlaybackIdentity:
    track_id: int
    path: Path
    size: int
    modified_ns: int


def owners_of_name(session: Session, path: Path) -> list[int]:
    """One distinct song number or proof of ambiguity. Never choose the latest mover.

    Count unavailable records too. A missing second song does not identify which
    song the caller intended. A move followed by Undo still gives just one ID.
    """
    key = normalize_path(path)
    track = InventoryRecordModel
    history = inventory_path_history.c
    current = select(track.id).where(track.normalized_path == key)
    previous = select(history.inventory_record_id).where(history.normalized_path == key)
    return list(session.scalars(current.union(previous).limit(2)))


def playback_identity(session: Session, track_id: int) -> PlaybackIdentity | None:
    """Require the live row and its path key to agree before checking the file itself."""
    track = InventoryRecordModel
    row = session.execute(
        select(track.path, track.normalized_path, track.size_bytes, track.modified_time_ns).where(
            track.id == track_id,
            track.status != "unavailable",
            track.outside_change_observed_at_ns.is_(None),
        )
    ).one_or_none()
    if row is None or normalize_path(row.path) != row.normalized_path:
        return None
    return PlaybackIdentity(track_id, Path(row.path), row.size_bytes, row.modified_time_ns)
