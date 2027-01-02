"""What Review shows for a loaded queue, computed once per load (0.8.33, part RA).

Review's queue (about 20,000 proposals on a production library) is read off the GUI thread;
:func:`build_review_queue_index` then derives, on the same worker, everything the page shows for
it and every count it gives, so the GUI thread only looks values up:

* each row's change flags and path change kind (the naming policy Apply uses: the expensive
  part), its eight cell texts and its row tone (:class:`ReviewRowCells`);
* the keys rows are matched by (the case-folded path text), the folded search text of the filter
  box, and the paths' absolute forms and parents, so the operation scope (the Library's selected
  folders and files) is checked with string comparisons (:meth:`ReviewQueueIndex.in_scope`);
* the state chips' counts, the apply bar's renames and moves, and which rows wait for the
  reviewer (the rail's count, Approve All) or for their write;
* which rows are unchanged since the queue shown before (their drawn row is kept).

Every value is a pure function of the rows, the settings Review draws rows with
(``review_items.REVIEW_ROW_SETTINGS``), the library roots and the last artwork write's file:
:meth:`ReviewQueueIndex.draws_with` says whether an index still describes them. Before 0.8.33
the GUI thread recomputed these per call (the rail's count parsed every row's path again: 9.5 s
per Review visit on production). A worker that builds an index asks its ``yield_gil`` between
rows; the desktop passes ``application.gui_yield.pause_for_gui`` (0.8.34), which leaves the GIL
to a busy GUI thread.
"""

from __future__ import annotations

import bisect
import itertools
import os
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, fields, replace
from functools import partial
from operator import attrgetter
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING, Any, Final, Literal, cast, overload

from beatneat.application.confidence_calibration import displayed_confidence
from beatneat.application.evidence_confidence import confidence_threshold_of
from beatneat.application.gui_yield import sort_pausing
from beatneat.application.parallel_work import ordered_map
from beatneat.application.review_queue_paths import PARALLEL_ROWS
from beatneat.application.review_rows import review_row_facts
from beatneat.application.review_rows import review_search_text as review_search_text
from beatneat.application.review_warnings import approval_warnings, titles_disagree
from beatneat.domain.identification import ReviewQueueItem
from beatneat.domain.pipeline import ReviewState
from beatneat.domain.scope import ScanRoot
from beatneat.ui import messages_review
from beatneat.ui import review_messages as words
from beatneat.ui.review_confidence import review_confidence_tone
from beatneat.ui.review_facets import (
    BITS,
    ReviewFacets,
    changed_field_bits,
    changes_text,
    evidence_text,
    facets_of,
    patched_facets,
    row_facet_mask,
    with_path_kind,
)
from beatneat.ui.review_items import (
    REVIEW_ROW_SETTINGS,
    review_damage_badge,
    review_duration_text,
    review_flag_inputs,
    review_item_path_change_kind,
    review_item_requires_album_recheck,
    review_item_requires_identity_recheck,
    review_item_requires_user_action,
    review_state_word_pair,
)
from beatneat.ui.review_proposal_rows import ReviewProposalEdit, ReviewProposalRows
from beatneat.ui.review_removals import removal_summary
from beatneat.ui.window_text import format_confidence, format_duration_mentions

if TYPE_CHECKING:
    from beatneat.config import UserSettings

REVIEW_COLUMNS = 10
CONFIDENCE_COLUMN = 4
STATE_COLUMN = 6
DURATION_COLUMN = 7
# 0.8.58 (Review option D): what the proposal changes and the evidence behind it (from the row's
# facet mask, ``review_facets``), after the eight columns before them.
CHANGES_COLUMN = 8
EVIDENCE_COLUMN = 9

type ScopeKey = tuple[tuple[tuple[str, bool], ...], frozenset[str]]
_SCOPE_CACHE_ENTRIES: Final = 4
_SCOPE_CACHE_LOCK = Lock()


def _remember_scope[T](cache: dict[ScopeKey, T], scope: ScopeKey, value: T) -> T:
    # The GUI and reload worker can share this cache. Keep expensive scans outside the lock.
    with _SCOPE_CACHE_LOCK:
        retained = cache.setdefault(scope, value)
        if len(cache) > _SCOPE_CACHE_ENTRIES:
            del cache[next(iter(cache))]
    return retained


CELL_TEXTS: Final = 0
CELL_TONE: Final = 1
CELL_KEYS: Final = 2

# Texts, row tone and UTF-16 sort keys. Plain tuples of values can leave cyclic collection.
type ReviewRowCells = tuple[tuple[str, ...], str | None, tuple[bytes, ...]]


def review_cells(texts: tuple[str, ...], tone: str | None) -> ReviewRowCells:
    return texts, tone, tuple(sort_key(text) for text in texts)


def changed_cell_text(cells: ReviewRowCells, column: int, text: str) -> ReviewRowCells:
    if cells[CELL_TEXTS][column] == text:
        return cells
    texts, tone, keys = cells
    new_texts, new_keys = list(texts), list(keys)
    new_texts[column] = text
    new_keys[column] = sort_key(text)
    return tuple(new_texts), tone, tuple(new_keys)


def sort_key(text: str) -> bytes:
    """Qt's string order (``QString::compare``, case-sensitive): UTF-16 code units."""

    return text.encode("utf-16-be", "surrogatepass")


def review_row_cells(
    item: ReviewQueueItem,
    *,
    has_metadata_changes: bool,
    has_path_change: bool,
    artwork_updated: bool,
    duration_display: Literal["seconds", "minutes_seconds"],
    confidence_routing: str = "score",
    confidence_threshold: int = 95,
) -> ReviewRowCells:
    """The texts and tone of one Review row (before 0.8.33: ``_review_queue_row``'s items)."""

    _pair, cells, _mask = _row_drawing(
        item,
        has_metadata_changes=has_metadata_changes,
        has_path_change=has_path_change,
        artwork_updated=artwork_updated,
        duration_display=duration_display,
        confidence_routing=confidence_routing,
        confidence_threshold=confidence_threshold,
    )
    return cells


def review_duration_cell(
    item: ReviewQueueItem, duration_display: Literal["seconds", "minutes_seconds"]
) -> str:
    """The Duration integrity cell: the damage badge, or the duration evidence."""

    return review_damage_badge(item) or format_duration_mentions(
        review_duration_text(item), duration_display
    )


def _changes_column(item: ReviewQueueItem, mask: int, kind: str) -> str:
    """Name removals first, without also counting their fields as ordinary edits."""
    if item.candidate_status == "applied" and not item.apply_undone:
        return words.STATE_APPLIED()
    if not item.cleared_fields:
        return changes_text(mask, kind)
    for field_name in item.cleared_fields:
        mask &= ~(1 << BITS[f"change:{field_name}"])
    removals = removal_summary(item.cleared_fields)
    other = changes_text(mask, kind)
    return removals if other == changes_text(0, "none") else f"{removals} · {other}"


