"""Library's track table model: a bounded, paged view of the inventory.

``InventoryTableModel`` reads the Library's rows a page at a time through ``InventoryFilter`` (the
search, the State and Format filters, the pipeline stage, Analytics' and the Assistant's
temporary filters), keeps the checked selection, and paints each row's pipeline tone and State
word. The row helpers (``inventory_pipeline_tone``, ``inventory_state_key``,
``audio_integrity_tooltip``) are shared with the window's Library actions.
"""

from __future__ import annotations

import json
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import ClassVar, Final, Literal

from PySide6.QtCore import (
    QItemSelectionModel,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    Qt,
    Signal,
    Slot,
)
from PySide6.QtGui import QColor, QFont, QIcon, QPixmap

from beatneat.application.fingerprint_service import has_unavailable_fingerprint_anchor
from beatneat.application.gui_yield import foreground_read
from beatneat.db.analytics_expressions import LOSSLESS_FORMATS, last_known_year
from beatneat.db.data_generations import Generations, read_generations
from beatneat.db.engine import SessionFactory
from beatneat.db.plex_plays import PlexPlaysUnreadable
from beatneat.db.repositories import InventoryRecord, InventoryRepository, pin_plex_read
from beatneat.domain.analytics import release_year
from beatneat.domain.audit_currency import OUTDATED_STATE
from beatneat.domain.library import InventoryFilter, LibraryNeed
from beatneat.domain.pipeline import (
    FingerprintState,
    IdentificationState,
    MetadataState,
    ProviderLookupState,
    ReviewState,
)
from beatneat.domain.source_damage import (
    audit_findings,
    classify_source_integrity,
)
from beatneat.domain.unreadable_audio import kind_text
from beatneat.messages import Message, display_date, display_number, display_time, viewing_draft
from beatneat.ui import review_messages as words
from beatneat.ui.design_system import STATE_KEY_ROLE
from beatneat.ui.join_status import display_status
from beatneat.ui.library_labels import (
    badge_meaning,
    badge_word,
    integrity_label,
    live_label,
    pipeline_label,
)
from beatneat.ui.library_workspace import (
    DETAIL_COLUMN_COUNT,
    INVENTORY_ALBUM_COLUMN,
    INVENTORY_ARTIST_COLUMN,
    INVENTORY_COVER_COLUMN,
    INVENTORY_FOLDER_COLUMN,
    INVENTORY_FORMAT_COLUMN,
    INVENTORY_LENGTH_COLUMN,
    INVENTORY_NEEDS_COLUMN,
    INVENTORY_SELECT_COLUMN,
    INVENTORY_STATE_COLUMN,
    INVENTORY_TITLE_COLUMN,
    INVENTORY_YEAR_COLUMN,
    LIBRARY_NEED_NAMES,
    LIBRARY_NEEDS_ROLE,
    TRACK_COLUMN_MESSAGES,
)
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.table_paint import TextTableModel
from beatneat.ui.table_widgets import PIPELINE_ROW_TONE_ROLE
from beatneat.ui.window_text import (
    format_confidence,
    format_duration,
    format_duration_mentions,
)
from beatneat.ui.write_confirmation import EMPTY_VALUE


def _local_stamp(moment: datetime) -> str:
    if not viewing_draft():
        return moment.astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
    aware = moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)
    local = aware.astimezone()
    return f"{display_date(local.date())} {display_time(local, seconds=True)} {local:%Z}"


def _need_text(need: LibraryNeed, row: InventoryRecord) -> str:
    if need == "similar_audio":
        return words.LIBRARY_SIMILAR_COUNT(n=row.similar_tracks)
    return LIBRARY_NEED_NAMES[need]()


PIPELINE_ROW_COLORS: Final[dict[str, QColor]] = {
    "progress": QColor(124, 140, 248, 38),
    "success": QColor(67, 199, 155, 38),
    # Neutral (the muted token as a tint): amber marks only what changes files.
    "attention": QColor(140, 151, 172, 46),
    "failure": QColor(233, 115, 107, 42),
}


def inventory_pipeline_tone(row: InventoryRecord) -> str | None:
    """Return the most advanced actionable pipeline tone for one inventory row."""

    if _corrupt_media_reason(row) is not None:
        return "failure"
    note = getattr(row, "unresolved_reason", None)
    if isinstance(note, str) and (
        note.casefold().startswith("filename-only identification")
        or note.casefold().startswith("duration-supported filename identification")
    ):
        return "attention"
    if row.identification_state is IdentificationState.IDENTIFIED:
        return "success"
    if (
        row.identification_state is IdentificationState.FAILED
        or row.provider_lookup_state
        in {
            ProviderLookupState.FAILED_RETRYABLE,
            ProviderLookupState.FAILED_TERMINAL,
        }
        or row.fingerprint_state is FingerprintState.FAILED
    ):
        return "failure"
    if row.identification_state in {
        IdentificationState.AMBIGUOUS,
        IdentificationState.UNRESOLVED,
        IdentificationState.BLOCKED,
    }:
        return "attention"
    if row.identification_state in {
        IdentificationState.QUEUED,
        IdentificationState.QUERYING,
    }:
        return "progress"
    if row.provider_lookup_state in {
        ProviderLookupState.PARTIAL,
        ProviderLookupState.NO_MATCH,
        ProviderLookupState.BLOCKED,
    }:
        return "attention"
    if row.provider_lookup_state in {
        ProviderLookupState.QUEUED,
        ProviderLookupState.RUNNING,
        ProviderLookupState.COMPLETED,
    }:
        return "progress"
    if row.fingerprint_state is FingerprintState.READY:
        return "success"
    if row.fingerprint_state is FingerprintState.BLOCKED:
        return "attention"
    if row.fingerprint_state in {FingerprintState.QUEUED, FingerprintState.RUNNING}:
        return "progress"
    return None


# 0.8.10: the formats whose bit rate the Format column leaves out (always lossless).


def inventory_state_key(row: InventoryRecord) -> str:
    """The one state word of a Library row (``design_system.STATE_VOCABULARY``; 0.8.10).

    Stopped first (Failed, then Blocked), then the decisions (Approved, Ready), then Applied
    or Undone, the lookups that found nothing yet (Retryable, No match, Unresolved), then how
    far the file got: Not started (tags not read), Up to date (identified, nothing to change) or
    Read.
    """

    if (
        _corrupt_media_reason(row) is not None
        or row.metadata_state is MetadataState.FAILED
        or row.fingerprint_state is FingerprintState.FAILED
        or row.provider_lookup_state is ProviderLookupState.FAILED_TERMINAL
        or row.identification_state is IdentificationState.FAILED
        or row.damaged_source
    ):
        return "failed"
    if (
        row.fingerprint_state is FingerprintState.BLOCKED
        or row.provider_lookup_state is ProviderLookupState.BLOCKED
        or row.identification_state is IdentificationState.BLOCKED
    ):
        return "blocked"
    if row.review_state is ReviewState.APPROVED:
        return "approved"
    if row.review_state is ReviewState.REQUIRED:
        return "ready"
    if row.applied and row.review_state is ReviewState.NOT_READY:
        return "applied"
    if row.undone and row.review_state is ReviewState.NOT_READY:
        return "undone"
    if row.provider_lookup_state is ProviderLookupState.FAILED_RETRYABLE:
        return "retryable"
    if row.provider_lookup_state is ProviderLookupState.NO_MATCH:
        return "no_match"
    if (
        row.identification_state in {IdentificationState.AMBIGUOUS, IdentificationState.UNRESOLVED}
        or row.review_state is ReviewState.REJECTED
    ):
        return "unresolved"
    if row.metadata_state in {MetadataState.PENDING, MetadataState.READING}:
        return "not_started"
    if row.identification_state is IdentificationState.IDENTIFIED:
        return "up_to_date"
    return "read"


