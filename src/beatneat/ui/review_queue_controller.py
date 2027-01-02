"""Review's queue: reading and drawing its rows, the filters, the apply bar, and moving on.

``ReviewQueueController`` keeps the Review table current:

* **Reading.** The queue is read off the GUI thread in the desktop application
  (``reload_review_queue_in_background``; a read asked for while one runs is read once it ends,
  a generation counter drops stale results) and on it in tests and embedders. While the
  rows shown predate the last write, decisions and writes wait (``review_refresh_holds``).
  0.8.64: the Kept count, your holds and your approval paces are read beside the queue, on
  their own background read (``request_list_facts``), so the rows never wait for them.
* **Drawing and filtering.** Each row's state, path change and flags (``review_item_flags``),
  the state segment, the filters rail and the text filter (0.8.58: ``review_facets``, bit sets
  made off the GUI thread with the index), the counts, the rail's count, the damaged sources.
  0.8.33 (part RA): the read's worker also computes what the rows show
  (``review_queue_index``: cells, flags, filter texts, counts, scope keys) and the table is a
  model over the loaded rows (``ReviewQueueModel``): a load, a filter or a sort no longer builds
  an item per cell on the GUI thread (10 s per Review visit on production), and the counts are
  looked up instead of recomputed per call.
* **The apply bar** applies every approved change not written yet as one batch (through the
  window's batch Apply); Review's keys approve, skip, withdraw and move the selection.
* **Moving on.** After a write or a removal the queue continues at the next proposal
  (``capture_review_continuation``, ``continue_review_after_apply``,
  ``continue_inventory_after_delete``); ``select_review_path`` selects a track's row.

Reading the queue never writes; withdrawing an approval changes only the review decision.
"""

from __future__ import annotations

import heapq
import operator
import os
from collections.abc import Callable, Iterable, Sequence
from contextlib import suppress
from dataclasses import dataclass, replace
from itertools import compress, repeat
from pathlib import Path
from threading import Event
from typing import TYPE_CHECKING, Any, cast

from PySide6.QtCore import QItemSelection, QItemSelectionModel, Qt, QTimer, Signal, Slot
from PySide6.QtWidgets import QLabel, QMessageBox
from sqlalchemy.orm import Session

from beatneat.application.gui_yield import SORT_RUN_ITEMS, note_desktop_activity, pause_for_gui
from beatneat.application.parallel_work import worker_processes
from beatneat.application.review_lists import ReviewListFacts, read_review_list_facts
from beatneat.application.review_pace import BulkReviewPace, ReviewPace, recent_review_paces
from beatneat.application.review_queue_paths import path_change_kinds
from beatneat.application.review_queue_rows import MAX_ROWS as ROWS_REFRESH_LIMIT
from beatneat.application.review_queue_rows import read_queue_rows
from beatneat.application.review_rows import review_item_approved_not_written
from beatneat.application.review_warnings import approval_warnings
from beatneat.db.repositories import InventoryRecord, InventoryRepository, normalize_path
from beatneat.db.review_read_observer import ReviewReadObserver
from beatneat.db.review_repository import IdentificationReviewRepository, ReviewDecisionTarget
from beatneat.db.writer_lease import WriterLeaseUnavailableError
from beatneat.domain.audit_currency import effective_verdict
from beatneat.domain.identification import ReviewQueueItem
from beatneat.domain.library import InventoryFilter
from beatneat.domain.pipeline import ReviewState
from beatneat.domain.playlist_source_filters import PlaylistReviewScope
from beatneat.domain.scope import ScanRoot
from beatneat.domain.source_damage import classify_source_integrity
from beatneat.ui import messages_review
from beatneat.ui import messages_review as decisions
from beatneat.ui import review_messages as words
from beatneat.ui.damaged_sources_panel import DamagedSourceRow
from beatneat.ui.gui_thread_priority import long_lived_build
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.notices import show_notice
from beatneat.ui.review_confidence import review_confidence_threshold, warning_text
from beatneat.ui.review_facets import (
    BITS,
    ReviewDynamic,
    ReviewFacets,
    ReviewQuery,
    bits_at,
    counts_for,
    query_bits,
    sources_of,
    totals_for,
    valid_facets,
)
from beatneat.ui.review_items import (
    REVIEW_QUEUE_SETTINGS,
    REVIEW_REFRESH_HOLD_TEXT,
    SKIP_APPROVED_KEPT_TEXT,
    SKIP_APPROVED_QUESTION,
    ReviewStateFilter,
    review_flag_inputs,
    review_item_has_metadata_changes,
    review_item_has_path_change,
    review_item_path_change_kind,
    skipped_with_approved_text,
)
from beatneat.ui.review_labels import displayed_facets
from beatneat.ui.review_letter_filter import LetterFilter
from beatneat.ui.review_proposal_rows import ReviewProposalRows
from beatneat.ui.review_queue_index import (
    CELL_KEYS,
    REVIEW_COLUMNS,
    STATE_COLUMN,
    ReviewQueueIndex,
    ReviewRowCells,
    ScopeKey,
    build_review_queue_index,
    patched,
    redrawn_for,
    scope_key,
)
from beatneat.ui.review_records import (
    ReviewQueueContinuation,
    ReviewQueueLoad,
    ReviewReloadRequest,
    ReviewSelection,
)
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.table_widgets import first_selected_row, selected_row_count
from beatneat.ui.table_widgets import selected_rows as selected_table_rows
from beatneat.ui.window_controller import WindowController
from beatneat.ui.window_text import (
    friendly_pipeline_label,
    safe_status_error,
)
from beatneat.ui.write_access_question import SameClick

# 0.8.34 (part SA): the desktop application filters Review once typing in the filter box pauses
# this long (each key filtered every loaded row: 120-180 ms per key on production).
_REVIEW_FILTER_TYPING_PAUSE_MS = 150

if TYPE_CHECKING:
    from beatneat.config import UserSettings
    from beatneat.db.engine import SessionFactory
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.writer_lease_controller import WriterLeaseController


_DAMAGED_FILTER = InventoryFilter(pipeline="damaged_source", include_unavailable=False)
# 0.8.33: a background read whose index no longer fits the settings is read again rather than
# indexed on the GUI thread when it has more rows than this.
_SYNC_INDEX_ROWS = 1_000
# 0.8.36: a queue with at least this many rows sorts a column by ranks worked out off the GUI
# thread (fewer sort here in well under 0.1 s).
_ASYNC_SORT_ROWS = 20_000
# 0.8.36: after a change whose rows were patched in, the whole queue is read again (without
# holding Review) once no further change came for this long (a read takes minutes at 200,000
# rows and competes with the window's other reads: one per pause in the work, not per change).
# 0.8.37 (part LE): the setting ``review_queue_reread_seconds`` (this is its default).
_FULL_READ_AFTER_CHANGES_MS = 30_000


def review_apply_hint(lease: WriterLeaseController) -> str:
    """The same writer and confirmation for Review, its Apply bar and Home."""

    hint = lease.review_read_only_hint("apply")
    if hint and lease.tool_server_connected():
        return (
            lease.review_request_blocker()
            or "The background server applies the changes you confirm."
        )
    return hint


def _read_list_facts(
    session: Session, settings: UserSettings
) -> tuple[ReviewListFacts, ReviewPace | None, BulkReviewPace | None]:
    """0.8.58: the Kept count and your holds (``review_lists``), and your approval paces as Home
    shows them, one at a time and bulk (``review_pace``; None while Home's approval pace is
    turned off). A failed read keeps Review working without them.

    0.8.64: the desktop application reads them on their own background read
    (``ReviewQueueController.request_list_facts``), beside the queue's, never inside it: the
    Kept count scans every track (1.1 to 1.4 s of the queue read after a scan of a
    190,660-track synthetic library, plus 0.3 s for the paces), and Review's decisions waited
    for it: Review was ready 1.65 s after the scan, now 0.25 s."""

    from datetime import UTC, datetime

    try:
        facts = read_review_list_facts(session)
    except Exception:  # an older or unreadable database: no Kept count, no holds
        facts = ReviewListFacts()
    pace: ReviewPace | None = None
    bulk: BulkReviewPace | None = None
    if getattr(settings, "home_show_approval_pace", True):
        try:
            paces = recent_review_paces(session, now=datetime.now(UTC), settings=settings)
            pace, bulk = paces.single, paces.bulk
        except Exception:
            pace, bulk = None, None
    return facts, pace, bulk


def _load_review_queue(
    load: ReviewQueueLoad,
    session_factory: SessionFactory,
    observer: ReviewReadObserver,
    *,
    cached: ReviewQueueLoad | None,
    opening_ready: Callable[[ReviewQueueLoad], None] | None,
) -> ReviewQueueLoad:
    """Read and prepare the projection away from the GUI thread."""

    # 0.8.33: no full garbage collection walks the heap while the rows are made, and
    # what the rows show is computed here too, yielding the GIL as it goes. 0.8.34
    # (part SB): the read and the index pause while the GUI thread is busy.
    with long_lived_build():
        previous_by_record = None
        if load.previous and not isinstance(load.previous, ReviewProposalRows):
            previous_by_record = {}
            for item in load.previous:
                pause_for_gui()
                previous_by_record[item.inventory_record_id] = item
        with session_factory() as session:
            version = observer.version(session)
            if (
                cached is not None
                and version is not None
                and cached.database_version == version
                and cached.index is not None
                and cached.index.draws_with(load.settings, load.roots)
                and cached.index.artwork_path == load.artwork_path
            ):
                same = load.with_index(cached.index, cached.damaged, yield_gil=pause_for_gui)
                return replace(same, damaged_rows=cached.damaged_rows, database_version=version)
            repository = IdentificationReviewRepository(session)
            if opening_ready is not None and not load.previous:
                opening = repository.list_opening_queue()
                if opening:
                    preview = load.loaded(opening, yield_gil=pause_for_gui)
                    opening_ready(preview)
            items = repository.list_full_queue(previous_by_record=previous_by_record)
            damaged = read_damaged_source_records(session)
            # 0.8.64: the Kept count, your holds and your approval paces are not read here
            # (``request_list_facts`` reads them beside this read).
            decode = decode_damage_rows(session_factory, damaged)
            if version != observer.version(session):
                version = None  # a write overlapped the reads; do not reuse this result
        # The whole index's fresh rows share the same worker pass for paths and drawing.
        loaded = replace(load, compact=load.compact and len(items) > _SYNC_INDEX_ROWS).loaded(
            items,
            damaged,
            yield_gil=pause_for_gui,
            processes=worker_processes(load.settings),
        )
        loaded = replace(
            loaded,
            damaged_rows=tuple(
                damaged_source_rows(damaged, items, yield_gil=pause_for_gui, decode=decode)
            ),
            database_version=version,
        )
        return loaded


def read_damaged_source_records(
    session: Session, *, between_chunks: Callable[[], object] = pause_for_gui
) -> list[InventoryRecord]:
    """The damaged sources retained for manual review (the Damaged sources tab), by path.
    ``between_chunks`` (0.8.36): as ``InventoryRepository.list_page``'s (on a worker the read
    pauses for a busy GUI thread; on the GUI thread it never pauses)."""

    records: list[InventoryRecord] = []
    offset = 0
    repository = InventoryRepository(session)
    while True:
        page = repository.list_page(
            limit=500,
            offset=offset,
            sort_column=12,
            inventory_filter=_DAMAGED_FILTER,
            between_chunks=between_chunks,
        )
        records.extend(page)
        if len(page) < 500:
            break
        offset += len(page)
    return records


def decode_damage_rows(session_factory: Any, records: Sequence[InventoryRecord]) -> list[Any]:
    """0.8.37 (part RP): the files the Full decode check found damaged (or could not decode) that
    the integrity audit's damaged sources (``records``) do not list
    (``application/decode_damage``)."""

    from beatneat.application.decode_damage import decode_damaged_rows

    return decode_damaged_rows(
        session_factory, exclude={normalize_path(record.path) for record in records}
    )


def damaged_source_rows(
    records: Sequence[InventoryRecord],
    items: Sequence[ReviewQueueItem],
    *,
    yield_gil: Callable[[], object] = pause_for_gui,
    decode: Sequence[Any] = (),
) -> list[DamagedSourceRow]:
    """The Damaged sources tab's rows: each damaged source, with its proposal when it has one.

    0.8.36 (part RB): ``yield_gil`` runs between items (on the queue read's worker it pauses for
    a busy GUI thread; on the GUI thread it never pauses): the read spent 10 s here without
    pausing while a window border was dragged, each frame waiting for the interpreter lock."""

    pause = yield_gil
    proposals: dict[str, ReviewQueueItem] = {}
    for item in items:
        pause()
        if item.damaged_source:
            proposals[normalize_path(Path(item.path))] = item
    rows = []
    for record in records:
        pause()
        proposal = proposals.get(normalize_path(record.path))
        rows.append(
            DamagedSourceRow(
                path=record.path,
                artist=record.artist,
                title=record.title,
                album=record.album,
                findings=classify_source_integrity(*effective_verdict(record)).findings,
                proposal=None
                if proposal is None
                else f"{proposal.proposed_artist} - {proposal.proposed_title} "
                f"({friendly_pipeline_label(proposal.review_state)})",
            )
        )
    # 0.8.37 (part RP): what the Full decode check found, each line saying so.
    for entry in decode:
        pause()
        proposal = proposals.get(normalize_path(entry.path))
        rows.append(
            DamagedSourceRow(
                path=entry.path,
                artist=entry.artist,
                title=entry.title,
                album=entry.album,
                findings=tuple(entry.findings),
                proposal=None
                if proposal is None
                else f"{proposal.proposed_artist} - {proposal.proposed_title} "
                f"({friendly_pipeline_label(proposal.review_state)})",
            )
        )
    return rows


def _differing_columns(
    cells: Sequence[ReviewRowCells],
    index_cells: Sequence[ReviewRowCells],
    *,
    yield_gil: Callable[[], None] | None = None,
) -> frozenset[int]:
    """The columns whose texts differ between kept drawn ``cells`` and the index's (0.8.36:
    the selected row's live State, a row drawn for other settings); every column when the two
    do not line up."""

    if len(cells) != len(index_cells):
        return frozenset(range(REVIEW_COLUMNS))
    differing: set[int] = set()
    for kept, new in zip(cells, index_cells, strict=True):
        if yield_gil is not None:
            yield_gil()
        if kept is new or kept[CELL_KEYS] == new[CELL_KEYS]:
            continue
        differing.update(
            column
            for column in range(REVIEW_COLUMNS)
            if kept[CELL_KEYS][column] != new[CELL_KEYS][column]
        )
    return frozenset(differing)


@dataclass(frozen=True, slots=True)
class _ReviewFilter:
    """What the visible rows depend on besides the index (0.8.58): the state, the search
    terms, the rail's chosen facets, the rows you skipped (their record ids), the tracks held by
    you (their inventory record ids) and the confidence threshold (a whole percent)."""

    state: str = "all"
    terms: tuple[str, ...] = ()
    facets: frozenset[str] = frozenset()
    skipped: frozenset[int] = frozenset()
    held: frozenset[int] = frozenset()
    threshold: int = 85
    letters: int = 0
    letter_index: int | None = None
    research: tuple[Path, ...] = ()

    @property
    def simple(self) -> bool:
        """A state of the index's own lists and no facet: the lists filter (as before 0.8.58)."""

        return (
            not self.research
            and not self.facets
            and self.state in {"all", "decide", "applied"}
            and not (self.state == "decide" and self.skipped)
        )


def _search_sources(index: ReviewQueueIndex, terms: tuple[str, ...]) -> list[int] | None:
    """Every row the search terms match, in queue order (None: no terms)."""

    if not terms:
        return None
    candidates: list[int] | range = range(len(index.items))
    texts = index.search_texts
    for term in terms:
        found: list[int] = []
        for offset in range(0, len(candidates), 4096):
            group = candidates[offset : offset + 4096]
            found.extend(
                compress(group, map(operator.contains, map(texts.__getitem__, group), repeat(term)))
            )
            if offset:
                pause_for_gui()
        candidates = found
    return list(candidates)


def _review_dynamic(
    index: ReviewQueueIndex, spec: _ReviewFilter, search: list[int] | None
) -> ReviewDynamic:
    """The bit sets ``spec`` needs beyond the index's facets."""

    rows = len(index.items)
    held = 0
    if spec.held:
        by_record = index.position_by_record()
        held = bits_at((by_record[record] for record in spec.held if record in by_record), rows)
    skipped = 0
    if spec.skipped:
        by_key = index.position_by_record()
        skipped = bits_at((by_key[key] for key in spec.skipped if key in by_key), rows)
    if spec.research:
        scoped = index.sources_at_absolute(spec.research)
        if search is None:
            search = list(scoped)
        else:
            wanted = set(scoped)
            search = [i for i in search if i in wanted]
    return ReviewDynamic(
        threshold_percent=spec.threshold,
        held=held,
        letters=spec.letters if spec.letter_index == id(index) else 0,
        skipped=skipped,
        search=None if search is None else bits_at(search, rows),
    )