def _row_drawing(
    item: ReviewQueueItem,
    *,
    has_metadata_changes: bool,
    has_path_change: bool,
    artwork_updated: bool,
    duration_display: Literal["seconds", "minutes_seconds"],
    confidence_routing: str = "score",
    confidence_threshold: int = 95,
    path_kind: str | None = None,
    mask: int | None = None,
    metadata_fields: int | None = None,
    rechecks: tuple[bool, bool] | None = None,
) -> tuple[tuple[str, str], ReviewRowCells, int]:
    """A row's State words without and with a path change (``review_state_word_pair``), its
    cells and its facet mask (0.8.58, ``review_facets``; ``mask``: the row's, when known). 0.8.36
    (part RA): each recheck is worked out once (the State word and the tone each worked them out
    before: most of a row's cost). ``path_kind``: the row's path change kind ("rename", "move";
    without it a path change is named "Path")."""

    kind = path_kind if path_kind is not None else ("path" if has_path_change else "none")
    if rechecks is None:
        rechecks = (
            review_item_requires_identity_recheck(item),
            review_item_requires_album_recheck(item),
        )
    pair = review_state_word_pair(
        item,
        has_metadata_changes=has_metadata_changes,
        artwork_updated=artwork_updated,
        rechecks=rechecks,
    )
    album_values = tuple(
        dict.fromkeys(value for value in (item.current_album, item.proposed_album) if value)
    )
    album_text = " → ".join(album_values) if album_values else "Unknown album"
    # 0.8.37 part AC2: under calibrated routing the evidence confidence.
    shown = displayed_confidence(
        item.confidence_score,
        item.evidence_confidence,
        confidence_routing,
        threshold=confidence_threshold,
        evidence_json=item.evidence_confidence_json,
    )
    attention = rechecks[0] or rechecks[1] or bool(approval_warnings(item))
    if mask is None:
        mask = row_facet_mask(
            item,
            path_kind=kind,
            attention=attention,
            shown=shown,
            has_changes=has_metadata_changes,
            metadata_fields=metadata_fields,
        )
    texts = (
        Path(item.path).name,
        item.proposed_artist or "Unknown artist",
        item.proposed_title or "Unknown title",
        album_text,
        format_confidence(shown),
        item.provider,
        pair[has_path_change],
        review_duration_cell(item, duration_display),
        _changes_column(item, mask, kind),
        evidence_text(mask),
    )
    tone = (
        "success"
        if (item.candidate_status == "applied" and not item.apply_undone) or artwork_updated
        else "failure"
        if item.damaged_source
        else "attention"
        if attention
        else review_confidence_tone(shown)
    )
    cells = review_cells(texts, tone)
    warning = mask & (1 << BITS["issue:warning"])
    if warning or item.apply_undone:
        # Confidence stays visible in the narrow layout. Keep the numeric sort key.
        painted = list(texts)
        if warning:
            painted[CONFIDENCE_COLUMN] = (
                f"{texts[CONFIDENCE_COLUMN]} · {words.QUEUE_LOOK()}"
                if titles_disagree(item.provider, item.current_title, item.proposed_title)
                else messages_review.CHECK_ROW(score=texts[CONFIDENCE_COLUMN])
            )
        if item.apply_undone:
            original = messages_review.ORIGINAL_SCORE(score=painted[CONFIDENCE_COLUMN])
            painted[CONFIDENCE_COLUMN] = f"{original} · {messages_review.UNDONE_ROW()}"
        cells = tuple(painted), tone, cells[CELL_KEYS]
    return pair, cells, mask


def _redrawn_cells(
    cells: ReviewRowCells, state: str, duration: str | None = None, changes: str | None = None
) -> ReviewRowCells:
    """``cells`` with another State text and, when given, another Duration integrity text and
    Changes text (the same object when none changes)."""

    texts, tone, keys = cells
    if (
        texts[STATE_COLUMN] == state
        and (duration is None or texts[DURATION_COLUMN] == duration)
        and (changes is None or texts[CHANGES_COLUMN] == changes)
    ):
        return cells
    new_texts = list(texts)
    new_keys = list(keys)
    if texts[STATE_COLUMN] != state:
        new_texts[STATE_COLUMN] = state
        new_keys[STATE_COLUMN] = sort_key(state)
    if duration is not None and texts[DURATION_COLUMN] != duration:
        new_texts[DURATION_COLUMN] = duration
        new_keys[DURATION_COLUMN] = sort_key(duration)
    if changes is not None and texts[CHANGES_COLUMN] != changes:
        new_texts[CHANGES_COLUMN] = changes
        new_keys[CHANGES_COLUMN] = sort_key(changes)
    return tuple(new_texts), tone, tuple(new_keys)


def scope_key(roots: Sequence[ScanRoot], files: Sequence[Path]) -> ScopeKey:
    """The operation scope as ``operation_scope_matcher`` compares it: absolute, with the
    platform's case rule (``os.path.normcase``: case-insensitive on Windows only, as ``Path``
    equality)."""

    return (
        tuple((os.path.normcase(root.path.absolute()), root.recursive) for root in roots),
        frozenset(os.path.normcase(path.absolute()) for path in files),
    )


@dataclass(frozen=True, slots=True)
class _Row:
    """Everything the index keeps for one row (``_row_values``)."""

    has_changes: bool
    kind: str
    pair: tuple[str, str]
    cells: ReviewRowCells
    key: str
    path_key: str
    absolute_key: str
    parent_key: str
    ancestors: tuple[str, ...]
    search_text: str
    applied: bool  # written, and the change still stands
    decide: bool
    pending: bool
    user_action: bool
    mask: int = 0
    # 0.8.62: the row's facts (``review_row_facts``) for the decisions over a selection.
    facts: int = 0


def _row_values(
    item: ReviewQueueItem,
    *,
    settings: UserSettings,
    roots: tuple[Path, ...],
    artwork_path: Path | None,
    confidence_threshold: int,
    kind: str | None = None,
) -> _Row:
    """One row's values (``build_review_queue_index``); ``kind``: its path change kind, when
    the caller worked it out already."""

    path = Path(item.path)
    absolute = path.absolute()
    metadata_fields = changed_field_bits(item)
    has_changes = bool(metadata_fields)
    if kind is None:
        kind = review_item_path_change_kind(item, settings=settings, available_roots=roots)
    has_path_change = kind != "none"
    is_applied = item.candidate_status == "applied"
    pending = bool(
        item.review_state == ReviewState.APPROVED.value
        and not is_applied
        and (
            item.saved_cover
            or (item.effective_change_state != "no_changes" and (has_changes or has_path_change))
        )
    )
    # Each recheck is worked out once: the row's State, tone and facts use it.
    rechecks = (
        review_item_requires_identity_recheck(item),
        review_item_requires_album_recheck(item),
    )
    pair, cells, mask = _row_drawing(
        item,
        has_metadata_changes=has_changes,
        has_path_change=has_path_change,
        artwork_updated=artwork_path is not None and path == artwork_path,
        duration_display=settings.duration_display,
        confidence_routing=confidence_routing_of(settings),
        confidence_threshold=confidence_threshold,
        path_kind=kind,
        metadata_fields=metadata_fields,
        rechecks=rechecks,
    )
    absolute_text = os.path.normcase(absolute)
    path_text = os.path.normcase(path)
    ancestors = _ancestor_keys(absolute, absolute_text)
    return _Row(
        has_changes=has_changes,
        kind=kind,
        pair=pair,
        cells=cells,
        key=os.path.normcase(item.path),
        path_key=absolute_text if path_text == absolute_text else path_text,
        absolute_key=absolute_text,
        parent_key=ancestors[0] if ancestors else absolute_text,
        ancestors=ancestors,
        search_text=review_search_text(item),
        applied=is_applied and not item.apply_undone,
        decide=item.apply_undone
        or (item.review_state == ReviewState.REQUIRED.value and not is_applied),
        pending=pending,
        user_action=review_item_requires_user_action(item, has_path_change=has_path_change),
        mask=mask,
        facts=review_row_facts(item, rechecks),
    )


def _ancestor_keys(absolute: Path, absolute_text: str) -> tuple[str, ...]:
    """``tuple(os.path.normcase(parent) for parent in absolute.parents)`` from the texts
    (0.8.36: a ``Path`` per parent per row was a tenth of a queue index; U-09)."""

    anchor = os.path.normcase(absolute.anchor)
    rest = absolute_text[len(anchor) :]
    if not rest:
        return ()
    names = rest.split(os.sep)
    return (
        *(anchor + os.sep.join(names[:count]) for count in range(len(names) - 1, 0, -1)),
        anchor,
    )


def _path_inputs(settings: UserSettings) -> tuple[object, ...]:
    """The settings a row's path change kind depends on (``REVIEW_ROW_SETTINGS`` but the
    Duration display, which only draws the Duration integrity cell)."""

    return tuple(
        getattr(settings, name)
        for name in sorted(REVIEW_ROW_SETTINGS)
        if name not in _DRAWING_ONLY_SETTINGS
    )


# The row settings that only draw a cell (the Duration integrity text, the confidence) and never
# change a row's path change kind.
_DRAWING_ONLY_SETTINGS: Final = frozenset(
    {"duration_display", "research_confidence_routing", "research_confidence_threshold_percent"}
)


def confidence_routing_of(settings: UserSettings) -> str:
    """The confidence Review shows (0.8.37 part AC2: ``research_confidence_routing``)."""

    return str(getattr(settings, "research_confidence_routing", "score"))


