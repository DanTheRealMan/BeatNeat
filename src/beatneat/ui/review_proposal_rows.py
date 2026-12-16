"""Store Review proposals as values and materialize records at the point of use."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from dataclasses import fields
from operator import attrgetter
from typing import Any, cast, overload

from beatneat.domain.identification import ReviewQueueItem

type ProposalValues = tuple[Any, ...]
_FIELD_NAMES = tuple(field.name for field in fields(ReviewQueueItem))
_VALUES_OF: Callable[[ReviewQueueItem], ProposalValues] = attrgetter(*_FIELD_NAMES)
_PATH = _FIELD_NAMES.index("path")
_RECORD = _FIELD_NAMES.index("inventory_record_id")


class ReviewProposalRows(Sequence[ReviewQueueItem]):
    """An immutable queue that keeps only tuples of scalar proposal fields.

    CPython can drop these tuples from cyclic collection. Review operations still receive the
    existing named records for the rows they use. The database and automation use those records
    directly.
    """

    __slots__ = ("_values",)

    def __init__(self, values: tuple[ProposalValues, ...]) -> None:
        self._values = values

    @classmethod
    def from_items(
        cls, items: Sequence[ReviewQueueItem], pause: Callable[[], None]
    ) -> ReviewProposalRows:
        values = []
        for item in items:
            pause()
            values.append(_VALUES_OF(item))
        return cls(tuple(values))

    def __len__(self) -> int:
        return len(self._values)

    @overload
    def __getitem__(self, position: int) -> ReviewQueueItem: ...

    @overload
    def __getitem__(self, position: slice) -> ReviewProposalRows: ...

    def __getitem__(self, position: int | slice) -> ReviewQueueItem | ReviewProposalRows:
        if isinstance(position, slice):
            return ReviewProposalRows(self._values[position])
        return ReviewQueueItem(*self._values[position])

    def __iter__(self) -> Iterator[ReviewQueueItem]:
        return (ReviewQueueItem(*values) for values in self._values)

    def matches(self, position: int, item: ReviewQueueItem) -> bool:
        return self._values[position] == _VALUES_OF(item)

    def same_values(self, other: ReviewProposalRows) -> bool:
        return self is other or self._values == other._values

    def paths(self) -> Iterator[str]:
        return (cast(str, row[_PATH]) for row in self._values)

    def path_at(self, position: int) -> str:
        """One row's path, read without making its record (0.8.62)."""

        return cast(str, self._values[position][_PATH])

    def record_ids(self) -> Iterator[int]:
        return (cast(int, row[_RECORD]) for row in self._values)

    def edit(self) -> ReviewProposalEdit:
        return ReviewProposalEdit(list(self._values))


def queue_path_at(items: Sequence[ReviewQueueItem], position: int) -> str:
    """The path of the queue row at ``position``: read from its values when the queue keeps
    them (no record is made), else from the record (0.8.62)."""

    if isinstance(items, ReviewProposalRows):
        return items.path_at(position)
    return items[position].path


class ReviewProposalEdit:
    """Patch a queue by copying its references to values and repacking the changed records."""

    def __init__(self, values: list[ProposalValues]) -> None:
        self._values = values

    def __len__(self) -> int:
        return len(self._values)

    def __getitem__(self, position: int) -> ReviewQueueItem:
        return ReviewQueueItem(*self._values[position])

    def __setitem__(self, position: int, item: ReviewQueueItem) -> None:
        self._values[position] = _VALUES_OF(item)

    def __delitem__(self, position: int) -> None:
        del self._values[position]

    def insert(self, position: int, item: ReviewQueueItem) -> None:
        self._values.insert(position, _VALUES_OF(item))

    def finish(self) -> ReviewProposalRows:
        return ReviewProposalRows(tuple(self._values))
