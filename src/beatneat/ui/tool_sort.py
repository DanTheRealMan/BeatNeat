"""Sort a tool's long list of results in steps, so that the window never waits for it (0.9.9)."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from heapq import merge
from typing import Final

from PySide6.QtCore import QCollator

from beatneat.ui.tool_model import ToolRow

# A step sorts, or puts together, this many rows (about 10 ms).
_STEP: Final = 2_000


def cell_text(row: ToolRow, column: int) -> str:
    """What a result is sorted by in this column of the list (0: the check box)."""

    if column == 0:
        return ""
    return row.cells[column - 1] if column <= len(row.cells) else row.why


def sorted_at_once(rows: Sequence[ToolRow], column: int, *, reverse: bool) -> tuple[ToolRow, ...]:
    key = QCollator().sortKey
    return tuple(sorted(rows, key=lambda row: key(cell_text(row, column)), reverse=reverse))


def sorted_in_steps(
    rows: Sequence[ToolRow], column: int, *, reverse: bool
) -> Iterator[tuple[ToolRow, ...] | None]:
    """The order of ``sorted_at_once``, also among equal texts: None after each step but the
    last, which gives all rows."""

    # The keys are made twice: keeping one for each row makes Python clean up its memory in
    # between, half a second at a time.
    key = QCollator().sortKey
    parts = []
    for first in range(0, len(rows), _STEP):
        part = rows[first : first + _STEP]
        parts.append(sorted(part, key=lambda row: key(cell_text(row, column)), reverse=reverse))
        yield None
    ordered: list[ToolRow] = []
    for row in merge(*parts, key=lambda row: key(cell_text(row, column)), reverse=reverse):
        ordered.append(row)
        if len(ordered) % _STEP == 0:
            yield None
    yield tuple(ordered)


__all__ = ["cell_text", "sorted_at_once", "sorted_in_steps"]