def _key_positions[K](keys: Iterable[K], yield_gil: Callable[[], None] | None) -> dict[K, int]:
    if yield_gil is None:
        return dict(zip(keys, itertools.count()))
    positions: dict[K, int] = {}
    for position, key in enumerate(keys):
        if position % 1_024 == 0:
            yield_gil()
        positions[key] = position
    return positions


class _RowLookup[T](Mapping[str, T]):
    """A path's value read from the aligned queue columns when requested."""

    def __init__(self, positions: Mapping[str, int], at: Callable[[int], T]) -> None:
        self._positions = positions
        self._at = at

    def __getitem__(self, path: str) -> T:
        return self._at(self._positions[path])

    def __iter__(self) -> Iterator[str]:
        return iter(self._positions)

    def __len__(self) -> int:
        return len(self._positions)


@dataclass(eq=False, slots=True)
class ReviewQueueIndex:
    """Everything Review shows for one loaded queue (see the module). Built by
    :func:`build_review_queue_index`; the lists are aligned with ``items``."""

    items: Sequence[ReviewQueueItem]
    flag_inputs: tuple[object, ...]
    roots: tuple[Path, ...]
    duration_display: Literal["seconds", "minutes_seconds"]
    artwork_path: Path | None
    exact_paths: dict[str, int]
    pending_paths: dict[str, int]
    cells: list[ReviewRowCells]
    keys: list[str]
    path_keys: list[str]
    absolute_keys: list[str]
    parent_keys: list[str]
    ancestor_keys: list[tuple[str, ...]]
    search_texts: list[str]
    applied: list[bool]
    decide: list[bool]
    awaits_apply: list[bool]
    user_action: list[bool]
    counts: dict[str, int]
    previous: Sequence[ReviewQueueItem] | None = None
    unchanged: list[bool] | None = None
    # 0.8.36 (part RA): each row's metadata change flag, path change kind and State words
    # without and with a path change (``review_state_word_pair``): what a redraw for other
    # naming settings starts from (``redrawn_for``).
    has_changes: list[bool] = field(default_factory=list)
    kinds: list[str] = field(default_factory=list)
    state_pairs: list[tuple[str, str]] = field(default_factory=list)
    # The columns whose texts may differ from ``previous``'s (rows aligned one for one), when
    # the index is a redraw of it (None: any column).
    changed_columns: frozenset[int] | None = None
    # 0.8.37 part AC2: the confidence the rows show (``research_confidence_routing``).
    confidence_routing: str = "score"
    confidence_threshold: int = 95
    # 0.8.58 (Review option D): each row's facet mask (``review_facets.row_facet_mask``) and,
    # once asked (``facets``, warmed off the GUI thread), the rail's bit sets for the rows.
    facet_masks: list[int] = field(default_factory=list)
    # 0.8.62: each row's facts (``review_row_facts``: its state, a damaged source, its
    # rechecks), what Review's decisions count over a selection's ranges
    # (``ui/review_selection_facts.py``); ``facts_bytes`` keeps them as one byte per row.
    row_facts: list[int] = field(default_factory=list)
    _facts_bytes: bytes | None = None
    _facets: ReviewFacets | None = None
    _scopes: dict[ScopeKey, list[bool]] = field(default_factory=dict)
    _counts_by_scope: dict[ScopeKey, tuple[int, int]] = field(default_factory=dict)
    _source_by_key: dict[str, int] | None = None
    _source_by_path_key: dict[str, int] | None = None
    _sources_by_absolute_key: dict[str, int] | None = None
    _position_by_record: dict[int, int] | None = None
    # 0.8.36 (part RA): per column, each row's rank among the column's distinct sort keys
    # (``prepare_sort``), and per (column, descending) every row in that stable sort's order.
    _sorts: dict[int, _ColumnSort] = field(default_factory=dict)
    _orders: dict[tuple[int, bool], list[int]] = field(default_factory=dict)

    @property
    def flags(self) -> Mapping[str, tuple[ReviewQueueItem, bool, bool]]:
        return _RowLookup(self.exact_paths, self._flags_at)

    def _flags_at(self, position: int) -> tuple[ReviewQueueItem, bool, bool]:
        return self.items[position], self.has_changes[position], self.kinds[position] != "none"

    @property
    def path_kinds(self) -> Mapping[str, tuple[ReviewQueueItem, str]]:
        return _RowLookup(self.pending_paths, self._path_kind_at)

    def _path_kind_at(self, position: int) -> tuple[ReviewQueueItem, str]:
        return self.items[position], self.kinds[position]

    def flags_for(self, item: ReviewQueueItem) -> tuple[bool, bool] | None:
        position = self.exact_paths.get(item.path)
        if position is None or not self._matches_item(position, item):
            return None
        return self.has_changes[position], self.kinds[position] != "none"

    def path_kind_for(self, item: ReviewQueueItem) -> str | None:
        position = self.pending_paths.get(item.path)
        if position is None or not self._matches_item(position, item):
            return None
        return self.kinds[position]

    def _matches_item(self, position: int, item: ReviewQueueItem) -> bool:
        if isinstance(self.items, ReviewProposalRows):
            return self.items.matches(position, item)
        return self.items[position] is item

    def compacted(self, *, yield_gil: Callable[[], None] | None = None) -> ReviewQueueIndex:
        if isinstance(self.items, ReviewProposalRows):
            return self
        return replace(
            self, items=ReviewProposalRows.from_items(self.items, yield_gil or (lambda: None))
        )

    def draws_with(self, settings: UserSettings, roots: tuple[Path, ...]) -> bool:
        """Whether the rows' flags, kinds and cells are still the ones these inputs give."""

        return (
            self.flag_inputs == review_flag_inputs(settings)
            and self.roots == roots
            and self.duration_display == settings.duration_display
            and self.confidence_routing == confidence_routing_of(settings)
            and self.confidence_threshold == confidence_threshold_of(settings)
        )

    def with_artwork_path(self, artwork_path: Path | None) -> ReviewQueueIndex:
        """The cells drawn for another last artwork write (its file's row says
        "Artwork updated"): only the rows of the old and the new file are drawn again."""

        if artwork_path == self.artwork_path:
            return self
        cells = list(self.cells)
        pairs = list(self.state_pairs)
        # ``Path`` equality is the equality of the normcased texts (path_keys).
        wanted = {os.path.normcase(path) for path in (self.artwork_path, artwork_path) if path}
        new_key = None if artwork_path is None else os.path.normcase(artwork_path)
        changed: list[int] = []
        sources = self.source_by_path_key()
        for index in sorted(sources[key] for key in wanted if key in sources):
            key = self.path_keys[index]
            item = self.items[index]
            has_changes = self.has_changes[index]
            has_path_change = self.kinds[index] != "none"
            pair, cells[index], _mask = _row_drawing(
                item,
                has_metadata_changes=has_changes,
                has_path_change=has_path_change,
                artwork_updated=key == new_key,
                duration_display=self.duration_display,
                confidence_routing=self.confidence_routing,
                confidence_threshold=self.confidence_threshold,
                path_kind=self.kinds[index] if index < len(self.kinds) else None,
                mask=self.facet_masks[index] if index < len(self.facet_masks) else None,
            )
            if index < len(pairs):
                pairs[index] = pair
            changed.append(index)
        return ReviewQueueIndex(
            items=self.items,
            flag_inputs=self.flag_inputs,
            roots=self.roots,
            duration_display=self.duration_display,
            confidence_routing=self.confidence_routing,
            confidence_threshold=self.confidence_threshold,
            artwork_path=artwork_path,
            exact_paths=self.exact_paths,
            pending_paths=self.pending_paths,
            cells=cells,
            keys=self.keys,
            path_keys=self.path_keys,
            absolute_keys=self.absolute_keys,
            parent_keys=self.parent_keys,
            ancestor_keys=self.ancestor_keys,
            search_texts=self.search_texts,
            applied=self.applied,
            decide=self.decide,
            awaits_apply=self.awaits_apply,
            user_action=self.user_action,
            counts=self.counts,
            previous=self.previous,
            unchanged=self.unchanged,
            has_changes=self.has_changes,
            kinds=self.kinds,
            state_pairs=pairs,
            changed_columns=self.changed_columns,
            facet_masks=self.facet_masks,
            # The artwork write changes no row's facts either.
            row_facts=self.row_facts,
            _facts_bytes=self._facts_bytes,
            # The artwork write changes no facet: the rows' bit sets are shared.
            _facets=self._facets,
            _scopes=self._scopes,
            _counts_by_scope=self._counts_by_scope,
            _source_by_key=self._source_by_key,
            _source_by_path_key=self._source_by_path_key,
            _sources_by_absolute_key=self._sources_by_absolute_key,
            _position_by_record=self._position_by_record,
            # The State texts of the redrawn rows changed: that column's ranks are updated for
            # them, and its full orders go (the model sorts by the ranks).
            _sorts={
                column: (
                    sort.updated(
                        changed, [cells[position][CELL_KEYS][column] for position in changed]
                    )
                    if changed and column == STATE_COLUMN
                    else sort
                )
                for column, sort in self._sorts.copy().items()
            },
            _orders={
                key: order
                for key, order in self._orders.copy().items()
                if not changed or key[0] != STATE_COLUMN
            },
        )

    def facts_bytes(self) -> bytes:
        """Each row's facts (``row_facts``) as one byte per row, made once (0.8.62). An index
        made without them (by hand, in a test) works them out here."""

        if self._facts_bytes is None:
            facts = self.row_facts
            if len(facts) != len(self.items):
                facts = [review_row_facts(item) for item in self.items]
            self._facts_bytes = bytes(facts)
        return self._facts_bytes

    def source_by_key(self, *, yield_gil: Callable[[], None] | None = None) -> dict[str, int]:
        """Each row's queue index by its path key (the last row of a key; made once)."""

        if self._source_by_key is None:
            self._source_by_key = _key_positions(self.keys, yield_gil)
        return self._source_by_key

    def source_by_path_key(self, *, yield_gil: Callable[[], None] | None = None) -> dict[str, int]:
        """Each row's queue index by its ``Path`` key (``path_keys``: the normcased text of
        ``Path(item.path)``, which ``Path`` equality compares; the last row of a key; made once).
        0.8.36 (part RA): Approve and Approve and apply now find the selected rows here instead of
        building a ``Path`` for every row of the queue (6.2 s for one proposal at 200,000 rows)."""

        if self._source_by_path_key is None:
            self._source_by_path_key = _key_positions(self.path_keys, yield_gil)
        return self._source_by_path_key

    def items_at_paths(self, paths: Sequence[Path]) -> dict[Path, ReviewQueueItem]:
        """The row of each of ``paths`` that has one (``Path`` equality, the last row of a
        path), keyed by the given path."""

        by_key = self.source_by_path_key()
        found: dict[Path, ReviewQueueItem] = {}
        for path in paths:
            source = by_key.get(os.path.normcase(path))
            if source is not None:
                found[path] = self.items[source]
        return found

    def sources_at_absolute(
        self, paths: Sequence[Path], *, yield_gil: Callable[[], None] | None = None
    ) -> list[int]:
        """The row whose path, made absolute, equals each of ``paths`` made absolute
        (``Path(item.path).absolute()``; the last row of a path), in queue order."""

        if self._sources_by_absolute_key is None:
            # 0.8.36: built in C (a loop per row took 0.9 s on the GUI thread at 200,000 rows);
            # ``warm_lookups`` builds it with the index, off the GUI thread.
            self._sources_by_absolute_key = _key_positions(self.absolute_keys, yield_gil)
        found = self._sources_by_absolute_key
        wanted = {os.path.normcase(path.absolute()) for path in paths}
        return sorted(found[key] for key in wanted if key in found)

    def loaded_record(self, record_id: int) -> ReviewQueueItem | None:
        """A Library paint must never build a large lookup table."""
        if self._position_by_record is None and len(self.items) > 256:
            return None
        position = self.position_by_record().get(record_id)
        return None if position is None else self.items[position]

    def position_by_record(self, *, yield_gil: Callable[[], None] | None = None) -> dict[int, int]:
        """Each row's queue index by its inventory record id (the last row of a record)."""

        if self._position_by_record is None:
            record_ids = (
                self.items.record_ids()
                if isinstance(self.items, ReviewProposalRows)
                else map(attrgetter("inventory_record_id"), self.items)
            )
            self._position_by_record = _key_positions(record_ids, yield_gil)
        return self._position_by_record

    def warm_lookups(self, *, yield_gil: Callable[[], None] | None = None) -> ReviewQueueIndex:
        """Build the index's path and record lookups now (off the GUI thread, 0.8.36): the
        decisions, the partial refreshes and the selection restore use them."""

        self.source_by_key(yield_gil=yield_gil)
        self.source_by_path_key(yield_gil=yield_gil)
        self.sources_at_absolute((), yield_gil=yield_gil)
        self.position_by_record(yield_gil=yield_gil)
        return self

    def facets(self, *, yield_gil: Callable[[], None] | None = None) -> ReviewFacets:
        """The filters rail's bit sets for these rows (0.8.58, ``review_facets``): made once,
        by the worker that made the index (``warm_facets``) or, for a small queue, here."""

        facets = self._facets
        if facets is None or facets.rows != len(self.items):
            masks = self.facet_masks
            if len(masks) != len(self.items):
                # An index made before 0.8.58's masks (never in the application): every row's
                # mask is worked out from its values.
                masks = [
                    row_facet_mask(
                        item,
                        path_kind=self.kinds[position] if position < len(self.kinds) else "none",
                        attention=False,
                        shown=None,
                    )
                    for position, item in enumerate(self.items)
                ]
                self.facet_masks = masks
            facets = facets_of(
                masks,
                self.items,
                folders=self.parent_keys,
                decide=self.decide,
                awaits_apply=self.awaits_apply,
                applied=self.applied,
                yield_gil=yield_gil,
            )
            self._facets = facets
        return facets

    def same_items(self, items: Sequence[ReviewQueueItem]) -> bool:
        """Whether these are the same records in the same order."""

        if items is self.items:
            return True
        if isinstance(self.items, ReviewProposalRows):
            if isinstance(items, ReviewProposalRows):
                return self.items.same_values(items)
            return len(items) == len(self.items) and all(
                self._matches_item(position, item) for position, item in enumerate(items)
            )
        return len(items) == len(self.items) and all(
            new is old for new, old in zip(items, self.items, strict=True)
        )

    def in_scope(
        self, scope: ScopeKey, *, yield_gil: Callable[[], None] | None = None
    ) -> list[bool]:
        """Each row's ``operation_scope_matcher`` answer for ``scope`` (recent scopes only).

        The matcher's ``source == root or (source.is_relative_to(root) and (recursive or
        source.parent == root))`` over every root becomes set lookups: the row itself among
        the roots, its parent among the folders taken without their subfolders, or any of its
        folders among the recursive roots (0.8.33: 0.3-0.8 s per new load on production when
        each row was compared with each root)."""

        cached = self._scopes.get(scope)
        if cached is not None:
            return cached
        roots, files = scope
        if not roots and not files:
            result = [True] * len(self.items)
        else:
            every_root = {root for root, _recursive in roots}
            recursive = {root for root, deep in roots if deep}
            flat = {root for root, deep in roots if not deep}
            result = []
            for source, parent, ancestors in zip(
                self.absolute_keys, self.parent_keys, self.ancestor_keys, strict=True
            ):
                if yield_gil is not None:
                    yield_gil()
                result.append(
                    source in files
                    or source in every_root
                    or parent in flat
                    or (bool(recursive) and not recursive.isdisjoint(ancestors))
                )
        return _remember_scope(self._scopes, scope, result)

    def waiting_count(self, scope: ScopeKey, *, yield_gil: Callable[[], None] | None = None) -> int:
        """The rail's Review count: in scope, waiting for a decision or, approved, a write."""

        return self._scope_counts(scope, yield_gil=yield_gil)[0]

    def awaiting_review_count(self, scope: ScopeKey) -> int:
        """Approve All's count: in scope and waiting for a reviewer's decision."""

        return self._scope_counts(scope)[1]

    def _scope_counts(
        self, scope: ScopeKey, *, yield_gil: Callable[[], None] | None = None
    ) -> tuple[int, int]:
        counted = self._counts_by_scope.get(scope)
        if counted is None:
            waiting = awaiting = 0
            for inside, user, pending in zip(
                self.in_scope(scope, yield_gil=yield_gil),
                self.user_action,
                self.awaits_apply,
                strict=True,
            ):
                if yield_gil is not None:
                    yield_gil()
                if inside:
                    waiting += user or pending
                    awaiting += user
            counted = _remember_scope(self._counts_by_scope, scope, (waiting, awaiting))
        return counted

    # -- sorting (0.8.36, part RA) -------------------------------------------------------------

    def sort_ranks(self, column: int) -> list[float] | None:
        """Each row's rank among ``column``'s distinct sort keys, when ``prepare_sort`` made
        them (equal texts share a rank; the ranks order as the keys do)."""

        sort = self._sorts.get(column)
        return None if sort is None else sort.ranks

    def full_order(self, column: int, descending: bool) -> list[int] | None:
        """Every row in the stable order of ``column`` (ties in queue order), when
        ``prepare_sort`` made it."""

        return self._orders.get((column, descending))

    def prepare_sort(
        self,
        column: int,
        descending: bool,
        *,
        yield_gil: Callable[[], None] | None = None,
    ) -> list[int]:
        """Work out ``column``'s ranks and its full order (see ``full_order``), off the GUI
        thread: the queue model sorts by them (0.8.36: sorting 81,000 rows by their texts took
        0.1-0.3 s on the GUI thread, a queue's arrival 0.76 s; 0.7-2.8 s at 200,000).

        The sorts pause for a busy GUI thread (``gui_yield.sort_pausing``) when ``yield_gil``
        is given; the order is the standard model's: the stable sort of the rows in queue
        order, descending keeping equal rows in queue order."""

        known = self._orders.get((column, descending))
        if known is not None:
            return known
        sort = self._sorts.get(column)
        if sort is None:
            sort = _ColumnSort.of([cells[CELL_KEYS][column] for cells in self.cells], yield_gil)
            self._sorts[column] = sort
        order = sort.order(descending, yield_gil)
        self._orders[(column, descending)] = order
        return order