def _inventory_format_text(row: InventoryRecord) -> str:
    """Show the extension and known lossless status or indexed bit rate."""

    suffix = row.path.suffix.lstrip(".").upper() or "?"
    if suffix.lower() in LOSSLESS_FORMATS:
        return words.LIBRARY_LOSSLESS_VALUE(format=suffix)
    if row.bitrate:
        rate = round(row.bitrate / 1000)
        return f"{suffix} · {display_number(rate) if viewing_draft() else rate} kbps"
    return suffix


def _year_of(year: int | None, date: str | None) -> int | None:
    """The year the Year column shows: the release year Analytics counts the track under
    (0.8.61: the year tag, else the date's year, as ``known_year``), else the year tag as it
    is (a tag Analytics cannot read as a year, such as "57", is still shown)."""

    return release_year(year, date, last_known_year()) or year or None


def unreadable_audio_text(row: object) -> str:
    """0.8.x (unreleased; part Y): why a row's audio cannot be read, in plain words ("" when it
    can, or nothing was recorded): the kind its fingerprint failure recorded."""

    state = getattr(row, "fingerprint_state", None)
    if str(getattr(state, "value", state)) != FingerprintState.FAILED.value:
        return ""
    return kind_text(
        getattr(row, "fingerprint_failure_kind", None),
        getattr(row, "fingerprint_decoded_share", None),
    )


def _corrupt_media_reason(row: InventoryRecord) -> str | None:
    """Return a concise truthful corruption reason for unreadable media containers."""

    detail = getattr(row, "error_message", None) or getattr(row, "unresolved_reason", None)
    if not isinstance(detail, str) or not detail:
        return None
    normalized = detail.casefold()
    if "zero-filled" in normalized or "no recoverable mp4/m4a audio" in normalized:
        return detail
    return None


def _album_art_pipeline_label(row: InventoryRecord) -> str:
    """Summarize current artwork and whether identified metadata calls for Review."""

    has_artwork = row.artwork_count > 0
    identified = row.identification_state in {
        IdentificationState.IDENTIFIED,
        IdentificationState.AMBIGUOUS,
    }
    if has_artwork and row.review_state in {ReviewState.REQUIRED, ReviewState.APPROVED}:
        return words.LIBRARY_ART_UPDATE()
    if has_artwork:
        return words.LIBRARY_ART_CURRENT()
    if identified and row.candidate_count > 0:
        return words.LIBRARY_ART_MISSING()
    if row.metadata_state is MetadataState.PENDING:
        return words.LIBRARY_ART_UNCHECKED()
    return words.LIBRARY_ART_UNKNOWN()


_USER_ROLE: Final = int(Qt.ItemDataRole.UserRole)
_BACKGROUND_ROLE: Final = int(Qt.ItemDataRole.BackgroundRole)
# 0.8.34 (part SA): the roles ``InventoryTableModel.data`` answers; every other role is None.
_SERVED_ROLES: Final = frozenset(
    {
        int(Qt.ItemDataRole.DisplayRole),
        int(Qt.ItemDataRole.ToolTipRole),
        int(Qt.ItemDataRole.TextAlignmentRole),
        _USER_ROLE,
        _BACKGROUND_ROLE,
        PIPELINE_ROW_TONE_ROLE,
        STATE_KEY_ROLE,
    }
)


@dataclass(frozen=True, slots=True)
class _PageRead:
    """What one background read of the table was asked for (0.8.34, part SA). ``superseded``
    (0.8.36): set when a newer request replaced it; the read stops at its next chunk.

    0.8.64 (review T1011d): a further page names the change generations the shown rows were
    read under (``data_generation``), the offsets where the shown last page starts
    (``window_start``) and where a bounded read starts (``read_start``: a page above it, the
    margin): see :func:`_page`. Its ``inventory_filter`` is the shown reload's, its Plex filter
    pinned (review T1011e: a bounded read keeps it, so the view keeps one Plex read). Review
    T1011f: ``shown``, the rows the view shows (a copy of the list, not of the rows), so a
    bounded read reads by id only the rows above it the view doesn't show."""

    generation: int
    inventory_filter: InventoryFilter
    sort_column: int
    descending: bool
    limit: int
    offset: int
    data_generation: Generations | None = None
    window_start: int = 0
    read_start: int = 0
    superseded: threading.Event = field(default_factory=threading.Event, compare=False)
    shown: tuple[InventoryRecord, ...] = field(default=(), compare=False, repr=False)


class _Superseded(Exception):
    """A background read a newer request replaced (0.8.36)."""


@dataclass(frozen=True, slots=True)
class _PageResult:
    """A read's rows; for the count and first page, the filter its later pages read
    (``read_filter``: 0.8.64, the Plex filter pinned to the read it counted) and the change
    generations read before them (``data_generation``). ``replaced`` (0.8.64): a further page
    found the Library changed and read again from ``request.read_start`` through the next page
    (the margin, the shown last page and the next one); ``total`` is the new count, and
    ``above`` (review T1011e) the ids of the rows above ``read_start``, in the list's order now.
    Review T1011f: ``fetched``, the rows among ``above`` the view didn't show (added, or moved up
    from below), read by id; ``problem``, why a reload lists nothing (the Plex filter's plays
    can't be read: :data:`PLEX_FILTER_UNREADABLE`), else ""."""

    request: _PageRead
    total: int
    rows: list[InventoryRecord]
    read_filter: InventoryFilter | None = None
    replaced: bool = False
    data_generation: Generations | None = None
    above: tuple[int, ...] = ()
    fetched: tuple[InventoryRecord, ...] = ()
    problem: str = ""


# 0.8.64 (review T1011d): the changes that move the Library's rows (the counts' own key,
# ``db.repositories``): read before the rows they guard.
WATCHED_GENERATIONS: Final = ("inventory", "identification")
PLEX_FILTER_UNREADABLE: Final = words.LIBRARY_FILTER_ERROR.text


def _between_chunks(request: _PageRead) -> Callable[[], None]:
    """Between chunks of a page: the GUI thread takes the interpreter lock if it waits; a read a
    newer request replaced stops (0.8.36)."""

    def between() -> None:
        if request.superseded.is_set():
            raise _Superseded
        time.sleep(0)

    return between


@dataclass(frozen=True, slots=True)
class _ChangedRows:
    generation: int
    rows: tuple[tuple[int, InventoryRecord], ...]


def _read_changed_rows(
    factory: SessionFactory,
    generation: int,
    visible: dict[int, tuple[int, Path]],
    pinned: InventoryFilter,
) -> _ChangedRows:
    """Fetch the same applied state and Needs as a page read, without sorting the list."""

    with foreground_read(), factory() as session:
        records = InventoryRepository(session).list_rows(
            tuple(visible), inventory_filter=pinned, include_needs=True
        )
    return _ChangedRows(
        generation,
        tuple(
            (visible[record.id][0], record)
            for record in records
            if record.path == visible[record.id][1]
        ),
    )


def _read_page(session_factory: SessionFactory, request: _PageRead) -> _PageResult:
    """The count and first page (``offset`` 0) or one further page, read on a worker."""

    if request.superseded.is_set():
        raise _Superseded
    between = _between_chunks(request)
    # 0.8.36 (part RB, U-01): what the user asked for; the background loops give way meanwhile.
    with foreground_read():
        generation = read_generations(session_factory, WATCHED_GENERATIONS)
        with session_factory() as session:
            return _page(InventoryRepository(session), request, between, generation=generation)