def _filter_review_rows(
    index: ReviewQueueIndex,
    state: str | _ReviewFilter,
    terms: tuple[str, ...] = (),
    previous_matches: list[int] | None = None,
) -> list[int]:
    """The visible queue sources, using the same filter for reads and keystrokes. 0.8.58: a
    filter with facets (or the Skipped and Kept states) combines the index's bit sets."""

    spec = state if isinstance(state, _ReviewFilter) else _ReviewFilter(state, terms)
    state, terms = spec.state, spec.terms
    if not spec.simple:
        if state == "kept":
            return []  # kept tracks left the queue: their list is Kept's own
        facets = index.facets(yield_gil=pause_for_gui if _in_worker() else None)
        search = (
            previous_matches
            if previous_matches is not None and terms
            else _search_sources(index, terms)
        )
        dynamic = _review_dynamic(index, spec, search)
        return sources_of(query_bits(facets, ReviewQuery(state, spec.facets, terms), dynamic))
    if previous_matches is None:
        candidates: list[int] | range = range(len(index.items))
        wanted = {
            "applied": index.applied,
            "decide": index.decide,
            "approved": index.awaits_apply,
        }.get(state)
        if wanted is not None:
            candidates = list(compress(candidates, wanted))
    else:
        candidates = previous_matches
    texts = index.search_texts
    for term in terms:
        candidates = list(
            compress(
                candidates,
                map(operator.contains, map(texts.__getitem__, candidates), repeat(term)),
            )
        )
    return list(candidates)


def _in_worker() -> bool:
    import threading

    return threading.current_thread() is not threading.main_thread()


@dataclass(frozen=True, slots=True)
class _ReviewDraw:
    visible_count: int
    rows: list[int]
    cells: list[ReviewRowCells]
    stale_columns: frozenset[int]
    sorted_by: tuple[int, Qt.SortOrder] | None
    restore_by_key: dict[str, int]
    valid_rows: bool
    update_in_place: bool
    keep_model: bool
    row_positions: dict[int, int] | None = None


def _published_rows(items: Sequence[ReviewQueueItem]) -> Sequence[ReviewQueueItem]:
    return items if isinstance(items, ReviewProposalRows) else list(items)


def _sort_review_rows(
    rows: Sequence[int], cells: Sequence[ReviewRowCells], column: int, descending: bool
) -> list[int]:
    """Sort displayed keys stably, yielding between small pieces of work."""

    if column == STATE_COLUMN:
        # State has a fixed vocabulary. Collect equal keys in the old display order,
        # then emit the groups by key.
        groups: dict[bytes, list[int]] = {}
        for source in rows:
            pause_for_gui()
            key = cells[source][CELL_KEYS][column]
            group = groups.get(key)
            if group is None:
                groups[key] = [source]
            else:
                group.append(source)
        return [source for key in sorted(groups, reverse=descending) for source in groups[key]]

    def cell_key(source: int) -> bytes:
        return cells[source][CELL_KEYS][column]

    runs = []
    for start in range(0, len(rows), SORT_RUN_ITEMS):
        pause_for_gui()
        runs.append(sorted(rows[start : start + SORT_RUN_ITEMS], key=cell_key, reverse=descending))
    ordered = []
    for source in heapq.merge(*runs, key=cell_key, reverse=descending):
        pause_for_gui()
        ordered.append(source)
    return ordered


