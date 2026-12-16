"""What Review's decisions ask about the selected rows, read from the selection's ranges.

0.8.62: a Shift-click over a few thousand Review rows froze the desktop for 5-10 s (on a copy of
production: 10,000 rows 6.4 s, Ctrl+A over the 57,000 rows shown 37 s). Each selection change
listed every selected row (``QItemSelectionModel.selectedRows``: a model index per row and a
Python ``flags`` call per cell) a dozen times, made a proposal record and a ``Path`` per selected
row for each decision and each label, and worked out every row's album and identity rechecks
again; when the first row's proposal arrived, all of it ran a second time.

Here a selection is its ranges (``SelectedSpans``). What the decisions ask of every selected row
(its review state, a damaged source, the two rechecks) is one byte per queue row
(``ReviewQueueIndex.row_facts``, worked out with the rest of the index, off the GUI thread),
laid out in display order once per order of the rows (``ReviewViewFacts``) and counted over the
ranges in C. A path is made only for a row that is read (``SelectedReviewPaths``).
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Sequence
from functools import cache
from itertools import chain, islice
from pathlib import Path
from typing import Final, overload

from PySide6.QtCore import QItemSelectionModel

from beatneat.application.review_rows import (
    FACT_ALBUM_RECHECK,
    FACT_APPROVED,
    FACT_DAMAGED,
    FACT_IDENTITY_RECHECK,
    FACT_REQUIRED,
    review_row_facts,
)
from beatneat.domain.identification import ReviewQueueItem
from beatneat.ui.review_proposal_rows import queue_path_at
from beatneat.ui.table_widgets import selected_spans


@cache
def _marks(fact: int) -> bytes:
    """A ``bytes.translate`` table: 1 for each byte value with any bit of ``fact``, else 0."""

    return bytes(1 if value & fact else 0 for value in range(256))


class SelectedSpans:
    """A row selection as its merged (top, bottom) spans of display rows, ascending."""

    __slots__ = ("count", "spans")

    def __init__(self, spans: Sequence[tuple[int, int]] = ()) -> None:
        self.spans: tuple[tuple[int, int], ...] = tuple(spans)
        self.count = sum(bottom - top + 1 for top, bottom in self.spans)

    @classmethod
    def of(cls, selection_model: QItemSelectionModel) -> SelectedSpans:
        """The selection of a row-selecting table (no model index per row)."""

        return cls(selected_spans(selection_model))

    @classmethod
    def from_rows(cls, rows: Iterable[int]) -> SelectedSpans:
        """The spans of these rows (any order, repeats allowed)."""

        spans: list[tuple[int, int]] = []
        for row in sorted(set(rows)):
            if spans and row == spans[-1][1] + 1:
                spans[-1] = (spans[-1][0], row)
            else:
                spans.append((row, row))
        return cls(spans)

    def __len__(self) -> int:
        return self.count

    def __bool__(self) -> bool:
        return bool(self.spans)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, SelectedSpans) and self.spans == other.spans

    def __hash__(self) -> int:
        return hash(self.spans)

    @property
    def first(self) -> int | None:
        """The first selected row, or None."""

        return self.spans[0][0] if self.spans else None

    def rows(self, limit: int | None = None) -> Iterator[int]:
        """The selected rows, ascending (the first ``limit``, when given)."""

        rows = chain.from_iterable(range(top, bottom + 1) for top, bottom in self.spans)
        return rows if limit is None else islice(rows, max(0, limit))

    def clipped(self, rows: int) -> SelectedSpans:
        """The spans within the first ``rows`` rows."""

        last = rows - 1
        if not self.spans or self.spans[-1][1] <= last:
            return self
        return SelectedSpans(
            [(top, min(bottom, last)) for top, bottom in self.spans if top <= last]
        )


class ReviewViewFacts:
    """Each shown row's facts (``review_row_facts``) in display order, for one queue index and one
    order of its rows: counted over a selection's spans in C."""

    __slots__ = ("_view",)

    def __init__(self, source_facts: bytes, view_sources: Sequence[int]) -> None:
        try:
            self._view = bytes(map(source_facts.__getitem__, view_sources))
        except IndexError:
            # A row of another queue (never once the rows and the index agree): no facts.
            size = len(source_facts)
            self._view = bytes(
                source_facts[source] if 0 <= source < size else 0 for source in view_sources
            )

    def __len__(self) -> int:
        return len(self._view)

    def count(self, fact: int, spans: SelectedSpans) -> int:
        """How many of the selected rows have any bit of ``fact``."""

        marks = _marks(fact)
        view = self._view
        return sum(view[top : bottom + 1].translate(marks).count(1) for top, bottom in spans.spans)

    def rows_with(self, fact: int, spans: SelectedSpans) -> Iterator[int]:
        """The selected rows that have any bit of ``fact``, ascending (each found in C)."""

        marks = _marks(fact)
        for top, bottom in spans.spans:
            found = self._view[top : bottom + 1].translate(marks)
            at = found.find(1)
            while at >= 0:
                yield top + at
                at = found.find(1, at + 1)


