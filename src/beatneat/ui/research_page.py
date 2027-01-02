"""Research: a page in Tools (0.8.58; on the redesigned page since 0.9.9).

* **Tracks**: a drop-down chooses which tracks to research: the ones selected in Library, the
  ones nobody researched yet, or a folder's. The line below says how many can start, how many
  need a fingerprint first, how many could not be fingerprinted (only deep research can use
  those), and about how long it takes.
* **Research N tracks** reads online sources. Its proposals wait in Review, where each change is
  approved; no file is changed here. Leaving the page keeps it running.
* **What it found**: the card says how many proposals wait in Review, what they change, and opens
  them. The list below holds the tracks that need the person: the ones it could not place (Deep
  research) and the ones without a fingerprint (Fingerprint and research). Its chips show the
  others too.

"No proposal for these tracks" and a finished Check step mean that every track got an answer. One
that did not (a source was silent, research was cancelled, the file is not found, a personal
recording) is counted and named with its reason instead, before the start and after it.

The page holds no run of its own. ``IdentificationController`` reads the tracks and their results
off the GUI thread, starts the runs, and hands both to the page (:meth:`ResearchPage.set_scope`,
:meth:`ResearchPage.set_report`); the page follows the job the controller names.
"""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Callable, Iterable, Sequence, Set
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from PySide6.QtCore import (
    QItemSelection,
    QItemSelectionModel,
    QModelIndex,
    QPersistentModelIndex,
    Qt,
    QTimer,
    Signal,
    Slot,
)
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.marker_names import plain_summary
from beatneat.application.research_outcomes import (
    ATTENTION,
    LEFT_OUT,
    ResearchReport,
    ResearchScope,
    ResearchState,
    ResearchTrack,
)
from beatneat.db.engine import SessionFactory
from beatneat.messages import Message
from beatneat.ui import review_messages as words
from beatneat.ui.job_choices import cancel_after_asking
from beatneat.ui.path_words import path_end
from beatneat.ui.review_handoff_card import ReviewHandoffCard, change_rows, set_kind, time_text
from beatneat.ui.table_fit import TableFit, fit_table
from beatneat.ui.table_paint import TextItemDelegate, TextTableModel
from beatneat.ui.table_widgets import remember_table_layout, selected_row_count, selected_rows
from beatneat.ui.tool_chips import CountChip, CountChips
from beatneat.ui.tool_left_open import LeftOpen
from beatneat.ui.tool_shell import ToolShell, bind_enter
from beatneat.ui.tool_status_line import Tone, ago
from beatneat.ui.tool_steps import PAGE_CHECK, PAGE_REVIEW, PAGE_SCOPE
from beatneat.ui.window_jobs import WindowJob
from beatneat.ui.wrapping_row import WrappingRowLayout

# Deep research and a run on the background server take this many tracks at a time.
# Which tracks to research (the drop-down's values).
CHOSEN, SELECTED, NEW, FOLDER = "chosen", "selected", "new", "folder"
NEED = "need"
_RESULT_TICKS: Final = 5  # seconds
# While research runs, the table of a longer list than this is filled again only every so often:
# a whole library's takes the window a moment. The counts follow every track.
LONG_LIST: Final = 2_000
LIST_SECONDS: Final = 10.0

RESEARCH_RESULTS_FIT = TableFit(elastic={0: 8, 1: 8, 2: 12})
# Deep research can look again at these.
_UNPLACED: Final = (ResearchState.UNPLACED, ResearchState.REJECTED)
_DEEP: Final = (*_UNPLACED, ResearchState.PARTLY, ResearchState.TAGS_ONLY)
_OTHER: Final = (
    ResearchState.TAGS_ONLY,
    ResearchState.FAILED,
    ResearchState.PARTLY,
    ResearchState.NEW,
    ResearchState.GONE,
)
# Research ended for these: they have a result.
_RESEARCHED: Final = (ResearchState.READY, ResearchState.RIGHT, *_UNPLACED)
# No answer yet: a source was silent, or research did not reach the track.
_UNANSWERED: Final = (
    ResearchState.FAILED,
    ResearchState.PARTLY,
    ResearchState.NEW,
    ResearchState.WAITING,
)
# The chips and the tracks each lists.
_CHIPS: Final[tuple[tuple[str, Message, tuple[ResearchState, ...]], ...]] = (
    (NEED, words.RESEARCH_NEED, ATTENTION),
    ("waiting", words.RESEARCH_WAITING, (ResearchState.WAITING,)),
    ("ready", words.RESEARCH_READY, (ResearchState.READY,)),
    ("right", words.RESEARCH_RIGHT, (ResearchState.RIGHT,)),
    ("unplaced", words.RESEARCH_UNPLACED, _UNPLACED),
    ("fingerprint", words.RESEARCH_PRINT, (ResearchState.FINGERPRINT,)),
    ("other", words.RESEARCH_OTHER, _OTHER),
)
# The reasons research stores for a track it could not place, by how they begin.
_REASONS: Final[tuple[tuple[str, Message], ...]] = (
    ("No provider-backed candidate met", words.RESEARCH_NOTHING_SURE),
    ("Fingerprint candidates conflicted with the explicit", words.RESEARCH_NAME_DISAGREES),
    ("Fingerprint candidates materially disagreed", words.RESEARCH_LENGTH_DISAGREES),
    ("The recording identity was found, but no verified", words.RESEARCH_NO_ALBUM),
)
# The run line's title by the running job's name (``IdentificationController``, the server's).
_RUNNING: Final[dict[str, Message]] = {
    "Researching": words.RESEARCH_RUNNING,
    "Identifying tracks": words.RESEARCH_RUNNING,
    "Deep research": words.RESEARCH_RUNNING_DEEP,
}
_PLAIN: Final[dict[ResearchState, Message]] = {
    ResearchState.WAITING: words.RESEARCH_WAITING,
    ResearchState.RIGHT: words.RESEARCH_IS_RIGHT,
    ResearchState.REJECTED: words.RESEARCH_REJECTED,
    ResearchState.PARTLY: words.RESEARCH_SILENT,
    ResearchState.FINGERPRINT: words.RESEARCH_NO_PRINT,
    ResearchState.TAGS_ONLY: words.RESEARCH_IS_TAGS_ONLY,
    ResearchState.NEW: words.RESEARCH_NOT_YET,
    ResearchState.GONE: words.RESEARCH_IS_GONE,
}