@dataclass(frozen=True, slots=True)
class _ColumnSort:
    """One column's sort: each row's rank (``ranks``), the rank of each distinct key
    (``rank_of``) and the distinct keys in order (``distinct``). Ranks start dense (0, 1, 2 ...);
    a key a later change adds takes a rank between its neighbours' (``rank_for``), so the ranks
    still order as the keys do without ranking every row again."""

    ranks: list[float]
    rank_of: dict[bytes, float]
    distinct: list[bytes]
    dense: bool = True

    @classmethod
    def of(cls, keys: list[bytes], yield_gil: Callable[[], None] | None) -> _ColumnSort:
        distinct = list(set(keys))
        if yield_gil is None:
            distinct.sort()
        else:
            sort_pausing(distinct)
        rank_of: dict[bytes, float] = {key: rank for rank, key in enumerate(distinct)}
        ranks: list[float] = []
        for start in range(0, len(keys), 4_096):
            if yield_gil is not None:
                yield_gil()
            ranks.extend(rank_of[key] for key in keys[start : start + 4_096])
        return cls(ranks, rank_of, distinct)

    def order(self, descending: bool, yield_gil: Callable[[], None] | None) -> list[int]:
        """Every row in the stable order of the ranks (``sorted(range(n), key=...,
        reverse=...)``): equal ranks keep queue order. Dense ranks sort by counting."""

        if not self.dense:
            return sorted(range(len(self.ranks)), key=self.ranks.__getitem__, reverse=descending)
        groups: list[list[int]] = [[] for _ in range(len(self.distinct))]
        ranks = self.ranks
        for start in range(0, len(ranks), 4_096):
            if yield_gil is not None:
                yield_gil()
            for source in range(start, min(start + 4_096, len(ranks))):
                groups[int(ranks[source])].append(source)
        order: list[int] = []
        for group in reversed(groups) if descending else groups:
            order.extend(group)
        return order

    def rank_for(self, key: bytes) -> float:
        """``key``'s rank, added between its neighbours' when it is new (only ever on a
        ``copy``)."""

        rank = self.rank_of.get(key)
        if rank is not None:
            return rank
        distinct = self.distinct
        at = bisect.bisect_left(distinct, key)
        if not distinct:
            rank = 0.0
        elif at == 0:
            rank = self.rank_of[distinct[0]] - 1.0
        elif at == len(distinct):
            rank = self.rank_of[distinct[-1]] + 1.0
        else:
            rank = (self.rank_of[distinct[at - 1]] + self.rank_of[distinct[at]]) / 2
        distinct.insert(at, key)
        self.rank_of[key] = rank
        return rank

    def copy(self) -> _ColumnSort:
        """A copy whose ranks and keys can change (``rank_for``, list edits)."""

        return _ColumnSort(list(self.ranks), dict(self.rank_of), list(self.distinct), dense=False)

    def updated(self, positions: Sequence[int], keys: Sequence[bytes]) -> _ColumnSort:
        """The same sort with the rows at ``positions`` now drawn with ``keys``."""

        sort = self.copy()
        for position, key in zip(positions, keys, strict=True):
            sort.ranks[position] = sort.rank_for(key)
        return sort