class SelectedReviewPaths(Sequence[Path]):
    """The selected Review rows' paths in display order (``review_decision_paths``).

    It keeps the queue and the selected rows' queue positions (copied in C); a ``Path`` is made
    only for a row that is read. The first ``HEAD`` are made at once: the reviewer decisions
    panel and its background read use at most 256, and a worker reading them touches no queue
    state. Equal to a tuple of the same paths, as the tuple it replaces was."""

    HEAD: Final = 257
    __slots__ = ("_all", "_head", "_items", "_sources")

    def __init__(self, items: Sequence[ReviewQueueItem], sources: list[int]) -> None:
        self._items = items
        self._sources = sources
        self._head = tuple(Path(queue_path_at(items, source)) for source in sources[: self.HEAD])
        self._all: tuple[Path, ...] | None = self._head if len(sources) <= self.HEAD else None

    @classmethod
    def of(
        cls, items: Sequence[ReviewQueueItem], view_sources: Sequence[int], spans: SelectedSpans
    ) -> SelectedReviewPaths:
        """The paths of the rows ``spans`` selects (``view_sources``: the model's rows)."""

        sources: list[int] = []
        for top, bottom in spans.clipped(len(items)).spans:
            sources.extend(view_sources[top : bottom + 1])
        return cls(items, sources)

    def _every(self) -> tuple[Path, ...]:
        if self._all is None:
            items = self._items
            self._all = tuple(Path(queue_path_at(items, source)) for source in self._sources)
        return self._all

    def __len__(self) -> int:
        return len(self._sources)

    @overload
    def __getitem__(self, position: int) -> Path: ...

    @overload
    def __getitem__(self, position: slice) -> tuple[Path, ...]: ...

    def __getitem__(self, position: int | slice) -> Path | tuple[Path, ...]:
        head = self._head
        if isinstance(position, slice):
            start, stop, step = position.indices(len(self._sources))
            if step == 1 and stop <= len(head):
                return head[start:stop]
            return self._every()[position]
        if 0 <= position < len(head):
            return head[position]
        return self._every()[position]

    def __iter__(self) -> Iterator[Path]:
        return iter(self._every())

    def __eq__(self, other: object) -> bool:
        if isinstance(other, SelectedReviewPaths):
            if len(other._sources) != len(self._sources):
                return False
            if other._items is self._items and other._sources == self._sources:
                return True
            return self._every() == other._every()
        if isinstance(other, tuple | list):
            return len(other) == len(self._sources) and self._every() == tuple(other)
        return NotImplemented

    def __hash__(self) -> int:
        return hash(self._every())

    def __repr__(self) -> str:
        return f"SelectedReviewPaths({len(self._sources)} paths)"


__all__ = [
    "FACT_ALBUM_RECHECK",
    "FACT_APPROVED",
    "FACT_DAMAGED",
    "FACT_IDENTITY_RECHECK",
    "FACT_REQUIRED",
    "ReviewViewFacts",
    "SelectedReviewPaths",
    "SelectedSpans",
    "review_row_facts",
]