def _page(
    repository: InventoryRepository,
    request: _PageRead,
    between: Callable[[], None] | None = None,
    *,
    generation: Generations | None = None,
) -> _PageResult:
    """The count and first page (``offset`` 0), with the Plex filter pinned, or one further
    page read with the shown reload's filter. ``generation``: the change generations, read
    just before.

    0.8.64 (review T1011d): when the generations moved since the shown rows were read
    (another writer renamed, added or removed rows, so the offsets may have moved, even with
    the row before the page unchanged), the shown last page and the next one are read again,
    and the count, from one page above them (the margin: a row that moved just above the shown
    last page is still found) (``replaced``): a bounded read, however far down the list.
    Review T1011e: with the shown reload's pinned filter (one Plex read for the whole view),
    and with the ids of every row above the read, in one id-only read, so the view can check
    the rows it shows above (see ``InventoryTableModel._show_page``). Without the generations
    (a database older than them) a further page reads its offset.

    Review T1011f: the rows above the read the view doesn't show (added there, or moved up from
    below) are read by id (``fetched``), so the view keeps its depth without reading every row
    above again. A reload whose Plex filter's plays can't be read lists nothing and says why
    (``problem``), instead of a count of 0 as if nothing matched."""

    if request.offset == 0:
        try:
            pinned = pin_plex_read(request.inventory_filter)
        except PlexPlaysUnreadable:
            return _PageResult(
                request, 0, [], data_generation=generation, problem=PLEX_FILTER_UNREADABLE
            )
        total, rows = repository.count_and_page(
            limit=request.limit,
            sort_column=request.sort_column,
            descending=request.descending,
            inventory_filter=pinned,
            between_chunks=between,
            include_needs=True,
        )
        return _PageResult(request, total, rows, pinned, data_generation=generation)
    if request.data_generation is None or generation == request.data_generation:
        rows = repository.list_page(
            limit=request.limit,
            offset=request.offset,
            sort_column=request.sort_column,
            descending=request.descending,
            inventory_filter=request.inventory_filter,
            between_chunks=between,
            include_needs=True,
        )
        return _PageResult(request, -1, rows)
    start = min(request.read_start, request.offset)
    pinned = request.inventory_filter  # the shown reload's pin: the view's one Plex read
    total = repository.count(inventory_filter=pinned)
    above = repository.page_ids(
        limit=start,
        sort_column=request.sort_column,
        descending=request.descending,
        inventory_filter=pinned,
    )
    rows = repository.list_page(
        limit=request.offset + request.limit - start,
        offset=start,
        sort_column=request.sort_column,
        descending=request.descending,
        inventory_filter=pinned,
        between_chunks=between,
        include_needs=True,
    )
    shown = {row.id for row in request.shown}
    missing = [record_id for record_id in above if record_id not in shown]
    fetched = (
        repository.list_rows(missing, inventory_filter=pinned, include_needs=True)
        if missing
        else []
    )
    return _PageResult(
        request,
        total,
        rows,
        pinned,
        replaced=True,
        data_generation=generation,
        above=tuple(above),
        fetched=tuple(fetched),
    )


@dataclass(slots=True)
class _PaintRow:
    text: dict[int, str | None] = field(default_factory=dict)
    needs: tuple[tuple[str, str], ...] | None = None
    state: str | None = None