_ITEM_VALUES = attrgetter(*(part.name for part in fields(ReviewQueueItem)))
_ROW_VALUES = attrgetter(*(part.name for part in fields(_Row)))


class _ItemsToSend(Sequence[tuple[Any, ...]]):
    """The queue's rows as plain values, made when a chunk of them leaves for a worker.

    0.9.13: the pool packs and unpacks in threads of its own, which never wait for a busy
    window, and a frozen dataclass with slots is packed and unpacked by Python code."""

    def __init__(self, items: Sequence[ReviewQueueItem]) -> None:
        self._items = items

    def __len__(self) -> int:
        return len(self._items)

    @overload
    def __getitem__(self, at: int) -> tuple[Any, ...]: ...
    @overload
    def __getitem__(self, at: slice) -> list[tuple[Any, ...]]: ...
    def __getitem__(self, at: int | slice) -> tuple[Any, ...] | list[tuple[Any, ...]]:
        if isinstance(at, slice):
            return [_ITEM_VALUES(item) for item in self._items[at]]
        return _ITEM_VALUES(self._items[at])


def _sent_row(values: tuple[Any, ...], **options: Any) -> tuple[Any, ...]:
    """In a worker: one row's values, both ways without their classes (``_ItemsToSend``)."""

    return _ROW_VALUES(_row_values(ReviewQueueItem(*values), **options))


def _prepare_fresh_rows(
    rows: Sequence[ReviewQueueItem],
    sources: Sequence[int],
    *,
    settings: UserSettings,
    roots: tuple[Path, ...],
    artwork_path: Path | None,
    confidence_threshold: int,
    path_kinds: Callable[[Sequence[ReviewQueueItem]], list[str]] | None,
    processes: int,
) -> Iterator[_Row]:
    """Work out fresh cells and flags in queue order, with bounded process transfers."""

    fresh = [item for item, source in zip(rows, sources, strict=True) if source < 0]
    if not fresh:
        return
    options: dict[str, Any] = {
        "settings": settings,
        "roots": roots,
        "artwork_path": artwork_path,
        "confidence_threshold": confidence_threshold,
    }
    if path_kinds is not None or processes <= 1:
        kinds = itertools.repeat(None, len(fresh)) if path_kinds is None else path_kinds(fresh)
        for item, kind in zip(fresh, kinds, strict=True):
            yield _row_values(item, kind=kind, **options)
        return
    for values in ordered_map(
        partial(_sent_row, **options),
        _ItemsToSend(fresh),
        processes=processes,
        chunk_size=96,
        minimum_items=PARALLEL_ROWS,
    ):
        yield _Row(*values)


