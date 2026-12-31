"""Durable intake provenance and snapshot-bound comparison results."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from itertools import batched
from pathlib import Path
from typing import Any, Literal

import sqlalchemy as sa
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel

type IntakeVerdict = Literal["new", "duplicate", "better_copy", "uncertain"]

_entries = sa.table(
    "intake_entries",
    sa.column("normalized_path", sa.Text),
    sa.column("size_bytes", sa.BigInteger),
    sa.column("modified_time_ns", sa.BigInteger),
    sa.column("verdict", sa.String),
    sa.column("library_path", sa.Text),
)
_inventory = InventoryRecordModel
_visible_entries = _entries.join(
    _inventory, _entries.c.normalized_path == _inventory.normalized_path
)


def intake_membership() -> sa.ColumnElement[bool]:
    """Membership persists if the user removes a configured folder."""
    return sa.exists().where(_entries.c.normalized_path == InventoryRecordModel.normalized_path)


@dataclass(frozen=True, slots=True)
class IntakeEntry:
    size_bytes: int
    modified_time_ns: int
    verdict: IntakeVerdict | None
    library_path: str | None

    def assessed(self, size_bytes: int, modified_time_ns: int) -> bool:
        return (
            self.verdict is not None
            and self.size_bytes == size_bytes
            and self.modified_time_ns == modified_time_ns
        )


class IntakeRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def entries(self, paths: Sequence[str]) -> dict[str, IntakeEntry]:
        if not paths:
            return {}
        return {
            row.normalized_path: IntakeEntry(
                row.size_bytes, row.modified_time_ns, row.verdict, row.library_path
            )
            for part in batched(paths, 500)
            for row in self._session.execute(
                sa.select(_entries).where(_entries.c.normalized_path.in_(part))
            )
        }

    def count(self) -> int:
        return int(
            self._session.scalar(
                sa.select(sa.func.count())
                .select_from(_visible_entries)
                .where(_inventory.status.not_in(("unavailable", "missing")))
            )
            or 0
        )

    def page(self, *, limit: int, offset: int) -> tuple[list[dict[str, Any]], int]:
        table = _inventory
        current = sa.and_(
            _entries.c.size_bytes == table.size_bytes,
            _entries.c.modified_time_ns == table.modified_time_ns,
        )
        rows = self._session.execute(
            sa.select(
                table.path,
                table.artist,
                table.title,
                table.review_state,
                sa.case((current, _entries.c.verdict)).label("verdict"),
                sa.case((current, _entries.c.library_path)).label("library_path"),
            )
            .select_from(_visible_entries)
            .where(table.status.not_in(("unavailable", "missing")))
            .order_by(_entries.c.normalized_path)
            .limit(limit)
            .offset(offset)
        )
        return [dict(row._mapping) for row in rows], self.count()

    def remember(self, sources: Iterable[tuple[Path, int, int]]) -> None:
        values = [
            dict(normalized_path=normalize_path(path), size_bytes=size, modified_time_ns=mtime)
            for path, size, mtime in sources
        ]
        if not values:
            return
        statement = insert(_entries)
        incoming = statement.excluded
        self._session.execute(
            statement.on_conflict_do_update(
                index_elements=[_entries.c.normalized_path],
                set_=dict(
                    size_bytes=incoming.size_bytes,
                    modified_time_ns=incoming.modified_time_ns,
                    verdict=None,
                    library_path=None,
                ),
                where=sa.or_(
                    _entries.c.size_bytes != incoming.size_bytes,
                    _entries.c.modified_time_ns != incoming.modified_time_ns,
                ),
            ),
            values,
        )

    def assess(
        self, path: Path, size: int, mtime: int, verdict: IntakeVerdict, library_path: str | None
    ) -> None:
        self._session.execute(
            sa.update(_entries)
            .where(
                _entries.c.normalized_path == normalize_path(path),
                _entries.c.size_bytes == size,
                _entries.c.modified_time_ns == mtime,
            )
            .values(verdict=verdict, library_path=library_path)
        )