class InventoryTableModel(TextTableModel):
    """Bounded SQL-backed table model intended to scale to large inventories.

    0.8.34 (part SA): with background reads on (``set_background_reads``: the desktop
    application), a reload and a further page are read on a worker; the rows on screen stay
    until the newest request's rows arrive, and a result a later request superseded is dropped
    (a generation). ``rows_reloaded`` follows every reload whose rows were shown, and
    ``when_reloaded`` runs a step once the pending reload's rows are shown. Without them
    (tests, embedders) every read happens at once on the calling thread, as before.

    0.8.64: a reload pins the filter's Plex filter to the published read
    (``db.repositories.pin_plex_read``) and the further pages read the pinned filter, so the
    count and the pages of the rows on screen come from one read; a new read shows at the next
    reload. ``inventory_filter`` stays the filter given. A further page first checks the
    Library's change generations: when another writer changed it since, the shown last page and
    the next one are read again (a bounded read, see :func:`_page`) instead of every row above.

    0.8.64 (review T1011f): a row added above the bounded read, or moved up from below, keeps the
    view's depth: only the rows it doesn't show are read, by id. ``read_problem`` says why a reload
    lists nothing when the Plex filter's plays can't be read (else "").
    """

    # The rows of a reload are shown (after ``endResetModel``), in either mode.
    rows_reloaded = Signal()
    # In-place updates preserve selection, so the inspector needs its own notification.
    records_refreshed = Signal(object)
    # A further page was asked for, or arrived (Library's count says how many are loaded).
    loading_changed = Signal()

    _header_messages: ClassVar[tuple[Message, ...]] = (
        words.LIBRARY_FILE,
        words.LIBRARY_PATH,
        words.LIBRARY_METADATA,
        words.LIBRARY_INTEGRITY,
        words.LIBRARY_FINGERPRINT,
        words.LIBRARY_PROVIDER,
        words.LIBRARY_IDENTIFICATION,
        words.LIBRARY_CONFIDENCE,
        words.LIBRARY_REVIEW,
        words.LIBRARY_CANDIDATES,
        words.LIBRARY_ART,
        # 0.8.10: the Library's columns (the detail columns above are hidden until the
        # user shows them; ui/library_workspace.py).
        *TRACK_COLUMN_MESSAGES,
    )
    # Persist stable names even when headerData renders a trial language.
    headers: ClassVar[tuple[str, ...]] = tuple(message.text for message in _header_messages)
    sql_sort_columns: ClassVar[tuple[int, ...]] = (
        0,
        12,
        5,
        14,
        6,
        7,
        8,
        9,
        10,
        11,
        15,
        # Title, Artist, Album, Year, Length, Format, State (by Review state), Folder (by path).
        1,
        2,
        3,
        15,
        16,
        17,
        10,
        12,
        1,
        1,
        18,
    )
    # 0.8.36 (part RB): every column of a row has the row's tone (``table_widgets``).
    row_uniform_tones: ClassVar[bool] = True
    right_aligned_columns: ClassVar[frozenset[int]] = frozenset(
        {INVENTORY_YEAR_COLUMN, INVENTORY_LENGTH_COLUMN}
    )
    orientation: ClassVar[Qt.Orientation] = Qt.Orientation.Horizontal
    display_role: ClassVar[Qt.ItemDataRole] = Qt.ItemDataRole.DisplayRole

    def __init__(
        self,
        session_factory: SessionFactory,
        *,
        page_size: int = 500,
        duration_display: Literal["seconds", "minutes_seconds"] = "seconds",
        trusted_tag_folders: Sequence[str] = (),
        inventory_filter: InventoryFilter | None = None,
        parent: QObject | None = None,
        first_read_batched: bool = False,
    ) -> None:
        super().__init__(parent)
        self._session_factory = session_factory
        self._page_size = page_size
        self._rows: list[InventoryRecord] = []
        # Only rows painted recently need display strings, even after Select All loads the library.
        self._paint_rows: OrderedDict[int, _PaintRow] = OrderedDict()
        self.total_rows = 0
        self._sort_column = 0
        self._sort_descending = False
        self._inventory_filter = inventory_filter or InventoryFilter()
        # 0.8.64: what the further pages read (the last shown reload's pinned filter).
        self._read_filter = self._inventory_filter
        # 0.8.64 (review T1011d): the change generations the shown rows were read under; how
        # far the next page's offset is from the shown rows' count after a bounded read (rows
        # moved above the shown last page: see _show_page); and whether rows above may be stale
        # since (a later page then takes the place of a row it shows again).
        self._data_generation: Generations | None = None
        self._shift = 0
        self._stale = False
        self._duration_display = duration_display
        self._trusted_tag_folders = tuple(trusted_tag_folders)
        self._row_selection: QItemSelectionModel | None = None
        self._cover_provider: Callable[[InventoryRecord], QPixmap | None] | None = None
        self.review_warning: Callable[[InventoryRecord], tuple[str, str] | None] = lambda _: None
        self._live_stages: dict[Path, tuple[int, str]] = {}
        self._reload_batches = 0
        self._reload_pending = False
        # 0.8.10: the library folders, longest first; Folder is shown relative to them.
        self._library_roots: tuple[Path, ...] = ()
        # 0.8.34 (part SA): background reads (see the class), the request generation (a reload
        # starts a new one; a result of an older one is dropped), the reload asked while one
        # runs, the steps waiting for the next shown reload, and how many reloads were shown.
        self._background_reads: Callable[[], bool] = lambda: False
        self.background_reload = False
        self._generation = 0
        # 0.8.36 (part RB, U-01): the reload reads in flight (a runner each, with its request).
        self._reload_runners: dict[TaskRunner, _PageRead | None] = {}
        self._page_runner: TaskRunner | None = None
        self._refresh_runner = TaskRunner(self)
        self._refresh_runner.succeeded.connect(self._refresh_finished)
        self._refresh_runner.failed.connect(self._refresh_failed)
        self._pending_refresh: set[Path] = set()
        self._page_request: _PageRead | None = None
        self._reload_waiting = False
        self._reload_in_flight = False
        self._after_reload: list[Callable[[], object]] = []
        self._shown_reloads = 0
        self._shown_generation = -1
        self._inventory_revision = 0
        # 0.8.64 (review T1011f): why the shown reload lists nothing (see ``read_problem``).
        self._read_problem = ""
        if first_read_batched:
            # 0.8.33: the first page is read when the first ``batched_reloads`` block ends (the
            # window's build), not here and again there.
            self._reload_pending = True
        else:
            self.reload()

    @contextmanager
    def batched_reloads(self) -> Iterator[None]:
        """Reload once when the block ends instead of at each sort or filter change (0.7.74).

        Building the window sets the filter and Qt sorts the views five times; each reload
        reads a count and a page (production: ~0.9 s each, 6.4 s of every start).
        """

        self._reload_batches += 1
        try:
            yield
        finally:
            self._reload_batches -= 1
            if self._reload_batches == 0 and self._reload_pending:
                self._reload_pending = False
                self.reload()

    def set_library_roots(self, roots: Sequence[Path]) -> None:
        """The library folders the Folder column is shown relative to (0.8.10)."""

        ordered = tuple(sorted(dict.fromkeys(roots), key=lambda root: len(str(root)), reverse=True))
        if ordered == self._library_roots:
            return
        self._library_roots = ordered
        self._paint_rows.clear()
        if self._rows:
            self.dataChanged.emit(
                self.index(0, INVENTORY_FOLDER_COLUMN),
                self.index(len(self._rows) - 1, INVENTORY_FOLDER_COLUMN),
            )

    def set_trusted_tag_folders(self, rules: Sequence[str]) -> None:
        if self._trusted_tag_folders == tuple(rules):
            return
        self._trusted_tag_folders = tuple(rules)
        self._paint_rows.clear()
        if self._rows:
            self.dataChanged.emit(
                self.index(0, INVENTORY_FOLDER_COLUMN),
                self.index(len(self._rows) - 1, INVENTORY_FOLDER_COLUMN),
            )

    def folder_text(self, path: Path) -> str:
        """A file's folder relative to its library folder (the folder's name at its top)."""

        from beatneat.domain.folder_trust import trusted_folder
        from beatneat.ui.messages_folder_trust import FOLDER_TRUST_LIBRARY

        badge = (
            f" · {FOLDER_TRUST_LIBRARY()}"
            if trusted_folder(path, self._trusted_tag_folders)
            else ""
        )
        parent = path.parent
        for root in self._library_roots:
            try:
                relative = parent.relative_to(root)
            except ValueError:
                continue
            return (root.name or str(root) if str(relative) == "." else str(relative)) + badge
        return str(parent) + badge

    def set_duration_display(self, display: Literal["seconds", "minutes_seconds"]) -> None:
        self._duration_display = display
        self._paint_rows.clear()
        if self._rows:
            self.dataChanged.emit(
                self.index(0, 0),
                self.index(len(self._rows) - 1, self.columnCount() - 1),
            )

    def set_background_reads(self, enabled: Callable[[], bool]) -> None:
        """Read reloads and further pages on a worker while ``enabled()`` (0.8.34)."""

        self._background_reads = enabled

    @property
    def generation(self) -> int:
        """Changes with every reload asked for (a read for an older one is stale)."""

        return self._generation

    @property
    def shown_reloads(self) -> int:
        """How many reloads have been shown (each ``modelReset`` of a reload counts)."""

        return self._shown_reloads

    @property
    def reloading(self) -> bool:
        """A reload was asked for and its rows are not shown yet."""

        return self._reload_in_flight or self._reload_waiting or self._reload_pending

    @property
    def fetching(self) -> bool:
        """A further page is being read in the background."""

        return self._page_request is not None

    @property
    def read_problem(self) -> str:
        """0.8.64 (review T1011f): why the shown reload lists nothing though tracks may match
        (the Plex filter's plays can't be read: :data:`PLEX_FILTER_UNREADABLE`), else ""."""

        return words.LIBRARY_FILTER_ERROR() if self._read_problem else ""

    def when_reloaded(self, step: Callable[[], object]) -> None:
        """Run ``step`` once the pending reload's rows are shown; at once when none is."""

        if self.reloading:
            if step not in self._after_reload:  # the same bound method once
                self._after_reload.append(step)
            return
        step()

    def reload(self, *, inventory_changed: bool = True, background: bool = False) -> None:
        """Reload the first bounded page from the database."""
        if inventory_changed:
            self._inventory_revision += 1
        if self._reload_batches:
            self._reload_pending = True
            return
        self._generation += 1
        if self._page_request is not None:
            self._page_request.superseded.set()
        self.background_reload = background or self._background_reads()
        if self.background_reload:
            self._request_background_reload()
            self.loading_changed.emit()
            return
        generation = self._generation
        self.beginResetModel()
        self._live_stages.clear()
        self._paint_rows.clear()
        data_generation = read_generations(self._session_factory, WATCHED_GENERATIONS)
        with self._session_factory() as session:
            try:
                pinned = pin_plex_read(self._inventory_filter)
            except PlexPlaysUnreadable:
                # Review T1011f: nothing listed, and why (not "no tracks match").
                pinned, self.total_rows, self._rows = self._inventory_filter, 0, []
                self._read_problem = PLEX_FILTER_UNREADABLE
            else:
                # 0.8.10: the count and the first page in one scan of the inventory.
                self.total_rows, self._rows = InventoryRepository(session).count_and_page(
                    limit=self._page_size,
                    sort_column=self.sql_sort_columns[self._sort_column],
                    descending=self._sort_descending,
                    inventory_filter=pinned,
                    include_needs=True,
                )
                self._read_problem = ""
        self._read_filter = pinned
        self._data_generation = data_generation
        self._shift, self._stale = 0, False
        self._shown_generation = generation
        self.endResetModel()
        self._reload_shown()

    def _next_offset(self) -> int:
        """Where the next page starts: the shown rows' count, moved by a bounded read."""

        return len(self._rows) + self._shift

    def _request(self, offset: int) -> _PageRead:
        return _PageRead(
            generation=self._generation,
            # A reload pins its filter; a further page reads the shown reload's pin.
            inventory_filter=self._inventory_filter if offset == 0 else self._read_filter,
            sort_column=self.sql_sort_columns[self._sort_column],
            descending=self._sort_descending,
            limit=self._page_size,
            offset=offset,
            # A further page checks the Library did not change since (see _page); if it did,
            # it reads the shown last page again and the next one.
            data_generation=self._data_generation if offset else None,
            window_start=max(0, offset - self._page_size),
            read_start=max(0, offset - 2 * self._page_size),
            # Review T1011f: a copy of the list (not of its rows) for a bounded read.
            shown=tuple(self._rows) if offset and self._data_generation is not None else (),
        )

    def _request_background_reload(self) -> None:
        """Read the count and first page on a worker, at once.

        0.8.36 (part RB, U-01): a request made while older reads run no longer waits for them.
        Each read runs on a runner of its own and the older ones stop at their next chunk (their
        rows were dropped anyway): a no-match filter typed while the matching query's read still
        ran waited for it, 17-30 s beside the window's other reads on a production copy. At most
        ``MAX_RELOAD_READS`` run at once; a request beyond that reads when one ends."""

        self._reload_in_flight = True
        for running in self._reload_runners.values():
            if running is not None:
                running.superseded.set()
        runner = next(
            (
                item
                for item, request in self._reload_runners.items()
                if request is None and not item.busy
            ),
            None,
        )
        if runner is None:
            if len(self._reload_runners) >= self.MAX_RELOAD_READS:
                self._reload_waiting = True
                return
            runner = TaskRunner(self)
            runner.succeeded.connect(
                lambda _phase, result, runner=runner: self._on_reload_read(runner, result)
            )
            runner.failed.connect(
                lambda _phase, _message, runner=runner: self._on_reload_failed(runner)
            )
            self._reload_runners[runner] = None
        self._reload_waiting = False
        request = self._request(0)
        self._reload_runners[runner] = request
        factory = self._session_factory
        runner.start("inventory_reload", lambda _progress: _read_page(factory, request))

    MAX_RELOAD_READS: ClassVar[int] = 3

    def _current_read_running(self) -> bool:
        return any(
            request is not None and request.generation == self._generation
            for request in self._reload_runners.values()
        )

    def _on_reload_failed(self, runner: TaskRunner) -> None:
        request = self._reload_runners.get(runner)
        self._reload_runners[runner] = None
        if self._reload_waiting:
            self._request_background_reload()
            return
        if request is None or request.generation != self._generation:
            # A read a newer request replaced (it stopped, or failed): the newer one serves.
            if self._reload_in_flight and not self._current_read_running():
                self._request_background_reload()
            return
        # The rows on screen stay (as a failed read on the GUI thread left them before).
        self._reload_in_flight = False
        self.loading_changed.emit()
        self._run_after_reload()

    def _on_reload_read(self, runner: TaskRunner, result: object) -> None:
        self._reload_runners[runner] = None
        if self._reload_waiting:
            self._request_background_reload()  # superseded: read the newest request now
            return
        if not isinstance(result, _PageResult) or result.request.generation != self._generation:
            if self._reload_in_flight and not self._current_read_running():
                self._request_background_reload()
            return
        self.beginResetModel()
        self._live_stages.clear()
        self._paint_rows.clear()
        self.total_rows, self._rows = result.total, result.rows
        self._read_filter = result.read_filter or result.request.inventory_filter
        self._data_generation = result.data_generation
        self._shift, self._stale = 0, False
        self._read_problem = result.problem
        self._shown_generation = result.request.generation
        # 0.8.36 (part RD, V-07): no longer reloading before the reset is announced, so a
        # reload that ends with no rows is counted (the count stayed "Loading tracks…").
        self._reload_in_flight = False
        self.endResetModel()
        self._reload_shown()

    def _reload_shown(self) -> None:
        self._shown_reloads += 1
        self.rows_reloaded.emit()
        self._run_after_reload()

    def _run_after_reload(self) -> None:
        steps, self._after_reload = self._after_reload, []
        for step in steps:
            step()

    def refresh_record(self, path: Path) -> bool:
        """Refresh one visible record synchronously for callers that need it immediately."""

        self._live_stages.pop(path, None)
        visible = self._visible_records({path})
        if not visible:
            return False
        result = _read_changed_rows(
            self._session_factory, self._generation, visible, self._read_filter
        )
        return bool(self._show_changed_rows(result))

    def _visible_records(self, paths: set[Path]) -> dict[int, tuple[int, Path]]:
        return {
            record.id: (row, record.path)
            for row, record in enumerate(self._rows)
            if record.path in paths
        }

    def refresh_records(self, paths: Sequence[Path]) -> None:
        """Coalesce live changes while a read is running. Never reset the selection or scroll."""

        for path in paths:
            self._live_stages.pop(path, None)
        self._pending_refresh.update(paths)
        self._start_refresh()

    def _start_refresh(self) -> None:
        if not self._pending_refresh or self._refresh_runner.busy:
            return
        if self.reloading:
            self.when_reloaded(self._start_refresh)
            return
        visible = self._visible_records(self._pending_refresh)
        self._pending_refresh.clear()
        if not visible:
            return
        factory, generation, pinned = self._session_factory, self._generation, self._read_filter
        if self._background_reads():
            self._refresh_runner.start(
                "inventory_changes",
                lambda _: _read_changed_rows(factory, generation, visible, pinned),
            )
        else:
            self._show_changed_rows(_read_changed_rows(factory, generation, visible, pinned))

    @Slot(str, object)
    def _refresh_finished(self, _phase: str, result: object) -> None:
        if isinstance(result, _ChangedRows):
            self._show_changed_rows(result)
        self._start_refresh()

    @Slot(str, str)
    def _refresh_failed(self, _phase: str, _error: str) -> None:
        # As on a failed page read, keep the rows shown. Newer requests still get their turn.
        self._start_refresh()

    def _show_changed_rows(self, result: _ChangedRows) -> set[Path]:
        changed: set[Path] = set()
        for row, record in result.rows:
            if result.generation != self._generation or self.reloading:
                break
            if record.path in self._pending_refresh or row >= len(self._rows):
                continue
            current = self._rows[row]
            if current.id != record.id or current.path != record.path:
                continue
            self._paint_rows.pop(row, None)
            self._rows[row] = record
            changed.add(record.path)
            self.dataChanged.emit(
                self.index(row, 0),
                self.index(row, self.columnCount() - 1),
                [
                    int(Qt.ItemDataRole.DisplayRole),
                    int(Qt.ItemDataRole.BackgroundRole),
                    int(Qt.ItemDataRole.ToolTipRole),
                    PIPELINE_ROW_TONE_ROLE,
                    LIBRARY_NEEDS_ROLE,
                ],
            )
        if changed:
            self.records_refreshed.emit(frozenset(changed))
        return changed

    def set_live_stage(self, path: Path, *, column: int, label: str) -> bool:
        """Show one active per-file stage without changing the stable SQL row order."""

        visible_row = next(
            (row for row, record in enumerate(self._rows) if record.path == path),
            None,
        )
        if visible_row is None:
            return False
        self._live_stages[path] = (column, label)
        self._paint_rows.pop(visible_row, None)
        self.dataChanged.emit(
            self.index(visible_row, 0),
            self.index(visible_row, self.columnCount() - 1),
            [
                int(Qt.ItemDataRole.DisplayRole),
                int(Qt.ItemDataRole.BackgroundRole),
                PIPELINE_ROW_TONE_ROLE,
            ],
        )
        return True

    def clear_live_stages(self) -> None:
        """Remove transient processing labels after a terminal batch refresh."""

        if not self._live_stages:
            return
        self._live_stages.clear()
        self._paint_rows.clear()
        if self._rows:
            self.dataChanged.emit(
                self.index(0, 0),
                self.index(len(self._rows) - 1, self.columnCount() - 1),
            )

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> int:
        if parent is not None and parent.isValid():
            return 0
        return len(self._rows)

    def columnCount(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> int:
        if parent is not None and parent.isValid():
            return 0
        return len(self.headers)

    def set_row_selection(self, selection: QItemSelectionModel) -> None:
        """Use the table selection for the check column's native indicator."""
        self._row_selection = selection

    def set_cover_provider(
        self, provider: Callable[[InventoryRecord], QPixmap | None] | None
    ) -> None:
        """Supply the GUI cache lookup for visible cover cells."""
        self._cover_provider = provider

    def data(
        self,
        index: QModelIndex | QPersistentModelIndex,
        role: int = int(Qt.ItemDataRole.DisplayRole),
    ) -> str | int | QColor | QFont | Qt.CheckState | QIcon | tuple[tuple[str, str], ...] | None:
        if not index.isValid():
            return None
        role = int(role)
        if role == Qt.ItemDataRole.FontRole and self.emphasized(index.column()):
            font = QFont()
            font.setWeight(QFont.Weight.DemiBold)
            return font
        if role == LIBRARY_NEEDS_ROLE and index.column() == INVENTORY_NEEDS_COLUMN:
            row_number = index.row()
            painted = self._paint_row(row_number)
            if painted.needs is None:
                record = self._rows[row_number]
                chips: list[tuple[str, str]] = [
                    (need, _need_text(need, record)) for need in record.needs
                ]
                if record.recent_change == "outside":
                    chips.insert(0, ("outside", words.LIBRARY_OUTSIDE()))
                painted.needs = tuple(chips)
            return painted.needs
        if role == Qt.ItemDataRole.DecorationRole and index.column() == INVENTORY_COVER_COLUMN:
            provider = self._cover_provider
            image = provider(self._rows[index.row()]) if provider is not None else None
            return QIcon(image) if image is not None else None
        if index.column() == INVENTORY_SELECT_COLUMN:
            if role == Qt.ItemDataRole.CheckStateRole and self._row_selection is not None:
                checked = self._row_selection.isRowSelected(index.row(), QModelIndex())
                return Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
            if role == Qt.ItemDataRole.AccessibleTextRole:
                return self._rows[index.row()].title or self._rows[index.row()].path.name
            if role == Qt.ItemDataRole.ToolTipRole:
                return words.LIBRARY_ROW_SELECT_CLEAR()
        if role not in _SERVED_ROLES:
            # 0.8.34 (part SA): the roles the view asks for and the model never serves (a font, a
            # decoration, a check state...) return at once: a repaint asks for about ten roles
            # per cell, and each one computed the row's tone first.
            return None
        row = self._rows[index.row()]
        if role == _USER_ROLE:
            return str(row.path) if index.column() == 0 else None
        if role == _BACKGROUND_ROLE:
            # 0.8.10: rows stay neutral; the State column carries the state.
            return None
        live_stage = self._live_stages.get(row.path) if self._live_stages else None
        if role == PIPELINE_ROW_TONE_ROLE:
            return "progress" if live_stage is not None else inventory_pipeline_tone(row)
        column = index.column()
        if role == STATE_KEY_ROLE:
            if column != INVENTORY_STATE_COLUMN:
                return None
            if (
                live_stage is None
                and inventory_state_key(row) == "ready"
                and self.review_warning(row)
            ):
                return "review_check"
            painted = self._paint_row(index.row())
            if painted.state is None:
                painted.state = (
                    "not_started" if live_stage is not None else inventory_state_key(row)
                )
            return painted.state
        if column >= DETAIL_COLUMN_COUNT:
            return self._track_column_data(row, column, role, live_stage)
        if role == int(Qt.ItemDataRole.ToolTipRole) and index.column() == 3:
            corrupt_reason = _corrupt_media_reason(row)
            if corrupt_reason is not None:
                return (
                    words.LIBRARY_CORRUPT_REASON(reason=corrupt_reason)
                    + "\n"
                    + words.LIBRARY_CORRUPT_HINT()
                )
            return format_duration_mentions(audio_integrity_tooltip(row), self._duration_display)
        if role == int(Qt.ItemDataRole.ToolTipRole) and index.column() == 4:
            details = [words.LIBRARY_PRINT_STATE(state=pipeline_label(row.fingerprint_state))]
            if (
                row.fingerprinted_at
                and row.current_fingerprint_id is None
                and row.fingerprint_state == FingerprintState.NOT_STARTED
            ):
                details.append(words.LIBRARY_EARLIER_PRINT())
            if has_unavailable_fingerprint_anchor(row):
                details.append(words.LIBRARY_NO_ANCHOR())
            elif row.current_fingerprint_id is not None:
                details.append(words.LIBRARY_PRINT_ID(id=str(row.current_fingerprint_id)))
            if row.fingerprint_duration_seconds is not None:
                details.append(
                    words.LIBRARY_PRINT_DURATION(
                        duration=format_duration(
                            row.fingerprint_duration_seconds, self._duration_display
                        )
                    )
                )
            if row.fingerprinted_at is not None:
                completed = _local_stamp(row.fingerprinted_at)
                details.append(words.LIBRARY_PRINT_DONE(time=completed))
            if (
                row.fingerprint_state in {FingerprintState.BLOCKED, FingerprintState.FAILED}
                and row.unresolved_reason
            ):
                details.append(
                    words.LIBRARY_PRINT_REASON(reason=display_status(row.unresolved_reason))
                )
            # 0.8.x (unreleased; part Y): why the audio cannot be read, in plain words.
            unreadable = unreadable_audio_text(row)
            if unreadable:
                details.insert(1, unreadable)
            return "\n".join(details)
        if role == int(Qt.ItemDataRole.ToolTipRole) and index.column() == 6:
            return (
                display_status(row.unresolved_reason)
                if row.unresolved_reason
                else pipeline_label(row.identification_state)
            )
        if role != self.display_role:
            return None
        return self._detail_text(row, column, live_stage)

    def text_for_paint(self, row: int, column: int) -> str | None:
        if column == INVENTORY_STATE_COLUMN:
            record = self._rows[row]
            return self._track_text(record, column, self._live_stages.get(record.path))
        if column < DETAIL_COLUMN_COUNT:
            record = self._rows[row]
            return self._detail_text(record, column, self._live_stages.get(record.path))

        texts = self._paint_row(row).text
        if column not in texts:
            record = self._rows[row]
            texts[column] = self._track_text(record, column, self._live_stages.get(record.path))
        return texts[column]

    def _paint_row(self, row: int) -> _PaintRow:
        cached = self._paint_rows.get(row)
        if cached is None:
            cached = _PaintRow()
            if len(self._paint_rows) >= 256:
                self._paint_rows.popitem(last=False)
            self._paint_rows[row] = cached
        return cached

    @staticmethod
    def _detail_text(
        row: InventoryRecord, column: int, live_stage: tuple[int, str] | None
    ) -> str | None:
        if live_stage is not None and column == live_stage[0]:
            return live_label(live_stage[1])
        match column:
            case 0:
                return row.filename
            case 1:
                return str(row.path.parent)
            case 2:
                if _corrupt_media_reason(row) is not None:
                    return words.LIBRARY_CORRUPT()
                return pipeline_label(row.metadata_state)
            case 3:
                if _corrupt_media_reason(row) is not None:
                    return words.LIBRARY_CORRUPT_FAILURE()
                # 0.7.40: a failed audit says whether the source is damaged (manual review) or
                # only needs its truncated final frame repaired.
                if row.integrity_class in {"damaged", "repairable"}:
                    integrity = classify_source_integrity(
                        row.audio_integrity_state, row.audio_integrity_findings
                    )
                    return integrity_label(integrity.classification)
                if row.integrity_class == "outdated":
                    # 0.8.63: a saved verdict today's audit does not stand behind.
                    return words.LIBRARY_INTEGRITY_OUTDATED()
                return pipeline_label(row.audio_integrity_state)
            case 4:
                if _corrupt_media_reason(row) is not None:
                    return words.LIBRARY_CORRUPT_BLOCKED()
                return pipeline_label(row.fingerprint_state)
            case 5:
                return pipeline_label(row.provider_lookup_state)
            case 6:
                if row.unresolved_reason:
                    note = row.unresolved_reason.casefold()
                    if note.startswith("filename-only identification"):
                        return words.LIBRARY_BY_FILENAME()
                    if note.startswith("duration-supported filename identification"):
                        return words.LIBRARY_BY_DURATION()
                    if note.startswith("catalog-only original album"):
                        return words.LIBRARY_BY_CATALOG()
                return pipeline_label(row.identification_state)
            case 7:
                return format_confidence(row.confidence_score)
            case 8:
                return pipeline_label(row.review_state)
            case 9:
                return (
                    display_number(row.candidate_count)
                    if viewing_draft()
                    else str(row.candidate_count)
                )
            case 10:
                return _album_art_pipeline_label(row)
            case _:
                return None

    def _track_column_data(
        self,
        row: InventoryRecord,
        column: int,
        role: int,
        live_stage: tuple[int, str] | None,
    ) -> str | int | None:
        """The Library's own columns (0.8.10): Title to Folder."""

        if role == int(Qt.ItemDataRole.ToolTipRole):
            if column == INVENTORY_NEEDS_COLUMN:
                if row.needs or row.recent_change == "outside":
                    return self._track_text(row, column, live_stage)
                return words.LIBRARY_NO_NEEDS()
            if column == INVENTORY_COVER_COLUMN:
                return words.LIBRARY_UNINDEXED_COVER() if "no_cover" in row.needs else None
            if column == INVENTORY_FOLDER_COLUMN:
                return str(row.path)
            if column == INVENTORY_STATE_COLUMN:
                if live_stage is not None:
                    return live_label(live_stage[1])
                if inventory_state_key(row) == "ready" and (warning := self.review_warning(row)):
                    return warning[1]
                return badge_meaning(inventory_state_key(row))
            return None
        if role == int(Qt.ItemDataRole.TextAlignmentRole):
            if column in self.right_aligned_columns:
                return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            return None
        if role != self.display_role:
            return None
        return self._track_text(row, column, live_stage)

    def _track_text(
        self, row: InventoryRecord, column: int, live_stage: tuple[int, str] | None
    ) -> str | None:
        if column == INVENTORY_TITLE_COLUMN:
            return row.title or row.path.name or words.LIBRARY_UNTITLED()
        if column == INVENTORY_ARTIST_COLUMN:
            return row.artist or words.LIBRARY_UNCREDITED()
        if column == INVENTORY_ALBUM_COLUMN:
            return row.album or EMPTY_VALUE
        if column == INVENTORY_YEAR_COLUMN:
            year = _year_of(row.year, row.date)
            return str(year) if year else EMPTY_VALUE
        if column == INVENTORY_LENGTH_COLUMN:
            if row.duration_seconds is None:
                return EMPTY_VALUE
            return format_duration(row.duration_seconds, self._duration_display)
        if column == INVENTORY_FORMAT_COLUMN:
            return _inventory_format_text(row)
        if column == INVENTORY_STATE_COLUMN:
            if live_stage is not None:
                return live_label(live_stage[1])
            if inventory_state_key(row) == "ready" and (warning := self.review_warning(row)):
                return warning[0]
            return badge_word(inventory_state_key(row))
        if column == INVENTORY_FOLDER_COLUMN:
            return self.folder_text(row.path)
        if column == INVENTORY_NEEDS_COLUMN:
            notes = [_need_text(need, row) for need in row.needs]
            if row.recent_change == "outside":
                notes.insert(0, words.LIBRARY_OUTSIDE())
            return " · ".join(notes) or EMPTY_VALUE
        return None

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = int(Qt.ItemDataRole.DisplayRole),
    ) -> str | None:
        if orientation == Qt.Orientation.Horizontal:
            if role == self.display_role:
                return self._header_messages[section]()
            if role == int(Qt.ItemDataRole.ToolTipRole) and section == 3:
                return words.LIBRARY_INTEGRITY_HINT()
        return None

    def canFetchMore(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> bool:
        """Return whether another database page can be appended."""
        if parent is not None and parent.isValid():
            return False
        return self._next_offset() < self.total_rows

    def fetchMore(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> None:
        """Append the next bounded database page using the active SQL ordering.

        0.8.34 (part SA): with background reads the page is read on a worker and appended
        when it arrives (scrolling to the end blocked 0.3-0.7 s per page on production); a
        page asked for while one is read, or while a reload is pending, is not read twice."""
        if parent is not None and parent.isValid():
            return
        if not self.canFetchMore(parent):
            return
        offset = self._next_offset()
        if self._background_reads():
            self._fetch_in_background(offset)
            return
        request = self._request(offset)
        generation = read_generations(self._session_factory, WATCHED_GENERATIONS)
        with self._session_factory() as session:
            result = _page(InventoryRepository(session), request, generation=generation)
        self._show_page(result)

    def _show_page(self, result: _PageResult) -> None:
        """Append a further page, or show a bounded read (0.8.64, review T1011d:
        ``replaced``, the Library changed since the shown rows were read), shown as a reload.

        Review T1011e: every row shown exists under the filter, in its place, and the count is
        what can be scrolled to. A bounded read names the ids above it in the list's order now
        (``above``): when the view shows every one of them, they stay (in that order; a shown
        row no longer among them, removed or moved down, goes) and the rows read follow. Review
        T1011f: a row it doesn't show that moved or was added above the read comes read by id
        (``fetched``) and takes its place, so the view keeps its depth; only a row still missing
        then (gone between the reads) reads the view again from the first page. Until the next
        reload a later page still takes the place of a row it shows again (a change between the
        reads)."""

        if result.replaced:
            shown_by_id = {row.id: row for row in self._rows}
            shown_by_id.update((row.id, row) for row in result.fetched)
            if any(record_id not in shown_by_id for record_id in result.above):
                self.reload()
                return
            above = [shown_by_id[record_id] for record_id in result.above]
            listed = set(result.above)
            rows = above + [row for row in result.rows if row.id not in listed]
            self.beginResetModel()
            self._live_stages.clear()
            self._paint_rows.clear()
            self._rows = rows
            # The next page starts after the rows read (a row read twice, between the reads,
            # shows once).
            self._shift = len(result.above) + len(result.rows) - len(rows)
            self._stale = True
            self.total_rows = result.total
            self._read_filter = result.read_filter or self._read_filter
            self._data_generation = result.data_generation
            self.endResetModel()
            self.loading_changed.emit()
            self._reload_shown()
            return
        if result.rows:
            if self._stale:
                self._drop_moved(result.rows)
            start = len(self._rows)
            self.beginInsertRows(QModelIndex(), start, start + len(result.rows) - 1)
            self._rows.extend(result.rows)
            self.endInsertRows()
        else:
            self.total_rows = self._next_offset()
        self.loading_changed.emit()

    def _drop_moved(self, page: Sequence[InventoryRecord]) -> None:
        """Remove the shown rows a later page shows again (0.8.64, review T1011d: they moved
        down past a bounded read; the page's copy is where they are now)."""

        fresh = {row.id for row in page}
        moved = [index for index, row in enumerate(self._rows) if row.id in fresh]
        for index in reversed(moved):
            self.beginRemoveRows(QModelIndex(), index, index)
            del self._rows[index]
            self.endRemoveRows()
        if moved:
            self._paint_rows.clear()
            self._shift += len(moved)

    def _fetch_in_background(self, offset: int) -> None:
        if self.reloading or self.fetching:
            return
        runner = self._page_runner
        if runner is None:
            runner = TaskRunner(self)
            runner.succeeded.connect(self._on_page_read)
            runner.failed.connect(self._on_page_failed)
            self._page_runner = runner
        request = self._request(offset)
        factory = self._session_factory
        self._page_request = request
        if runner.start("inventory_page", lambda _progress: _read_page(factory, request)):
            self.loading_changed.emit()
        else:
            self._page_request = None

    @Slot(str, str)
    def _on_page_failed(self, _phase: str, _message: str) -> None:
        self._page_request = None
        self.loading_changed.emit()

    @Slot(str, object)
    def _on_page_read(self, _phase: str, result: object) -> None:
        self._page_request = None
        if (
            not isinstance(result, _PageResult)
            or result.request.generation != self._generation
            or result.request.offset != self._next_offset()
            or self.reloading
        ):
            self.loading_changed.emit()
            return  # the table was read again meanwhile
        self._show_page(result)

    def load_all(self) -> None:
        """Materialize every filtered page for an explicit Select All operation."""

        while self.canFetchMore():
            # 0.8.64: how far the pages reached (a page may also take the place of shown rows).
            previous = self._next_offset()
            self.fetchMore()
            if self._next_offset() <= previous:
                break

    def emphasized(self, column: int) -> bool:
        """Only primary sort text changes weight. Badges and artwork keep their own style."""
        return column == self._sort_column and column not in (
            INVENTORY_SELECT_COLUMN,
            INVENTORY_STATE_COLUMN,
            INVENTORY_COVER_COLUMN,
            INVENTORY_NEEDS_COLUMN,
        )

    def sort(self, column: int, order: Qt.SortOrder = Qt.SortOrder.AscendingOrder) -> None:
        """Reload the first page using deterministic whole-inventory SQL ordering."""
        if column in (INVENTORY_SELECT_COLUMN, INVENTORY_COVER_COLUMN):
            return
        if 0 <= column < len(self.headers):
            self._sort_column = column
        else:
            self._sort_column = 0
        self._sort_descending = order == Qt.SortOrder.DescendingOrder
        self.reload(inventory_changed=False)

    def set_filter(self, inventory_filter: InventoryFilter) -> None:
        """Reload from SQL with one immutable global inventory filter."""
        if not isinstance(inventory_filter, InventoryFilter):
            raise TypeError("Inventory table filter must be an InventoryFilter.")
        self._inventory_filter = inventory_filter
        self.reload(inventory_changed=False)

    @property
    def inventory_revision(self) -> int:
        """Advance for inventory updates, so view counts survive filters and sorts."""
        return self._inventory_revision

    @property
    def inventory_filter(self) -> InventoryFilter:
        """Return the immutable filter shared by SQL paging and export."""

        return self._inventory_filter

    @property
    def shown_filter(self) -> InventoryFilter:
        """0.8.64 (review T1011h): the filter of the list on screen, its Plex filter pinned to
        the read the list counted (Export lists what the count says, even after a newer Plex
        read); the filter as chosen while no read of it is shown yet."""

        read = self._read_filter
        source = read.browse.plex_source
        if self.reloading or source is None or source.paths is None:
            return self._inventory_filter
        unpinned = replace(
            read, browse=replace(read.browse, plex_source=replace(source, read=None, paths=None))
        )
        return read if unpinned == self._inventory_filter else self._inventory_filter

    def total_for_shown_filter(self, inventory_filter: InventoryFilter) -> int | None:
        """Reuse the last successful page total when it is current and matches the filter."""

        if (
            not self.reloading
            and self._shown_generation == self._generation
            and self._inventory_filter == inventory_filter
        ):
            return self.total_rows
        return None

    @property
    def sql_sort(self) -> tuple[int, bool]:
        """The repository's sort column and whether it is descending (the table's order)."""

        return self.sql_sort_columns[self._sort_column], self._sort_descending

    def record_at(self, row: int) -> InventoryRecord:
        """Return the immutable record represented by one visible row."""
        return self._rows[row]


def audio_integrity_tooltip(record: InventoryRecord) -> str:
    """Render persisted bounded findings without trusting arbitrary document shapes."""

    if record.audio_integrity_summary is None:
        return words.LIBRARY_NOT_AUDITED()
    if record.integrity_class == "outdated":
        # 0.8.63: what the older audit said is context only; the file needs a new check.
        older = classify_source_integrity(OUTDATED_STATE, record.audio_integrity_findings)
        lines = [words.LIBRARY_INTEGRITY_OUTDATED(), words.LIBRARY_OLD_GUIDANCE()]
        if older.findings:
            lines.append(words.LIBRARY_OLD_RESULTS())
            lines.extend(f"• {finding}" for finding in older.findings)
        if record.audio_integrity_checked_at is not None:
            lines.append(
                words.LIBRARY_CHECKED(time=_local_stamp(record.audio_integrity_checked_at))
            )
        return "\n".join(lines)
    lines = [record.audio_integrity_summary]
    damage = classify_source_integrity(
        record.audio_integrity_state, record.audio_integrity_findings
    )
    if damage.damaged:
        # 0.7.40: what the damage means and what to do, before the stored findings.
        lines.append(f"{words.LIBRARY_DAMAGE_BADGE()} · {integrity_label(damage.classification)}")
        lines.extend(f"• {finding}" for finding in damage.findings)
        lines.append(words.LIBRARY_DAMAGE_GUIDANCE())
    elif damage.classification == "repairable":
        codes = {
            code for code, _severity, _summary in audit_findings(record.audio_integrity_findings)
        }
        if "duration_header_wrong" in codes:
            lines.append(words.LIBRARY_FIX_DURATION(label=integrity_label(damage.classification)))
        if "truncated_final_frame" in codes:
            lines.append(words.LIBRARY_FIX_FRAMES(label=integrity_label(damage.classification)))
    if record.audio_integrity_checked_at is not None:
        lines.append(words.LIBRARY_CHECKED(time=_local_stamp(record.audio_integrity_checked_at)))
    try:
        findings = json.loads(record.audio_integrity_findings or "[]")
    except (json.JSONDecodeError, TypeError):
        findings = []
    if isinstance(findings, list):
        for finding in findings[:20]:
            if not isinstance(finding, dict):
                continue
            severity = finding.get("severity")
            summary = finding.get("summary")
            if isinstance(severity, str) and isinstance(summary, str):
                lines.append(f"{severity.title()}: {summary[:500]}")
    return "\n".join(lines)