def build_review_queue_index(
    items: Sequence[ReviewQueueItem],
    *,
    settings: UserSettings,
    roots: tuple[Path, ...],
    artwork_path: Path | None = None,
    previous: Sequence[ReviewQueueItem] | None = None,
    yield_gil: Callable[[], None] | None = None,
    reuse: ReviewQueueIndex | None = None,
    reuse_equal: bool = False,
    path_kinds: Callable[[Sequence[ReviewQueueItem]], list[str]] | None = None,
    processes: int = 1,
) -> ReviewQueueIndex:
    """Derive what Review shows for ``items`` (see the module). ``previous`` is the queue shown
    before: ``unchanged`` says which rows equal its row of the same path. ``yield_gil`` is
    called before each row (0.8.34: a worker passes ``gui_yield.pause_for_gui``). ``reuse``
    is an index of the same settings and roots: a row that is the very same object at the same
    position (an approval replaces only its own rows) or, with ``reuse_equal``, an equal row of
    the same path (a read that found the row unchanged) keeps the previous row and its values,
    which are pure functions of the row, the settings and the roots (a visit's read of 81,000
    unchanged production rows then indexes in about a second instead of 44 s).
    ``path_kinds`` (0.8.36) works out the path change kinds of the rows not kept (in worker
    processes, in their order). Without a separate path projection, ``processes`` also distributes
    the fresh rows' cells, flags and search text while the caller assembles the index."""

    rows = tuple(items)
    confidence_threshold = confidence_threshold_of(settings)
    if reuse is not None and (
        reuse.flag_inputs != review_flag_inputs(settings)
        or reuse.roots != roots
        or reuse.duration_display != settings.duration_display
        or reuse.confidence_routing != confidence_routing_of(settings)
        or reuse.confidence_threshold != confidence_threshold
    ):
        reuse = None
    if reuse is not None and previous is None and reuse.same_items(rows):
        return reuse.with_artwork_path(artwork_path)
    if reuse is not None and reuse.artwork_path != artwork_path:
        reuse = reuse.with_artwork_path(artwork_path)
    pause = yield_gil or (lambda: None)
    reused = reuse.items if reuse is not None else ()
    reuse_at: dict[str, int] = (
        {key: position for position, key in enumerate(reuse.keys)}
        if reuse is not None and reuse_equal
        else {}
    )
    # Where each row's values come from: a kept row's position in ``reuse``, or -1.
    sources: list[int] = []
    for position, item in enumerate(rows):
        source = -1
        if reuse is not None:
            # 0.8.36 (part RA): matching the kept rows is a pass of its own (a stall at scale
            # without a pause); without rows to keep it does nothing.
            pause()
            if position < len(reused) and reuse._matches_item(position, item):
                source = position
            elif reuse_at:
                found = reuse_at.get(os.path.normcase(item.path), -1)
                if found >= 0 and (
                    reuse._matches_item(found, item)
                    or (not isinstance(reused, ReviewProposalRows) and reused[found] == item)
                ):
                    source = found
        sources.append(source)
    if reuse is not None and reuse_equal:
        # The worker decoded another copy of each proposal. Keep one copy of equal rows
        # across the visible, incoming and retired indexes.
        if (
            len(sources) == len(reused)
            and all(source == position for position, source in enumerate(sources))
            and (previous is None or reuse.same_items(previous))
        ):
            return reuse
        if not isinstance(reused, ReviewProposalRows):
            rows = tuple(
                reused[source] if source >= 0 else item
                for item, source in zip(rows, sources, strict=True)
            )
            if reuse.same_items(rows) and (previous is None or reuse.same_items(previous)):
                return reuse
    previous_by_key: dict[str, ReviewQueueItem] | None = None
    if previous is not None:
        previous_by_key = {os.path.normcase(item.path): item for item in previous}
    fresh_rows = _prepare_fresh_rows(
        rows,
        sources,
        settings=settings,
        roots=roots,
        artwork_path=artwork_path,
        confidence_threshold=confidence_threshold,
        path_kinds=path_kinds,
        processes=processes,
    )
    exact_paths: dict[str, int] = {}
    pending_paths: dict[str, int] = {}
    cells: list[ReviewRowCells] = []
    keys: list[str] = []
    path_keys: list[str] = []
    absolute_keys: list[str] = []
    parent_keys: list[str] = []
    ancestor_keys: list[tuple[str, ...]] = []
    search_texts: list[str] = []
    applied: list[bool] = []
    decide: list[bool] = []
    awaits_apply: list[bool] = []
    user_action: list[bool] = []
    has_changes_list: list[bool] = []
    kinds: list[str] = []
    state_pairs: list[tuple[str, str]] = []
    masks: list[int] = []
    facts: list[int] = []
    reused_facts = reuse is not None and len(reuse.row_facts) == len(reuse.items)
    unchanged: list[bool] | None = [] if previous_by_key is not None else None
    for position, item in enumerate(rows):
        # 0.8.34 (part SB): asked between every two rows (a production row takes about 0.4 ms;
        # 64 rows were 25-40 ms of work between two yields); ``pause_for_gui`` itself decides
        # when to pause.
        pause()
        exact_paths[item.path] = position
        source = sources[position]
        if reuse is not None and source >= 0:
            has_changes = reuse.has_changes[source]
            if reuse.awaits_apply[source] and reuse.kinds[source] != "none":
                pending_paths[item.path] = position
            applied.append(reuse.applied[source])
            decide.append(reuse.decide[source])
            awaits_apply.append(reuse.awaits_apply[source])
            user_action.append(reuse.user_action[source])
            cells.append(reuse.cells[source])
            keys.append(reuse.keys[source])
            path_keys.append(reuse.path_keys[source])
            absolute_keys.append(reuse.absolute_keys[source])
            parent_keys.append(reuse.parent_keys[source])
            ancestor_keys.append(reuse.ancestor_keys[source])
            search_texts.append(reuse.search_texts[source])
            has_changes_list.append(has_changes)
            kinds.append(reuse.kinds[source])
            state_pairs.append(reuse.state_pairs[source])
            masks.append(reuse.facet_masks[source])
            facts.append(reuse.row_facts[source] if reused_facts else review_row_facts(item))
            if unchanged is not None and previous_by_key is not None:
                before = previous_by_key.get(reuse.keys[source])
                unchanged.append(before is not None and (before is item or before == item))
            continue
        row = next(fresh_rows)
        has_path_change = row.kind != "none"
        if row.pending and has_path_change:
            pending_paths[item.path] = position
        applied.append(row.applied)
        decide.append(row.decide)
        awaits_apply.append(row.pending)
        user_action.append(row.user_action)
        cells.append(row.cells)
        keys.append(row.key)
        path_keys.append(row.path_key)
        absolute_keys.append(row.absolute_key)
        parent_keys.append(row.parent_key)
        ancestor_keys.append(row.ancestors)
        search_texts.append(row.search_text)
        has_changes_list.append(row.has_changes)
        kinds.append(row.kind)
        state_pairs.append(row.pair)
        masks.append(row.mask)
        facts.append(row.facts)
        if unchanged is not None and previous_by_key is not None:
            before = previous_by_key.get(row.key)
            unchanged.append(before is not None and before == item)
    result = ReviewQueueIndex(
        items=rows,
        flag_inputs=review_flag_inputs(settings),
        roots=roots,
        duration_display=settings.duration_display,
        confidence_routing=confidence_routing_of(settings),
        confidence_threshold=confidence_threshold,
        artwork_path=artwork_path,
        exact_paths=exact_paths,
        pending_paths=pending_paths,
        cells=cells,
        keys=keys,
        path_keys=path_keys,
        absolute_keys=absolute_keys,
        parent_keys=parent_keys,
        ancestor_keys=ancestor_keys,
        search_texts=search_texts,
        applied=applied,
        decide=decide,
        awaits_apply=awaits_apply,
        user_action=user_action,
        counts=_counts(rows, applied, decide, awaits_apply, pending_paths, kinds),
        previous=previous,
        unchanged=unchanged,
        has_changes=has_changes_list,
        kinds=kinds,
        state_pairs=state_pairs,
        facet_masks=masks,
        row_facts=facts,
    )
    return (
        result.compacted(yield_gil=yield_gil) if isinstance(items, ReviewProposalRows) else result
    )


