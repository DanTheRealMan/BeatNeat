"""Select all over the Library's paged table, read as a selection of the filter (0.8.34, part SA).

The Library's table holds a page of rows at a time (``InventoryTableModel``). Before 0.8.34,
Select all paged every row of the filter into the table on the GUI thread (146,369 tracks: 6.5
minutes, stalls of up to 34 s), and every handler that showed the selection's size or what it
could do built a ``QModelIndex`` and a path for each selected row (6-22 s per Review click while
every Library row was selected).

:class:`FilterSelection` is "every row of this filter": the rows' ids, paths and the two states
the Library's actions ask about, read in one narrow query on a worker
(:func:`read_filter_selection`). ``LibraryActionsController`` keeps it while every row stays
selected; the table shows its loaded rows selected. The selection's size and rows otherwise come
from its ranges (``table_widgets.selected_row_count`` and ``selected_rows``).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from beatneat.db.engine import SessionFactory
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.library import InventoryFilter
from beatneat.domain.pipeline import FingerprintState, ReviewState

# Review states whose tracks wait in Review (Show in Review acts on them).
_WAITING_IN_REVIEW = frozenset({ReviewState.REQUIRED.value, ReviewState.APPROVED.value})
# Rows handled between two pauses of the worker, and the pause.
_CHUNK = 2_000
_PAUSE_S = 0.002


class SelectionReadStopped(Exception):
    """The Select all the read was for was stopped; nothing is selected."""


@dataclass(frozen=True, slots=True)
class FilterSelection:
    """Every row of one filter, in the table's order (see the module).

    ``model_generation`` is the table's request generation the read was made for: the rows
    stand for the table only while it has not been read again since."""

    inventory_filter: InventoryFilter
    sort_column: int
    descending: bool
    model_generation: int
    ids: tuple[int, ...]
    paths: tuple[Path, ...]
    # The ids of the rows waiting in Review and of the rows not fingerprinted (ready).
    waiting_in_review: frozenset[int]
    not_fingerprinted: frozenset[int]

    @property
    def count(self) -> int:
        return len(self.ids)


def read_filter_selection(
    session_factory: SessionFactory,
    *,
    inventory_filter: InventoryFilter,
    sort_column: int,
    descending: bool,
    model_generation: int,
    stopped: Callable[[], bool] = lambda: False,
) -> FilterSelection:
    """Read every row of ``inventory_filter`` for Select all (on a worker; nothing is written).

    The worker gives the interpreter lock back between chunks of rows, so the GUI thread is
    never kept waiting for it, and ends early (``SelectionReadStopped``) once ``stopped()``."""

    def pause() -> None:
        if stopped():
            raise SelectionReadStopped
        # A short sleep, not ``sleep(0)``: the GUI thread paints a table cell by cell and needs
        # the lock for each; a worker that takes it back at once makes each wait its turn.
        time.sleep(_PAUSE_S)

    with session_factory() as session:
        rows = InventoryRepository(session).list_selection_rows(
            sort_column=sort_column,
            descending=descending,
            inventory_filter=inventory_filter,
            chunk=_CHUNK,
            between_chunks=pause,
        )
    ids: list[int] = []
    paths: list[Path] = []
    waiting: set[int] = set()
    not_ready: set[int] = set()
    ready = FingerprintState.READY.value
    for start in range(0, len(rows), _CHUNK):
        for record_id, path, review_state, fingerprint_state in rows[start : start + _CHUNK]:
            ids.append(record_id)
            paths.append(Path(path))
            if review_state in _WAITING_IN_REVIEW:
                waiting.add(record_id)
            if fingerprint_state != ready:
                not_ready.add(record_id)
        pause()
    return FilterSelection(
        inventory_filter=inventory_filter,
        sort_column=sort_column,
        descending=descending,
        model_generation=model_generation,
        ids=tuple(ids),
        paths=tuple(paths),
        waiting_in_review=frozenset(waiting),
        not_fingerprinted=frozenset(not_ready),
    )


__all__ = ["FilterSelection", "SelectionReadStopped", "read_filter_selection"]
