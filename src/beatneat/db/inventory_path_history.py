"""Where a track's inventory record used to be (0.7.70, migration ``0066_reviewer_decisions``).

The inventory is keyed by path, and a write that renames or moves a file moves its record to the
new path (the record's id stays). ``inventory_path_history`` keeps every path a record left, so
a caller holding an older path (a selection made before a Full Auto rename) reaches the record
that now holds the file, instead of keeping its own old-to-new path map. The history is
append-only; a path another file holds now always resolves to that file.
"""

from __future__ import annotations

import os
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import batched
from pathlib import Path
from typing import Final, Literal

import sqlalchemy as sa
from sqlalchemy import select
from sqlalchemy.orm import Session

from beatneat.db.models import InventoryRecordModel

type PathHistoryReason = Literal[
    "apply", "filename_rename", "artwork", "superseded_row", "backfill", "folder_moved"
]

_METADATA: Final = sa.MetaData()
inventory_path_history: Final = sa.Table(
    "inventory_path_history",
    _METADATA,
    sa.Column("sequence", sa.Integer(), primary_key=True, autoincrement=True),
    sa.Column("inventory_record_id", sa.Integer(), nullable=False),
    sa.Column("normalized_path", sa.Text(), nullable=False),
    sa.Column("path", sa.Text(), nullable=False),
    sa.Column("reason", sa.String(32), nullable=False),
    sa.Column("operation_id", sa.String(64)),
    sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
)
# A record followed through more than this many history rows is refused (a corrupt cycle).
_MAXIMUM_HOPS: Final = 64


def _normalize(path: str | Path) -> str:
    # The inventory key (``db.repositories.normalize_path``), without importing that module.
    return os.path.normcase(os.path.abspath(os.fspath(path)))


@dataclass(frozen=True, slots=True)
class ResolvedInventoryPath:
    """A requested path and the inventory record that holds that file now."""

    requested: Path
    path: Path
    inventory_record_id: int
    followed: bool
    status: str

    def document(self) -> dict[str, object]:
        return {
            "requested": str(self.requested),
            "path": str(self.path),
            "inventory_record_id": self.inventory_record_id,
            "followed": self.followed,
            "status": self.status,
        }


def record_path_left(
    session: Session,
    *,
    inventory_record_id: int,
    path: str,
    reason: PathHistoryReason,
    operation_id: str | None = None,
) -> None:
    """Remember that ``inventory_record_id`` left ``path`` (called before the record moves)."""

    session.execute(
        inventory_path_history.insert().values(
            inventory_record_id=inventory_record_id,
            normalized_path=_normalize(path),
            path=str(path),
            reason=reason,
            operation_id=operation_id,
            recorded_at=datetime.now(UTC),
        )
    )


def resolve_inventory_path(session: Session, path: Path) -> ResolvedInventoryPath | None:
    """The inventory record that holds the file a current or former ``path`` names.

    A record at exactly this path that is available wins. Otherwise the newest record that left
    this path and is still available (wherever it is now) is followed. A record at this path that
    is unavailable is returned last, as it is; ``None`` when nothing ever held the path.
    """

    key = _normalize(path)
    current = session.scalar(
        select(InventoryRecordModel).where(InventoryRecordModel.normalized_path == key)
    )
    if current is not None and current.status != "unavailable":
        return _resolved(path, current, followed=False)
    record_ids = session.scalars(
        select(inventory_path_history.c.inventory_record_id)
        .where(inventory_path_history.c.normalized_path == key)
        .order_by(inventory_path_history.c.sequence.desc())
        .limit(_MAXIMUM_HOPS)
    ).all()
    for record_id in dict.fromkeys(int(value) for value in record_ids):
        record = session.get(InventoryRecordModel, record_id)
        if record is not None and record.status != "unavailable" and record.normalized_path != key:
            return _resolved(path, record, followed=True)
    if current is not None:
        return _resolved(path, current, followed=False)
    return None


def same_size_since(session: Session, size_bytes: int, since: datetime) -> dict[Path, bool]:
    """0.9.1: the files of ``size_bytes`` that the Library knows, and whether it found each one only
    after ``since``."""

    rows = session.execute(
        select(InventoryRecordModel.path, InventoryRecordModel.discovered_at).where(
            InventoryRecordModel.size_bytes == size_bytes,
            InventoryRecordModel.status != "unavailable",
        )
    )
    return {
        Path(path): (found if found.tzinfo else found.replace(tzinfo=UTC)) >= since
        for path, found in rows
    }


def found_since(session: Session, size_bytes: int, since: datetime) -> list[Path]:
    """0.9.9: the files of ``size_bytes`` that the Library found at or after ``since``, the newest
    first. Records are numbered as they are found, so only the newest ones are read: a batch asks
    this for each of its songs."""

    rows = session.execute(
        select(
            InventoryRecordModel.path,
            InventoryRecordModel.size_bytes,
            InventoryRecordModel.status,
            InventoryRecordModel.discovered_at,
        )
        .order_by(InventoryRecordModel.id.desc())
        .execution_options(yield_per=500)
    )
    found: list[Path] = []
    try:
        for path, size, status, discovered in rows:
            if (discovered if discovered.tzinfo else discovered.replace(tzinfo=UTC)) < since:
                break
            if size == size_bytes and status != "unavailable":
                found.append(Path(path))
    finally:
        rows.close()
    return found