def _counts(
    rows: Sequence[ReviewQueueItem],
    applied: list[bool],
    decide: list[bool],
    awaits_apply: list[bool],
    pending_paths: Mapping[str, int],
    path_kinds: Sequence[str],
) -> dict[str, int]:
    """The state chips' counts and the apply bar's renames and moves."""

    kinds = [path_kinds[position] for position in pending_paths.values()]
    return {
        "all": len(rows),
        "decide": sum(decide),
        "approved": sum(awaits_apply),
        "applied": sum(applied),
        "renames": kinds.count("rename"),
        "moves": kinds.count("move"),
    }


def redrawn_for(
    index: ReviewQueueIndex,
    *,
    settings: UserSettings,
    roots: tuple[Path, ...],
    previous: Sequence[ReviewQueueItem] | None = None,
    yield_gil: Callable[[], None] | None = None,
    path_kinds: Callable[[Sequence[ReviewQueueItem]], list[str]] | None = None,
) -> ReviewQueueIndex:
    """The same rows drawn with other naming settings, library roots or Duration display
    (0.8.36, part RA): equal to ``build_review_queue_index(index.items, settings=settings,
    roots=roots, artwork_path=index.artwork_path)``, made from ``index``.

    Saving a naming or path setting rebuilt every row on the GUI thread (98 s at 200,000 rows,
    about 40 s for production's 81,000). Only the path change kind (the naming policy, worked
    out by ``path_kinds`` in worker processes when given) and the Duration integrity text
    depend on these settings: each row's other values, its State words with and without a path
    change and its search text are kept. ``previous``: the rows shown (their drawn cells stay
    where the State and Duration texts are unchanged)."""

    if index.draws_with(settings, roots):
        return index
    if (
        not index.state_pairs
        or len(index.kinds) != len(index.items)
        or index.confidence_routing != confidence_routing_of(settings)
        or index.confidence_threshold != confidence_threshold_of(settings)
    ):
        # An index made before 0.8.36's values (never in the application), or one showing
        # another confidence (0.8.37 part AC2: every row's confidence cell and tone): built
        # again.
        return build_review_queue_index(
            index.items,
            settings=settings,
            roots=roots,
            artwork_path=index.artwork_path,
            previous=previous,
            yield_gil=yield_gil,
        )
    pause = yield_gil or (lambda: None)
    rows = index.items
    kinds_change = (
        _path_inputs(settings) != _path_inputs_of(index.flag_inputs) or index.roots != roots
    )
    duration_change = index.duration_display != settings.duration_display
    if kinds_change:
        if path_kinds is not None:
            kinds = path_kinds(rows)
        else:
            kinds = []
            for item in rows:
                pause()
                kinds.append(
                    review_item_path_change_kind(item, settings=settings, available_roots=roots)
                )
    else:
        kinds = index.kinds
    display = settings.duration_display
    pending_paths: dict[str, int] = {}
    cells: list[ReviewRowCells] = []
    awaits_apply: list[bool] = []
    user_action: list[bool] = []
    unchanged: list[bool] = []
    masks: list[int] = list(index.facet_masks) if kinds_change else index.facet_masks
    old_cells = index.cells
    for position, item in enumerate(rows):
        if position % 64 == 0:
            pause()
        kind = kinds[position]
        has_path_change = kind != "none"
        has_changes = index.has_changes[position]
        pending = bool(
            item.review_state == ReviewState.APPROVED.value
            and item.candidate_status != "applied"
            and (
                item.saved_cover
                or (
                    item.effective_change_state != "no_changes" and (has_changes or has_path_change)
                )
            )
        )
        if pending and has_path_change:
            pending_paths[item.path] = position
        awaits_apply.append(pending)
        user_action.append(review_item_requires_user_action(item, has_path_change=has_path_change))
        old = old_cells[position]
        changes: str | None = None
        if kinds_change and position < len(masks):
            # 0.8.58: the row's facet mask and Changes text follow its path change.
            masks[position] = with_path_kind(masks[position], kind, has_changes)
            changes = _changes_column(item, masks[position], kind)
        new = _redrawn_cells(
            old,
            index.state_pairs[position][has_path_change],
            review_duration_cell(item, display) if duration_change else None,
            changes,
        )
        cells.append(new)
        unchanged.append(new is old)
    changed_columns = frozenset(
        ((STATE_COLUMN, CHANGES_COLUMN) if kinds_change else ())
        + ((DURATION_COLUMN,) if duration_change else ())
    )
    return ReviewQueueIndex(
        items=rows,
        flag_inputs=review_flag_inputs(settings),
        roots=roots,
        duration_display=display,
        confidence_routing=confidence_routing_of(settings),
        confidence_threshold=confidence_threshold_of(settings),
        artwork_path=index.artwork_path,
        exact_paths=index.exact_paths,
        pending_paths=pending_paths,
        cells=cells,
        keys=index.keys,
        path_keys=index.path_keys,
        absolute_keys=index.absolute_keys,
        parent_keys=index.parent_keys,
        ancestor_keys=index.ancestor_keys,
        search_texts=index.search_texts,
        applied=index.applied,
        decide=index.decide,
        awaits_apply=awaits_apply,
        user_action=user_action,
        counts=_counts(rows, index.applied, index.decide, awaits_apply, pending_paths, kinds),
        previous=previous,
        unchanged=unchanged if previous is not None else None,
        has_changes=index.has_changes,
        kinds=list(kinds),
        state_pairs=index.state_pairs,
        changed_columns=changed_columns,
        facet_masks=masks,
        # A row's facts do not depend on these settings.
        row_facts=index.row_facts,
        _facts_bytes=index._facts_bytes,
        # The facets follow the masks and the pending rows: shared when neither changed.
        _facets=None if kinds_change or awaits_apply != index.awaits_apply else index._facets,
        # The rows' paths are the same: their scope membership stays (not their counts).
        _scopes=index._scopes,
        _source_by_key=index._source_by_key,
        _source_by_path_key=index._source_by_path_key,
        _sources_by_absolute_key=index._sources_by_absolute_key,
        _position_by_record=index._position_by_record,
        _sorts={
            column: sort for column, sort in index._sorts.items() if column not in changed_columns
        },
        _orders={
            key: order for key, order in index._orders.items() if key[0] not in changed_columns
        },
    )


def _path_inputs_of(flag_inputs: tuple[object, ...]) -> tuple[object, ...]:
    """``_path_inputs`` of the settings ``flag_inputs`` (``review_flag_inputs``) were made of."""

    names = sorted(REVIEW_ROW_SETTINGS)
    return tuple(
        value
        for name, value in zip(names, flag_inputs, strict=True)
        if name not in _DRAWING_ONLY_SETTINGS
    )


_PER_ROW_LISTS: Final = (
    "cells",
    "keys",
    "path_keys",
    "absolute_keys",
    "parent_keys",
    "ancestor_keys",
    "search_texts",
    "applied",
    "decide",
    "awaits_apply",
    "user_action",
    "has_changes",
    "kinds",
    "state_pairs",
    "facet_masks",
    "row_facts",
)


def _row_list_values(row: _Row) -> tuple[object, ...]:
    """``row``'s value for each of ``_PER_ROW_LISTS``, in that order."""

    return (
        row.cells,
        row.key,
        row.path_key,
        row.absolute_key,
        row.parent_key,
        row.ancestors,
        row.search_text,
        row.applied,
        row.decide,
        row.pending,
        row.user_action,
        row.has_changes,
        row.kind,
        row.pair,
        row.mask,
        row.facts,
    )


