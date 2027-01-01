"""Read narrow inventory columns without buffering all the result rows."""

from collections.abc import Callable, Iterator, Sequence
from itertools import batched
from pathlib import Path

from sqlalchemy import Row, Select
from sqlalchemy.orm import Session

from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel

PAGE_SIZE = 500


class SelectionCancelled(Exception):
    """Discard the partial selection before starting any work."""


class InventorySelection:
    """One row per normalized name, in path order, including across SQLite parameter batches.

    A caller can filter the query. After exhaustion, unknown counts distinct names
    that did not match. The unrestricted case uses one streaming cursor.
    """

    def __init__(self, paths: Sequence[Path] | None, cancelled: Callable[[], bool] | None = None):
        self.cancelled = cancelled
        self.keys: list[str] | None = None
        self.unknown = 0
        if paths is not None:
            keys: set[str] = set()
            for part in batched(paths, PAGE_SIZE):
                self.check()
                keys.update(map(normalize_path, part))
            self.keys = sorted(keys)
            self.unknown = len(keys)

    def check(self) -> None:
        if self.cancelled is not None and self.cancelled():
            raise SelectionCancelled

    def rows[*Columns](self, session: Session, query: Select[*Columns]) -> Iterator[Row[*Columns]]:
        name = InventoryRecordModel.normalized_path
        query = query.order_by(name)
        if self.keys is None:
            with session.execute(query.execution_options(yield_per=PAGE_SIZE)) as rows:
                for part in rows.partitions(PAGE_SIZE):
                    self.check()
                    yield from part
        else:
            for keys in batched(self.keys, PAGE_SIZE):
                self.check()
                with session.execute(query.where(name.in_(keys))) as rows:
                    for row in rows:
                        self.unknown -= 1
                        yield row