def places_since(session: Session, path: Path, since: datetime) -> list[Path]:
    """0.9.1: where the songs that left ``path`` after ``since`` are now, the first to leave first:
    that is the one that was there at ``since``. A record that a later write replaced by another one
    is followed to that one. What is at ``path`` itself now is not asked: the caller knows it is
    another song."""

    return [
        Path(record.path)
        for record in _followed(session, path, since)
        if record.status != "unavailable"
    ]


def song_since(session: Session, path: Path, since: datetime) -> list[Path]:
    """0.9.10: where the song is now that was at ``path`` at ``since``, when it left that place.
    Another song can have had the place after it, and a new name too: it is never named here."""

    return [
        Path(record.path)
        for record in _followed(session, path, since, first=True)
        if record.status != "unavailable"
    ]


def names_since(session: Session, path: Path, since: datetime) -> list[str]:
    """0.9.10: every place where the song that was at ``path`` at ``since`` was known last, also
    when it is gone from there: ``path`` itself first, as given and as the Library spells it."""

    here = session.scalar(
        select(InventoryRecordModel.path).where(
            InventoryRecordModel.normalized_path == _normalize(path)
        )
    )
    since_then = [record.path for record in _followed(session, path, since, first=True)]
    return list(dict.fromkeys([str(path), *([here] if here else []), *since_then]))


def _followed(
    session: Session, path: Path, since: datetime, *, first: bool = False
) -> list[InventoryRecordModel]:
    start = _normalize(path)
    found: list[InventoryRecordModel] = []
    keys, seen = [start], {start}
    while keys and len(seen) <= _MAXIMUM_HOPS:
        key = keys.pop(0)
        rows = session.execute(
            select(
                inventory_path_history.c.inventory_record_id, inventory_path_history.c.recorded_at
            )
            .where(inventory_path_history.c.normalized_path == key)
            .order_by(inventory_path_history.c.sequence.desc())
            .limit(_MAXIMUM_HOPS)
        ).all()
        for record_id, recorded_at in reversed(rows):
            moment = recorded_at if recorded_at.tzinfo else recorded_at.replace(tzinfo=UTC)
            record = session.get(InventoryRecordModel, int(record_id))
            if moment < since or record is None:
                continue
            place = _normalize(record.path)
            if place in seen:
                if first and record.status != "unavailable":
                    break  # it came back
                continue  # or it is the record of an older file that was gone already
            seen.add(place)
            found.append(record)
            if record.status == "unavailable":
                keys.append(place)
            if first:
                break
    return found


def left_folder(session: Session, folder: Path) -> list[tuple[Path, Path]]:
    """0.9.2: the songs that were in ``folder`` or below it once and are still in the Library: where
    each of them was there last, and where it is now."""

    start = _normalize(folder).rstrip(os.sep) + os.sep
    rows = session.execute(
        select(inventory_path_history.c.path, InventoryRecordModel.id, InventoryRecordModel.path)
        .join(
            InventoryRecordModel,
            InventoryRecordModel.id == inventory_path_history.c.inventory_record_id,
        )
        .where(
            inventory_path_history.c.normalized_path >= start,
            inventory_path_history.c.normalized_path < start[:-1] + chr(ord(os.sep) + 1),
            InventoryRecordModel.status != "unavailable",
        )
        .order_by(inventory_path_history.c.sequence)
    )
    return list({record: (Path(before), Path(now)) for before, record, now in rows}.values())


def former_paths(session: Session, inventory_record_id: int, *, limit: int = 20) -> list[str]:
    """The paths a record left, newest first (at most ``limit``)."""

    return [
        str(value)
        for value in session.scalars(
            select(inventory_path_history.c.path)
            .where(inventory_path_history.c.inventory_record_id == inventory_record_id)
            .order_by(inventory_path_history.c.sequence.desc())
            .limit(limit)
        )
    ]


def paths_left_since(session: Session, record_ids: Iterable[int], since: datetime) -> list[Path]:
    """0.9.9: the paths these records left at or after ``since``. Only the rows recorded since
    then are read (the table grows with the library, and its rows are in time order)."""

    ids = [int(value) for value in record_ids]
    table = inventory_path_history.c
    earlier = session.scalar(
        select(table.sequence)
        .where(table.recorded_at < since)
        .order_by(table.sequence.desc())
        .limit(1)
    )
    found: list[Path] = []
    for group in batched(ids, 500):
        found.extend(
            Path(path)
            for path in session.scalars(
                select(table.path)
                .where(table.sequence > (earlier or 0), table.inventory_record_id.in_(group))
                .order_by(table.sequence)
            )
        )
    return found


def _resolved(
    requested: Path, record: InventoryRecordModel, *, followed: bool
) -> ResolvedInventoryPath:
    return ResolvedInventoryPath(
        requested=requested,
        path=Path(record.path),
        inventory_record_id=int(record.id),
        followed=followed,
        status=str(record.status),
    )


__all__ = [
    "PathHistoryReason",
    "ResolvedInventoryPath",
    "former_paths",
    "inventory_path_history",
    "left_folder",
    "names_since",
    "paths_left_since",
    "places_since",
    "record_path_left",
    "resolve_inventory_path",
]