def patched(
    index: ReviewQueueIndex,
    fresh: Sequence[ReviewQueueItem],
    gone: Sequence[int],
    *,
    settings: UserSettings,
    roots: tuple[Path, ...],
    artwork_path: Path | None,
    previous: Sequence[ReviewQueueItem] | None = None,
    orders: bool = False,
    yield_gil: Callable[[], None] | None = None,
    check_settings: bool = True,
) -> ReviewQueueIndex:
    """``index`` with the rows a write changed read again (0.8.36, part RA): ``fresh`` are the
    rows of the changed tracks as the queue lists them now, ``gone`` the inventory record ids of
    changed tracks the queue no longer lists. Each fresh row takes the place of the row of its
    track; a track not listed before joins in queue order (confidence, then the record id).
    The result equals ``build_review_queue_index`` of the patched rows; the other rows' values
    are kept. Unchanged per-row lists are shared with the old index. Before this patching
    path, a refresh after a write read the whole queue again (92 s and more at 200,000 rows),
    while Review held every decision. The
    columns ``index`` has sort ranks for keep them (the changed rows ranked among the others);
    with ``orders`` their full orders are worked out again too (off the GUI thread). Without
    ``check_settings`` an index drawn for older settings is patched too (its redraw for the
    settings, ``redrawn_for``, follows and works the path kinds out again)."""

    pause = yield_gil or (lambda: None)
    pause()
    if check_settings and not index.draws_with(settings, roots):
        raise ValueError("The index was drawn with other settings.")
    if index.artwork_path != artwork_path:
        index = index.with_artwork_path(artwork_path)
    if len(index.row_facts) != len(index.items):
        # An index made without the rows' facts (by hand, in a test): worked out first.
        index = replace(index, row_facts=list(index.facts_bytes()))
    by_record = index.position_by_record()
    replace_at: dict[int, ReviewQueueItem] = {}
    joining: list[ReviewQueueItem] = []
    for item in fresh:
        position = by_record.get(item.inventory_record_id)
        if position is None:
            joining.append(item)
        else:
            replace_at[position] = item
    remove = {by_record[record] for record in gone if record in by_record} - replace_at.keys()
    same_records = not joining and not remove
    same_paths = same_records and all(
        index.items[position].path == item.path for position, item in replace_at.items()
    )
    items = index.items.edit() if isinstance(index.items, ReviewProposalRows) else list(index.items)
    unchanged = [True] * len(items)
    sorts = {column: sort.copy() for column, sort in index._sorts.copy().items()}
    confidence_threshold = confidence_threshold_of(settings)

    def row_of(item: ReviewQueueItem) -> _Row:
        return _row_values(
            item,
            settings=settings,
            roots=roots,
            artwork_path=artwork_path,
            confidence_threshold=confidence_threshold,
        )

    replacement_rows = {position: row_of(item) for position, item in replace_at.items()}
    changed_rows = {position: _row_list_values(row) for position, row in replacement_rows.items()}
    lists: list[list[object]] = []
    for column, name in enumerate(_PER_ROW_LISTS):
        pause()
        values = getattr(index, name)
        if same_records and all(
            values[position] == row_values[column] for position, row_values in changed_rows.items()
        ):
            lists.append(values)
        else:
            updated = list(values)
            for position, row_values in changed_rows.items():
                updated[position] = row_values[column]
            lists.append(updated)
    for position, item in replace_at.items():
        unchanged[position] = items[position] == item
        items[position] = item
        row_cells = replacement_rows[position].cells
        for column, sort in sorts.items():
            sort.ranks[position] = sort.rank_for(row_cells[CELL_KEYS][column])
    for position in sorted(remove, reverse=True):
        del items[position]
        del unchanged[position]
        for values in lists:
            del values[position]
        for sort in sorts.values():
            del sort.ranks[position]
    for item in joining:
        position = bisect.bisect_right(
            items,
            (-item.confidence_score, item.inventory_record_id),
            key=lambda row: (-row.confidence_score, row.inventory_record_id),
        )
        items.insert(position, item)
        unchanged.insert(position, False)
        row = row_of(item)
        for values, value in zip(lists, _row_list_values(row), strict=True):
            values.insert(position, value)
        for column, sort in sorts.items():
            sort.ranks.insert(position, sort.rank_for(row.cells[CELL_KEYS][column]))
    pause()
    rows = items.finish() if isinstance(items, ReviewProposalEdit) else tuple(items)
    named = dict(zip(_PER_ROW_LISTS, lists, strict=True))
    user_action = cast("list[bool]", named["user_action"])
    awaits_apply = cast("list[bool]", named["awaits_apply"])
    kinds = cast("list[str]", named["kinds"])
    if same_paths:
        exact_paths = index.exact_paths
        pending_paths = index.pending_paths.copy()
        for position, item in replace_at.items():
            pending_paths.pop(item.path, None)
            if awaits_apply[position] and kinds[position] != "none":
                pending_paths[item.path] = position
    else:
        exact_paths = {}
        pending_paths = {}
        paths = (
            rows.paths() if isinstance(rows, ReviewProposalRows) else (item.path for item in rows)
        )
        for position, path in enumerate(paths):
            if position % 1_024 == 0:
                pause()
            exact_paths[path] = position
            if awaits_apply[position] and kinds[position] != "none":
                pending_paths[path] = position
    # Scope membership is unchanged, so only changed proposals affect the cached counts.
    scope_counts = {}
    if same_paths:
        with _SCOPE_CACHE_LOCK:
            masks = index._scopes.copy()
            counts = index._counts_by_scope.copy()
        for scope, (waiting, awaiting) in counts.items():
            inside = masks.get(scope)
            if inside is None:
                continue
            for position in replace_at:
                if inside[position]:
                    waiting += user_action[position] or awaits_apply[position]
                    waiting -= index.user_action[position] or index.awaits_apply[position]
                    awaiting += user_action[position] - index.user_action[position]
            scope_counts[scope] = (waiting, awaiting)
    applied = cast("list[bool]", named["applied"])
    decide = cast("list[bool]", named["decide"])
    facet_masks = cast("list[int]", named["facet_masks"])
    # 0.8.58: rows replaced in place (an approval) patch the rail's bit sets; any other change
    # works them out again (on the worker that patched the rows).
    facets = (
        patched_facets(
            index._facets,
            {position: facet_masks[position] for position in replace_at},
            decide=decide,
            awaits_apply=awaits_apply,
            applied=applied,
        )
        if same_paths and index._facets is not None and index._facets.rows == len(rows)
        else None
    )
    full_orders = (
        {
            key: sorts[key[0]].order(key[1], yield_gil)
            for key in index._orders.copy()
            if key[0] in sorts
        }
        if orders
        else {}
    )
    return ReviewQueueIndex(
        items=rows,
        flag_inputs=index.flag_inputs,
        roots=index.roots,
        duration_display=index.duration_display,
        confidence_routing=index.confidence_routing,
        confidence_threshold=index.confidence_threshold,
        artwork_path=artwork_path,
        exact_paths=exact_paths,
        pending_paths=pending_paths,
        cells=cast("list[ReviewRowCells]", named["cells"]),
        keys=cast("list[str]", named["keys"]),
        path_keys=cast("list[str]", named["path_keys"]),
        absolute_keys=cast("list[str]", named["absolute_keys"]),
        parent_keys=cast("list[str]", named["parent_keys"]),
        ancestor_keys=cast("list[tuple[str, ...]]", named["ancestor_keys"]),
        search_texts=cast("list[str]", named["search_texts"]),
        applied=applied,
        decide=decide,
        awaits_apply=awaits_apply,
        user_action=cast("list[bool]", named["user_action"]),
        counts=_counts(rows, applied, decide, awaits_apply, pending_paths, kinds),
        previous=previous,
        unchanged=unchanged if previous is not None else None,
        has_changes=cast("list[bool]", named["has_changes"]),
        kinds=kinds,
        state_pairs=cast("list[tuple[str, str]]", named["state_pairs"]),
        facet_masks=facet_masks,
        row_facts=cast("list[int]", named["row_facts"]),
        _facets=facets,
        _scopes=index._scopes if same_paths else {},
        _counts_by_scope=scope_counts,
        _source_by_key=index._source_by_key if same_paths else None,
        _source_by_path_key=index._source_by_path_key if same_paths else None,
        _sources_by_absolute_key=index._sources_by_absolute_key if same_paths else None,
        _position_by_record=index._position_by_record if same_records else None,
        _sorts=sorts,
        _orders=full_orders,
    )


__all__ = [
    "CHANGES_COLUMN",
    "CONFIDENCE_COLUMN",
    "DURATION_COLUMN",
    "EVIDENCE_COLUMN",
    "REVIEW_COLUMNS",
    "STATE_COLUMN",
    "ReviewQueueIndex",
    "ReviewRowCells",
    "ScopeKey",
    "build_review_queue_index",
    "patched",
    "redrawn_for",
    "review_duration_cell",
    "review_row_cells",
    "review_search_text",
    "scope_key",
    "sort_key",
]