def _left_out_text(tags_only: int, not_found: int, personal: int) -> str:
    """The tracks research never starts with, one sentence a reason."""

    sentences = []
    if tags_only:
        sentences.append(words.RESEARCH_TAGS_ONLY(n=tags_only))
    if not_found:
        sentences.append(words.DECODE_RESULT_GONE(n=not_found))
    if personal:
        sentences.append(words.RESEARCH_PERSONAL(n=personal))
    return " ".join(sentences)


def happened_text(track: ResearchTrack) -> str:
    """One track's What happened."""

    if (plain := _PLAIN.get(track.state)) is not None:
        return plain()
    detail = track.detail
    if track.state is ResearchState.READY:
        if not detail:
            return words.RESEARCH_IN_REVIEW_PLAIN()
        return words.RESEARCH_IN_REVIEW(proposal=detail)
    if track.state is ResearchState.FAILED:
        return words.RESEARCH_UNFINISHED(reason=plain_summary(detail) or "—")
    known = next((text for begins, text in _REASONS if detail.startswith(begins)), None)
    return (known or words.RESEARCH_NOTHING_SURE)()


def _cell(track: ResearchTrack, column: int) -> str:
    if column == 0:
        return track.path.name
    return path_end(track.path.parent) if column == 1 else happened_text(track)