def _prepare_review_draw(
    index: ReviewQueueIndex,
    *,
    visible: Sequence[int],
    old_rows: list[int],
    previous_cells: Sequence[ReviewRowCells],
    previous_list: Sequence[ReviewQueueItem],
    previous_index: ReviewQueueIndex | None,
    unchanged_draw: bool,
    previous_sort: tuple[int, Qt.SortOrder] | None,
    sort: tuple[int, bool] | None = None,
    in_worker: bool = False,
) -> _ReviewDraw:
    """Prepare everything the drawing and its sort need from Python row data alone."""
    key = os.path.normcase
    # 0.7.80: rows are matched by their paths' case-folded text, as ``Path`` equality on
    # Windows matches them (hashing ~160,000 ``Path`` objects took ~2 s per production draw).
    valid_rows = bool(old_rows) and min(old_rows) >= 0 and max(old_rows) < len(previous_list)
    # 0.8.33: row counts further apart than a patch bridges are a rebuild: the shown rows'
    # keys are then needed only for the selection (a filter keystroke over 81,000 rows).
    matchable = abs(len(old_rows) - len(visible)) <= max(64, len(old_rows) // 10)

    # A path-preserving patch shares its keys and lookups with the preceding index.
    aligned = previous_index is not None and (
        previous_index.keys is index.keys or previous_index.keys == index.keys
    )
    all_rows = len(visible) == len(index.items)
    fast_match = aligned and valid_rows and all_rows and len(old_rows) == len(index.items)
    by_key = index.source_by_key(yield_gil=pause_for_gui if in_worker else None)
    fast_match = fast_match and len(by_key) == len(visible)
    old_keys: list[str] = []
    if not fast_match and valid_rows and matchable:
        old_keys = (
            list(map(previous_index.keys.__getitem__, old_rows))
            if previous_index is not None
            else [key(previous_list[source].path) for source in old_rows]
        )
    fresh_by_key: dict[str, int] = (
        {}
        if not matchable
        else by_key
        if all_rows
        else {index.keys[source]: source for source in visible}
    )
    # Where a selected path's row is now (a filtered-out row has none after the reset).
    restore_by_key = fresh_by_key if matchable else by_key
    old_key_set = set(old_keys)
    update_in_place = fast_match or bool(
        old_keys
        and len(old_keys) == len(visible)
        and len(fresh_by_key) == len(visible)
        and old_key_set == fresh_by_key.keys()
    )
    patch_in_place = False
    if (
        not update_in_place
        and old_keys
        and len(old_key_set) == len(old_keys)
        and len(fresh_by_key) == len(visible)
    ):
        removed = sum(1 for path in old_keys if path not in fresh_by_key)
        added = sum(1 for source in visible if index.keys[source] not in old_key_set)
        patch_in_place = removed + added <= max(64, len(old_keys) // 10)

    # The drawn row of a row unchanged since the last draw is kept (it may show the
    # selected row's exact live State).
    cells: list[ReviewRowCells]
    unchanged = index.unchanged if index.previous is previous_list else None
    all_kept = False
    # 0.8.36: whether drawn cells were kept (then the columns whose texts differ from the
    # index's do not sort by its ranks).
    merged = False
    if (
        update_in_place
        and unchanged_draw
        and aligned
        and len(visible) == len(index.items)
        and (unchanged is not None or index.same_items(previous_list))
    ):
        # Every row is kept where it was: its drawn cells unless it changed.
        old_cells = previous_cells
        if unchanged is None:
            cells = list(old_cells)
            all_kept = True
        else:
            cells = [
                old if same else new
                for old, new, same in zip(old_cells, index.cells, unchanged, strict=True)
            ]
            all_kept = all(unchanged)
        merged = True
    elif (update_in_place or patch_in_place) and unchanged_draw:
        cells = list(index.cells)
        old_source_by_key = by_key if fast_match else dict(zip(old_keys, old_rows, strict=True))
        same_snapshot = (
            previous_index is not None
            and index.items is previous_index.items
            and previous_list is previous_index.items
        )
        previous_by_key: dict[str, ReviewQueueItem] | None = None
        old_cells = previous_cells
        for source in visible:
            path_key = index.keys[source]
            old_source = old_source_by_key.get(path_key)
            if old_source is None:
                continue
            if unchanged is not None:
                same = unchanged[source]
            elif same_snapshot:
                same = True
            else:
                if previous_by_key is None:
                    previous_by_key = (
                        dict(zip(previous_index.keys, previous_list, strict=True))
                        if previous_index is not None
                        else {key(item.path): item for item in previous_list}
                    )
                before = previous_by_key.get(path_key)
                fresh = index.items[source]
                same = before is fresh or before == fresh
            if same and 0 <= old_source < len(old_cells):
                cells[source] = old_cells[old_source]
                merged = True
    else:
        cells = list(index.cells)
    new_rows = (
        (old_rows if aligned else [fresh_by_key[path] for path in old_keys])
        if update_in_place
        else visible
        if isinstance(visible, list)
        else list(visible)
    )
    # Nothing moved and nothing was drawn again: the rows are still in their sort's order.
    # 0.8.36: neither when a redraw for other settings left the sorted column's texts as
    # they were (``changed_columns``: the State and Duration texts of a naming setting).
    redrawn_columns = (
        index.changed_columns
        if index.previous is previous_list and index.changed_columns is not None
        else None
    )
    sorted_by = (
        previous_sort
        if update_in_place
        and aligned
        and (
            all_kept
            or (
                redrawn_columns is not None
                and previous_sort is not None
                and previous_sort[0] not in redrawn_columns
            )
        )
        else None
    )

    keep_model = all_kept and new_rows == old_rows and cells == previous_cells
    if in_worker and sort is not None:
        column, descending = sort
        order = Qt.SortOrder.DescendingOrder if descending else Qt.SortOrder.AscendingOrder
        if (previous_sort if keep_model else sorted_by) != (column, order):
            new_rows = _sort_review_rows(new_rows, cells, column, descending)
            sorted_by = (column, order)
            keep_model = False

    stale_columns = (
        _differing_columns(cells, index.cells, yield_gil=pause_for_gui if in_worker else None)
        if merged and not keep_model
        else frozenset()
    )
    row_positions = None
    if in_worker and not keep_model:
        row_positions = {}
        for row, source in enumerate(new_rows):
            pause_for_gui()
            row_positions[source] = row
    return _ReviewDraw(
        len(visible),
        new_rows,
        cells,
        stale_columns,
        sorted_by,
        restore_by_key,
        valid_rows,
        update_in_place,
        keep_model,
        row_positions,
    )


@dataclass(frozen=True, slots=True)
class _ReviewDrawRequest:
    index: ReviewQueueIndex
    current: Callable[[], bool]
    publish: Callable[[ReviewQueueIndex, _ReviewDraw], None]


@dataclass(frozen=True, slots=True)
class _ReviewDrawBasis:
    previous_items: Sequence[ReviewQueueItem]
    previous_index: ReviewQueueIndex | None
    rows: list[int]
    cells: list[ReviewRowCells]
    revision: int
    stamp: tuple[object, ...]
    unchanged_draw: bool
    previous_sort: tuple[int, Qt.SortOrder] | None
    filter_state: _ReviewFilter
    terms: tuple[str, ...]
    sort: tuple[int, bool] | None
    scope: ScopeKey


class ReviewQueueController(WindowController):
    """Reads, draws and filters Review's queue, runs its apply bar and moves the selection on."""

    _opening_page_ready = Signal(object)

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        # 0.8.33 (part RA): what the loaded rows show (``_index``, for the exact list
        # ``_index_list``), and the damaged sources the last background read found.
        self._index: ReviewQueueIndex | None = None
        self._index_list: Sequence[ReviewQueueItem] | None = None
        self._flags_index: ReviewQueueIndex | None = None
        self._damaged_records: list[InventoryRecord] | None = None
        self._shown_damaged_rows: list[DamagedSourceRow] | None = None
        self._loaded_damaged_rows: (
            tuple[Sequence[ReviewQueueItem], list[DamagedSourceRow]] | None
        ) = None
        self._review_pending_counts: dict[str, int] = {}
        self._review_path_kinds: dict[str, tuple[ReviewQueueItem, str]] = {}
        self._review_path_kinds_stamp: tuple[object, ...] | None = None
        self._review_queue_runner = TaskRunner(self._window)
        self._review_queue_runner.succeeded.connect(self._on_review_queue_loaded)
        self._review_queue_runner.failed.connect(self._on_review_queue_load_failed)
        self._opening_page_ready.connect(
            self._on_opening_page_ready, Qt.ConnectionType.QueuedConnection
        )
        self._showing_opening_page = False
        self._review_queue_generation = 0
        self.first_load_settled = Event()
        self._review_queue_read_generation = 0
        self._review_queue_reload_pending = False
        self._running_read_settings: UserSettings | None = None
        self._published_queue_read: ReviewQueueLoad | None = None
        self._review_read_observer = ReviewReadObserver()
        self._letter_filter = LetterFilter(self)
        self._letter_filter.changed.connect(self._on_letter_filter_read)
        # 0.7.80: the actions' refreshes waiting for the next current read, and whether the rows
        # shown predate the last change (Review's decisions and writes wait until they do not).
        self._review_reload_requests: list[ReviewReloadRequest] = []
        self._write_hold = False
        self._review_flags: dict[str, tuple[ReviewQueueItem, bool, bool]] = {}
        self._review_flags_stamp: tuple[tuple[object, ...], tuple[Path, ...]] | None = None
        # What the drawn rows were drawn with, and a token that stops a chunked fill (0.7.74).
        self._review_rows_drawn_with: tuple[object, ...] | None = None
        self._review_fill_token = 0
        # 0.8.34 (part SA): the filter box filters once typing pauses (desktop application),
        # and the last filter's rows: the index, state and terms they were found for. A query
        # that only grows narrows them instead of scanning every loaded row again.
        self._review_filter_typing = QTimer(self)
        self._review_filter_typing.setSingleShot(True)
        self._review_filter_typing.setInterval(_REVIEW_FILTER_TYPING_PAUSE_MS)
        self._review_filter_typing.timeout.connect(self._apply_review_filter)
        self._visible_found: tuple[ReviewQueueIndex, str, tuple[str, ...], list[int]] | None = None
        # 0.8.58 (Review option D): the rail's chosen facets, the rows skipped in this session
        # (their path keys), the Kept count and the holds a queue read found, your approval pace
        # (Home's figure), and the last search's every matching row (narrowed as typing grows).
        self._facet_filters: frozenset[str] = frozenset()
        self._research: tuple[Path, ...] = ()
        self._research_state = "decide"
        self._skipped_ids: set[int] = set()
        self._last_skip: tuple[int, ...] = ()
        # The view (state, rail filters, search terms) the rows shown were filtered for.
        self._shown_view: tuple[object, ...] | None = None
        self._list_facts = ReviewListFacts()
        self._pace: ReviewPace | None = None
        self._bulk_pace: BulkReviewPace | None = None
        # 0.8.64: the desktop reads those three on their own background read, started with
        # each queue read (``request_list_facts``); the figures shown stay until a newer read
        # lands, and a read an older request started never replaces them (by generation).
        self._list_facts_runner = TaskRunner(self._window)
        self._list_facts_runner.succeeded.connect(self._on_list_facts_read)
        self._list_facts_generation = 0
        self._list_facts_after_change = False
        self._search_found: tuple[ReviewQueueIndex, tuple[str, ...], list[int] | None] | None = None
        # 0.8.36 (part RA): the loaded rows drawn again for saved naming, path or Duration
        # settings, off the GUI thread (``redraw_for_settings``); Review's decisions and writes
        # wait while the rows shown were drawn with the settings before.
        self._review_redraw_runner = TaskRunner(self._window)
        self._review_redraw_runner.succeeded.connect(self._on_review_redrawn)
        self._review_redraw_runner.failed.connect(self._on_review_redraw_failed)
        self._review_redraw_generation = 0
        self._review_redraw_pending = False
        self._review_redraw_again = False
        self._redraw_inputs: tuple[Sequence[ReviewQueueItem], tuple[object, ...]] | None = None
        # 0.8.36: a column's sort ranks worked out off the GUI thread when a header is clicked
        # on a large queue (the rows keep their order until they arrive).
        self._review_sort_runner = TaskRunner(self._window)
        self._review_sort_runner.succeeded.connect(self._on_review_sort_ready)
        self._review_sort_runner.failed.connect(self._on_review_sort_failed)
        self._review_sort_wanted: tuple[ReviewQueueIndex, int, bool] | None = None
        # 0.8.36: after a change, the rows of the files it changed are read again and patched in
        # (``_start_rows_refresh``); the whole queue is read again once changes pause.
        self._review_rows_runner = TaskRunner(self._window)
        self._review_rows_runner.succeeded.connect(self._on_review_rows_read)
        self._review_rows_runner.failed.connect(self._on_review_rows_failed)
        self._filter_runner = TaskRunner(self._window, asked=False)
        self._filter_runner.succeeded.connect(self._filter_ready)
        self._filter_runner.failed.connect(self._filter_failed)
        self._review_draw_runner = TaskRunner(self._window)
        self._review_draw_runner.succeeded.connect(self._on_review_draw_ready)
        self._review_draw_runner.failed.connect(self._on_review_draw_failed)
        self._review_draw_request: _ReviewDrawRequest | None = None
        self._review_draw_running: _ReviewDrawRequest | None = None
        self._rows_refresh_generation = 0
        self._rows_refresh_paths: dict[str, Path] = {}
        self._rows_refresh_records: set[int] = set()
        self._rows_refresh_again = False
        self._full_read_timer = QTimer(self)
        self._full_read_timer.setSingleShot(True)
        self._full_read_timer.setInterval(_FULL_READ_AFTER_CHANGES_MS)
        self._full_read_timer.timeout.connect(self._read_whole_queue_after_changes)

    def shutdown(self) -> None:
        self._review_filter_typing.stop()
        self._full_read_timer.stop()
        self._review_draw_request = self._review_draw_running = None
        self._review_queue_generation += 1
        self._review_reload_requests.clear()
        self._published_queue_read = None
        self._review_sort_wanted = None
        self._letter_filter.close()
        self._review_read_observer.close()
        for runner in (
            self._review_queue_runner,
            self._review_redraw_runner,
            self._review_sort_runner,
            self._review_rows_runner,
            self._review_draw_runner,
            self._filter_runner,
        ):
            runner.discard()
        # 0.8.64: a list facts read still running reports nowhere, and the window waits briefly
        # for its thread (the window's release waits for or parks a longer one, as for any read).
        self._list_facts_generation += 1
        self._list_facts_runner.close()

    @property
    def _review_rows_predate_write(self) -> bool:
        """Whether the rows shown predate the last change (0.7.80): a write's refresh is being
        read, or (0.8.36) the rows are being drawn again for saved settings. Review's decisions
        and writes wait while it holds (``review_refresh_holds``)."""

        return self._write_hold or self._review_redraw_pending or self._showing_opening_page

    @_review_rows_predate_write.setter
    def _review_rows_predate_write(self, value: bool) -> None:
        self._write_hold = value

    def show_research(self, paths: tuple[Path, ...], *, state: str = "decide") -> None:
        """A removable path filter, also applied to rows that arrive after the handoff."""
        self.clear_review_filters()
        self._window.review_workspace.reveal_proposals()
        self._research = paths
        self._research_state = state
        self._show_filter_chips()
        self.set_review_state_filter(state)

    def _show_filter_chips(self) -> None:
        chips = list(displayed_facets(self._facet_filters))
        if self._research:
            name = (
                words.LOST_APPROVALS_NAME
                if self._research_state == "approved"
                else words.TOOLS_CATALOG_RESEARCH_NAME
            )
            chips.insert(0, ("research", name()))
        self._window.review_page.review_filter_chip_row.set_filters(chips)

    def show_whole_state(self, key: str) -> None:
        """0.9.11: every proposal of one state. A number of the whole queue led here (Library's
        "to review", "Show 12" beside Apply), so a search or filter chosen earlier ends."""

        self.clear_review_filters()
        self.set_review_state_filter(key)

    def choose_review_state(self, key: str) -> None:
        """0.9.11: the state segment. It counts within the songs that Research handed over, so
        another state stays within them too (their chip ends that)."""

        self.set_review_state_filter(key, keep_research=True)

    def set_review_state_filter(self, key: str, *, keep_research: bool = False) -> None:
        """Show the proposals of one state (0.8.58: the state segment's To decide, Approved,
        Applied, Kept and Skipped; ``all``: none chosen). Kept shows its own list: the kept
        tracks left the queue."""

        if key not in {"all", "decide", "approved", "applied", "kept", "skipped"}:
            return
        if key != self._research_state and self._research and not keep_research:
            self._research = ()
            self._show_filter_chips()
        returning = self._window._review_state_filter == "kept" and key != "kept"
        self._window._review_state_filter = cast(ReviewStateFilter, key)
        self._window.review_workspace.filter_chips.set_current(key)
        page = self._window.review_page
        tabs = getattr(page, "review_queue_tabs", None)
        if tabs is not None:
            from beatneat.ui.review_page import KEPT_PAGE, PROPOSALS_PAGE

            wanted = KEPT_PAGE if key == "kept" else PROPOSALS_PAGE
            if tabs.currentIndex() != wanted:
                tabs.setCurrentIndex(wanted)
        if returning:
            self.show_review_filter_change()
        else:
            self._apply_review_filter()

    @Slot(str, str)
    def undo_keep(self, name: str, decision_id: str) -> None:
        window = self._window
        status = window.review_page.review_kept_view.status_label
        path = Path(name)
        if self.review_refresh_holds(status):
            return
        if window._background_processing_conflicts((path,)) or window._has_active_job(
            ignore_identification=True, ignore_library_processing=True
        ):
            status.setText(decisions.KEEP_BUSY())
            return
        if window.writer_lease_controller.refuse_review_change(
            decisions.UNDO_KEEP(), decisions.UNDO_KEEP(), status.setText, ask=True
        ):
            return
        try:
            with window._session_factory.begin() as session:
                if not IdentificationReviewRepository(session).withdraw_keep(path, decision_id):
                    status.setText(decisions.KEEP_CHANGED())
                    return
        except (ValueError, WriterLeaseUnavailableError):
            status.setText(decisions.KEEP_CHANGED())
            return
        # A one-row refresh defers the full list counts. The committed withdrawal
        # removed exactly one keep, so show that change with the returning proposal.
        self._list_facts = replace(self._list_facts, kept=max(0, self._list_facts.kept - 1))
        window.inventory_model.reload()
        self.set_review_state_filter("decide")
        self.reload_review_queue(changed_paths=(path,), then=lambda: self.select_review_path(path))
        window.review_page.review_action_status.setText(decisions.DECISION_UNDONE())

    # -- the filters rail (0.8.58) ------------------------------------------------------------

    @property
    def review_facets(self) -> frozenset[str]:
        """The rail's chosen entries (their internal keys)."""

        return self._facet_filters

    def has_review_filters(self) -> bool:
        """Whether a search, a state or a rail filter hides proposals."""

        return (
            bool(self._window.review_page.review_search_box.text().strip())
            or self._window._review_state_filter != "all"
            or bool(self._facet_filters)
        )

    @Slot(str, bool)
    def toggle_review_facet(self, key: str, chosen: bool) -> None:
        """Choose or drop one rail entry (a chip's ✕ drops it)."""

        if key == "research":
            self._research = ()
        facets = set(self._facet_filters)
        if chosen:
            facets.add(key)
        else:
            facets.discard(key)
        self.set_review_facets(facets)

    def set_review_facets(self, keys: frozenset[str] | set[str]) -> None:
        """Filter by these rail entries (AND across groups, OR within one)."""

        self._facet_filters = valid_facets(keys)
        if not self._window._user_settings.review_garbled_letters:
            self._facet_filters -= {"issue:letters"}
        page = self._window.review_page
        page.review_filters_rail.set_active(self._facet_filters)
        self._show_filter_chips()
        if page.review_queue_tabs.currentIndex() != 0:
            page.show_proposals_list()
        self.show_review_filter_change()

    def confidence_threshold_percent(self) -> int:
        """The confidence threshold the words and Low confidence use, as a whole percent (the
        one Why this proposal names)."""

        return round(review_confidence_threshold(self._window._user_settings) * 100)

    def confidence_word(self, fraction: float) -> str:
        """The Confidence column's word: as Why this proposal says it."""

        return (
            words.CONFIDENT()
            if fraction * 100 + 1e-9 >= self.confidence_threshold_percent()
            else words.NEEDS_REVIEW()
        )

    def _review_filter_spec(self) -> _ReviewFilter:
        return _ReviewFilter(
            state=self._window._review_state_filter,
            terms=tuple(self._window.review_page.review_search_box.text().casefold().split()),
            facets=self._facet_filters,
            skipped=frozenset(self._skipped_ids),
            held=self._list_facts.held,
            letter_index=id(self._index) if "issue:letters" in self._facet_filters else None,
            letters=(
                self._letter_filter.bits(
                    self._index, self._review_queue_generation, self._window._user_settings
                )
                or 0
            )
            if "issue:letters" in self._facet_filters
            else 0,
            threshold=self.confidence_threshold_percent(),
            research=self._research,
        )

    def playlist_filter(self) -> PlaylistReviewScope:
        """Capture the Review filters whose rows are already shown."""
        state, facets, terms = self._shown_view or self._view_inputs()
        skipped = (
            tuple(
                item.inventory_record_id
                for item in self.review_queue_index().items
                if item.inventory_record_id in self._skipped_ids
            )
            if state == "skipped"
            else ()
        )
        if len(skipped) > 5_000:
            raise ValueError(
                "The Skipped filter has too many entries for a saved playlist recipe. "
                "Select individual tracks or clear some skipped marks."
            )
        return PlaylistReviewScope.model_validate(
            {
                "state": state,
                "facets": tuple(sorted(cast("frozenset[str]", facets))),
                "terms": terms,
                "threshold": self.confidence_threshold_percent(),
                "skipped_ids": skipped,
            }
        )

    def _view_inputs(self) -> tuple[object, ...]:
        return (
            self._window._review_state_filter,
            self._facet_filters,
            tuple(self._window.review_page.review_search_box.text().casefold().split()),
        )

    def _facets_for(self, index: ReviewQueueIndex) -> ReviewFacets:
        return index.facets()

    def _search_sources_for(
        self, index: ReviewQueueIndex, terms: tuple[str, ...]
    ) -> list[int] | None:
        """Every row the terms match (remembered; a query that only grows narrows the last)."""

        found = self._search_found
        if found is not None and found[0] is index and found[1] == terms:
            return found[2]
        result: list[int] | None
        if not terms:
            result = None
        elif (
            found is not None
            and found[0] is index
            and found[2] is not None
            and found[1]
            and all(any(old in new for new in terms) for old in found[1])
        ):
            texts = index.search_texts
            candidates = found[2]
            for term in terms:
                candidates = list(
                    compress(
                        candidates,
                        map(operator.contains, map(texts.__getitem__, candidates), repeat(term)),
                    )
                )
            result = candidates
        else:
            result = _search_sources(index, terms)
        self._search_found = (index, terms, result)
        return result

    def review_rail_counts(self) -> dict[str, int]:
        """Every rail entry's and state's count under the current filters (milliseconds: bit
        sets of the loaded rows' index, made off the GUI thread)."""

        return self._rail_counts()[0]

    def _rail_counts(self) -> tuple[dict[str, int], dict[str, int]]:
        """The counts under the current filters, and each entry's count over the whole list
        shown (whether the rail leaves it out)."""

        index = self.review_queue_index()
        spec = self._review_filter_spec()
        facets = self._facets_for(index)
        dynamic = _review_dynamic(index, spec, self._search_sources_for(index, spec.terms))
        dynamic = replace(
            dynamic,
            letters=self._letter_filter.bits(
                index, self._review_queue_generation, self._window._user_settings
            )
            or 0,
        )
        counts = counts_for(facets, ReviewQuery(spec.state, spec.facets, spec.terms), dynamic)
        counts["state:kept"] = self._list_facts.kept
        return counts, totals_for(facets, dynamic, spec.state)

    def _show_rail_counts(self) -> None:
        page = self._window.review_page
        rail = getattr(page, "review_filters_rail", None)
        if rail is None:
            return
        settings = self._window._user_settings
        index = self.review_queue_index()
        self._letter_filter.request(
            index,
            self._review_queue_generation,
            settings,
            self._window._session_factory,
            self._review_read_observer,
        )
        if not settings.review_garbled_letters and "issue:letters" in self._facet_filters:
            self._facet_filters -= {"issue:letters"}
            rail.set_active(self._facet_filters)
            self._show_filter_chips()
            self._review_filter_typing.start()
        rail.set_letter_count(
            settings.review_garbled_letters,
            self._letter_filter.bits(index, self._review_queue_generation, settings),
            failed=self._letter_filter.failed,
        )
        counts, totals = self._rail_counts()
        rail.set_counts(counts, totals, self._window._review_state_filter)
        self._window.review_workspace.filter_chips.set_counts(counts)

    def refresh_letter_filter(self) -> None:
        """A saved preference can change the proof without changing the queue itself."""

        if self._index is None or self._showing_opening_page:
            return
        self._show_rail_counts()
        if "issue:letters" in self._facet_filters:
            self.show_review_filter_change()

    @Slot()
    def _on_letter_filter_read(self) -> None:
        if self._showing_opening_page:
            return
        if "issue:letters" in self._facet_filters and self._review_draw_request is None:
            self.show_review_queue(self._window._review_items)
        else:
            self._show_rail_counts()

    def _show_progress(self) -> None:
        workspace = self._window.review_workspace
        progress = getattr(workspace, "progress", None)
        if progress is None:
            return
        counts = self.review_state_counts()
        total = int(counts.get("all", 0)) + self._list_facts.kept
        progress.setVisible(total > 0)
        decided = total - int(counts.get("decide", 0))
        pace, bulk = self._pace, self._bulk_pace
        home = getattr(self._window, "home_workspace", None)
        if pace is None and bulk is None and home is not None:
            pace = getattr(home, "_approval_pace", None)
            bulk = getattr(home, "_bulk_approval_pace", None)
        shown = self._window._user_settings.home_show_approval_pace
        # 0.8.58: both of Home's figures; the bulk one where a bulk action applies.
        progress.set_progress(
            decided,
            total,
            pace.seconds_per_decision if pace is not None and shown else None,
            bulk if shown else None,
        )

    @property
    def _skipped(self) -> set[str]:
        """Current paths of the skipped records, including after Rename and Undo."""
        index = self.review_queue_index()
        positions = index.position_by_record()
        return {index.keys[positions[key]] for key in self._skipped_ids if key in positions}

    def mark_skipped(self, paths: Sequence[Path]) -> None:
        """Paths skipped in this session (the state segment's Skipped)."""

        index = self.review_queue_index()
        self._last_skip = tuple(
            index.items[position].inventory_record_id
            for position in index.sources_at_absolute(paths)
        )
        self._skipped_ids.update(self._last_skip)

    def _take_skip_back(self, items: Sequence[ReviewQueueItem]) -> bool:
        """U after S: the selected skipped proposals, else those skipped last, wait again."""

        index = self.review_queue_index()
        positions = index.position_by_record()
        chosen = [
            Path(item.path) for item in items if item.inventory_record_id in self._skipped_ids
        ] or [Path(index.items[positions[key]].path) for key in self._last_skip if key in positions]
        self._last_skip = ()
        if not chosen:
            return False
        self._skipped_ids.difference_update(
            index.items[position].inventory_record_id
            for position in index.sources_at_absolute(chosen)
        )
        self._after_skip(0)
        self.select_review_paths(tuple(path.absolute() for path in chosen))
        self._window.review_page.review_action_status.setText(
            words.REVIEW_SKIP_TAKEN_BACK(n=len(chosen))
        )
        return True

    @Slot()
    def skip_selected_proposals(self) -> None:
        """The bulk bar's Skip N: the selected proposals wait under Skipped, and the next
        proposal below them that needs a decision is selected.

        0.8.62: an approved proposal not written yet is not skipped (Skip never kept it out of
        the next Apply; Undo the decision does): the bar says how many were skipped and how many
        are approved, and the approved ones stay selected for Undo the decision (U)."""

        page = self._window.review_page
        rows = selected_table_rows(page.review_table.selectionModel())
        if not rows:
            return
        paths = []
        approved: list[Path] = []
        for row in rows:
            with suppress(IndexError):
                item = self.review_item_at_row(row)
                if review_item_approved_not_written(item):
                    approved.append(Path(item.path))
                else:
                    paths.append(Path(item.path))
        if not approved:
            self.mark_skipped(paths)
            self._skip_after(rows[-1], len(paths))
            return
        self.mark_skipped(paths)
        if paths:
            self._after_skip(len(paths))
            # The approved ones stay selected, ready for Undo the decision.
            self.select_review_paths(tuple(path.absolute() for path in approved))
        page.review_action_status.setText(skipped_with_approved_text(len(paths), len(approved)))

    def _skip_after(self, start: int, skipped: int) -> None:
        page = self._window.review_page
        total = page.review_model.rowCount()
        for row in range(start + 1, total):
            item = self.review_item_at_row(row)
            if item.review_state == ReviewState.REQUIRED.value and item.candidate_status != (
                "applied"
            ):
                self._select_review_row(row)
                self._after_skip(skipped)
                return
        self._after_skip(skipped)
        page.review_action_status.setText(
            "No proposal below this one needs a decision"
            if skipped <= 1
            else f"Skipped {skipped:,} · no proposal below them needs a decision"
        )

    def _after_skip(self, skipped: int) -> None:
        # A skip changes only the session's decision list. No inventory or album read.
        count = self.to_decide_count()
        self._window.library_page.library_pipeline_counts.set_review_count(count)
        self._publish_decisions(count)
        if self._window._review_state_filter in {"skipped", "decide"}:
            self._apply_review_filter()
        else:
            self._show_rail_counts()
        if skipped == 1:
            self._window.review_page.review_action_status.setText(decisions.SKIPPED_ONE())
        elif skipped > 1:
            self._window.review_page.review_action_status.setText(
                f"Skipped {skipped:,} · they wait under Skipped"
            )

    def review_item_awaits_apply(self, item: ReviewQueueItem) -> bool:
        """Approved, not written yet, and with something to write."""

        if item.review_state != ReviewState.APPROVED.value or item.candidate_status == "applied":
            return False
        if item.saved_cover:
            return True
        if item.effective_change_state == "no_changes":
            return False
        has_changes, has_path_change = self.review_item_flags(item)
        return has_changes or has_path_change

    def review_state_counts(self) -> dict[str, int]:
        """The state chips' counts and the apply bar's pending changes, from the loaded rows
        (0.8.33: counted once per load, ``review_queue_index``)."""

        return dict(self.review_queue_index().counts)

    def review_queue_index(self) -> ReviewQueueIndex:
        """What the loaded rows show for the current settings, roots and last artwork write
        (0.8.33, part RA). A background read brings it computed; otherwise it is computed here,
        keeping the values of rows that are the very same objects (an approval shown in place
        replaces only its own rows)."""

        items = self._window._review_items
        index = self._index_for(items)
        self._index, self._index_list = index, items
        if self._flags_index is not index:
            self._adopt_index_flags(index)
        return index

    def _index_for(self, items: Sequence[ReviewQueueItem]) -> ReviewQueueIndex:
        settings = self._window._user_settings
        roots = self._window._review_root_paths
        receipt = self._window._last_artwork_receipt
        artwork_path = None if receipt is None else receipt.source_path
        base = self._index
        if base is not None and (self._index_list is items or base.same_items(items)):
            if base.draws_with(settings, roots):
                return base.with_artwork_path(artwork_path)
            if self._review_redraw_pending:
                # 0.8.36: drawn again off the GUI thread; until then the rows keep the settings
                # they were drawn with (Review's decisions and writes wait meanwhile).
                return base.with_artwork_path(artwork_path)
            if (
                self._window._defer_startup_work
                and self._index_list is items
                and len(items) > _SYNC_INDEX_ROWS
            ):
                # Asked before the settings save drew the rows again: drawn off the GUI thread
                # now, and held meanwhile (never redrawn here: seconds at scale).
                self.redraw_for_settings()
                return base.with_artwork_path(artwork_path)
            # 0.8.36: only what the settings change is worked out again (every row was built
            # again here: 98 s at 200,000 rows).
            return redrawn_for(base, settings=settings, roots=roots).with_artwork_path(artwork_path)
        return build_review_queue_index(
            items, settings=settings, roots=roots, artwork_path=artwork_path, reuse=base
        )

    def library_warning(self, record: InventoryRecord) -> tuple[str, str] | None:
        """Only use an already loaded proposal for this exact Library row."""
        from beatneat.ui.review_confidence import check_caption, warning_text

        index = self._index
        if (
            index is None
            or self._index_list is not self._window._review_items
            or self._review_rows_predate_write
        ):
            return None
        item = index.loaded_record(record.id)
        if (
            item is None
            or Path(item.path) != record.path
            or item.current_title != record.title
            or item.current_artist != record.artist
            or item.current_album != record.album
            or item.review_state != record.review_state.value
        ):
            return None
        if caption := check_caption(item):
            return caption, "\n".join(map(warning_text, approval_warnings(item)))
        return None

    def queue_rows_for_cohorts(self) -> Sequence[ReviewQueueItem] | None:
        """The loaded queue rows while they are current (no write's refresh pending, not
        drawn for other settings), else None (0.8.36: an album cover's cohort reads them
        instead of the whole queue). Safe from a worker: the published rows are immutable."""

        index = self._index
        if index is None or self._review_rows_predate_write:
            return None
        return index.items

    def review_items_at(self, paths: Sequence[Path]) -> dict[Path, ReviewQueueItem]:
        """The loaded row of each of ``paths`` that has one (``Path`` equality), from the index
        (0.8.36: Approve walked every row building a ``Path`` per row to find the selected ones:
        6.2 s for one proposal at 200,000 rows)."""

        return self.review_queue_index().items_at_paths(paths)

    def replace_loaded_rows(
        self,
        paths: Sequence[Path],
        change: Callable[[ReviewQueueItem], ReviewQueueItem],
    ) -> None:
        """Replace the loaded rows of ``paths`` (made absolute, as ``Path.absolute`` compares
        them) with ``change(row)``, keeping the other rows and the index's values for them
        (0.8.36: an approval shown in place rebuilt the list, a ``Path`` per row, and the index
        on the GUI thread: seconds at 200,000 rows)."""

        index = self.review_queue_index()
        items = self._window._review_items
        sources = index.sources_at_absolute(paths)
        if not sources:
            return
        receipt = self._window._last_artwork_receipt
        updated = patched(
            index,
            [change(items[source]) for source in sources],
            (),
            settings=self._window._user_settings,
            roots=self._window._review_root_paths,
            artwork_path=None if receipt is None else receipt.source_path,
            # Rows drawn for older settings (a redraw on its way): the redraw follows these.
            check_settings=False,
        )
        fresh = _published_rows(updated.items)
        self._window._review_items = fresh
        self._index, self._index_list = updated, fresh
        self._adopt_index_flags(updated)
        if self._review_redraw_pending:
            self.redraw_for_settings()  # for these rows (the running one is for the old rows)

    def redraw_for_settings(self) -> None:
        """Draw the loaded rows again after a saved naming, path or Duration display setting
        (0.8.36, part RA; ``review_items.REVIEW_ROW_SETTINGS``).

        The settings save rebuilt every row on the GUI thread (98 s at 200,000 rows, about
        40 s for production's 81,000: "Not responding"). Only what the settings change is
        worked out again (``review_queue_index.redrawn_for``): in the desktop application off
        the GUI thread, the path change kinds in worker processes. Meanwhile the rows stay as
        they were drawn and Review's decisions and writes wait ("refreshing…"); tests,
        embedders and small queues draw them here."""

        items = self._window._review_items
        index = self._index if self._index_list is items else None
        settings = self._window._user_settings
        roots = self._window._review_root_paths
        if (
            index is None
            or index.draws_with(settings, roots)
            or not self._window._defer_startup_work
            or len(items) <= _SYNC_INDEX_ROWS
        ):
            self._review_redraw_pending = False
            self.show_review_queue(items)
            self._window.library_page.refresh_summary()
            return
        inputs = (review_flag_inputs(settings), roots)
        running = self._redraw_inputs
        if (
            self._review_redraw_runner.busy
            and running is not None
            and running[0] is items
            and running[1] == inputs
        ):
            return  # the redraw running is for these rows and settings
        self._review_redraw_generation += 1
        if not self._review_redraw_pending:
            self._review_redraw_pending = True
            self._show_review_counts(self._window.review_page.review_model.rowCount())
            self.update_review_write_holds()
        if self._review_redraw_runner.busy:
            self._review_redraw_again = True  # started again for these settings when it ends
            return
        generation = self._review_redraw_generation
        self._redraw_inputs = (items, inputs)
        sort = self._review_sort()
        scope = scope_key(*self.review_scope())

        def kinds(rows: Sequence[ReviewQueueItem]) -> list[str]:
            return list(
                path_change_kinds(rows, settings=settings, roots=roots, pause=pause_for_gui)
            )

        def work(_progress: object) -> tuple[int, Sequence[ReviewQueueItem], ReviewQueueIndex]:
            with long_lived_build():
                redrawn = redrawn_for(
                    index,
                    settings=settings,
                    roots=roots,
                    previous=items,
                    yield_gil=pause_for_gui,
                    path_kinds=kinds,
                )
                if sort is not None:
                    redrawn.prepare_sort(*sort, yield_gil=pause_for_gui)
                redrawn.waiting_count(scope, yield_gil=pause_for_gui)
                redrawn.warm_lookups(yield_gil=pause_for_gui)
                redrawn.facets(yield_gil=pause_for_gui)
            return generation, items, redrawn

        self._review_redraw_runner.start("review_redraw", work)

    def _review_sort(self) -> tuple[int, bool] | None:
        """The column Review's rows are sorted by and whether descending, or None."""

        page = self._window.review_page
        column = page.review_header.sortIndicatorSection()
        if not page.review_table.isSortingEnabled() or not 0 <= column < REVIEW_COLUMNS:
            return None
        return column, page.review_header.sortIndicatorOrder() == Qt.SortOrder.DescendingOrder

    def _request_review_sort(self, index: ReviewQueueIndex, column: int, descending: bool) -> bool:
        """The queue model asks for a column's sort ranks (``ReviewQueueModel.request_order``):
        on a large queue in the desktop application they are worked out off the GUI thread and
        the rows sorted when they arrive (sorting 81,000 rows by their texts took 0.1-0.3 s on
        the GUI thread, 0.7 s at 200,000)."""

        if not self._window._defer_startup_work or len(index.items) < _ASYNC_SORT_ROWS:
            return False
        self._review_sort_wanted = (index, column, descending)
        if not self._review_sort_runner.busy:
            self._start_review_sort()
        return True

    def _start_review_sort(self) -> None:
        wanted = self._review_sort_wanted
        if wanted is None:
            return
        index, column, descending = wanted

        def work(_progress: object) -> tuple[ReviewQueueIndex, int, bool]:
            with long_lived_build():
                index.prepare_sort(column, descending, yield_gil=pause_for_gui)
            return wanted

        self._review_sort_runner.start("review_sort", work)

    @Slot(str, object)
    def _on_review_sort_ready(self, _phase: str, result: object) -> None:
        index, column, descending = cast("tuple[ReviewQueueIndex, int, bool]", result)
        if self._review_sort_wanted == result:
            self._review_sort_wanted = None
        self._sort_review_rows_if_still(index, column, descending)
        if self._review_sort_wanted is not None:
            self._start_review_sort()

    @Slot(str, str)
    def _on_review_sort_failed(self, _phase: str, _message: str) -> None:
        wanted, self._review_sort_wanted = self._review_sort_wanted, None
        if wanted is not None:
            model = self._window.review_page.review_model
            request, model.request_order = model.request_order, None
            try:
                self._sort_review_rows_if_still(*wanted)  # sorted here instead
            finally:
                model.request_order = request

    def _sort_review_rows_if_still(
        self, index: ReviewQueueIndex, column: int, descending: bool
    ) -> None:
        """Sort the rows by ``column`` while the table still shows ``index`` sorted by it."""

        page = self._window.review_page
        order = Qt.SortOrder.DescendingOrder if descending else Qt.SortOrder.AscendingOrder
        if (
            page.review_model._orders_source is index
            and page.review_table.isSortingEnabled()
            and page.review_header.sortIndicatorSection() == column
            and page.review_header.sortIndicatorOrder() == order
        ):
            page.review_model.sort(column, order)

    @Slot(str, object)
    def _on_review_redrawn(self, _phase: str, result: object) -> None:
        again, self._review_redraw_again = self._review_redraw_again, False
        generation, items, redrawn = cast(
            "tuple[int, Sequence[ReviewQueueItem], ReviewQueueIndex]", result
        )
        current = (
            generation == self._review_redraw_generation
            and items is self._window._review_items
            and redrawn.draws_with(self._window._user_settings, self._window._review_root_paths)
        )
        if not current:
            if self._review_redraw_pending and (again or items is not self._window._review_items):
                self.redraw_for_settings()  # for the rows and settings shown now
            return
        self._review_redraw_pending = False
        self.show_review_queue(items, index=redrawn)
        self._window.library_page.refresh_summary()
        self.update_review_write_holds()

    @Slot(str, str)
    def _on_review_redraw_failed(self, _phase: str, message: str) -> None:
        # Drawn here instead (on the GUI thread): Review is never left held.
        self._review_redraw_again = False
        self._review_redraw_pending = False
        self._window.review_page.review_filter_count.setToolTip(safe_status_error(message))
        self.show_review_queue(self._window._review_items)
        self._window.library_page.refresh_summary()
        self.update_review_write_holds()

    def _adopt_index_flags(self, index: ReviewQueueIndex) -> None:
        """Serve ``review_item_flags`` and the path kinds from the index's values."""

        self._flags_index = index
        self._review_flags = {}
        self._review_flags_stamp = (index.flag_inputs, index.roots)
        self._review_path_kinds = {}
        self._review_path_kinds_stamp = (index.flag_inputs, index.roots)

    def review_scope(self) -> tuple[tuple[ScanRoot, ...], tuple[Path, ...]]:
        """The operation scope: the Library's scope roots and selected files."""

        return (
            tuple(self._window.scan_controller.roots_from_model()),
            tuple(self._window.scan_controller._selected_scope_files),
        )

    def to_decide_count(self) -> int:
        """Library opens the whole To decide list, clearing earlier filters."""
        index = self.review_queue_index()
        if not self._skipped_ids:
            return index.counts["decide"]
        spec = _ReviewFilter("decide", (), skipped=frozenset(self._skipped_ids))
        return query_bits(
            self._facets_for(index),
            ReviewQuery("decide"),
            _review_dynamic(index, spec, None),
        ).bit_count()

    def awaiting_review_count(self, roots: Sequence[ScanRoot], files: Sequence[Path]) -> int:
        """In-scope proposals that wait for a reviewer's decision (Approve All, the summary)."""

        return self.review_queue_index().awaiting_review_count(scope_key(roots, files))

    def _review_path_change_kind(self, item: ReviewQueueItem) -> str:
        """'rename', 'move' or 'none': what Apply would do with the row's path (cached like
        ``_review_item_flags``, until the settings or the roots change)."""

        stamp = (review_flag_inputs(self._window._user_settings), self._window._review_root_paths)
        if self._review_path_kinds_stamp != stamp:
            self._review_path_kinds = {}
            self._review_path_kinds_stamp = stamp
        cached = self._review_path_kinds.get(item.path)
        if cached is not None and cached[0] is item:
            return cached[1]
        index = self._flags_index
        if index is not None and (index.flag_inputs, index.roots) == stamp:
            kind = index.path_kind_for(item)
            if kind is not None:
                return kind
        kind = review_item_path_change_kind(
            item,
            settings=self._window._user_settings,
            available_roots=self._window._review_root_paths,
        )
        self._review_path_kinds[item.path] = (item, kind)
        return kind

    def update_review_apply_bar(self) -> None:
        """The chips' counts and the apply bar: what is approved and not written yet."""

        if self._showing_opening_page:
            self._review_pending_counts.clear()
            self.render_review_apply_bar()
            return
        counts = self.review_state_counts()
        self._review_pending_counts = counts
        # 0.8.58: the state segment, the rail and the progress line follow the filters.
        self._show_rail_counts()
        self._show_progress()
        self.render_review_apply_bar()
        if getattr(self._window, "_window_constructed", True):
            self.show_review_rail_count_for_scope(*self.review_scope())

    def _publish_decisions(self, count: int) -> None:
        self._window.navigation_rail.set_count(Workspace.REVIEW, count)
        home = getattr(self._window, "home_workspace", None)
        if home is not None:
            home.set_review_decide_count(count)

    def show_review_rail_count_for_scope(
        self, roots: Sequence[ScanRoot], files: Sequence[Path]
    ) -> None:
        """Start review opens the entire To decide list, regardless of Library filters."""
        if not self._showing_opening_page:
            self._publish_decisions(self.to_decide_count())

    @property
    def apply_count(self) -> int:
        """Home offers only the current Review batch, never inventory flags."""
        if self._review_rows_predate_write:
            return 0
        return self._review_pending_counts.get("approved", 0)

    def render_review_apply_bar(self) -> None:
        counts = getattr(self, "_review_pending_counts", None) or {}
        held = (
            "Writes are off in Safe Mode."
            if self._window._safe_mode
            else REVIEW_REFRESH_HOLD_TEXT
            if self._review_rows_predate_write
            else self._window._retry_after_job(blocker)
            if (blocker := self._window._review_blocking_job())
            else ""
        )
        home = getattr(self._window, "home_workspace", None)
        if home is not None:
            home.set_review_apply_count(self.apply_count)
        hint = review_apply_hint(self._window.writer_lease_controller)
        self._window.review_workspace.apply_bar.set_pending(
            counts.get("approved", 0),
            renames=counts.get("renames", 0),
            moves=counts.get("moves", 0),
            held_reason=held,
            note=hint,
            needs_recovery=not hint and not self._window._user_settings.backup_directory,
        )

    @Slot()
    def apply_approved_from_bar(self) -> None:
        """Apply all waiting approvals through one confirmation."""

        page = self._window.review_page
        bar = self._window.review_workspace.apply_bar
        if bar.sample:
            return
        if bar.recovery_button.isVisible():
            bar.recovery_button.setFocus()
            return
        if self.review_refresh_holds():
            return
        if self._window._safe_mode:
            page.review_action_status.setText("Media writes are disabled in Safe Mode")
            return
        if blocker := self._window._review_blocking_job():
            page.review_action_status.setText(self._window._retry_after_job(blocker))
            return
        if self._window.writer_lease_controller.server_click("apply", self.apply_approved_from_bar):
            return
        items = self._window._review_items
        index = self._index
        # A current packed queue already knows which rows can be waiting. Materialize only
        # those records, and still check each one before selecting the batch.
        candidates: Iterable[ReviewQueueItem] = items
        if (
            isinstance(items, ReviewProposalRows)
            and self._index_list is items
            and index is not None
            and index.draws_with(self._window._user_settings, self._window._review_root_paths)
        ):
            if (
                bar.batch_count > 256
                and not self._window.writer_lease_controller.tool_server_connected()
            ):
                self._window.review_apply_controller.preview_positions(
                    (i for i, waiting in enumerate(index.awaits_apply) if waiting), bar.batch_count
                )
                return
            candidates = (
                items[position] for position, waiting in enumerate(index.awaits_apply) if waiting
            )
        batch = [item for item in candidates if self.review_item_awaits_apply(item)]
        if not batch:
            page.review_action_status.setText("Nothing is approved and waiting to be written")
            return
        if len(batch) == 1:
            # One change: the one-track Apply (it also writes the approved cover).
            # The To decide view drops a proposal as soon as it is approved. Reveal
            # the approved row, still requiring selection of this exact path.
            if self._window._review_state_filter == "decide":
                self.set_review_state_filter("approved")
            if not self.select_review_path(Path(batch[0].path)):
                page.review_action_status.setText("The approved row is no longer in the queue")
                return
            self.capture_review_continuation()
            # Start while this exact row is shown. A timer could pick up the next selection.
            self._window.review_selection_controller.after_selection_shown(
                self._window.review_apply_controller.apply_selected_file_changes
            )
            return
        self.capture_review_continuation()
        self._window.review_apply_controller.start_bulk_apply(
            tuple(Path(item.path) for item in batch),
            scope="approved",
            visible_approvals=tuple((Path(item.path), item.top_candidate_id) for item in batch),
        )

    def approve_from_keyboard(self) -> None:
        """A: approve the selection, or say why it cannot be approved now."""

        page = self._window.review_page
        selection = self._window.review_selection_controller
        if selection.selection_pending:
            # 0.8.33: the selected row is still being read; A acts once it is shown.
            selection.after_selection_shown(self.approve_from_keyboard)
            return
        if page.approve_button.isEnabled():
            page.approve_button.click()
            return
        # 0.8.62: counted from the selection's ranges (a record per selected row before).
        spans = selection.selection_spans()
        page.review_action_status.setText(
            "Select a proposal to approve"
            if not spans
            else "Already approved · U undoes the decision"
            if selection.approved_count(spans) == spans.count
            else "Nothing to approve here · the proposal changes nothing"
        )

    def keep_from_keyboard(self) -> None:
        """K (0.8.58): Keep as is for the selection, or say why it cannot be kept now; with the
        K key setting on the previous proposal, K moves there instead (as before 0.8.58)."""

        if self._window._user_settings.review_k_key == "previous":
            self.move_review_selection(-1)
            return
        page = self._window.review_page
        selection = self._window.review_selection_controller
        if selection.selection_pending:
            selection.after_selection_shown(self.keep_from_keyboard)
            return
        if page.reject_button.isEnabled():
            page.reject_button.click()
            return
        selected = selected_row_count(page.review_table.selectionModel())
        page.review_action_status.setText(
            "Select a proposal to keep as is" if not selected else "Nothing to keep as is here"
        )

    def move_review_selection(self, step: int) -> None:
        """J and K: select the next or previous row of the queue (one row, scrolled into view)."""

        page = self._window.review_page
        rows = page.review_model.rowCount()
        if rows == 0:
            return
        current = page.review_table.currentIndex()
        first = first_selected_row(page.review_table.selectionModel())
        row = current.row() if current.isValid() else (first if first is not None else -1)
        target = min(max(row + step, 0), rows - 1) if row >= 0 else 0
        self._select_review_row(target)

    def _select_review_row(self, row: int) -> None:
        page = self._window.review_page
        index = page.review_model.index(row, 0)
        selection = page.review_table.selectionModel()
        selection.select(
            index,
            QItemSelectionModel.SelectionFlag.ClearAndSelect
            | QItemSelectionModel.SelectionFlag.Rows,
        )
        selection.setCurrentIndex(index, QItemSelectionModel.SelectionFlag.NoUpdate)
        page.review_table.scrollTo(index)

    @Slot()
    def skip_review_proposal(self) -> None:
        """S and Skip for now: the next proposal below that still needs a decision."""

        page = self._window.review_page
        rows = page.review_model.rowCount()
        if rows == 0:
            return
        current = page.review_table.currentIndex()
        spans = self._window.review_selection_controller.selection_spans()
        if spans.count > 1:
            # 0.8.58: several rows: each waits under Skipped (the bulk bar's Skip N).
            self.skip_selected_proposals()
            return
        first = spans.first
        start = current.row() if current.isValid() else (first if first is not None else -1)
        if 0 <= start < rows and spans.count == 1 and spans.first == start:
            # 0.8.62: Skip on an approved proposal not written yet left it in the next Apply
            # and only moved on; now it offers Undo the decision, which takes it out.
            with suppress(IndexError):
                if review_item_approved_not_written(self.review_item_at_row(start)):
                    self._offer_undo_instead_of_skip()
                    return
        if 0 <= start < rows:
            # 0.8.58: the skipped proposal waits under Skipped (this session).
            with suppress(IndexError):
                item = self.review_item_at_row(start)
                if item.review_state == ReviewState.REQUIRED.value:
                    self.mark_skipped([Path(item.path)])
                    if self._window._review_state_filter == "decide":
                        continuation = self.make_review_continuation()
                        self._after_skip(0)
                        if continuation is not None:
                            self.continue_after_decision(continuation)
                        page.review_action_status.setText(decisions.SKIPPED_ONE())
                        return
        for row in range(start + 1, rows):
            item = self.review_item_at_row(row)
            if item.review_state == ReviewState.REQUIRED.value and item.candidate_status != (
                "applied"
            ):
                self._select_review_row(row)
                self._after_skip(1)
                return
        self._after_skip(1)
        page.review_action_status.setText("No proposal below this one needs a decision")

    def _offer_undo_instead_of_skip(self) -> None:
        """Skip on an approved proposal not written yet (0.8.62): ask whether to take it out of
        the next Apply (Undo the decision); otherwise it stays approved and selected."""

        page = self._window.review_page
        answer = show_notice(
            "question",
            self._window,
            "Skip an approved proposal",
            SKIP_APPROVED_QUESTION,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.withdraw_selected_approval()
            return
        page.review_action_status.setText(SKIP_APPROVED_KEPT_TEXT)

    @Slot()
    def withdraw_selected_approval(self) -> None:
        """U: undo the decision; an approval not written yet goes back to waiting."""

        page = self._window.review_page
        if self.review_refresh_holds():
            return
        selected = page.review_table.selectionModel().selectedRows()
        items = [self.review_item_at_row(index.row()) for index in selected]
        approved = [
            item
            for item in items
            if item.review_state == ReviewState.APPROVED.value
            and item.candidate_status != "applied"
        ]
        if not approved:
            if self._take_skip_back(items):
                return
            page.review_action_status.setText(
                "Nothing to undo · select an approved proposal that is not written yet"
                if items
                else "Select an approved proposal to undo its decision"
            )
            return
        paths = tuple(Path(item.path) for item in approved)
        if self._window._background_processing_conflicts(paths) or self._window._has_active_job(
            ignore_identification=True, ignore_library_processing=True
        ):
            page.review_action_status.setText(
                "Undo the decision waits · a task is using this track; retry when it finishes"
            )
            return
        window = self._window
        menu = window.track_menu_controller
        if reason := menu.server_change_blocker("records"):
            page.review_action_status.setText(reason)
            window.writer_lease_controller.ask_to_write(
                "withdraw the approval",
                retry=SameClick(
                    self.withdraw_selected_approval,
                    window.review_approvals_controller.selected_review_targets,
                    "Undo the decision",
                ),
            )
            return
        if window.writer_lease_controller.tool_server_connected():
            if len(items) != 1:
                page.review_action_status.setText(
                    "Select one approved proposal. The server withdraws one approval per request."
                )
                return
            item = approved[0]
            target = ReviewDecisionTarget(paths[0], item.top_candidate_id)
            known, approval = window.review_selection_controller.shown_approval(
                item, target.candidate_id
            )
            if not known:
                with window._session_factory() as session:
                    approval = IdentificationReviewRepository(session).get_approved_decision(
                        target.path, target.candidate_id
                    )
            if approval is None:
                page.review_action_status.setText(
                    "The approval changed. Review the proposal again."
                )
                return
            window.review_approvals_controller.withdraw_on_server(
                target, approval.id, lambda: self._show_withdrawn_approvals(paths, 1)
            )
            return
        withdrawn = self._withdraw_approval_paths(paths)
        if withdrawn is None:
            return
        self._show_withdrawn_approvals(paths, withdrawn)

    def _show_withdrawn_approvals(self, paths: tuple[Path, ...], withdrawn: int) -> None:
        page = self._window.review_page
        self._window.inventory_model.reload()
        status = (
            decisions.DECISION_UNDONE()
            if withdrawn == 1
            else decisions.DECISIONS_UNDONE(n=withdrawn)
        )
        continuation = self.make_review_continuation()
        first = paths[0]

        def show_again() -> None:
            if continuation is not None and self._window._review_state_filter == "approved":
                self.continue_after_decision(continuation)
            else:
                self.select_review_path(first)
            page.review_action_status.setText(status)

        self.reload_review_queue(then=show_again, changed_paths=paths)
        page.review_action_status.setText(status)

    def _withdraw_approval_paths(self, paths: tuple[Path, ...]) -> int | None:
        """Withdraw these tracks' approvals not written yet; None (and a status) on failure."""

        withdrawn = 0
        try:
            with self._window._session_factory.begin() as session:
                repository = IdentificationReviewRepository(session)
                for path in paths:
                    withdrawn += repository.withdraw_approval(path)
        except (ValueError, WriterLeaseUnavailableError) as exc:
            self._window.review_page.review_action_status.setText(
                "Undo the decision failed · nothing changed"
            )
            self._window.review_page.review_action_status.setToolTip(safe_status_error(str(exc)))
            return None
        return withdrawn

    def _withdraw_approvals(self, paths: tuple[Path, ...]) -> str:
        """Activity's Revoke (0.8.9): withdraw approvals not applied yet; never a file write."""

        if self.review_refresh_holds():
            return "Revoke waits · Review is refreshing; try again in a moment"
        if self._window._background_processing_conflicts(paths) or self._window._has_active_job(
            ignore_identification=True, ignore_library_processing=True
        ):
            return "Revoke waits · a task is using these tracks; retry when it finishes"
        withdrawn = self._withdraw_approval_paths(paths)
        if withdrawn is None:
            return "Revoke failed · nothing changed"
        self._window.inventory_model.reload()
        self.reload_review_queue(changed_paths=paths)
        self._window.library_page.refresh_summary()
        message = (
            "Nothing to revoke · those approvals were applied or changed already"
            if withdrawn == 0
            else "Revoked 1 approval · the proposal waits again; no file was changed"
            if withdrawn == 1
            else f"Revoked {withdrawn:,} approvals · the proposals wait again; no file was changed"
        )
        if withdrawn:
            self._window.shell.announce(
                "Revoked 1 approval." if withdrawn == 1 else f"Revoked {withdrawn:,} approvals.",
                "The proposals wait for a decision again. No file was changed.",
                view=self._window.shell.view_workspace(Workspace.REVIEW),
                view_label="Open Review",
            )
        return message

    def correct_review_values(self) -> None:
        """C: correct the values (Approve with my values…) for one selected track."""

        page = self._window.review_page
        selection = self._window.review_selection_controller
        if selection.selection_pending:
            # 0.8.33: the selected row is still being read; C acts once it is shown.
            selection.after_selection_shown(self.correct_review_values)
            return
        if page.approve_values_action.isEnabled():
            page.approve_values_action.trigger()
            return
        page.review_action_status.setText("Select one proposal to correct its values")

    def review_item_flags(self, item: ReviewQueueItem) -> tuple[bool, bool]:
        """``(has metadata changes, has a path change)`` of one queue row (0.7.74: cached).

        Both are pure functions of the row, the settings and the library roots; a background
        load computes them off the GUI thread, and the cache serves every later redraw and the
        summary until the settings or the roots change.
        """

        stamp = (review_flag_inputs(self._window._user_settings), self._window._review_root_paths)
        if self._review_flags_stamp != stamp:
            self._review_flags = {}
            self._review_flags_stamp = stamp
        flags = self._review_flags.get(item.path)
        index = self._flags_index
        if flags is not None and flags[0] is item:
            return flags[1], flags[2]
        if index is not None and (index.flag_inputs, index.roots) == stamp:
            published = index.flags_for(item)
            if published is not None:
                return published
        flags = (
            item,
            review_item_has_metadata_changes(item),
            review_item_has_path_change(
                item,
                settings=self._window._user_settings,
                available_roots=self._window._review_root_paths,
            ),
        )
        self._review_flags[item.path] = flags
        return flags[1], flags[2]

    @Slot()
    def review_filter_typed(self) -> None:
        """A key in Review's filter box (0.8.34): the desktop application filters once typing
        pauses (120-180 ms per key on production); tests and embedders filter at once."""

        if self._window._defer_startup_work:
            self._review_filter_typing.start()
            return
        self._apply_review_filter()

    @Slot()
    def _apply_review_filter(self) -> None:
        """Filter the local Review projection without changing persisted proposals.

        0.7.74: the loaded projection is filtered again; the database is not read (each typed
        character re-read the whole queue, 11-139 s on production).
        """

        self._review_filter_typing.stop()
        # 0.8.36 (part RA): the selected proposals stay selected when they
        # are still in the rows (``show_review_queue`` restores them); otherwise none is (the
        # first row was selected). The same list: a copy made a read started before it look
        # like other rows (its rows were matched again one by one on the GUI thread).
        if not self._request_filter(select_first=False):
            self.show_review_queue(self._window._review_items)

    def _request_filter(self, *, select_first: bool) -> bool:
        items = self._window._review_items
        if not self._window._defer_startup_work or len(items) <= _SYNC_INDEX_ROWS:
            return False
        index = self.review_queue_index()
        basis = self._review_draw_basis()
        self._window.review_page.review_filter_count.setText(messages_review.FILTERING())

        def work(_progress: object) -> object:
            with long_lived_build():
                spec = basis.filter_state
                search = _search_sources(index, spec.terms)
                facets = index.facets(yield_gil=pause_for_gui)
                dynamic = _review_dynamic(index, spec, search)
                query = ReviewQuery(spec.state, spec.facets, spec.terms)
                visible = (
                    [] if spec.state == "kept" else sources_of(query_bits(facets, query, dynamic))
                )
                draw = _prepare_review_draw(
                    index,
                    visible=visible,
                    old_rows=basis.rows,
                    previous_cells=basis.cells,
                    previous_list=basis.previous_items,
                    previous_index=basis.previous_index,
                    unchanged_draw=basis.unchanged_draw,
                    previous_sort=basis.previous_sort,
                    sort=basis.sort,
                    in_worker=True,
                )
                return basis, index, draw, search, select_first

        def start() -> None:
            self._filter_runner.start("filter", work)

        self._filter_runner.replace_when_idle(start)
        return True

    @Slot(str, str)
    def _filter_failed(self, _phase: str, message: str) -> None:
        self._window.review_page.review_filter_count.setText(safe_status_error(message))

    @Slot(str, object)
    def _filter_ready(self, _phase: str, result: object) -> None:
        basis, index, draw, search, select_first = cast(
            "tuple[_ReviewDrawBasis, ReviewQueueIndex, _ReviewDraw, list[int] | None, bool]", result
        )
        if (
            basis.previous_items is not self._window._review_items
            or index is not self._index
            or (basis.filter_state, basis.terms) != self._review_filter_inputs()
        ):
            return
        if (
            basis.revision != self._window.review_page.review_model.presentation_revision
            or basis.stamp != self._review_draw_stamp()
            or basis.sort != self._review_sort()
        ):
            self._request_filter(select_first=select_first)
            return
        self._search_found = (index, basis.terms, search)
        self.show_review_queue(basis.previous_items, index=index, prepared=draw)
        if select_first:
            self._select_first_match()

    def _visible_sources(self, index: ReviewQueueIndex) -> list[int]:
        """The rows the state, the rail and the filter box show, in queue order (0.8.33: from
        the index's precomputed states and folded texts; 0.8.58: its facets' bit sets)."""

        spec, terms = self._review_filter_inputs()
        if not spec.simple:
            visible = _filter_review_rows(
                index, spec, previous_matches=self._search_sources_for(index, terms)
            )
            self._visible_found = None
            return visible
        state = spec.state
        found = self._visible_found
        candidates = (
            found[3]
            if found is not None
            and found[0] is index
            and found[1] == state
            and all(any(old in new for new in terms) for old in found[2])
            else None
        )
        visible = _filter_review_rows(index, state, terms, candidates)
        self._visible_found = (index, state, terms, visible)
        if state == "all" and terms:
            # Every row the terms match: the rail's counts start from it (no second search).
            self._search_found = (index, terms, visible)
        return visible

    def _review_filter_inputs(self) -> tuple[_ReviewFilter, tuple[str, ...]]:
        spec = self._review_filter_spec()
        return spec, spec.terms

    def reload_review_queue(
        self,
        *,
        background: bool = False,
        defer_selection_render: bool = False,
        restore_selection: bool = True,
        then: Callable[[], object] | None = None,
        after_write: bool = True,
        changed_paths: Sequence[Path] | None = None,
        follow_saved_covers: bool = True,
    ) -> None:
        """Refresh Review atomically without exposing an intermediate selection.

        Apply completion can immediately continue to the next pre-captured path.  In that
        case the queue is rebuilt and re-sorted here, while detail rendering stays deferred
        until the continuation selects its final row.

        0.7.74: the queue is read in one query (``list_full_queue``), and a reload here
        supersedes a background load still running (its result is then ignored).

        0.7.80: in the desktop application (``defer_startup_work``) the queue is read off the
        GUI thread too (production: ~11 s per action on the GUI thread). ``then`` is what the
        action does with the refreshed rows (the Apply continuation, a reselection): it runs
        once they are shown, with this request's selection options, while the Review selection
        is still the one the action left (a row the reviewer chose meanwhile is kept, and its
        ``then`` is skipped). ``after_write`` (the default: the action changed the database)
        ignores a read already running, which may predate the change, and holds Review's
        decisions and writes until rows read after the change are shown. Without
        ``defer_startup_work`` (tests, embedders) the queue is read here and ``then`` runs at
        once unless the caller explicitly requests a background read.

        0.8.36 (part RA): ``changed_paths``, the files the change wrote, moved or decided (a
        rename names the old and the new path): only their rows are read again
        (``application.review_queue_rows``) and patched into the rows shown
        (``review_queue_index.patched``), which lifts the hold in a moment; the whole queue
        is read again in the background a little later, without holding (before, every
        decision and write waited for it: 92 s and more at 200,000 rows).
        """

        if changed_paths and follow_saved_covers:
            # 0.8.65: an Apply's files may wait for the cover their approval saved (asked of
            # the rows shown, before they are replaced).
            self._window.artwork_apply_controller.note_written_paths(changed_paths)
        if not background and not self._window._defer_startup_work:
            self._review_queue_generation += 1
            settings = self._window._user_settings
            with self._window._session_factory() as session:
                fresh_items = IdentificationReviewRepository(session).list_full_queue()
                # 0.8.58: the Kept count, your holds and your approval pace (one read each).
                # 0.8.64: read here too, as the queue (tests, embedders); a background read
                # still running from before reports nowhere.
                self._list_facts_generation += 1
                self._list_facts_runner.discard()
                self._list_facts, self._pace, self._bulk_pace = _read_list_facts(session, settings)
            self._window.review_page.set_queue_read_state("ready")
            self.show_review_queue(
                fresh_items,
                defer_selection_render=defer_selection_render,
                restore_selection=restore_selection,
            )
            if then is not None:
                then()
            return
        self._review_reload_requests.append(
            ReviewReloadRequest(
                defer_selection_render=defer_selection_render,
                restore_selection=restore_selection,
                selection=self.review_selection_snapshot(),
                then=then,
            )
        )
        if after_write:
            self._published_queue_read = None
            if not self._write_hold:
                self._write_hold = True
                self._show_review_counts(self._window.review_page.review_model.rowCount())
                self.update_review_write_holds()
            if changed_paths is not None and self._start_rows_refresh(changed_paths):
                # A full read already running or preparing its view predates this write.
                # Read the whole queue again once the changes pause.
                self._review_queue_generation += 1
                # 0.8.64: so does a list facts read running (that full read reads them again).
                self._list_facts_generation += 1
                self._list_facts_runner.discard()
                self._full_read_timer.start(self.full_read_after_changes_ms())
                return
            # This write needs a full read. A pending patch cannot vouch for all its rows.
            self._rows_refresh_generation += 1
            self._rows_refresh_again = False
            self._rows_refresh_paths.clear()
            self._rows_refresh_records.clear()
            self._full_read_timer.stop()
            self._request_review_queue_read(supersede=True)
        elif not self._review_queue_runner.busy and self._review_draw_request is None:
            # Nothing changed: a read or presentation being prepared serves this request.
            self._request_review_queue_read(supersede=False)

    def _start_rows_refresh(self, changed_paths: Sequence[Path]) -> bool:
        """Read the rows of ``changed_paths`` again and patch them into the rows shown
        (see ``reload_review_queue``); False when the rows shown cannot be patched (none yet,
        drawn for other settings, too many files): the whole queue is read instead."""

        items = self._window._review_items
        base = self._index if self._index_list is items else None
        settings = self._window._user_settings
        roots = self._window._review_root_paths
        if (
            base is None
            or self._showing_opening_page
            or self._review_redraw_pending
            or not base.draws_with(settings, roots)
            or len(changed_paths) > ROWS_REFRESH_LIMIT
        ):
            return False
        for path in changed_paths:
            absolute = path.absolute()
            self._rows_refresh_paths[os.path.normcase(absolute)] = absolute
        self._rows_refresh_records.update(
            base.items[source].inventory_record_id
            for source in base.sources_at_absolute(changed_paths)
        )
        if len(self._rows_refresh_paths) > ROWS_REFRESH_LIMIT:
            return False
        self._rows_refresh_generation += 1
        if self._review_rows_runner.busy:
            self._rows_refresh_again = True  # read again, with these paths too, when it ends
            return True
        generation = self._rows_refresh_generation
        paths = tuple(self._rows_refresh_paths.values())
        records = tuple(self._rows_refresh_records)
        receipt = self._window._last_artwork_receipt
        artwork_path = None if receipt is None else receipt.source_path
        sort = self._review_sort()
        scope = scope_key(*self.review_scope())
        session_factory = self._window._session_factory
        existing_damaged = self._damaged_records

        def work(
            _progress: object,
        ) -> tuple[
            int,
            ReviewQueueIndex,
            object,
            ReviewQueueIndex,
            list[InventoryRecord],
            list[DamagedSourceRow],
        ]:
            with long_lived_build():
                pause_for_gui()
                with session_factory() as session:
                    found = read_queue_rows(session, record_ids=records, paths=paths)
                index = patched(
                    base,
                    found.rows,
                    found.gone,
                    settings=settings,
                    roots=roots,
                    artwork_path=artwork_path,
                    previous=items,
                    yield_gil=pause_for_gui,
                )
                if sort is not None and len(index.items) <= _SYNC_INDEX_ROWS:
                    index.prepare_sort(*sort, yield_gil=pause_for_gui)
                index.waiting_count(scope, yield_gil=pause_for_gui)
                index.warm_lookups(yield_gil=pause_for_gui)
                # 0.8.58: the filters rail's bit sets, off the GUI thread.
                index.facets(yield_gil=pause_for_gui)
                damaged = existing_damaged
                if damaged is None:
                    with session_factory() as session:
                        damaged = read_damaged_source_records(session)
                decoded = decode_damage_rows(session_factory, damaged)
                damaged_rows = (
                    damaged_source_rows(
                        damaged, index.items, yield_gil=pause_for_gui, decode=decoded
                    )
                    if damaged or decoded
                    else []
                )
                pause_for_gui()
            return generation, base, items, index, damaged, damaged_rows

        self._review_rows_runner.start("review_rows", work)
        return True

    @Slot(str, object)
    def _on_review_rows_read(self, _phase: str, result: object) -> None:
        again, self._rows_refresh_again = self._rows_refresh_again, False
        generation, base, items, index, damaged, damaged_rows = cast(
            "tuple[int, ReviewQueueIndex, Sequence[ReviewQueueItem], ReviewQueueIndex,"
            " list[InventoryRecord], list[DamagedSourceRow]]",
            result,
        )

        def current() -> bool:
            return (
                generation == self._rows_refresh_generation
                and self._index is base
                and self._window._review_items is items
                and index.draws_with(self._window._user_settings, self._window._review_root_paths)
            )

        if not current():
            if again and self._write_hold and self._index is base:
                # The paths of both changes are kept: read them again.
                if not self._start_rows_refresh(()):
                    self._request_review_queue_read(supersede=True)
            elif (
                self._write_hold
                and not self._review_queue_runner.busy
                and self._review_draw_request is None
            ):
                self._request_review_queue_read(supersede=True)
            return

        def before_show() -> None:
            self._rows_refresh_paths.clear()
            self._rows_refresh_records.clear()
            self._damaged_records = damaged
            self._loaded_damaged_rows = (index.items, damaged_rows)

        self._show_requested_review_queue(
            _published_rows(index.items), index, current, before_show, self._finish_review_refresh
        )

    @Slot(str, str)
    def _on_review_rows_failed(self, _phase: str, message: str) -> None:
        # The whole queue is read instead (Review holds until it is shown, as before 0.8.36).
        self._rows_refresh_again = False
        self._rows_refresh_paths.clear()
        self._rows_refresh_records.clear()
        self._full_read_timer.stop()
        self._window.review_page.review_filter_count.setToolTip(safe_status_error(message))
        self._request_review_queue_read(supersede=True)

    @Slot()
    def _read_whole_queue_after_changes(self) -> None:
        """The whole queue read again after patched changes (0.8.36): what a change touched
        beyond the files it named (an album's covers, a sibling's proposal) is shown too."""

        if self._review_rows_runner.busy or self._review_draw_request is not None:
            # after the patch has been read and shown
            self._full_read_timer.start(self.full_read_after_changes_ms())
            return
        self._request_review_queue_read(supersede=True)

    def full_read_after_changes_ms(self) -> int:
        """How long after the last change the whole queue is read again (0.8.37, part LE: the
        saved ``review_queue_reread_seconds``; 30 s by default)."""

        seconds = getattr(self._window._user_settings, "review_queue_reread_seconds", None)
        if isinstance(seconds, int) and not isinstance(seconds, bool) and 5 <= seconds <= 600:
            return seconds * 1000
        return _FULL_READ_AFTER_CHANGES_MS

    def load_review_queue_at_start(self) -> None:
        """The start's background load, unless an action's refresh already read Review.

        It starts after Home has painted and read its totals. An action's refresh that ran
        before it (``reload_review_queue``, which counts as a generation) has shown a
        newer queue already, so a second read would only arrive later with the same rows.
        0.7.80: in the desktop application that refresh is itself a background read, started at
        once (the generation counts it as soon as it starts); one asked while the window is
        still being built waits for this load (``_request_review_queue_read``), which serves it.
        """

        if self._review_queue_generation == 0:
            self.reload_review_queue_in_background()

    def reload_review_queue_in_background(self) -> None:
        """Read the Review queue off the GUI thread and show it when it arrives (0.7.74).

        The desktop's start, a visit to Review and a settings save that changes the queue's
        projection use this: a production queue of about 20,000 rows took 139 s on the GUI thread
        (paged) and still takes ~11 s in one query. Each row's change flags are computed on
        the worker too. The rows on screen stay as they are until the new queue arrives; an
        action's refresh meanwhile (``reload_review_queue``) supersedes this one.

        0.8.36 (part RA): a read already running for the same queue settings serves the request
        (a visit to Review during the start's read read the whole queue a second time right after
        it: half a minute of background work at 81,000 rows, minutes at 200,000). That same
        read can serve a visit after it returns while its rows are still being drawn.
        """

        running = self._running_read_settings
        current = self._window._user_settings
        drawing = self._review_draw_request
        if not (
            (self._review_queue_runner.busy or (drawing is not None and drawing.current()))
            and running is not None
            and all(
                getattr(running, name) == getattr(current, name) for name in REVIEW_QUEUE_SETTINGS
            )
        ):
            self._request_review_queue_read(supersede=False)
        if not self._window._review_items:
            self._window.review_page.set_queue_read_state("loading")

    def _request_review_queue_read(self, *, supersede: bool) -> None:
        """Start a background read of the queue, or one after the read running (0.7.80).

        ``supersede``: the read running may predate a change, so its result is ignored (by
        generation); the next read starts as soon as it has ended.
        """

        if not self._window._window_constructed:
            # As the start's loads: a read started while the window is built takes its GIL.
            self._window._when_constructed(lambda: self._request_review_queue_read(supersede=False))
            return
        if supersede:
            self._published_queue_read = None
        if self._review_queue_runner.busy:
            if supersede:
                self._review_queue_generation += 1
                # 0.8.64: a list facts read running predates the change too: read them again
                # now (this read serves the queue read that follows).
                self.request_list_facts()
                self._list_facts_after_change = True
            self._review_queue_reload_pending = True
            return
        self._review_queue_reload_pending = False
        if self._review_queue_generation == 0:
            # When Review opened before preload started, save its hint before reading.
            self._window.job_surface_controller.save_review_keys_hint()
        self._review_queue_generation += 1
        self._review_queue_read_generation = self._review_queue_generation
        receipt = self._window._last_artwork_receipt
        self._running_read_settings = self._window._user_settings
        load = ReviewQueueLoad(
            generation=self._review_queue_generation,
            settings=self._window._user_settings,
            roots=self._window._review_root_paths,
            artwork_path=None if receipt is None else receipt.source_path,
            previous=self._window._review_items,
            scope=scope_key(*self.review_scope()),
            previous_index=self._index if self._index_list is self._window._review_items else None,
            sort=self._review_sort(),
            compact=self._window._defer_startup_work,
        )
        session_factory = self._window._session_factory
        cached = self._published_queue_read
        if (
            cached is None
            or cached.items is not load.previous
            or cached.index is not load.previous_index
        ):
            cached = None

        def work(_progress: object) -> ReviewQueueLoad:
            return _load_review_queue(
                load,
                session_factory,
                self._review_read_observer,
                cached=cached,
                opening_ready=self._opening_page_ready.emit,
            )

        self._review_queue_runner.start("review_queue", work)
        if self._list_facts_after_change:
            self._list_facts_after_change = False  # asked for when the change came
        else:
            self.request_list_facts()

    def request_list_facts(self) -> None:
        """Read the Kept count, your holds and your approval paces again, off the GUI thread
        (0.8.64), beside the queue's read: the queue's rows, and Review's decisions held after a
        change, no longer wait for them.

        The figures shown stay until the read lands. A read asked for while one runs replaces
        it: the running read's result is dropped and the new one starts when it ends."""

        self._list_facts_generation += 1
        generation = self._list_facts_generation
        settings = self._window._user_settings
        session_factory = self._window._session_factory

        def work(
            _progress: object,
        ) -> tuple[int, ReviewListFacts, ReviewPace | None, BulkReviewPace | None]:
            with session_factory() as session:
                facts, pace, bulk = _read_list_facts(session, settings)
            return generation, facts, pace, bulk

        def start() -> None:
            if generation == self._list_facts_generation:
                self._list_facts_runner.start("review_list_facts", work)

        self._list_facts_runner.replace_when_idle(start)

    @Slot(str, object)
    def _on_list_facts_read(self, _phase: str, result: object) -> None:
        generation, facts, pace, bulk = cast(
            "tuple[int, ReviewListFacts, ReviewPace | None, BulkReviewPace | None]", result
        )
        if generation != self._list_facts_generation:
            return  # a newer read was asked for: its figures are the ones to show
        held_changed = facts.held != self._list_facts.held
        self._list_facts, self._pace, self._bulk_pace = facts, pace, bulk
        if self._showing_opening_page:
            return  # the whole queue shows them when it arrives
        if not self._window._review_items:
            if self._review_queue_runner.busy:
                return  # the queue's rows show them when they arrive
            # T1017: an empty queue still shows them: Kept counts tracks outside the queue
            # (every proposal kept as is leaves it empty and Kept at their number).
            self.update_review_apply_bar()
            return
        if (
            held_changed
            and not self._review_filter_spec().simple
            and self._review_draw_request is None
        ):
            # Held by you is chosen: the rows it lists changed.
            self.show_review_queue(self._window._review_items)
        else:
            self.update_review_apply_bar()

    @Slot(object)
    def _on_opening_page_ready(self, preview: ReviewQueueLoad) -> None:
        # The full load, a newer refresh or another view can win before the sample arrives.
        index = preview.index
        if (
            index is None
            or preview.generation != self._review_queue_generation
            or not self._review_queue_runner.busy
            or self._window._review_items
            or not index.draws_with(self._window._user_settings, self._window._review_root_paths)
            or not self._visible_sources(index)
        ):
            return
        self._showing_opening_page = True
        self.show_review_queue(_published_rows(preview.items), index=index)
        self.update_review_write_holds()

    @Slot(str, object)
    def _on_review_queue_loaded(self, _phase: str, result: object) -> None:
        pending = self._review_queue_reload_pending
        self._review_queue_reload_pending = False
        if (
            isinstance(result, ReviewQueueLoad)
            and result.generation == self._review_queue_generation
        ):
            index = result.index
            if (
                index is not None
                and len(result.items) <= _SYNC_INDEX_ROWS
                and not index.draws_with(
                    self._window._user_settings, self._window._review_root_paths
                )
            ):
                index = None  # A small queue can be drawn for the new settings here.
            if index is None and len(result.items) > _SYNC_INDEX_ROWS:
                self._request_review_queue_read(supersede=False)
                return
            generation = result.generation
            redraw = False

            def before_show() -> None:
                nonlocal redraw
                self._showing_opening_page = False
                self._published_queue_read = (
                    replace(result, previous=None, previous_index=None)
                    if result.database_version is not None
                    and isinstance(result.items, ReviewProposalRows)
                    else None
                )
                redraw = index is not None and not index.draws_with(
                    self._window._user_settings, self._window._review_root_paths
                )
                if redraw:
                    self._review_redraw_pending = True
                self._damaged_records = None if result.damaged is None else list(result.damaged)
                self._loaded_damaged_rows = (
                    None
                    if result.damaged_rows is None
                    else (result.items, list(result.damaged_rows))
                )
                # 0.8.64: the Kept count, your holds and your paces come from their own read.

            def after_show() -> None:
                if redraw:
                    self.redraw_for_settings()
                self._finish_review_refresh()
                if pending:
                    self._request_review_queue_read(supersede=False)

            self._show_requested_review_queue(
                _published_rows(result.items),
                index,
                lambda: generation == self._review_queue_generation,
                before_show,
                after_show,
            )
        elif pending:
            self._request_review_queue_read(supersede=False)

    def _finish_review_refresh(self) -> None:
        self._window.library_page.refresh_summary()
        self._window.library_actions_controller.update_filename_rename_action()
        self.update_review_write_holds()
        # The shortcut hint's own commit must not invalidate the preloaded queue before
        # the first visit checks it.
        self._window.job_surface_controller.save_review_keys_hint()
        note_desktop_activity()
        self.first_load_settled.set()

    def _show_requested_review_queue(
        self,
        fresh_items: Sequence[ReviewQueueItem],
        index: ReviewQueueIndex | None,
        is_current: Callable[[], bool],
        before_show: Callable[[], None],
        after_show: Callable[[], None],
    ) -> None:
        """Show current data, then finish the requests whose selection still matches."""

        def show(prepared_index: ReviewQueueIndex | None, draw: _ReviewDraw | None) -> None:
            # Newer writes invalidate the read until the prepared rows have actually appeared.
            requests, self._review_reload_requests = self._review_reload_requests, []
            selection = self.review_selection_snapshot() if requests else None
            current = [request for request in requests if request.selection == selection]
            before_show()
            self._write_hold = False
            self._window.review_page.set_queue_read_state("ready")
            self.show_review_queue(
                fresh_items,
                defer_selection_render=any(req.defer_selection_render for req in current),
                restore_selection=all(req.restore_selection for req in current),
                index=prepared_index,
                prepared=draw,
            )
            for request in current:
                if request.then is not None:
                    request.then()
            after_show()

        if (
            self._window._defer_startup_work
            and index is not None
            and max(len(fresh_items), len(self._window._review_items)) > _SYNC_INDEX_ROWS
        ):
            self._review_draw_request = _ReviewDrawRequest(index, is_current, show)
            self._start_review_draw()
        else:
            show(index, None)

    def _start_review_draw(self) -> None:
        request = self._review_draw_request
        if request is None or self._review_draw_runner.busy:
            return
        if not request.current():
            self._review_draw_request = None
            if (
                self._write_hold
                and not self._review_rows_runner.busy
                and not self._review_queue_runner.busy
            ):
                self._request_review_queue_read(supersede=True)
            return
        self._review_draw_running = request
        basis = self._review_draw_basis()

        def work(_progress: object) -> tuple[_ReviewDrawBasis, ReviewQueueIndex, _ReviewDraw]:
            with long_lived_build():
                index = request.index.with_artwork_path(cast("Path | None", basis.stamp[2]))
                spec = basis.filter_state
                # 0.8.58: the rail's bit sets are made here, off the GUI thread, if not yet.
                index.facets(yield_gil=pause_for_gui)
                visible: Sequence[int] = (
                    range(len(index.items))
                    if spec.simple and spec.state == "all" and not spec.terms
                    else _filter_review_rows(index, spec)
                )
                draw = _prepare_review_draw(
                    index,
                    visible=visible,
                    old_rows=basis.rows,
                    previous_cells=basis.cells,
                    previous_list=basis.previous_items,
                    previous_index=basis.previous_index,
                    unchanged_draw=basis.unchanged_draw,
                    previous_sort=basis.previous_sort,
                    sort=basis.sort,
                    in_worker=True,
                )
                index.waiting_count(basis.scope, yield_gil=pause_for_gui)
                pause_for_gui()
            return basis, index, draw

        self._review_draw_runner.start("review_draw", work)

    def _review_draw_basis(self) -> _ReviewDrawBasis:
        model = self._window.review_page.review_model
        previous_items = self._window._review_items
        stamp = self._review_draw_stamp()
        state, terms = self._review_filter_inputs()
        return _ReviewDrawBasis(
            previous_items,
            self._index if self._index_list is previous_items else None,
            list(model.rows),
            list(model.cells),
            model.presentation_revision,
            stamp,
            self._review_rows_drawn_with == stamp,
            model.sorted_by,
            state,
            terms,
            self._review_sort(),
            scope_key(*self.review_scope()),
        )

    @Slot(str, object)
    def _on_review_draw_ready(self, _phase: str, result: object) -> None:
        request, self._review_draw_running = self._review_draw_running, None
        basis, index, draw = cast("tuple[_ReviewDrawBasis, ReviewQueueIndex, _ReviewDraw]", result)
        if request is not None and request is self._review_draw_request and request.current():
            model = self._window.review_page.review_model
            if (
                basis.previous_items is self._window._review_items
                and basis.revision == model.presentation_revision
                and basis.stamp == self._review_draw_stamp()
                and (basis.filter_state, basis.terms) == self._review_filter_inputs()
                and basis.sort == self._review_sort()
                and basis.scope == scope_key(*self.review_scope())
            ):
                self._review_draw_request = None
                request.publish(index, draw)
                return
        self._start_review_draw()

    @Slot(str, str)
    def _on_review_draw_failed(self, _phase: str, message: str) -> None:
        request, self._review_draw_running = self._review_draw_running, None
        if request is self._review_draw_request and request is not None and request.current():
            self._review_draw_request = None
            self._show_review_refresh_error(message)
        else:
            self._start_review_draw()

    @Slot(str, str)
    def _on_review_queue_load_failed(self, _phase: str, message: str) -> None:
        pending = self._review_queue_reload_pending
        self._review_queue_reload_pending = False
        if self._review_queue_read_generation != self._review_queue_generation:
            # A read a later change superseded failed: the read that change asked for runs now.
            if pending:
                self._request_review_queue_read(supersede=False)
            return
        self._show_review_refresh_error(message)
        if pending:
            self._request_review_queue_read(supersede=False)

    def _show_review_refresh_error(self, message: str) -> None:
        # The waiting actions' follow-ups are dropped; the rows shown may still predate their
        # changes, so Review's decisions and writes stay held until a read succeeds.
        self._review_reload_requests.clear()
        self._window.review_page.set_queue_read_state("failed")
        self._window.review_page.review_filter_count.setToolTip(safe_status_error(message))
        self._window.job_surface_controller.save_review_keys_hint()
        note_desktop_activity()
        self.first_load_settled.set()

    def review_selection_snapshot(self) -> ReviewSelection:
        """The selected Review rows' paths and the current row's path (0.7.80)."""

        selection_model = self._window.review_page.review_table.selectionModel()
        selected: set[str] = set()
        for row in selected_table_rows(selection_model):
            with suppress(IndexError):
                selected.add(self.review_item_at_row(row).path)
        current: str | None = None
        current_index = selection_model.currentIndex()
        if current_index.isValid():
            with suppress(IndexError):
                current = self.review_item_at_row(current_index.row()).path
        return frozenset(selected), current

    def review_refresh_holds(self, status: QLabel | None = None) -> bool:
        """Whether Review's rows predate the last change (0.7.80); says so on ``status``.

        A decision or a write taken from them could act on a proposal the change already
        replaced (an applied row still shown as approved); the services would refuse most,
        but none is started until the refreshed rows are shown.
        """

        if not self._review_rows_predate_write:
            return False
        (self._window.review_page.review_action_status if status is None else status).setText(
            REVIEW_REFRESH_HOLD_TEXT
        )
        return True

    def update_review_write_holds(self) -> None:
        """Enable or hold Review's decisions and writes after the hold changed (0.7.80)."""

        self._window.review_selection_controller.update_review_decision_actions()
        self._window.review_selection_controller.update_file_write_actions()
        self._window.library_actions_controller.update_filename_rename_action()
        self._window.artwork_lookup_controller.update_artwork_write_actions()

    def show_review_queue(
        self,
        fresh_items: Sequence[ReviewQueueItem],
        *,
        defer_selection_render: bool = False,
        restore_selection: bool = True,
        index: ReviewQueueIndex | None = None,
        prepared: _ReviewDraw | None = None,
    ) -> None:
        """Show ``fresh_items`` in Review, keeping the selection and the scroll position.

        0.7.74: a row whose item and drawing inputs are unchanged is not redrawn (redrawing all
        about 20,000 production rows in place took ~5 s).

        0.7.80: when only a few rows left or joined the visible set (an Apply that renamed its
        file, a decision that took a row out of the queue), those rows are removed or added and
        the others kept, in the order a rebuild gives (queue order, then the column sort);
        rebuilding all of production's rows took ~5 s on the GUI thread.

        0.8.33 (part RA): the table is a model over the loaded rows. ``index`` (what the rows
        show, ``review_queue_index``) comes computed from a background read; the rows shown are
        the visible rows' queue indices in display order, so a load, a filter or a sort sets a
        list instead of building eight items per row (10 s per Review visit on production). An
        unchanged row keeps its drawn cells (the selected row's live State); the order is the
        one the standard model gave: kept rows keep their order before the column's stable sort
        when the visible set is the same, otherwise queue order then the sort. A large desktop
        refresh supplies the prepared rows, merged cells and sort from the presentation worker.
        """

        page = self._window.review_page
        model = page.review_model
        if model.request_order is None:
            model.request_order = self._request_review_sort
        draw_stamp = self._review_draw_stamp()
        unchanged_draw = self._review_rows_drawn_with == draw_stamp
        previous_list = self._window._review_items
        previous_index = self._index if self._index_list is previous_list else None
        if index is None:
            index = self._index_for(fresh_items)
        else:
            index = index.with_artwork_path(cast("Path | None", draw_stamp[2]))
        if self._review_redraw_pending and index.draws_with(
            self._window._user_settings, self._window._review_root_paths
        ):
            # 0.8.36: rows drawn with the saved settings (a read or a redraw): no longer held.
            self._review_redraw_pending = False
        prepared_in_worker = prepared is not None
        if prepared is None:
            prepared = _prepare_review_draw(
                index,
                visible=self._visible_sources(index),
                old_rows=model.rows,
                previous_cells=model.cells,
                previous_list=previous_list,
                previous_index=previous_index,
                unchanged_draw=unchanged_draw,
                previous_sort=model.sorted_by,
            )
        # The draw has used its comparison with the retired queue. The published index
        # outlives that comparison and should retain only the current rows.
        index.previous = None
        index.unchanged = None
        index.changed_columns = None
        old_rows = model.rows

        def old_key(row: int) -> str:
            source = old_rows[row]
            if previous_index is not None:
                return previous_index.keys[source]
            return os.path.normcase(previous_list[source].path)

        selection_model = page.review_table.selectionModel()
        selected_keys: set[str] = set()
        current_key: str | None = None
        if restore_selection and prepared.valid_rows:
            for selected in selected_table_rows(selection_model):
                if 0 <= selected < len(old_rows):
                    selected_keys.add(old_key(selected))
            current_index = selection_model.currentIndex()
            if current_index.isValid() and 0 <= current_index.row() < len(old_rows):
                current_key = old_key(current_index.row())
        vertical_scroll = page.review_table.verticalScrollBar().value()
        review_sort_column = page.review_header.sortIndicatorSection()
        review_sort_order = page.review_header.sortIndicatorOrder()
        review_sorting_enabled = page.review_table.isSortingEnabled()
        review_updates_enabled = page.review_table.updatesEnabled()
        page.review_table.setUpdatesEnabled(False)
        page.review_table.suspend_initial_row_selection(True)
        selection_signals_were_blocked = selection_model.blockSignals(True)
        try:
            self._window._review_items = fresh_items
            self._index, self._index_list = index, fresh_items
            if self._flags_index is not index:
                self._adopt_index_flags(index)
            hover = getattr(page, "review_hover", None)
            if hover is not None:
                hover.retain(
                    fresh_items,
                    positions=index.position_by_record()
                    if prepared_in_worker or isinstance(fresh_items, ReviewProposalRows)
                    else None,
                )
            if not prepared.update_in_place:
                page.review_header.set_checked(False)
            if not prepared.keep_model:
                model.reset_rows(
                    prepared.rows,
                    prepared.cells,
                    sorted_by=prepared.sorted_by,
                    cells_source=index,
                    orders=index,
                    stale_columns=prepared.stale_columns,
                    row_positions=prepared.row_positions,
                )
            # else: the same rows drawn the same way in the same order (a visit that changed
            # nothing): the table is left as it is (resetting 81,000 rows took about a second).
            if review_sorting_enabled and model.sorted_by != (
                review_sort_column,
                review_sort_order,
            ):
                page.review_table.sortByColumn(review_sort_column, review_sort_order)

            # Model rebuilds, state-sort moves, and path-changing Apply projection can each make
            # Qt briefly attach the old current index to row zero. Keep selection signals and
            # painting suspended until the exact surviving paths have been restored, so the
            # detail pane never flashes an unrelated proposal between approval and continuation.
            selection_model.clearSelection()
            selected_rows = sorted(
                row
                for row in (
                    model.row_of_source(prepared.restore_by_key[path])
                    for path in selected_keys
                    if path in prepared.restore_by_key
                )
                if row is not None
            )
            if selected_rows:
                selection = QItemSelection()
                start = previous = selected_rows[0]
                for row in [*selected_rows[1:], None]:
                    if row is not None and row == previous + 1:
                        previous = row
                        continue
                    selection.select(model.index(start, 0), model.index(previous, 0))
                    if row is not None:
                        start = previous = row
                selection_model.select(
                    selection,
                    QItemSelectionModel.SelectionFlag.Select
                    | QItemSelectionModel.SelectionFlag.Rows,
                )
            current_row = (
                model.row_of_source(prepared.restore_by_key[current_key])
                if current_key is not None and current_key in prepared.restore_by_key
                else None
            )
            if current_row is not None:
                selection_model.setCurrentIndex(
                    model.index(current_row, 0),
                    QItemSelectionModel.SelectionFlag.NoUpdate,
                )
            elif selected_rows:
                selection_model.setCurrentIndex(
                    model.index(selected_rows[0], 0),
                    QItemSelectionModel.SelectionFlag.NoUpdate,
                )
            else:
                selection_model.clearCurrentIndex()
            page.review_table.verticalScrollBar().setValue(vertical_scroll)
        finally:
            page.review_table.suspend_initial_row_selection(False)
            selection_model.blockSignals(selection_signals_were_blocked)
            page.review_table.setUpdatesEnabled(review_updates_enabled)
            if review_updates_enabled:
                page.review_table.viewport().update()
        # Qt can apply a deferred current-index scroll after sorting or row insertion. Restore
        # the exact pre-refresh viewport after those queued layout events have been consumed.
        stable_scroll = min(vertical_scroll, page.review_table.verticalScrollBar().maximum())
        page.review_table.verticalScrollBar().setValue(stable_scroll)
        QTimer.singleShot(
            0,
            page.review_table,
            lambda value=stable_scroll: page.review_table.verticalScrollBar().setValue(
                min(value, page.review_table.verticalScrollBar().maximum())
            ),
        )

        self._review_rows_drawn_with = draw_stamp
        self._shown_view = self._view_inputs()
        visible_count = prepared.visible_count
        self._show_review_counts(visible_count)
        if defer_selection_render:
            self.sync_review_header_checkbox()
        elif visible_count == 0:
            self._window.review_selection_controller.clear_review_selection()
        elif prepared.update_in_place:
            self.sync_review_header_checkbox()
            if selection_model.hasSelection():
                self._window.review_selection_controller.on_review_selection_changed()
        elif selection_model.hasSelection():
            self._window.review_selection_controller.on_review_selection_changed()
        elif selected_keys:
            self._window.review_selection_controller.clear_review_selection()
        self._window.library_actions_controller.update_filename_rename_action()
        self.reload_damaged_sources()

    def _review_draw_stamp(self) -> tuple[object, ...]:
        """What a drawn Review row depends on besides its item (0.7.74)."""

        receipt = self._window._last_artwork_receipt
        return (
            review_flag_inputs(self._window._user_settings),
            self._window._review_root_paths,
            None if receipt is None else receipt.source_path,
        )

    def _show_review_counts(self, visible_count: int) -> None:
        page = self._window.review_page
        active_filter = self.has_review_filters()
        if self._showing_opening_page and page.queue_read_state != "failed":
            page.review_filter_count.setText("Preview · Loading the full queue…")
        elif page.queue_read_state == "ready":
            page.review_filter_count.setText(
                (
                    f"{visible_count} Applied of {len(self._window._review_items)} proposals"
                    if self._window._review_state_filter == "applied"
                    else f"{visible_count} of {len(self._window._review_items)} proposals"
                    if active_filter
                    else f"{visible_count} proposals"
                )
                # 0.7.80: an action's refresh is being read in the background.
                + (" · refreshing…" if self._review_rows_predate_write else "")
            )
        page.clear_review_filter_button.setEnabled(active_filter)
        opened = not self._showing_opening_page
        if visible_count == 0 and opened:
            page.refresh_empty_detail()
        page.review_empty_state.setVisible(not self._window._review_items and opened)
        page._update_prompt()
        # 0.8.5: the state chips and the apply bar follow the loaded rows.
        self.update_review_apply_bar()

    def reload_damaged_sources(self) -> None:
        """List the damaged sources retained for manual review beside the proposals (0.7.40).

        0.8.33: in the desktop application they come with the queue's background read (the
        last one's), so a filter or a redraw no longer reads them on the GUI thread; tests and
        embedders read them here, as before.
        """

        if self._showing_opening_page:
            return
        records = self._damaged_records if self._window._defer_startup_work else None
        loaded = self._loaded_damaged_rows if records is not None else None
        index = self._index
        if (
            loaded is not None
            and index is not None
            and self._index_list is self._window._review_items
            and index.items is loaded[0]
        ):
            rows = loaded[1]  # made with these very rows on the read's worker
        else:
            if records is None:
                with self._window._session_factory() as session:
                    records = read_damaged_source_records(session)
            rows = damaged_source_rows(
                records,
                self._window._review_items,
                decode=decode_damage_rows(self._window._session_factory, records),
            )
        if rows == self._shown_damaged_rows:
            return  # 0.8.33: the same rows: the tab is left as it is (rebuilt per redraw before)
        self._shown_damaged_rows = rows
        self._window.review_page.damaged_sources_panel.set_rows(rows)
        self._window.review_page.review_queue_tabs.setTabText(
            1,
            f"{words.QUEUE_DAMAGED_SOURCES()} ({len(rows):,})"
            if rows
            else words.QUEUE_DAMAGED_SOURCES(),
        )
        # 0.8.58: the rail's Other lists count them.
        self._window.review_page.review_filters_rail.set_list_count("damaged", len(rows))

    @Slot(str)
    def _show_damaged_source_in_library(self, path_text: str) -> None:
        """Open Library filtered to damaged sources with this file found by name."""

        self._window.library_page.show_library_state("damaged_source", text=Path(path_text).name)

    @Slot(str)
    def open_source_proposal(self, path_text: str) -> None:
        """Show a source's proposal in the Proposals list."""

        page = self._window.review_page
        path = Path(path_text)
        page.show_identification_proposals()
        if self.select_review_path(path):
            page.review_table.setFocus()
            return
        if self.has_review_filters():
            self.clear_review_filters()
        if not self.select_review_path(path):
            self.reload_review_queue(after_write=False, then=lambda: self.select_review_path(path))
        page.review_table.setFocus()

    def publish_completed_review_apply(
        self, changed_paths: Sequence[Path] | None = None, *, follow_saved_covers: bool = True
    ) -> None:
        """Publish durable values and move focus to the pre-Apply next work item
        (``changed_paths``, 0.8.36: the files the Apply wrote, old and new paths)."""

        # The continuation should have been captured when Apply was accepted. Reconstruct it
        # from the still-visible pre-transaction model if an older/queued path did not retain it.
        if self._window._pending_review_continuation is None:
            self.capture_review_continuation(replace_existing=True)
        self._window.inventory_model.reload()
        self.reload_review_queue_and_continue(
            changed_paths, follow_saved_covers=follow_saved_covers
        )

    @Slot()
    def clear_review_filters(self) -> None:
        """Clear both text search and workflow-state filtering."""

        page = self._window.review_page
        self._window._review_state_filter = "all"
        self._window.review_workspace.filter_chips.set_current("all")
        page.review_search_box.blockSignals(True)
        page.review_search_box.clear()
        page.review_search_box.blockSignals(False)
        self._research = ()
        # 0.8.58: and every rail filter.
        self._facet_filters = frozenset()
        page.review_filters_rail.set_active(())
        page.review_filter_chip_row.set_filters(())
        if page.review_queue_tabs.currentIndex() != 0:
            page.review_queue_tabs.setCurrentIndex(0)
        self.show_review_filter_change()

    def show_review_filter_change(self) -> None:
        """Show Review after a filter changed (0.7.80: the loaded rows, filtered again).

        The desktop application filters the rows it has (a refresh still being read shows
        with the same filter when it arrives); without ``defer_startup_work`` the queue is
        read again, as before.
        """

        if self._window._defer_startup_work:
            if self._request_filter(select_first=True):
                return
            self.show_review_queue(self._window._review_items)
        else:
            self.reload_review_queue()
        self._select_first_match()

    def _select_first_match(self) -> None:
        page = self._window.review_page
        if (
            page.review_queue_tabs.currentIndex() == 0
            and page.review_model.rowCount()
            and not page.review_table.selectionModel().hasSelection()
        ):
            self._select_review_row(0)

    def review_item_at_row(self, row: int) -> ReviewQueueItem:
        """Resolve a visible Review row after user sorting."""

        source_index = self._window.review_page.review_model.source_index(row)
        if not 0 <= source_index < len(self._window._review_items):
            raise IndexError("Review row no longer maps to a persisted proposal.")
        return self._window._review_items[source_index]

    def review_row_for_item(self, item: ReviewQueueItem) -> int | None:
        """Locate the exact visible proposal whose State the detail pane is updating."""

        model = self._window.review_page.review_model
        items = self._window._review_items
        index = self._index
        if index is not None and self._index_list is items:
            source = index.position_by_record().get(item.inventory_record_id)
            if source is not None and items[source].path == item.path:
                return model.row_of_source(source)
        return next(
            (
                row
                for row, source in enumerate(model.rows)
                if 0 <= source < len(items) and items[source].path == item.path
            ),
            None,
        )

    @Slot()
    def show_warning_rows(self) -> None:
        page = self._window.review_page
        page.warning_notice.hide()
        page.review_search_box.blockSignals(True)
        page.review_search_box.clear()
        page.review_search_box.blockSignals(False)
        self._window._review_state_filter = "all"
        self._window.review_workspace.filter_chips.set_current("all")
        self.set_review_facets({"issue:warning"})

    def report_warnings(self, count: int, reason: str) -> None:
        page = self._window.review_page
        page.warning_count.setText(words.LEFT_OUT(n=count, reason=warning_text(reason)))
        page.warning_notice.setVisible(count > 0)

    @Slot(bool)
    def toggle_all_review_rows(self, checked: bool) -> None:
        """Select or clear every currently loaded Review proposal via the header checkbox."""
        page = self._window.review_page
        if checked:
            index = self.review_queue_index()
            masks = index.facet_masks
            warning = 1 << BITS["issue:warning"]
            excluded = [
                row
                for row in range(page.review_model.rowCount())
                if masks[page.review_model.source_index(row)] & warning
            ]
            if not excluded:
                page.review_table.selectAll()
            else:
                selection = QItemSelection()
                start = 0
                for end in [*excluded, page.review_model.rowCount()]:
                    if start < end:
                        selection.select(
                            page.review_model.index(start, 0), page.review_model.index(end - 1, 0)
                        )
                    start = end + 1
                page.review_table.selectionModel().select(
                    selection,
                    QItemSelectionModel.SelectionFlag.ClearAndSelect
                    | QItemSelectionModel.SelectionFlag.Rows,
                )
                self.report_warnings(
                    len(excluded), approval_warnings(self.review_item_at_row(excluded[0]))[0]
                )
        else:
            page.review_table.clearSelection()
            page.warning_notice.hide()
        self.sync_review_header_checkbox()

    def sync_review_header_checkbox(self) -> None:
        """Reflect whether all loaded Review rows are selected back onto the header checkbox."""
        page = self._window.review_page
        total_rows = page.review_model.rowCount()
        selected_rows = self._window.review_selection_controller.selected_count()
        state = (
            Qt.CheckState.Unchecked
            if selected_rows == 0 or total_rows == 0
            else Qt.CheckState.Checked
            if selected_rows == total_rows
            else Qt.CheckState.PartiallyChecked
        )
        page.review_header.set_check_state(state)

    def select_review_path(self, path: Path) -> bool:
        """Restore one queue selection after a reload without relying on row order.

        0.8.33: rows are matched by the index's case-folded path texts (``Path`` equality on
        Windows), not by a ``Path`` made per row."""

        page = self._window.review_page
        index = self.review_queue_index()
        wanted = os.path.normcase(path)
        source = index.source_by_path_key().get(wanted)
        row = None if source is None else page.review_model.row_of_source(source)
        if row is not None:
            model_index = page.review_model.index(row, 0)
            page.review_table.selectionModel().select(
                model_index,
                QItemSelectionModel.SelectionFlag.ClearAndSelect
                | QItemSelectionModel.SelectionFlag.Rows,
            )
            page.review_table.selectionModel().setCurrentIndex(
                model_index,
                QItemSelectionModel.SelectionFlag.NoUpdate,
            )
            return True
        self._window.review_selection_controller.clear_review_selection()
        return False

    def review_paths_in_queue(self, paths: Sequence[Path]) -> tuple[Path, ...]:
        """The given absolute paths that have a row in the loaded queue (0.8.33: from the
        index's absolute path texts, not a ``Path`` per queue row)."""

        index = self.review_queue_index()
        return tuple(path for path in paths if index.sources_at_absolute((path,)))

    def select_review_paths(self, paths: tuple[Path, ...]) -> bool:
        """Restore an exact single or multi-row Review selection after a queue refresh."""

        page = self._window.review_page
        index = self.review_queue_index()
        requested = {os.path.normcase(path.absolute()) for path in paths}
        selection_model = page.review_table.selectionModel()
        selection_model.clearSelection()
        matched: set[str] = set()
        rows: list[int] = []
        for source in index.sources_at_absolute(paths):
            row = page.review_model.row_of_source(source)
            if row is not None:
                rows.append(row)
                matched.add(index.absolute_keys[source])
        rows.sort()
        if rows:
            selection = QItemSelection()
            for row in rows:
                selection.select(page.review_model.index(row, 0), page.review_model.index(row, 0))
            selection_model.select(
                selection,
                QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
            )
            selection_model.setCurrentIndex(
                page.review_model.index(rows[0], 0),
                QItemSelectionModel.SelectionFlag.NoUpdate,
            )
        return matched == requested

    def capture_review_continuation(self, *, replace_existing: bool = False) -> None:
        """Remember the next visible work item without following a renamed/sorted row."""

        if self._window._pending_review_continuation is not None and not replace_existing:
            return
        self._window._pending_review_continuation = self.make_review_continuation()

    def make_review_continuation(self) -> ReviewQueueContinuation | None:
        """Capture the next visible Review item without mutating Apply continuation state."""

        page = self._window.review_page
        selected_rows = selected_table_rows(page.review_table.selectionModel())
        if not selected_rows:
            return None
        selected_set = set(selected_rows)
        next_row = next(
            (
                row
                for row in range(selected_rows[-1] + 1, page.review_model.rowCount())
                if row not in selected_set
            ),
            None,
        )
        if next_row is None:
            next_row = next(
                (row for row in range(selected_rows[0] - 1, -1, -1) if row not in selected_set),
                None,
            )
        next_path = (
            None if next_row is None else Path(self.review_item_at_row(next_row).path).absolute()
        )
        return ReviewQueueContinuation(
            next_path=next_path,
            fallback_row=selected_rows[0],
            scroll_value=page.review_table.verticalScrollBar().value(),
        )

    def capture_inventory_continuation(self) -> ReviewQueueContinuation | None:
        """Capture the next visible Inventory item for post-Delete keyboard flow."""

        selected_rows = selected_table_rows(
            self._window.library_page.inventory_table.selectionModel()
        )
        if not selected_rows:
            return None
        selected_set = set(selected_rows)
        next_row = next(
            (
                row
                for row in range(selected_rows[-1] + 1, self._window.inventory_model.rowCount())
                if row not in selected_set
            ),
            None,
        )
        if next_row is None:
            next_row = next(
                (row for row in range(selected_rows[0] - 1, -1, -1) if row not in selected_set),
                None,
            )
        next_path = (
            None
            if next_row is None
            else self._window.inventory_model.record_at(next_row).path.absolute()
        )
        return ReviewQueueContinuation(
            next_path=next_path,
            fallback_row=selected_rows[0],
            scroll_value=self._window.library_page.inventory_table.verticalScrollBar().value(),
        )

    def continue_inventory_after_delete(self, continuation: ReviewQueueContinuation | None) -> None:
        """Select the next Inventory item after a successful recoverable Delete."""

        if continuation is None:
            return
        next_path = continuation.next_path
        for row in range(self._window.inventory_model.rowCount()):
            if (
                next_path is None
                or self._window.inventory_model.record_at(row).path.absolute() != next_path
            ):
                continue
            index = self._window.inventory_model.index(row, 0)
            selection_model = self._window.library_page.inventory_table.selectionModel()
            selection_model.select(
                index,
                QItemSelectionModel.SelectionFlag.ClearAndSelect
                | QItemSelectionModel.SelectionFlag.Rows,
            )
            selection_model.setCurrentIndex(index, QItemSelectionModel.SelectionFlag.NoUpdate)
            break
        else:
            if self._window.inventory_model.canFetchMore():
                self._window.inventory_model.fetchMore()
                QTimer.singleShot(0, lambda: self.continue_inventory_after_delete(continuation))
                return
            if self._window.inventory_model.rowCount() > 0:
                row = min(continuation.fallback_row, self._window.inventory_model.rowCount() - 1)
                index = self._window.inventory_model.index(row, 0)
                selection_model = self._window.library_page.inventory_table.selectionModel()
                selection_model.select(
                    index,
                    QItemSelectionModel.SelectionFlag.ClearAndSelect
                    | QItemSelectionModel.SelectionFlag.Rows,
                )
                selection_model.setCurrentIndex(index, QItemSelectionModel.SelectionFlag.NoUpdate)
        scroll_bar = self._window.library_page.inventory_table.verticalScrollBar()
        scroll_value = min(continuation.scroll_value, scroll_bar.maximum())
        scroll_bar.setValue(scroll_value)
        QTimer.singleShot(0, lambda: scroll_bar.setValue(scroll_value))
        self._window.library_actions_controller.sync_inventory_header_checkbox()
        self._window.library_actions_controller.update_library_actions()

    def continue_review_after_apply(self) -> None:
        """Select the next queue item while keeping the viewport near its prior location."""

        continuation = self._window._pending_review_continuation
        self._window._pending_review_continuation = None
        self._continue_review_with(continuation)

    def reload_review_queue_and_continue(
        self, changed_paths: Sequence[Path] | None = None, *, follow_saved_covers: bool = True
    ) -> None:
        """Refresh Review, then select the pending continuation's next row.

        0.7.80: the continuation is taken now and kept with the refresh, which the desktop
        application reads in the background; it is followed when the refreshed rows are shown.
        """

        continuation = self._window._pending_review_continuation
        self._window._pending_review_continuation = None
        self.reload_review_queue(
            defer_selection_render=True,
            restore_selection=False,
            then=lambda: self._continue_review_with(continuation),
            changed_paths=changed_paths,
            follow_saved_covers=follow_saved_covers,
        )

    def continue_after_decision(self, continuation: ReviewQueueContinuation) -> None:
        """Keep the next visible song and the keyboard together as decided rows leave."""
        page = self._window.review_page
        if page.review_model.rowCount():
            self._continue_review_with(continuation)
        else:
            self._window.review_selection_controller.on_review_selection_changed()
        if page.review_table.isVisible():
            page.review_table.setFocus()

    def _continue_review_with(self, continuation: ReviewQueueContinuation | None) -> None:
        page = self._window.review_page
        requests = self._window.review_selection_controller.selection_requests
        if continuation is None:
            self._window.review_selection_controller.clear_review_selection()
            return
        selected = bool(
            continuation.next_path is not None and self.select_review_path(continuation.next_path)
        )
        if not selected and page.review_model.rowCount() > 0:
            row = min(continuation.fallback_row, page.review_model.rowCount() - 1)
            index = page.review_model.index(row, 0)
            selection_model = page.review_table.selectionModel()
            selection_model.select(
                index,
                QItemSelectionModel.SelectionFlag.ClearAndSelect
                | QItemSelectionModel.SelectionFlag.Rows,
            )
            selection_model.setCurrentIndex(
                index,
                QItemSelectionModel.SelectionFlag.NoUpdate,
            )
        elif not selected:
            self._window.review_selection_controller.clear_review_selection()
        final_selection = page.review_table.selectionModel().selectedRows()
        if (
            final_selection
            and self._window.review_selection_controller.selection_requests == requests
        ):
            # The atomic reload restores selection with signals blocked. When the fallback is
            # the same sole row, Qt correctly emits no later selectionChanged signal, so render
            # the final durable row explicitly if no selection signal already rendered it.
            self._window.review_selection_controller.on_review_selection_changed()
        scroll_bar = page.review_table.verticalScrollBar()
        scroll_value = min(continuation.scroll_value, scroll_bar.maximum())
        scroll_bar.setValue(scroll_value)
        QTimer.singleShot(
            0,
            lambda value=scroll_value: page.review_table.verticalScrollBar().setValue(value),
        )

    def clear_review_continuation(self) -> None:
        self._window._pending_review_continuation = None