class ResearchResultsModel(TextTableModel):
    """The listed tracks: file name, folder and what happened."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self._heads = (
            words.RESEARCH_TRACK(),
            words.RESEARCH_FOLDER_COLUMN(),
            words.RESEARCH_HAPPENED(),
        )
        self.tracks: list[ResearchTrack] = []
        # The title clicked: a list that follows a running research stays in that order.
        self._sorted: tuple[int, Qt.SortOrder] | None = None

    def show_tracks(self, tracks: list[ResearchTrack]) -> bool:
        """List these tracks; False when they are listed already."""

        if self._sorted is not None:
            tracks = [tracks[row] for row in self._in_order(tracks)]
        if tracks == self.tracks:
            return False
        self.beginResetModel()
        self.tracks = tracks
        self.endResetModel()
        return True

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> int:
        return 0 if parent is not None and parent.isValid() else len(self.tracks)

    def columnCount(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> int:
        return 0 if parent is not None and parent.isValid() else len(self._heads)

    def text_for_paint(self, row: int, column: int) -> str:
        return _cell(self.tracks[row], column)

    def data(
        self, index: QModelIndex | QPersistentModelIndex, role: int = Qt.ItemDataRole.DisplayRole
    ) -> Any:
        if not index.isValid():
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return self.text_for_paint(index.row(), index.column())
        track = self.tracks[index.row()]
        if role == Qt.ItemDataRole.ToolTipRole:
            # The whole path, and the stored reason behind the short one.
            detail = plain_summary(track.detail) if index.column() == 2 else ""
            return detail or str(track.path)
        return str(track.path) if role == Qt.ItemDataRole.UserRole else None

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> Any:
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self._heads[section]
        return None

    def _in_order(self, tracks: list[ResearchTrack]) -> list[int]:
        """The rows of ``tracks`` in the order of the title clicked (their own before that)."""

        rows = list(range(len(tracks)))
        if self._sorted is not None:
            column, order = self._sorted
            rows.sort(
                key=lambda row: _cell(tracks[row], column).casefold(),
                reverse=order == Qt.SortOrder.DescendingOrder,
            )
        return rows

    def sort(self, column: int, order: Qt.SortOrder = Qt.SortOrder.AscendingOrder) -> None:
        if not 0 <= column < len(self._heads):
            return
        self._sorted = (column, order)
        self.layoutAboutToBeChanged.emit()
        rows = self._in_order(self.tracks)
        place = {row: index for index, row in enumerate(rows)}
        held = self.persistentIndexList()
        self.tracks = [self.tracks[row] for row in rows]
        self.changePersistentIndexList(
            held, [self.index(place[index.row()], index.column()) for index in held]
        )
        self.layoutChanged.emit()


@dataclass(frozen=True, slots=True)
class _Finished:
    """The run the results came from: how many tracks, when it ended, how long it took."""

    tracks: int
    at: datetime
    seconds: float


class ResearchPage(ToolShell):
    """The Research page (see the module)."""

    # Which tracks: one of the drop-down's values and the folder chosen (a path or None).
    count_cancelled = Signal()
    scope_requested = Signal(str, object)
    research_requested = Signal()
    # The paths to do it with.
    deep_research_requested = Signal(object)
    fingerprint_requested = Signal(object)
    library_requested = Signal(object)
    review_requested = Signal(object)
    # One track whose proposal is ready.
    proposal_requested = Signal(str)
    settings_requested = Signal()
    results_requested = Signal()
    # The page is in view again: what it counted may have changed meanwhile.
    came_back = Signal()
    # The job the page followed ended (it finished, paused or was cancelled).
    job_ended = Signal()
    recheck_requested = Signal()

    def __init__(
        self,
        jobs: Callable[[], list[WindowJob[Any]]],
        parent: QWidget | None = None,
        *,
        session_factory: SessionFactory | None = None,
    ) -> None:
        super().__init__(
            words.TOOLS_CATALOG_RESEARCH_NAME(),
            "deep-research",
            description=words.RESEARCH_SUBTITLE(),
            touches=("reads",),
        )
        if parent is not None:
            self.setParent(parent)
        # Research stores what it finds, so a window that only reads can't run it.
        self.check_writes = True
        from beatneat.ui.joined_tool_parts import research_parts

        self.parts = research_parts(self, 0, self.recheck_requested.emit)
        self._jobs = jobs
        self._kind = SELECTED
        self._folder: Path | None = None
        self._scope: ResearchScope | None = None
        self._seconds_each: float | None = None
        self._print_seconds: float | None = None
        self._limit: int | None = None
        self._chosen = 0  # how many exact tracks the page was opened with
        self._report = ResearchReport()
        self._earlier = ResearchReport()
        self._previous: dict[Path, ResearchTrack] = {}
        self._run: frozenset[Path] | None = None
        self.current_song = ""
        # The listed tracks by state, when the list was filled, and whether it is behind.
        self._listed_counts: Counter[ResearchState] = Counter()
        self._listed_at = 0.0
        self._list_behind = False
        # What this list tried without a result: a button takes the others first.
        self.deep_tried: set[Path] = set()
        self.print_tried: set[Path] = set()
        self._bare: tuple[Path, ...] = ()  # the scope's tracks to fingerprint next
        self._finished: _Finished | None = None
        # Tracks of the folder or the Library that the list is about but leaves out: not found at
        # the last scan, personal recordings, and the ones for the next run (the controller sets
        # them with the list).
        self.left_out = (0, 0, 0)
        self._was_active = False
        self._seen_done = 0
        self._ticks = 0
        self._stopped = False
        self._timer = QTimer(self, interval=1_000)
        self._timer.timeout.connect(self.refresh_job)

        self.back_button = self.header.back_button
        self.add_scope(self._scope_row())
        self.research_button = self.summary.check_button
        self.scope_fingerprint = self.summary.open_button
        self.on_write(
            self.scope_fingerprint,
            words.RESEARCH_ACTION(),
            lambda: self.fingerprint_requested.emit(self._bare),
            lambda: self._bare,
        )
        self.cancel_count = self.summary.load_more_button
        self.cancel_count.setText(words.TOOL_RUN_CANCEL())
        self.cancel_count.setAccessibleName(self.cancel_count.text())
        self.cancel_count.setToolTip("")
        self.cancel_count.clicked.connect(self.count_cancelled.emit)
        self.on_write(
            self.research_button,
            words.RESEARCH_ACTION(),
            self._research,
            lambda: self._scope,
        )
        # The bar of the job Home and the activity strip show (``ToolsWorkspace.show_job``).
        self.job_controls = self.run_line
        self.run_line.setAccessibleName(words.TOOL_RUN_PROGRESS())
        self.run_line.pause_button.clicked.connect(self._pause)
        self.on_write(self.run_line.continue_button, words.RESEARCH_ACTION(), self._continue)
        self.run_line.cancel_button.clicked.connect(self._cancel)

        self.card = ReviewHandoffCard()
        self.card.open_requested.connect(
            lambda: self.review_requested.emit(self._report.paths(ResearchState.READY))
        )
        reads = QPushButton(words.RESEARCH_WHAT_READS())
        reads.setObjectName("researchWhatButton")
        reads.setProperty("kind", "quiet")
        reads.setProperty("actionIcon", "none")
        reads.clicked.connect(lambda: self.help_requested.emit(self.help_topic))
        self.card.add_action(reads)
        self.chips = CountChips(
            [
                CountChip(value, text(), words.RESEARCH_NEED_TIP() if value == NEED else "")
                for value, text, _states in _CHIPS
            ]
        )
        self.chips.chosen.connect(lambda _value: self._show_tracks())
        self.earlier_heading = QLabel(words.RESEARCH_EARLIER())
        self.earlier_card = ReviewHandoffCard()
        self.earlier_card.open_requested.connect(
            lambda: self.review_requested.emit(self._earlier.paths(ResearchState.READY))
        )
        self.add_filters(self.card, self.chips)
        self.add_below(self.earlier_heading, self.earlier_card)
        self.results_panel = self._results(session_factory)
        self.set_body(self.results_panel)
        QWidget.setTabOrder(self.header.help_button, self.tracks_box)
        QWidget.setTabOrder(self.tracks_box, self.deep_box)
        self._show_report()
        self.refresh_job()

    # What the page is made of -------------------------------------------------------------------

    def _scope_row(self) -> QWidget:
        row = QWidget()
        row.setObjectName("toolPageScopeCards")  # transparent, like the scope cards
        layout = WrappingRowLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        caption = QLabel(words.RESEARCH_TRACKS())
        layout.addWidget(caption)
        self.tracks_box = QComboBox()
        self.tracks_box.setObjectName("researchTracksComboBox")
        self.tracks_box.setAccessibleName(words.RESEARCH_TRACKS())
        self.tracks_box.setToolTip(words.RESEARCH_TRACKS_TIP())
        self.tracks_box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.tracks_box.addItem(words.RESEARCH_SELECTED_PLAIN(), SELECTED)
        self.tracks_box.addItem(words.RESEARCH_NEW_PLAIN(), NEW)
        self.tracks_box.addItem(words.RESEARCH_FOLDER(), FOLDER)
        self.tracks_box.activated.connect(lambda _index: self._choose_tracks())
        caption.setBuddy(self.tracks_box)
        layout.addWidget(self.tracks_box)
        self.deep_box = QCheckBox(words.RESEARCH_DEEP_BOX())
        self.deep_box.toggled.connect(self.header.refresh_effective)
        self.deep_box.setObjectName("researchDeepCheckBox")
        self._saved_deep: bool | None = None
        self.deep_box.setToolTip(words.RESEARCH_DEEP_BOX_TIP())
        layout.addWidget(self.deep_box)
        return row

    def _results(self, session_factory: SessionFactory | None) -> QWidget:
        panel = QWidget()
        panel.setObjectName("toolPageFilters")  # transparent
        column = QVBoxLayout(panel)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        actions = WrappingRowLayout()
        actions.setSpacing(8)
        self.deep_button = self._action("deepResearchButton", words.RESEARCH_DEEP_TIP())
        self.on_write(
            self.deep_button,
            words.RESEARCH_ACTION(),
            lambda: self.deep_research_requested.emit(self._unplaced()),
            self._unplaced,
        )
        self.fingerprint_button = self._action("researchFingerprintButton")
        self.on_write(
            self.fingerprint_button,
            words.RESEARCH_ACTION(),
            lambda: self.fingerprint_requested.emit(self._without_fingerprint()),
            self._without_fingerprint,
        )
        self.library_button = self._action("researchLibraryButton")
        self.library_button.clicked.connect(lambda: self.library_requested.emit(self._in_library()))
        for button in (self.deep_button, self.fingerprint_button, self.library_button):
            actions.addWidget(button)
        bind_enter(self.deep_button, self.fingerprint_button, self.library_button)
        column.addLayout(actions)

        self.results_model = ResearchResultsModel(self)
        table = QTableView()
        self.results_table = table
        table.setObjectName("researchResultsTable")
        table.setAccessibleName(words.RESEARCH_TABLE())
        table.setToolTip(words.RESEARCH_OPEN_TIP())
        table.setModel(self.results_model)
        table.setItemDelegate(TextItemDelegate(table))
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        table.setTabKeyNavigation(False)
        table.setWordWrap(False)
        table.verticalHeader().setVisible(False)
        header = table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setMinimumSectionSize(56)
        # Sorting only at a click on a title: the list keeps the order of the tracks chosen.
        header.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        table.setSortingEnabled(True)
        widths = (240, 260, 380)
        for index, width in enumerate(widths):
            table.setColumnWidth(index, width)
        fit_table(table, RESEARCH_RESULTS_FIT, default_widths=widths)
        remember_table_layout(table, session_factory, "research-results")
        table.activated.connect(self._open_track)
        table.selectionModel().selectionChanged.connect(lambda *_args: self._show_actions())
        self.results_model.modelReset.connect(self._show_actions)
        column.addWidget(table, 1)
        return panel

    @staticmethod
    def _action(name: str, tip: str = "") -> QPushButton:
        button = QPushButton()
        button.setObjectName(name)
        button.setProperty("actionIcon", "none")
        button.setToolTip(tip)
        return button

    # Which tracks -------------------------------------------------------------------------------

    @property
    def kind(self) -> str:
        return self._kind

    @property
    def deep_afterwards(self) -> bool:
        """Deep research on the tracks a run could not place is wanted."""

        return self.deep_box.isChecked()

    def _choose_tracks(self) -> None:
        kind = str(self.tracks_box.currentData())
        folder: Path | None = None
        if kind == FOLDER:
            start = str(self._folder or "")
            chosen = QFileDialog.getExistingDirectory(self, words.RESEARCH_FOLDER_CHOOSE(), start)
            if not chosen:
                self._show_kind()
                return
            folder = Path(chosen)
        self.scope_requested.emit(kind, folder)

    def set_scope(
        self,
        kind: str,
        scope: ResearchScope | None,
        *,
        folder: Path | None = None,
        seconds_each: float | None = None,
        print_seconds: float | None = None,
        limit: int | None = None,
    ) -> None:
        """The tracks to research (None: still being counted). ``seconds_each`` is what a track
        took before, ``limit`` how many one run takes."""

        self.refresh_default()
        self.cancel_count.setVisible(scope is None)
        self._kind, self._folder, self._scope = kind, folder, scope
        self._seconds_each, self._limit = seconds_each, limit
        self._print_seconds = print_seconds
        without = () if scope is None else scope.without
        if self.print_tried:
            without = tuple(path for path in without if path not in self.print_tried)
        self._bare = without[:limit]
        if kind == CHOSEN:
            self._chosen = 0 if scope is None else scope.total
        self._show_kind()
        self._show_summary()
        self._show_steps()

    def refresh_default(self) -> None:
        settings = getattr(self.window(), "_user_settings", None)
        if settings is not None and self._saved_deep != settings.tool_deep_after:
            self._saved_deep = settings.tool_deep_after
            self.deep_box.setChecked(settings.tool_deep_after)

    def count_progress(self, done: int) -> None:
        if self._scope is None:
            self.summary.headline_label.setText(words.RESEARCH_COUNTING(n=done))

    def count_stopped(self) -> None:
        self.cancel_count.hide()
        self.summary.headline_label.setText(words.RESEARCH_COUNT_STOPPED())

    def _show_kind(self) -> None:
        box = self.tracks_box
        total = None if self._scope is None else self._scope.total
        if self._kind == CHOSEN and box.findData(CHOSEN) < 0:
            box.insertItem(0, "", CHOSEN)
        for index in range(box.count()):
            value = box.itemData(index)
            counted = total if value == self._kind else None
            box.setItemText(index, self._kind_text(value, counted))
        box.setCurrentIndex(box.findData(self._kind))

    def _kind_text(self, kind: str, total: int | None) -> str:
        if kind == CHOSEN:
            return (
                words.RESEARCH_CHOSEN(n=self._chosen) if self._chosen else words.RESEARCH_TRACKS()
            )
        if kind == SELECTED:
            if total is None:
                return words.RESEARCH_SELECTED_PLAIN()
            return words.RESEARCH_SELECTED(n=total)
        if kind == NEW:
            return words.RESEARCH_NEW_PLAIN() if total is None else words.RESEARCH_NEW(n=total)
        if self._kind == FOLDER and self._folder is not None:
            return words.RESEARCH_FOLDER_NAMED(name=self._folder.name or str(self._folder))
        return words.RESEARCH_FOLDER()

    def run_size(self) -> int:
        """How many tracks Research starts with now."""

        ready = 0 if self._scope is None else len(self._scope.ready)
        return ready if self._limit is None else min(ready, self._limit)

    # What it found ------------------------------------------------------------------------------

    def set_pending_tracks(self, paths: tuple[Path, ...]) -> None:
        """These tracks are about to be researched (a long list shows once it is read)."""

        self.begin_run(paths, subset=False)
        shown = paths if len(paths) <= LONG_LIST else ()
        self.set_report(ResearchReport(ResearchTrack(p, ResearchState.WAITING) for p in shown))

    def begin_run(self, paths: tuple[Path, ...], *, subset: bool = True) -> None:
        """Keep the current run separate when retrying a subset of a previous list."""
        self.current_song = ""
        self._run = frozenset(paths) if subset else None
        # Keep only the previous proposals, not old waiting or progress rows.
        for previous in (self._earlier, self._report):
            if previous.count(ResearchState.READY):
                self._previous.update(
                    (t.path, t) for t in previous.tracks if t.state == ResearchState.READY
                )
        if self._previous:
            for path in paths:
                self._previous.pop(path, None)
        self._earlier = ResearchReport(self._previous.values())
        self._finished = None
        self._report = ResearchReport()
        self._show_report(at_once=True)

    def set_report(self, report: ResearchReport) -> None:
        run = self._run
        if self._previous:
            for track in report.tracks:
                self._previous.pop(track.path, None)
        if run is not None:
            older = dict(self._previous)
            older.update((t.path, t) for t in report.tracks if t.path not in run)
            self._earlier = ResearchReport(older.values())
            report = ResearchReport(t for t in report.tracks if t.path in run)
        elif self._earlier.tracks:
            self._earlier = ResearchReport(self._previous.values())
        self._report = report
        self._show_report(at_once=True)
        self.refresh_job()

    def update_tracks(self, tracks: Iterable[ResearchTrack]) -> None:
        """Research finished these tracks of the list."""

        if self._report.update(tracks):
            self._show_report()
            self._show_job()

    @property
    def report(self) -> ResearchReport:
        return self._report

    def set_finished(self, tracks: int, seconds: float) -> None:
        """A run ended after ``seconds``; it researched ``tracks`` (0: another one starts)."""

        self._finished = _Finished(tracks, datetime.now(UTC), seconds) if tracks else None

    def tell(
        self,
        text: str,
        tone: Tone = "neutral",
        actions: Sequence[tuple[str, Callable[[], object]]] = (),
        *,
        stopped: bool = False,
    ) -> None:
        """Say how a step ended (no text takes it back); ``stopped`` marks the Check step."""

        self._stopped = stopped
        self.outcome.show_outcome(text, tone, actions)
        self._show_steps()

    def tell_settings(self, text: str, tone: Tone = "neutral", *, stopped: bool = False) -> None:
        """Say what Settings must allow first, with the way there."""

        way = ((words.MATCHES_SETTINGS(), self.settings_requested.emit),)
        self.tell(text, tone, way, stopped=stopped)

    def _show_report(self, *, at_once: bool = False) -> None:
        report = self._report
        counts = {value: report.count(*states) for value, _text, states in _CHIPS}
        self.chips.set_counts(counts)
        has = bool(report.tracks)
        for value, button in self.chips.buttons.items():
            button.setVisible(value == NEED or counts[value] > 0)
        self.chips.setVisible(has)
        self.results_panel.setVisible(has)
        if not counts.get(self.chips.value()):
            # The chosen chip's tracks are gone: the ones that need the person, else the others.
            shown = next((value for value, count in counts.items() if count), NEED)
            self.chips.set_value(shown)
            at_once = True
        if at_once or not self._list_waits():
            self._show_tracks()
        else:
            self._list_behind = True

    def _list_waits(self) -> bool:
        """A long list that follows a running research was filled a moment ago."""

        return (
            len(self._report.tracks) > LONG_LIST
            and time.monotonic() - self._listed_at < LIST_SECONDS
            and self._active()
        )

    def _show_tracks(self) -> None:
        chosen, report = self.chips.value(), self._report
        states = next(states for value, _text, states in _CHIPS if value == chosen)
        table = self.results_table
        kept = {t.path for t in self._listed()} if table.selectionModel().hasSelection() else set()
        place = table.verticalScrollBar().value()
        self._listed_counts = Counter({state: report.count(state) for state in states})
        if self.results_model.show_tracks([t for t in report.tracks if t.state in states]):
            if kept:
                self._select(kept)
            table.verticalScrollBar().setValue(place)
        self._list_behind, self._listed_at = False, time.monotonic()
        self._show_actions()

    def _select(self, paths: set[Path]) -> None:
        """Keep the selection while the list follows a running research."""

        model, chosen = self.results_model, QItemSelection()
        start: int | None = None
        for row in range(len(model.tracks) + 1):
            wanted = row < len(model.tracks) and model.tracks[row].path in paths
            if wanted and start is None:
                start = row
            elif not wanted and start is not None:
                chosen.select(model.index(start, 0), model.index(row - 1, 2))
                start = None
        flag = QItemSelectionModel.SelectionFlag.ClearAndSelect
        self.results_table.selectionModel().select(chosen, flag)

    def _listed(self) -> list[ResearchTrack]:
        """The tracks a button acts on: the selected ones, else every listed one."""

        tracks = self.results_model.tracks
        if self._all_listed():
            return tracks
        rows = selected_rows(self.results_table.selectionModel())
        return [tracks[row] for row in rows if row < len(tracks)] or tracks

    def _all_listed(self) -> bool:
        """No row is selected, or every one."""

        chosen = self.results_table.selectionModel()
        return not chosen.hasSelection() or selected_row_count(chosen) == len(
            self.results_model.tracks
        )

    def _targets(self, states: Sequence[ResearchState], tried: Set[Path]) -> tuple[Path, ...]:
        """The tracks a button takes. Selected rows are taken as they are; of the whole list,
        the ones it tried before are left out (they would have come first again)."""

        selected = self.results_table.selectionModel().hasSelection()
        if selected:
            tried = frozenset()
        paths = tuple(t.path for t in self._listed() if t.state in states and t.path not in tried)
        if (
            not selected
            and self._run is not None
            and states == _DEEP
            and self.chips.value() in (NEED, "unplaced")
        ):
            # A limited deep run still leaves the rest of the same list to try.
            paths += tuple(
                t.path for t in self._earlier.tracks if t.state in states and t.path not in tried
            )
        return paths

    def _unplaced(self) -> tuple[Path, ...]:
        return self._targets(_DEEP, self.deep_tried)

    def _without_fingerprint(self) -> tuple[Path, ...]:
        return self._targets((ResearchState.FINGERPRINT,), self.print_tried)[: self._limit]

    def _in_library(self) -> tuple[Path, ...]:
        return tuple(t.path for t in self._listed() if t.state is not ResearchState.GONE)

    def _research(self) -> None:
        """The button above: research, or fingerprint first when no track has a fingerprint. Deep
        research when none could be fingerprinted."""

        scope = self._scope
        if self.run_size() or scope is None:
            self.research_requested.emit()
        elif self._bare:
            self.fingerprint_requested.emit(self._bare)
        else:
            self.deep_research_requested.emit(scope.tags_only)

    def _show_actions(self) -> None:
        """The buttons above the table, for the selected or all the listed tracks."""

        counts = (
            self._listed_counts
            if self._all_listed()
            else Counter(track.state for track in self._listed())
        )
        self._show_action(
            self.deep_button,
            words.RESEARCH_DEEP,
            (_DEEP, self.deep_tried),
            counts,
            None,
            words.RESEARCH_DEEP_TIP(),
        )
        self._show_action(
            self.fingerprint_button,
            words.RESEARCH_PRINT_RUN,
            ((ResearchState.FINGERPRINT,), self.print_tried),
            counts,
            self._limit,
        )
        listed = counts.total() - counts[ResearchState.GONE]
        self.library_button.setText(words.RESEARCH_SHOW(n=listed))
        self.library_button.setAccessibleName(self.library_button.text())
        self.library_button.setVisible(listed > 0)
        self._enable_actions()

    def _show_action(
        self,
        button: QPushButton,
        text: Message,
        takes: tuple[Sequence[ResearchState], Set[Path]],
        counts: Counter[ResearchState],
        limit: int | None,
        tip: str = "",
    ) -> None:
        states, tried = takes
        there = sum(counts[state] for state in states)
        if (
            self._run is not None
            and states == _DEEP
            and not self.results_table.selectionModel().hasSelection()
            and self.chips.value() in (NEED, "unplaced")
        ):
            there += self._earlier.count(*states)
        left = len(self._targets(states, tried)) if there and tried else there
        # Every one was tried: the button stays, off, and its tip says how to try one again.
        count = left or there
        count = count if limit is None else min(count, limit)
        button.setProperty("nothingLeft", there > 0 and not left)
        button.setText(text(n=count))
        button.setAccessibleName(button.text())
        button.setVisible(there > 0)
        if there and not left:
            tip = words.RESEARCH_TRIED()
        elif count < left:
            tip = words.RESEARCH_MORE(max=count)
        button.setToolTip(tip)

    def _enable_actions(self) -> None:
        idle = not self._active()
        for button in (self.deep_button, self.fingerprint_button):
            button.setEnabled(idle and not button.property("nothingLeft"))

    @Slot(QModelIndex)
    def _open_track(self, index: QModelIndex) -> None:
        """Enter or a double-click: the proposal in Review, any other track in Library."""

        track = self.results_model.tracks[index.row()]
        if track.state is ResearchState.READY:
            self.proposal_requested.emit(str(track.path))
        elif track.state is not ResearchState.GONE:
            self.library_requested.emit((track.path,))

    # The run ------------------------------------------------------------------------------------

    def _job(self) -> WindowJob[Any] | None:
        """The job to show: the one that runs, else one that is paused (the controller names the
        running one first)."""

        jobs = self._jobs()
        return next(
            (job for job in jobs if job.active()),
            next((job for job in jobs if job.can_continue()), None),
        )

    def _active(self) -> bool:
        return any(job.active() for job in self._jobs())

    def _pause(self) -> None:
        if (job := self._job()) is not None:
            job.pause()
        self.refresh_job()

    def _continue(self) -> None:
        if (job := self._job()) is not None:
            self.tell("")
            job.continue_()
        self.refresh_job()

    def _cancel(self) -> None:
        job = self._job()
        if job is not None and job.can_cancel():
            running = job.active()
            if cancel_after_asking(self, job) and not running:
                self.came_back.emit()  # a paused run is gone at once: nothing waits any more
        self.refresh_job()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if not event.spontaneous() and not self.resuming_part:
            self.came_back.emit()

    @Slot()
    def refresh_job(self) -> None:
        """Show what the followed job does now (once a second while it runs)."""

        active = self._active()
        if active != self._timer.isActive():
            (self._timer.start if active else self._timer.stop)()
        ended, self._was_active = self._was_active and not active, active
        self._show_job()
        if self._list_behind and not self._list_waits():
            self._show_tracks()
        if ended:
            self.job_ended.emit()
        elif active:
            self._follow_results()

    def _show_job(self) -> None:
        """What depends on the run and the counts. Nothing here goes through the tracks: a list
        can be a whole library."""

        self._show_run()
        self._show_summary()
        self._show_card()
        self._enable_actions()
        self._show_steps()

    def _follow_results(self) -> None:
        """Another part's run (the background server's) tells how many tracks are done, not
        what it found: read that every few seconds while the number grows."""

        job = self._job()
        self._ticks += 1
        if job is None or job.key == "identification" or self._ticks % _RESULT_TICKS:
            return
        if job.progress.done != self._seen_done:
            self._seen_done = job.progress.done
            self.results_requested.emit()

    def _show_run(self) -> None:
        line, job = self.run_line, self._job()
        line.setVisible(job is not None)
        if job is None:
            for button in (line.pause_button, line.continue_button, line.cancel_button):
                button.setEnabled(False)
            return
        progress = job.progress
        done, total = progress.done, progress.total
        line.progress_bar.setRange(0, total or 0)
        line.progress_bar.setValue(min(done, total) if total else 0)
        so_far = self._report.count(ResearchState.READY)
        parts = [job.line()]
        if self.current_song and job.active():
            parts.append(self.current_song)
        held = job.state in {"paused", "stopped"} or not job.active()
        if so_far and not held:
            parts.append(words.HANDOFF_SO_FAR(n=so_far))
        line.progress_label.setText(" · ".join(part for part in parts if part))
        server = job.key.startswith("track_server_run")
        if held:
            title = words.HANDOFF_PAUSED_AT(done=done, total=total or done)
        elif job.state == "pausing":
            title = words.TOOL_RUN_PAUSING()
        elif job.state in {"cancelling", "stopping"}:
            title = words.TOOL_RUN_CANCELLING()
        elif (running := _RUNNING.get(job.label or "")) is not None:
            title = running(done=done, total=total or 0)
        else:
            title = words.RESEARCH_RUNNING_PRINT()
        where, leave = (
            (words.RECHECK_ON_SERVER, words.RESEARCH_LEAVE)
            if server
            else (words.RECHECK_HERE, words.RESEARCH_LEAVE_HERE)
        )
        note = [words.RESEARCH_WAIT_NOTE()]
        if not held:
            note = [where(), *note, leave()]
        line.set_step(title, " ".join(note), writes=False)
        line.pause_button.setVisible(not held)
        line.pause_button.setEnabled(job.can_pause())
        line.continue_button.setVisible(held)
        line.continue_button.setEnabled(job.can_continue())
        line.cancel_button.setEnabled(job.can_cancel())

    # What the page says -------------------------------------------------------------------------

    def _show_summary(self) -> None:
        summary, scope = self.summary, self._scope
        active, paused = self._active(), self._job() is not None
        summary.setVisible(not active)
        for widget in (self.tracks_box, self.deep_box):
            widget.setEnabled(not active)
        size = self.run_size()
        # Not one of them has a fingerprint: the button makes them first.
        without = 0 if size or scope is None else len(self._bare)
        tried = 0 if size or without or scope is None else len(scope.without)
        deep = 0 if size or without or tried or scope is None else len(scope.tags_only)
        headline, note = self._scope_words(scope)
        summary.headline_label.setText(headline)
        summary.note_label.setText(note)
        summary.note_label.setVisible(bool(note))
        extra = self.scope_fingerprint
        extra.setVisible(bool(size and self._bare and not paused))
        extra.setText(words.RESEARCH_PRINT_RUN(n=len(self._bare)))
        extra.setAccessibleName(extra.text())
        extra.setToolTip(extra.text())
        button = self.research_button
        if tried:
            text = words.RESEARCH_PRINT_RUN(n=tried)
        elif without:
            text = words.RESEARCH_PRINT_RUN(n=without)
        elif deep:
            text = words.RESEARCH_DEEP(n=deep)
        else:
            text = words.MATCHES_START_OVER() if paused else words.RESEARCH_START(n=size)
        button.setText(text)
        button.setAccessibleName(text)
        button.setToolTip(
            words.RESEARCH_TRIED_SCOPE()
            if tried
            else words.RESEARCH_DEEP_TIP()
            if deep
            else words.RESEARCH_START_OVER_TIP()
            if paused and not without
            else words.RESEARCH_START_TIP()
        )
        button.setVisible(bool(size or without or tried or deep))
        button.setEnabled(not active and not tried)
        waits = self._report.count(ResearchState.READY) > 0
        set_kind(button, "" if paused or waits else "primary")

    def _scope_words(self, scope: ResearchScope | None) -> tuple[str, str]:
        if scope is None:
            return words.RESEARCH_READING(), ""
        title, note = self._scope_open(scope)
        if self._bare and self._print_seconds:
            estimate = words.RESEARCH_PRINT_TIME(
                time=time_text(len(self._bare) * self._print_seconds)
            )
            note = " ".join(part for part in (note, estimate) if part)
        # Files somebody deleted are only named: they leave nothing to research.
        gone = words.TAGS_GONE(n=scope.deleted) if scope.deleted else ""
        return title, " ".join(part for part in (note, gone) if part)

    def _scope_open(self, scope: ResearchScope) -> tuple[str, str]:
        ready, without = len(scope.ready), len(scope.without)
        left_out = _left_out_text(len(scope.tags_only), scope.not_found, scope.personal)
        if not ready and not without:
            if left_out:
                return words.RESEARCH_NONE_NOW(), left_out
            if self._kind == NEW:
                return words.RESEARCH_NONE_NEW(), ""
            if self._kind == FOLDER:
                return words.RESEARCH_NONE_FOLDER(), ""
            return words.RESEARCH_NONE(), words.RESEARCH_NONE_NOTE()
        if not ready:
            return words.RESEARCH_ALL_WITHOUT(n=without), left_out
        size, note = self.run_size(), []
        if without:
            note.append(words.RESEARCH_WITHOUT(n=without))
        if left_out:
            note.append(left_out)
        if size < ready:
            note.append(words.RESEARCH_SERVER_LIMIT(max=size))
        if self._seconds_each is None:
            note.append(words.RESEARCH_READS())
        else:
            note.append(words.RESEARCH_READS_FOR(time=time_text(size * self._seconds_each)))
        note.append(words.RESEARCH_NO_WRITE())
        return words.RESEARCH_CAN(n=ready), " ".join(note)

    def _show_card(self) -> None:
        report, finished = self._report, self._finished
        earlier = self._earlier
        show_earlier = bool(earlier.tracks) and not self._active()
        self.earlier_heading.setVisible(show_earlier)
        self.earlier_card.setVisible(show_earlier)
        if show_earlier:
            count = earlier.count(ResearchState.READY)
            self.earlier_card.show_result(
                words.HANDOFF_WAIT(n=count) if count else words.MATCHES_NO_NEW(),
                words.RESEARCH_FACT_TRACKS(n=len(earlier.tracks)),
                waiting=count,
            )
        has = self._has_results()
        self.card.setVisible(has and not self._active())
        if not has:
            return
        ready, left = report.count(ResearchState.READY), self._left_text()
        note = []
        if finished is not None:
            took = (
                words.RESEARCH_SECONDS(n=max(1, round(finished.seconds)))
                if finished.seconds < 60
                else time_text(finished.seconds)
            )
            # A retry keeps earlier proposals in the list. Their number says nothing about
            # whether the tracks just retried got an answer.
            researched = not self._left_open() and finished.tracks == len(report.tracks)
            went = words.RESEARCH_DONE if researched else words.RESEARCH_THROUGH
            done = went(n=finished.tracks)
            note = [f"{done} {words.RESEARCH_TOOK(time=took)}", ago(finished.at)]
        note.append(words.HANDOFF_NO_FILE())
        text = " · ".join(note)
        self.card.show_result(
            words.HANDOFF_WAIT(n=ready)
            if ready
            else words.MATCHES_NO_NEW()  # the reasons follow
            if left
            else words.RESEARCH_NOTHING(),
            text[:1].upper() + text[1:],
            waiting=ready,
            rows=change_rows(
                (change.field, change.tracks, change.current, change.proposed)
                for change in report.changes
            ),
            left=left,
            hint=words.RESEARCH_APPROVE(),
        )
        self.card.set_primary(self._job() is None)

    def _has_results(self) -> bool:
        """Something to say about the listed tracks. When not one got an answer, the red card
        that ``tell`` shows says it."""

        report = self._report
        return bool(
            report.count(*_RESEARCHED, ResearchState.PARTLY)
            or (report.count(ResearchState.FAILED) and not self._stopped)
        )

    def _left_text(self) -> str:
        """Which tracks have no answer, one sentence a reason; empty when every one has."""

        report, (missing, personal, rest) = self._report, self.left_out
        sentences = []
        if unanswered := report.count(*_UNANSWERED):
            sentences.append(words.RESEARCH_NO_ANSWER(n=unanswered))
        if without := report.count(ResearchState.FINGERPRINT):
            sentences.append(words.RESEARCH_WITHOUT(n=without))
        gone = report.count(ResearchState.GONE) + missing
        if left_out := _left_out_text(report.count(ResearchState.TAGS_ONLY), gone, personal):
            sentences.append(left_out)
        if rest:
            sentences.append(words.MATCHES_LEFT_REST(n=rest))
        return " ".join(sentences)

    def _left_open(self) -> LeftOpen:
        """The same tracks as one number: with any, the step Check is not a finished one."""

        without = self._report.count(*_UNANSWERED, *LEFT_OUT)
        return LeftOpen(unread=without + sum(self.left_out))

    def _show_steps(self) -> None:
        checking = self._job() is not None
        results = self._has_results() and not checking and not self._stopped
        ended_early = not checking and self._stopped
        left = self._left_open() if results else LeftOpen()
        step = PAGE_CHECK if checking or ended_early else PAGE_REVIEW if results else PAGE_SCOPE
        self.steps.set_current(
            step, stopped=ended_early, partial=frozenset({PAGE_CHECK}) if left else frozenset()
        )
        facts = {}
        tracks = len(self._report.tracks) or (0 if self._scope is None else self._scope.total)
        if (job := self._job()) is not None and job.unit == "tracks":
            tracks = job.progress.total or tracks
        elif self._finished is not None and not self._left_open():
            tracks = self._finished.tracks
        if tracks:
            facts[PAGE_SCOPE] = words.RESEARCH_FACT_TRACKS(n=tracks)
        if checking:
            facts[PAGE_CHECK] = (
                words.RESEARCH_FACT_RUNNING() if self._active() else words.TOOL_PAGE_FACT_PAUSED()
            )
        elif ended_early:
            facts[PAGE_CHECK] = words.TOOL_PAGE_FACT_UNFINISHED()
        elif left:
            facts[PAGE_CHECK] = left.words()
        if results:
            facts[PAGE_REVIEW] = words.RESEARCH_FACT_PROPOSALS(
                n=self._report.count(ResearchState.READY)
            )
        self.steps.set_facts(facts)

    def shutdown(self) -> None:
        self._timer.stop()


__all__ = [
    "CHOSEN",
    "FOLDER",
    "NEED",
    "NEW",
    "SELECTED",
    "ResearchPage",
    "ResearchResultsModel",
    "happened_text",
]
