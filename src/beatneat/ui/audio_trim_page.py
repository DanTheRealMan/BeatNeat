"""Tools > Trim song starts and ends: what was found, heard and seen before anything is cut (0.9.1).

From top to bottom: where to look and the job that looks, the songs found with their filters, and
the selected song with the sound of its two ends (``ui/audio_trim_detail.py``). Looking reads
files and changes none. **Trim selected** asks the trim tool for a preview, shows it, asks, and
starts the trim as an operation run. A song with another copy in the Library is left out of it
until a person ticks **Trim this file anyway**. The page cuts nothing itself and knows only
:class:`~beatneat.ui.audio_trim_work.SongTrimmer`.

Reading the list, reading the sound and everything else have a worker each: choosing the next
song never waits for the sound of the last one. The list follows while a look runs, and a new
reading of it changes neither the songs selected nor the place it is scrolled to.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from pathlib import Path
from threading import Event
from typing import Any, Final

from PySide6.QtCore import (
    QElapsedTimer,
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
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from beatneat.audio.quality_analysis import resolve_ffmpeg
from beatneat.automation.format_conversion_operations import MAX_EXPLICIT_SCOPE_TRACKS
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.messages import Message, display_locale, display_number, viewing_draft
from beatneat.ui import review_messages as words
from beatneat.ui.audio_progress import run_line
from beatneat.ui.audio_trim_detail import (
    CONFIDENCE_NAMES,
    CONFIDENCE_STATES,
    TrimDetail,
    confidence_name,
    length_words,
    removed_words,
    seconds_text,
    song_name,
)
from beatneat.ui.audio_trim_work import (
    DISMISS,
    EXECUTE,
    FIND,
    FINDINGS,
    MAXIMUM_TRIMMED,
    CutBook,
    Document,
    Finding,
    ServiceTrimmer,
    SongTrimmer,
    read_levels,
    resume_run,
    submit_run,
    trimmed_parts,
    trims_now,
    unfinished_trims,
)
from beatneat.ui.design_system import STATE_KEY_ROLE, StateBadgeDelegate
from beatneat.ui.job_choices import confirm_run_cancel, run_start_choice
from beatneat.ui.job_controls import OperationRunJob
from beatneat.ui.page_controls import PageControls
from beatneat.ui.repair_undo_words import undo_result
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.table_fit import TableFit, fit_table
from beatneat.ui.table_paint import TextTableModel
from beatneat.ui.table_widgets import remember_table_layout
from beatneat.ui.tool_run import bind_tool_keys
from beatneat.ui.tool_server_service import ToolServerService, ToolService
from beatneat.ui.trim_waveform import Side
from beatneat.ui.window_jobs import JobControls
from beatneat.ui.write_access_question import SameClick, WriteBlocked
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec, confirm_write

_PAGE: Final = 100
_ACTIVE: Final = frozenset({"queued", "running", "pausing", "cancelling"})
_RESUMABLE: Final = frozenset({"paused", "interrupted"})
# The page's own looks at a run and the journal: what a person asks for goes before them.
_QUIET: Final = frozenset({"poll", "last", "open", "reopen"})
_SIDES: Final[tuple[Side, ...]] = ("start", "end")
_LOOKING: Final = words.AUDIO_TRIM_LOOKING
_TRIMMING: Final = words.AUDIO_TRIM_TRIMMING
_HEADINGS: Final = (
    words.AUDIO_TRIM_SONG,
    words.AUDIO_EDGE_START,
    words.AUDIO_EDGE_END,
    words.AUDIO_TRIM_LENGTH,
    words.AUDIO_TRIM_SURE,
    words.AUDIO_TRIM_COPY,
)
_WIDTHS: Final = (300, 208, 208, 126, 138, 118)
_SURE_COLUMN: Final = 4
# In a narrow window the last column gives its room to the song's name; the chosen song's other
# copy is named below the list as well.
_SONGS_FIT: Final = TableFit(elastic={0: 14}, give_way=(5,), comfort=32)
_REASON_CHOICES: Final = (
    (words.AUDIO_TRIM_ANY_REASON, ""),
    (words.AUDIO_TRIM_SILENCE, "silence"),
    (words.AUDIO_TRIM_PREVIOUS, "previous_song"),
    (words.AUDIO_TRIM_NEXT, "next_song"),
    (words.AUDIO_TRIM_COMPARE, "compare"),
)
_SHOWN: Final = (
    (words.AUDIO_TRIM_DECIDE, "new"),
    (words.AUDIO_TRIM_DISMISSED, "dismissed"),
    (words.AUDIO_TRIM_TRIMMED, "trimmed"),
)
# A song whose trim is still open: the row below says why, in Activity's words.
_UNFINISHED: Final = frozenset({"ORIGINAL_RECOVERED", "STAGED", "STARTED"})
# A refusal that is about the settings, and not about a song.
_SETTINGS: Final = frozenset({"no_backup_directory", "ffmpeg_unavailable"})
# How many songs with an open trim are named at once.
_NAMED: Final = 3
_STOPPED: Final = words.AUDIO_TRIM_STOPPED
_RUN_TEXT: Final = {
    "queued": words.AUDIO_LEVEL_QUEUED,
    "pausing": words.AUDIO_TRIM_PAUSING,
    "cancelling": words.AUDIO_LEVEL_CANCELLING,
    "paused": words.AUDIO_LEVEL_PAUSED,
    "interrupted": words.AUDIO_TRIM_INTERRUPTED,
}
# While a look runs the list is read again so often.
_LIST_EVERY_MS: Final = 5_000
_NOT_LOOKED: Final = words.AUDIO_TRIM_NOT_READ

_NOTHING_YET: Final = words.AUDIO_TRIM_STARTING

type _LevelReader = Callable[[Path, str | None, Callable[[], bool]], Sequence[float]]


def _label(name: str, *, caption: bool = False) -> QLabel:
    label = QLabel()
    label.setAccessibleName(name)
    label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.PlainText)
    if caption:
        label.setProperty("typeStyle", "caption")
    return label


_NOTICES = {
    item.text: item
    for item in (
        words.AUDIO_TRIM_WRITER,
        words.AUDIO_TRIM_FFMPEG,
        words.AUDIO_TRIM_MISSING,
        words.AUDIO_TRIM_CANNOT_READ,
    )
}


def _display(value: str) -> str:
    """Only localize exact built-in notices. Keep any service details intact."""
    label = _NOTICES.get(value)
    return label() if label else value


class _Songs(TextTableModel):
    """The findings of one page."""

    def __init__(self, cuts: CutBook, parent: QWidget) -> None:
        super().__init__(parent)
        self._cuts = cuts
        self.items: list[Document] = []

    def replace(self, items: Sequence[Document]) -> None:
        self.beginResetModel()
        self.items = list(items)
        self.endResetModel()

    def refresh(self, row: int) -> None:
        self.dataChanged.emit(self.index(row, 0), self.index(row, len(_HEADINGS) - 1))

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> int:
        return 0 if parent is not None and parent.isValid() else len(self.items)

    def columnCount(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> int:
        return 0 if parent is not None and parent.isValid() else len(_HEADINGS)

    def text_for_paint(self, row: int, column: int) -> str:
        item = self.items[row]
        match column:
            case 0:
                return song_name(item)
            case 1 | 2:
                side: Side = "start" if column == 1 else "end"
                return removed_words(item, side, self._cuts.removed_seconds(item, side))
            case 3:
                return length_words(item, self._cuts.kept_seconds(item))
            case 4:
                return confidence_name(item)
        if item["offer"] == "trim":
            return ""
        return (
            words.AUDIO_TRIM_COMPARE_FIRST()
            if self._cuts.waits(item)
            else words.AUDIO_TRIM_ANYWAY()
        )

    def data(
        self, index: QModelIndex | QPersistentModelIndex, role: int = Qt.ItemDataRole.DisplayRole
    ) -> str | None:
        if not index.isValid():
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return self.text_for_paint(index.row(), index.column())
        item = self.items[index.row()]
        if role == Qt.ItemDataRole.ToolTipRole:
            return "\n".join((str(item["path"]), *item["reasons"]))
        if role == STATE_KEY_ROLE and index.column() == _SURE_COLUMN:
            return CONFIDENCE_STATES.get(item["confidence"], "unresolved")
        return None

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> str | None:
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return _HEADINGS[section]()
        return None


class AudioTrimPage(QWidget):
    """Look for songs to trim, listen, and trim the chosen ones after a preview."""

    back_requested = Signal()
    wrote = Signal()
    play_requested = Signal(object, float, float)
    stop_requested = Signal()
    library_requested = Signal(object, str)
    duplicates_requested = Signal()
    activity_requested = Signal()

    def __init__(
        self,
        service_factory: Callable[[], ToolService],
        *,
        confirm: Callable[[QWidget, WriteConfirmationSpec], bool] = confirm_write,
        session_factory: SessionFactory | None = None,
        trimmer: Callable[[ToolService], SongTrimmer] = ServiceTrimmer,
        levels: _LevelReader = read_levels,
        write_blocked: WriteBlocked | None = None,
    ) -> None:
        super().__init__()
        self.setObjectName("audioTrimPage")
        self.setAccessibleName(words.AUDIO_TRIM_TITLE())
        self._factory = service_factory
        # 0.9.8 (owner ruling): the page opens in a read-only window (its list and last runs are
        # read); a click that writes asks whether to switch this window to writing first.
        self._write_blocked = write_blocked
        self._confirm = confirm
        self._trimmer = trimmer
        self._levels = levels
        self._service: ToolService | None = None
        self._selected: tuple[Path, ...] = ()
        self._selection_count = 0
        self._ffmpeg: str | None = None
        self._cuts = CutBook()
        self._current: Document | None = None
        self._result: Document = {}
        self._offset = 0
        self._page_size = _PAGE
        self._run: Document = {}
        self._trimming = False
        self._left_out = 0
        # What the person agreed to, and the stopped trims that were spoken of.
        self._agreed: list[Document] = []
        self._told: set[str] = set()
        self._trimmed_songs: list[Document] = []
        self._undo_runs: list[str] = []
        # 0.9.8: the songs the Undo puts back (its confirmation lists them).
        self._undo_paths: list[str] = []
        # How many songs of these were undone when it was last said, and whether the page was just
        # opened, so that showing it reads nothing twice.
        self._back = 0
        self._opening = False
        self._reading_sound = Event()
        self._closed = False

        self._work = TaskRunner(self)
        self._work.succeeded.connect(self._finished)
        self._work.failed.connect(self._failed)
        self._work.busy_changed.connect(self._update)
        self._reader = TaskRunner(self)
        self._reader.succeeded.connect(self._show_page)
        self._reader.failed.connect(self._list_failed)
        self._sound = TaskRunner(self)
        self._sound.succeeded.connect(self._show_sound)
        self._sound.failed.connect(self._sound_failed)
        self._list_read = QElapsedTimer()
        self._timer = QTimer(self, interval=500)
        self._timer.timeout.connect(self._poll)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 16)
        layout.setSpacing(10)
        title = QLabel(words.AUDIO_TRIM_TITLE())
        title.setObjectName("toolRunTitle")
        title.setProperty("typeStyle", "heading")
        layout.addWidget(title)
        layout.addLayout(self._build_scope())
        self._build_run_controls(layout)
        layout.addLayout(self._build_filters())
        self._build_list(session_factory, layout)
        self._build_footer(layout)
        self._update()

    # -- building ----------------------------------------------------------------------------

    def _button(
        self, text: str, name: str, action: Callable[[], None], tip: str = "", *, kind: str = ""
    ) -> QPushButton:
        button = QPushButton(text)
        button.setObjectName(name)
        button.setAccessibleName(text)
        button.setMinimumHeight(24)
        if tip:
            button.setToolTip(tip)
        if kind:
            button.setProperty("kind", kind)
        button.clicked.connect(action)
        return button

    def _combo(
        self, name: str, object_name: str, choices: Sequence[tuple[str | Message, str]]
    ) -> tuple[QLabel, QComboBox]:
        box = QComboBox()
        box.setObjectName(object_name)
        box.setAccessibleName(name)
        box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        for text, value in choices:
            box.addItem(text() if isinstance(text, Message) else text, value)
        label = QLabel(name)
        label.setBuddy(box)
        return label, box

    def _build_scope(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(8)
        label, self.scope = self._combo(
            words.AUDIO_TRIM_WHERE(),
            "audioTrimScope",
            (
                (words.AUDIO_LEVEL_LIBRARY(), "library"),
                (words.AUDIO_LEVEL_SELECTED_TRACKS(), "paths"),
            ),
        )
        self.find_button = self._button(
            words.AUDIO_TRIM_FIND(),
            "audioTrimFind",
            self._find,
            words.AUDIO_TRIM_FIND_HELP(),
            kind="primary",
        )
        self.read_again = QCheckBox(words.AUDIO_TRIM_AGAIN())
        self.read_again.setObjectName("audioTrimReadAgain")
        self.read_again.setMinimumHeight(24)
        self.read_again.setToolTip(words.AUDIO_TRIM_AGAIN_HELP())
        self.scope.currentIndexChanged.connect(self._update)
        row.addWidget(label)
        row.addWidget(self.scope)
        row.addWidget(self.read_again)
        row.addWidget(self.find_button)
        row.addSpacing(8)
        self.status = _label(words.AUDIO_TRIM_STATUS())
        self.status.setObjectName("audioTrimStatus")
        row.addWidget(self.status, 1)
        return row

    def _build_run_controls(self, parent: QVBoxLayout) -> None:
        self.run_controls = QWidget()
        row = QHBoxLayout(self.run_controls)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.progress = QProgressBar()
        self.progress.setAccessibleName(words.AUDIO_TRIM_PROGRESS())
        row.addWidget(self.progress, 1)
        self.pause_button = self._button(words.AUDIO_GAIN_PAUSE(), "audioTrimPause", self._pause)
        self.continue_button = self._button(
            words.AUDIO_GAIN_RESUME(), "audioTrimContinue", self._continue
        )
        self.cancel_button = self._button(
            words.AUDIO_GAIN_CANCEL(), "audioTrimCancel", self._cancel
        )
        self.cancel_button.setAccessibleName(words.AUDIO_TRIM_CANCEL())
        for button in (self.pause_button, self.continue_button, self.cancel_button):
            row.addWidget(button)
        parent.addWidget(self.run_controls)
        self.stopped = QWidget()
        row = QHBoxLayout(self.stopped)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.stopped_text = _label(words.AUDIO_TRIM_LAST())
        self.stopped_text.setObjectName("audioTrimStopped")
        self.activity_button = self._button(
            words.AUDIO_TRIM_ACTIVITY(),
            "audioTrimActivity",
            self.activity_requested.emit,
            words.AUDIO_TRIM_ACTIVITY_HELP(),
        )
        row.addWidget(self.stopped_text, 1)
        row.addWidget(self.activity_button)
        self.stopped.hide()
        parent.addWidget(self.stopped)
        self.job = OperationRunJob(
            "audio_trim",
            words.AUDIO_TRIM_TITLE(),
            pause=self.pause_button,
            continue_=self.continue_button,
            cancel=self.cancel_button,
            send_cancel=self._send_cancel,
            unit="files",
        )

    def _build_filters(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(8)
        shown, self.shown = self._combo(words.AUDIO_TRIM_SHOW(), "audioTrimShown", _SHOWN)
        reason, self.reason = self._combo(
            words.AUDIO_TRIM_REASON(), "audioTrimReason", _REASON_CHOICES
        )
        sure, self.sure = self._combo(
            words.AUDIO_TRIM_SURE(),
            "audioTrimSure",
            (
                (words.AUDIO_TRIM_ANY(), ""),
                *((label, key) for key, label in CONFIDENCE_NAMES.items()),
            ),
        )
        for label, box in ((shown, self.shown), (reason, self.reason), (sure, self.sure)):
            box.currentIndexChanged.connect(lambda _index: self.refresh())
            row.addWidget(label)
            row.addWidget(box)
            row.addSpacing(8)
        row.addStretch(1)
        self.list_text = _label(words.AUDIO_TRIM_SHOWN(), caption=True)
        self.list_text.setObjectName("audioTrimListText")
        self.list_text.setWordWrap(False)
        row.addWidget(self.list_text)
        return row

    def _build_list(self, session_factory: SessionFactory | None, parent: QVBoxLayout) -> None:
        self.songs = QTableView()
        self.songs.setObjectName("audioTrimSongs")
        self.songs.setAccessibleName(words.AUDIO_TRIM_LIST())
        self.songs.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.songs.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.songs.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        # Tab goes on to the sound and the buttons below; the arrow keys move in the list.
        self.songs.setTabKeyNavigation(False)
        self._rows = _Songs(self._cuts, self.songs)
        self.songs.setModel(self._rows)
        self.songs.setItemDelegateForColumn(_SURE_COLUMN, StateBadgeDelegate(self.songs))
        self.songs.verticalHeader().hide()
        for column, width in enumerate(_WIDTHS):
            self.songs.setColumnWidth(column, width)
        fit_table(self.songs, _SONGS_FIT, default_widths=_WIDTHS)
        remember_table_layout(
            self.songs,
            session_factory,
            "audio-trim-songs",
            column_ids=tuple(header.text for header in _HEADINGS),
        )
        selection = self.songs.selectionModel()
        selection.currentRowChanged.connect(self._song_chosen)
        selection.selectionChanged.connect(self._update)
        self.empty = _label(words.AUDIO_TRIM_NONE())
        self.empty.setObjectName("audioTrimEmpty")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.list_pages = QStackedWidget()
        self.list_pages.addWidget(self.songs)
        self.list_pages.addWidget(self.empty)
        self.empty.setText(words.AUDIO_TRIM_READING())
        self.list_pages.setCurrentWidget(self.empty)
        upper = QWidget()
        layout = QVBoxLayout(upper)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.list_pages, 1)
        self.pager = PageControls()
        self.pager.page_requested.connect(lambda page: self.refresh(page * self._page_size))
        self.pager.page_size_changed.connect(self._change_page_size)
        layout.addWidget(self.pager)
        self.detail = TrimDetail()
        self.detail.cut_changed.connect(self._cut_moved)
        self.detail.cut_reset.connect(self._cut_reset)
        self.detail.anyway_chosen.connect(self._trim_anyway)
        self.detail.play_requested.connect(self._play)
        self.detail.stop_requested.connect(self.stop_requested)
        self.detail.copies_requested.connect(self._show_copies)
        self.detail.duplicates_requested.connect(self.duplicates_requested)
        self.splitter = QSplitter(Qt.Orientation.Vertical)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(upper)
        self.splitter.addWidget(self.detail)
        self.splitter.setStretchFactor(0, 2)
        self.splitter.setStretchFactor(1, 3)
        self.splitter.setSizes([225, 375])
        parent.addWidget(self.splitter, 1)

    def _build_footer(self, parent: QVBoxLayout) -> None:
        row = QHBoxLayout()
        row.setSpacing(8)
        self.back_button = self._button(
            words.AUDIO_LEVEL_BACK(), "audioTrimBack", self.back_requested.emit
        )
        self.back_button.setProperty("kind", "quiet")
        self.dismiss_button = self._button(
            words.AUDIO_TRIM_DISMISS(),
            "audioTrimDismiss",
            self._dismiss,
            words.AUDIO_TRIM_DISMISS_HELP(),
        )
        self.again_button = self._button(
            words.AUDIO_TRIM_LOOK_AGAIN(),
            "audioTrimLookAgain",
            self._look_again,
            words.AUDIO_TRIM_LOOK_HELP(),
        )
        self.undo_button = self._button(
            words.AUDIO_TRIM_UNDO(),
            "audioTrimUndo",
            self._undo,
            words.AUDIO_TRIM_UNDO_HELP(),
        )
        self.trim_button = self._button(
            words.AUDIO_TRIM_TRIM(),
            "audioTrimTrim",
            self._preview,
            words.AUDIO_TRIM_TRIM_HELP(),
        )
        for button in (self.undo_button, self.trim_button):
            button.setProperty("writeAction", True)
        row.addWidget(self.back_button)
        row.addStretch(1)
        row.addWidget(self.undo_button)
        row.addWidget(self.again_button)
        row.addWidget(self.dismiss_button)
        row.addWidget(self.trim_button)
        parent.addLayout(row)
        # 0.9.8: Esc goes back, as on the other Tools pages.
        bind_tool_keys(self, self.back_button)

    # -- opening -----------------------------------------------------------------------------

    def open_selection(
        self,
        selected: Sequence[Path],
        settings: UserSettings,
        *,
        selection_count: int | None = None,
    ) -> None:
        """Show the page. It offers the Library's selection first when that is more than the one
        track Library always marks; what a running job reads stays."""

        if self._closed:
            return
        self._ffmpeg = resolve_ffmpeg(settings.ffmpeg_executable)
        self._selected = tuple(selected)
        count = len(self._selected) if selection_count is None else selection_count
        self._selection_count = count
        index = self.scope.findData("paths")
        self.scope.setItemText(
            index,
            words.AUDIO_TRIM_SELECTED(n=count) if count else words.AUDIO_LEVEL_SELECTED_TRACKS(),
        )
        if not self._working():
            self.scope.setCurrentIndex(index if count > 1 else 0)
            self._service = None
        self._opening = not self.isVisible()
        self.refresh()
        if not self._run:
            self._ask_last()
        self._update()

    def showEvent(self, event: QShowEvent) -> None:
        """Songs can be undone in Activity while the page is away."""

        super().showEvent(event)
        if event.spontaneous() or self._closed:
            return
        opening, self._opening = self._opening, False
        asked = self._work.busy and self._work.phase not in _QUIET
        if self._service is not None and not (opening or asked or self._working()):
            self.refresh(self._offset)
            self._ask_last()

    def _ask_last(self) -> None:
        last, runs = self._last_runs, tuple(self._undo_runs)
        self._task("last", lambda service: {**last(service), "now": trims_now(service, runs)})

    def _follow_undo_paths(self, now: Mapping[str, Any]) -> None:
        """0.9.8: the Undo's list follows the songs still trimmed (an Undo here that left some,
        or one in Activity, put others back)."""

        if self._undo_runs and now["runs"] == tuple(self._undo_runs) and now.get("paths"):
            self._undo_paths = list(now["paths"])

    def _tell_undone(self, now: Mapping[str, Any]) -> None:
        """Count the songs of this page's trim again when some were undone elsewhere."""

        self._follow_undo_paths(now)
        back, trimmed = int(now["back"]), int(now["repaired"])
        if not self._undo_runs or now["runs"] != tuple(self._undo_runs) or back == self._back:
            return
        self._back = back
        parts = [undo_result({"results": [{"state": "UNDONE"}] * back}).words]
        if trimmed:
            parts.append(words.AUDIO_TRIM_STILL(n=trimmed))
        elif not now["open"]:
            self._undo_runs = []
        self.status.setText(" ".join(part for part in parts if part))

    @staticmethod
    def _last_runs(service: ToolService) -> Document:
        """A look that was left paused, or still runs, goes on here. A trim that was stopped
        before it was finished, as by a power cut, is told, and so is each trim still open."""

        def last(operation: str) -> Document:
            runs = service.list_operation_runs(operation=operation, limit=1).get("runs") or []
            return dict(runs[0]) if runs else {}

        look, trim = last(FIND), last(EXECUTE)
        state = trim.get("status")
        return {
            "look": look if look.get("status") in _ACTIVE | _RESUMABLE else {},
            # While a trim runs, its song is between two steps on purpose.
            "told": {}
            if state in _ACTIVE
            else unfinished_trims(service, trim if state in _RESUMABLE else {}),
        }

    def _tell_stopped(self, told: Mapping[str, Any], *, lead: str | None = None) -> None:
        """Say what a trim that did not finish has done, once, with the way to its Undo. A song
        whose trim is open is named for as long as it is."""

        if lead is None:
            lead = _STOPPED()
        run_id, still_open = str(told.get("run_id") or ""), told.get("open") or []
        trimmed, half, back = (int(told.get(name) or 0) for name in ("trimmed", "half", "back"))
        # Nothing to say when all its songs have their originals back.
        new = run_id not in {"", *self._told} and bool(trimmed or half or not back)
        self._told.add(run_id)
        self.stopped.setVisible(new or bool(still_open))
        self.activity_button.setVisible(bool(still_open) or (new and trimmed > 0))
        more = len(still_open) - _NAMED
        lines = (
            f"{lead} {_so_far(trimmed, half, back)}".strip() if new else "",
            *still_open[:_NAMED],
            words.AUDIO_TRIM_MORE(n=more) if more > 0 else "",
        )
        self.stopped_text.setText("\n".join(line for line in lines if line))

    def _working(self) -> bool:
        return self._run.get("status") in _ACTIVE | _RESUMABLE

    # -- the list ----------------------------------------------------------------------------

    def refresh(self, offset: int = 0) -> None:
        """Read the list again; the newest request wins."""

        if self._closed:
            return
        arguments: Document = {
            "limit": self._page_size,
            "offset": max(0, offset),
            "state": self.shown.currentData(),
            "reasons": [self.reason.currentData()] if self.reason.currentData() else [],
            "confidences": [self.sure.currentData()] if self.sure.currentData() else [],
        }
        factory = self._factory

        def start() -> None:
            self._reader.start("list", lambda _progress: factory().invoke(FINDINGS, arguments))

        self._reader.replace_when_idle(start)

    def _change_page_size(self, size: int) -> None:
        self._page_size = size
        self.refresh()

    @Slot(str, object)
    def _show_page(self, _phase: str, result: Document) -> None:
        if self._closed:
            return
        total, offset = int(result["total"]), int(result["offset"])
        if offset and offset >= total:
            self.refresh(max(0, (total - 1) // self._page_size) * self._page_size)
            return
        moved = offset != self._offset
        self._result, self._offset = result, offset
        self._list_read.start()
        self.pager.set_state(offset // self._page_size, self._page_size, total)
        self.pager.setVisible(total > self._page_size)
        self._show_counts(result["counts"])
        self.list_text.setText(words.AUDIO_TRIM_SONGS(n=total) if total else "")
        self._show_unreadable(int(result["unreadable_files"]))
        self.empty.setText(self._empty_text(result))
        self.list_pages.setCurrentWidget(self.songs if total else self.empty)
        if result["items"] != self._rows.items or (result["items"] and self._current is None):
            self._show_songs(result["items"], from_top=moved)
        self._update()

    def _show_songs(self, items: Sequence[Document], *, from_top: bool) -> None:
        """Show these songs. The ones that were selected stay so, and the list stays where it
        was; when none of them is left the one in their place is selected."""

        kept = {item["id"] for item in self._chosen()}
        current = None if self._current is None else self._current["id"]
        near = 0 if from_top else max(0, self.songs.currentIndex().row())
        scrolled = 0 if from_top else self.songs.verticalScrollBar().value()
        self._rows.replace(items)
        if not items:
            self._choose(None)
            return
        rows = [row for row, item in enumerate(items) if item["id"] in kept]
        at = next((row for row in rows if items[row]["id"] == current), None)
        if at is None:
            at = rows[0] if rows else min(near, len(items) - 1)
        chosen = QItemSelection()
        for row in rows or [at]:
            chosen.select(self._rows.index(row, 0), self._rows.index(row, len(_HEADINGS) - 1))
        selection = self.songs.selectionModel()
        selection.setCurrentIndex(
            self._rows.index(at, 0), QItemSelectionModel.SelectionFlag.NoUpdate
        )
        selection.select(chosen, QItemSelectionModel.SelectionFlag.ClearAndSelect)
        self.songs.verticalScrollBar().setValue(scrolled)

    def _show_unreadable(self, count: int) -> None:
        """Offer the files that could not be read while there are any."""

        index = self.scope.findData("unreadable")
        if not count:
            if index >= 0 and self.scope.currentIndex() != index:
                self.scope.removeItem(index)
            elif index >= 0:
                self.scope.setItemText(index, words.AUDIO_TRIM_UNREADABLE())
            return
        label = words.AUDIO_TRIM_UNREADABLE_COUNT(n=count)
        if index < 0:
            self.scope.addItem(label, "unreadable")
        else:
            self.scope.setItemText(index, label)

    @Slot(str, str)
    def _list_failed(self, _phase: str, message: str) -> None:
        self._list_read.start()
        self._rows.replace([])
        self._choose(None)
        self.list_text.setText("")
        self.empty.setText(message)
        self.list_pages.setCurrentWidget(self.empty)
        self.pager.hide()
        self._update()

    def _show_counts(self, counts: Mapping[str, Mapping[str, int]]) -> None:
        for box, found in ((self.reason, counts["reasons"]), (self.sure, counts["confidences"])):
            choices = (
                {key: label for label, key in _REASON_CHOICES}
                if box is self.reason
                else CONFIDENCE_NAMES
            )
            for index in range(1, box.count()):
                key = box.itemData(index)
                label = choices[key]()
                number = found.get(key, 0)
                box.setItemText(
                    index, words.AUDIO_TRIM_FILTER_COUNT(label=label, n=number) if number else label
                )

    def _empty_text(self, result: Document) -> str:
        looking = not self._trimming and self._run.get("status") in _ACTIVE | _RESUMABLE
        if not result["measured_files"]:
            return _NOTHING_YET() if looking else _NOT_LOOKED()
        state = self.shown.currentData()
        if sum(result["counts"]["confidences"].values()):
            return words.AUDIO_TRIM_FILTERED()
        if state == "dismissed":
            return words.AUDIO_TRIM_NOT_DISMISSED()
        if state == "trimmed":
            return words.AUDIO_TRIM_NOT_TRIMMED()
        return (
            words.AUDIO_TRIM_PENDING() if looking else words.AUDIO_TRIM_NO_CUT()
        ) + words.AUDIO_TRIM_FILES_READ(n=int(result["measured_files"]))

    # -- the chosen song ---------------------------------------------------------------------

    @Slot(QModelIndex, QModelIndex)
    def _song_chosen(self, current: QModelIndex, _previous: QModelIndex) -> None:
        row = current.row()
        self._choose(self._rows.items[row] if 0 <= row < len(self._rows.items) else None)

    def _places(self, item: Finding) -> dict[Side, float | None]:
        return {side: self._cuts.place(item, side) for side in _SIDES}

    def _moved(self, item: Finding) -> dict[Side, bool]:
        return {side: self._cuts.moved(item, side) for side in _SIDES}

    def _choose(self, item: Document | None) -> None:
        if item is not None and item == self._current:
            # The same song from a new reading of the list: what it shows stays.
            self._current = item
            return
        self._reading_sound.set()
        self._current = item
        if item is None:
            self._sound.discard()
            self.detail.clear(words.AUDIO_EDGE_CHOOSE() if self._rows.items else "")
            return
        self.detail.show_finding(
            item, self._places(item), self._moved(item), chosen=self._cuts.chosen(item)
        )
        self._reading_sound = cancelled = Event()
        read, ffmpeg, path = self._levels, self._ffmpeg, Path(item["path"])

        def work(_progress: Progress) -> tuple[int, Sequence[float]]:
            return int(item["id"]), read(path, ffmpeg, cancelled.is_set)

        def start() -> None:
            self._sound.start("sound", work)

        self._sound.replace_when_idle(start)

    @Slot(str, object)
    def _show_sound(self, _phase: str, outcome: tuple[int, Sequence[float]]) -> None:
        item = self._current
        if item is None or item["id"] != outcome[0] or self._closed:
            return
        self.detail.show_sound(
            item,
            outcome[1],
            self._places(item),
            {side: self._cuts.proposed(item, side) for side in _SIDES},
            self._moved(item),
        )

    @Slot(str, str)
    def _sound_failed(self, _phase: str, message: str) -> None:
        self.detail.show_sound_problem(_display(message))

    @Slot(str, float)
    def _cut_moved(self, side: Side, seconds: float) -> None:
        item = self._current
        if item is None:
            return
        place = self._cuts.move(item, side, seconds)
        if abs(place - seconds) > 0.001:
            self.detail.move_cut(side, place, adjusted=True)
        self._cut_changed(item)

    @Slot(str)
    def _cut_reset(self, side: Side) -> None:
        item = self._current
        if item is None:
            return
        self._cuts.reset(item, side)
        place = self._cuts.place(item, side)
        if place is not None:
            self.detail.move_cut(side, place, adjusted=False)
        self._cut_changed(item)

    @Slot(bool)
    def _trim_anyway(self, wanted: bool) -> None:
        item = self._current
        if item is not None:
            self._cuts.choose(item, wanted)
            self._cut_changed(item)

    def _cut_changed(self, item: Document) -> None:
        for row, shown in enumerate(self._rows.items):
            if shown is item:
                self._rows.refresh(row)
        self._update()

    @Slot(float, float)
    def _play(self, start: float, seconds: float) -> None:
        if self._current is not None:
            self.play_requested.emit(Path(self._current["path"]), start, seconds)

    def _show_copies(self) -> None:
        item = self._current
        if item is not None and item["other_copy"]:
            self.library_requested.emit(
                (Path(item["path"]), Path(item["other_copy"])), song_name(item)
            )

    def set_playback(self, message: str, active: bool) -> None:
        self.detail.set_playback(message, active=active)

    # -- looking -----------------------------------------------------------------------------

    def _refused(
        self, retry: Callable[[], None], targets: Callable[[], object], button: QPushButton
    ) -> bool:
        """0.9.8 (owner ruling): a click that writes, refused while this window may not write
        (it says why and, read-only, asks whether to switch; the click then starts again on
        what it was made on)."""

        blocked = self._write_blocked
        return blocked is not None and blocked(
            "trim songs", SameClick(retry, targets, button.text().replace("&", ""))
        )

    def _chosen_paths(self) -> tuple[str, ...]:
        return tuple(str(item["path"]) for item in self._chosen())

    def _look_again(self) -> None:
        songs = self._chosen()
        if songs and not self._refused(self._look_again, self._chosen_paths, self.again_button):
            self._look({"paths": [str(item["path"]) for item in songs], "again": True})

    def _find(self) -> None:
        if self._refused(
            self._find, lambda: (self.scope.currentData(), self._selected), self.find_button
        ):
            return
        if self.scope.currentData() == "unreadable":
            self._look({"only_unreadable": True})
            return
        selected = self.scope.currentData() == "paths"
        if selected and not self._selection_count:
            self.status.setText(words.AUDIO_TRIM_CHOOSE())
            return
        if selected and self._selection_count > MAX_EXPLICIT_SCOPE_TRACKS:
            self.status.setText(words.AUDIO_TRIM_SCOPE_LIMIT(n=MAX_EXPLICIT_SCOPE_TRACKS))
            return
        arguments: Document = {"paths": [str(path) for path in self._selected]} if selected else {}
        if selected and self.read_again.isChecked():
            arguments["again"] = True
        self._look(arguments)

    def _look(self, arguments: Document) -> None:
        paused = ""
        if self._run.get("status") in _RESUMABLE and not self._trimming:
            choice = run_start_choice(self, _LOOKING(), self._run, unit="files")
            if choice == "continue":
                self._continue()
            if choice != "start_over":
                return
            paused = str(self._run.get("run_id") or "")
        self.status.setText(words.AUDIO_TRIM_STARTING_RUN())

        def submit(service: ToolService) -> Document:
            if paused:
                service.cancel_operation_run(paused)
            return submit_run(service, FIND, arguments)

        self._task("look", submit)

    # -- trimming ----------------------------------------------------------------------------

    def _chosen(self) -> list[Document]:
        rows = sorted({index.row() for index in self.songs.selectionModel().selectedRows()})
        return [self._rows.items[row] for row in rows if row < len(self._rows.items)]

    def _preview(self) -> None:
        songs = self._chosen()
        requests = {str(item["path"]): request for item in songs if (request := self._cut(item))}
        if not requests or self._work.busy:
            return
        if self._refused(self._preview, self._chosen_paths, self.trim_button):
            return
        if len(requests) > MAXIMUM_TRIMMED:
            self.status.setText(words.AUDIO_TRIM_LIMIT(n=MAXIMUM_TRIMMED))
            return
        self._trimmed_songs = [
            {**self._as_cut(item), "request": requests[str(item["path"])]}
            for item in songs
            if str(item["path"]) in requests
        ]
        self._check(self._trimmed_songs)

    def _check(self, songs: list[Document], paused_run: str = "") -> None:
        """Ask the trim tool what it would do; :meth:`_ask` shows the answer. A paused trim goes
        on the same way: the songs may have changed since, and the finished ones are left out."""

        asked = [item["request"] for item in songs]
        self.status.setText(words.AUDIO_TRIM_CHECKING(n=len(asked)))
        trimmer = self._trimmer
        self._task(
            "preview",
            lambda service: {
                **trimmer(service).preview(asked),
                "requests": asked,
                "songs": songs,
                "paused_run": paused_run,
            },
        )

    def _as_cut(self, item: Finding) -> Document:
        """The song for the confirmation. How much of it lies under the other song's crossfade
        is known for BeatNeat's own cut only."""

        moved = {f"overlap_{side}_seconds": 0.0 for side in _SIDES if self._cuts.moved(item, side)}
        return {**item, **moved}

    def _cut(self, item: Finding) -> Document | None:
        return self._cuts.request(item) if item["state"] == "new" else None

    def _ask(self, preview: Document) -> None:
        """The preview in the confirmation every write has; nothing is written before its yes."""

        items = preview["items"]
        ready = [item for item in items if item["status"] == "ready"]
        refused = [item for item in items if item["status"] == "refused"]
        paused_run = str(preview.get("paused_run") or "")
        if not ready or not preview.get("confirmation_id"):
            why = next((text for item in refused if (text := _refusal(item))), "")
            lead = words.AUDIO_TRIM_NO_MORE() if paused_run else words.AUDIO_TRIM_NOTHING()
            self.status.setText(f"{lead} {why or words.AUDIO_TRIM_UNNECESSARY()}")
            if paused_run:
                self._send_cancel()
            return
        songs = {str(item["path"]): item for item in preview["songs"]}
        count = len(ready)
        tags = any((item.get("plan") or {}).get("tag_changes") for item in ready)
        unsure = sum(
            songs.get(str(item["path"]), {}).get("confidence") == "check" for item in ready
        )
        yes = self._confirm(
            self,
            WriteConfirmationSpec(
                words.AUDIO_TRIM_CONFIRM(n=count),
                words.AUDIO_TRIM_DURATION(
                    seconds=display_number(float(preview["removed_seconds"]), decimals=1)
                )
                + " ".join(
                    part
                    for part in (
                        words.AUDIO_TRIM_UNCHANGED(),
                        _to_hear(unsure) if len(ready) > 1 else "",
                        _players(ready),
                    )
                    if part
                ),
                tuple(
                    row
                    for item in ready
                    for row in _change_rows(item, songs.get(str(item["path"]), {}))
                ),
                (
                    words.AUDIO_TRIM_COMPARE_AUDIO(),
                    words.AUDIO_TRIM_BACKUP(),
                    words.AUDIO_TRIM_PROMOTE(),
                ),
                confirm_label=words.AUDIO_TRIM_CONFIRM_LABEL(n=count),
                problems=tuple(
                    f"{Path(str(item['path'])).name}: "
                    f"{_refusal(item) or words.AUDIO_TRIM_REFUSED()}"
                    for item in refused
                ),
                unchanged=(
                    words.AUDIO_TRIM_OTHER_TAGS() if tags else words.AUDIO_TRIM_TAGS(),
                    words.AUDIO_TRIM_COVERS(),
                    words.AUDIO_TRIM_NAMES(),
                ),
                reversibility=words.AUDIO_TRIM_ORIGINAL(),
                can_undo=True,
            ),
        )
        if not yes or self._closed:
            self.status.setText(
                words.AUDIO_LEVEL_PAUSED() if paused_run else words.AUDIO_TRIM_NOTHING()
            )
            return
        # The songs that were trimmed before a pause are done, and not left out.
        done = sum(bool(paused_run) and item.get("reason") == "already_trimmed" for item in items)
        self._left_out = len(items) - len(ready) - done
        self.status.setText(words.AUDIO_TRIM_START_TRIM())
        trimmer, requests = self._trimmer, preview["requests"]
        agreed = {str(item["path"]) for item in ready}
        self._agreed = [request for request in requests if str(request["path"]) in agreed]
        confirmation = str(preview["confirmation_id"])
        self._task(
            "trim", lambda service: trimmer(service).trim(requests, confirmation, paused_run)
        )

    def _undo(self) -> None:
        runs = list(self._undo_runs)
        if not runs or self._work.busy:
            return
        if self._refused(self._undo, lambda: tuple(self._undo_runs), self.undo_button):
            return
        yes = self._confirm(
            self,
            WriteConfirmationSpec(
                words.AUDIO_TRIM_UNDO_TITLE(),
                words.AUDIO_TRIM_UNDO_SUMMARY(),
                # 0.9.8: the songs that get their original files back.
                tuple(
                    ChangeRow(
                        Path(path).name,
                        words.AUDIO_TRIM_LENGTH(),
                        words.AUDIO_TRIM_UNDO_NOW(),
                        words.AUDIO_TRIM_UNDO_BACK(),
                        tooltip=path,
                    )
                    for path in self._undo_paths
                ),
                (words.AUDIO_TRIM_CHECK_BACKUP(),),
                confirm_label=words.AUDIO_TRIM_UNDO_LABEL(),
            ),
        )
        if yes and not self._closed:
            trimmer = self._trimmer
            self.status.setText(words.AUDIO_TRIM_RESTORING())
            self._task("undo", lambda service: trimmer(service).undo(runs))

    def _dismiss(self) -> None:
        songs = self._chosen()
        if not songs or self._refused(self._dismiss, self._chosen_paths, self.dismiss_button):
            return
        restore = self.shown.currentData() == "dismissed"
        arguments = {"ids": [item["id"] for item in songs], "restore": restore}
        self._task("dismiss", lambda service: service.invoke(DISMISS, arguments))

    # -- calls and runs ----------------------------------------------------------------------

    def _task(self, phase: str, action: Callable[[ToolService], Document]) -> None:
        service, factory = self._service, self._factory

        def work(_progress: Progress) -> tuple[ToolService, Document]:
            active = service or factory()
            return active, action(active)

        def start() -> None:
            self._work.start(phase, work)

        if self._work.busy and self._work.phase in _QUIET:
            # What a person asks for goes before the next look at the run.
            self._work.replace_when_idle(start)
        else:
            start()

    @Slot(str, object)
    def _finished(self, phase: str, outcome: tuple[ToolService, Document]) -> None:
        if self._closed:
            return
        self._service, result = outcome
        if phase in {"look", "trim"}:
            self._trimming = phase == "trim"
            self._undo_runs = [] if self._trimming else self._undo_runs
        if phase in {"look", "trim", "run", "poll"}:
            self._follow(result)
        elif phase in {"last", "ended"}:
            if phase == "ended":
                self._broke_off(result)
            else:
                self._tell_stopped(result["told"])
                self._tell_undone(result["now"])
            if result["look"]:
                said = self.status.text()
                self._follow(result["look"])
                self.status.setText(said or self.status.text())
        elif phase == "open":
            self._tell_stopped(result)
        elif phase == "reopen":
            self._tell_stopped(result["open"])
            self._follow_undo_paths(result["now"])
        elif phase == "preview":
            self._ask(result)
        elif phase == "undo":
            self._undone(result)
        elif phase == "dismiss":
            changed = int(result["changed"])
            self.status.setText(
                words.AUDIO_TRIM_DISMISSED_COUNT(n=changed)
                if result["state"] == "dismissed"
                else words.AUDIO_TRIM_RETURNED(n=changed)
            )
            self.refresh(self._offset)
        self._update()

    @Slot(str, str)
    def _failed(self, phase: str, message: str) -> None:
        if phase == "poll":
            # One missed look at a run that goes on is not its end.
            return
        if phase not in {"last", "ended", "open"}:
            self.status.setText(_display(message))
        self._update()

    def _follow(self, run: Document) -> None:
        """Show an operation run's state; ask again while it goes on."""

        self._run = run
        state = str(run.get("status") or "")
        progress = run.get("progress") or {}
        percent = progress.get("percent")
        self.progress.setRange(0, 0 if percent is None and state in _ACTIVE else 100)
        if percent is not None:
            self.progress.setValue(round(float(percent)))
        self.status.setToolTip("")
        if state in _ACTIVE:
            self._timer.start()
            self.status.setText(self._progress_text(state, progress))
            if not (self._trimming or self._reader.busy) and (
                not self._list_read.isValid() or self._list_read.hasExpired(_LIST_EVERY_MS)
            ):
                self.refresh(self._offset)
            return
        self._timer.stop()
        problem = run.get("error") or {}
        error = str(problem.get("message") or "")
        if state in _RESUMABLE:
            self.status.setText(error or _RUN_TEXT[state]())
            # What was found until now is kept, and shown.
            self.refresh(self._offset)
            if self._trimming and state == "interrupted":
                self._ask_open()
            return
        parts = trimmed_parts(run) if self._trimming else []
        if self._trimming and state == "cancelled" and not parts:
            # Before its first song, or after a stop that left no result.
            self._ended(run, words.AUDIO_TRIM_WAS_CANCELLED(), refused=False)
        elif self._trimming and state in {"failed", "refused"}:
            self._ended(run, _plain(error), refused=problem.get("error") == "refused")
        elif self._trimming:
            self._trimmed(state, parts, error)
        else:
            result = run.get("result") or {}
            self.status.setText(_looked(state, result, error))
            self.status.setToolTip(
                "\n".join(f"{name}: {message}" for name, message in _problems(result))
            )
            self.refresh(self._offset)

    def _progress_text(self, state: str, progress: Document) -> str:
        what = _TRIMMING() if self._trimming else _LOOKING()
        line = run_line(
            progress.get("done"),
            progress.get("total"),
            unit="songs" if self._trimming else "files",
            eta_seconds=progress.get("eta_seconds"),
            running=state == "running",
        )
        stopping = progress.get("stop_requested")
        if stopping == "cancel" or state == "cancelling":
            text = _RUN_TEXT["cancelling"]()
        elif stopping or state == "pausing":
            text = _RUN_TEXT["pausing"]()
        elif state == "queued":
            text = _RUN_TEXT["queued"]()
        else:
            text = f"{what} · {line}" if line else f"{what}…"
        if isinstance(self._service, ToolServerService):
            return f"{words.HOME_RUNNING_SERVER()} · {text}"
        return text

    def _trimmed(self, state: str, results: Sequence[Document], error: str) -> None:
        done = sum(int(result.get("repaired_count") or 0) for result in results)
        songs = [item for result in results for item in result.get("results") or ()]
        failed = [item for item in songs if item.get("state") == "FAILED"]
        waiting = [item for item in songs if item.get("state") in _UNFINISHED]
        self._can_undo(results)
        parts = [words.AUDIO_TRIM_TRIMMED_COUNT(n=done)] if done else []
        if failed:
            # A trim fails only when the original was seen at its place.
            why = str(failed[0].get("error") or "").rstrip(".")
            parts.append(words.AUDIO_TRIM_FAILED(n=len(failed), why=why))
        if waiting:
            parts.append(words.AUDIO_TRIM_UNFINISHED(n=len(waiting)))
        parts.extend(_to_scan(songs))
        if self._left_out:
            parts.append(words.AUDIO_TRIM_LEFT_OUT(n=self._left_out))
        if state == "cancelled":
            parts.insert(0, words.AUDIO_TRIM_CANCELLED())
        self.status.setText(" ".join(parts) or error or words.AUDIO_TRIM_NOTHING())
        self.refresh(self._offset)
        if done or waiting:
            self.wrote.emit()
        # A look that was paused for this trim can go on now.
        self._trimming, self._run = False, {}
        self._ask_last()

    def _can_undo(self, results: Sequence[Document]) -> None:
        """The parts of a trim that changed a song, the newest first as any Undo goes."""

        self._back = 0
        self._undo_runs = [
            str(result["run_id"])
            for result in reversed(results)
            if result.get("repaired_count")
            or any(item.get("state") in _UNFINISHED for item in result.get("results") or ())
        ]
        self._undo_paths = list(
            dict.fromkeys(
                str(item["path"])
                for result in results
                for item in result.get("results") or ()
                if item.get("path")
                and (item.get("state") == "REPAIRED" or item.get("state") in _UNFINISHED)
            )
        )

    def _ended(self, run: Document, error: str, *, refused: bool) -> None:
        """A trim that ended with an error, or that was refused: ask the journal what was trimmed
        before that, and the trim tool what it has against the songs now."""

        self._can_undo(trimmed_parts(run))
        self._trimming, self._run = False, {}
        self.status.setText(words.AUDIO_TRIM_HALTED(why=error).strip())
        trimmer, agreed, last = self._trimmer, self._agreed, self._last_runs

        def work(service: ToolService) -> Document:
            items: list[Document] = []
            if refused:
                with suppress(OSError, ValueError):  # then the first reason stands
                    items = trimmer(service).preview(agreed)["items"]
            return {
                **last(service),
                "told": unfinished_trims(service, run),
                "refusals": items,
                "error": error,
            }

        self._task("ended", work)

    def _broke_off(self, ended: Document) -> None:
        told = ended["told"]
        wrote = bool(told["trimmed"] or told["half"])
        self.status.setText(
            (words.AUDIO_TRIM_HALTED if wrote else words.AUDIO_TRIM_NO_CHANGE)(
                why=_why_not(ended["refusals"]) or ended["error"]
            ).strip()
        )
        self._tell_stopped(told if wrote else {**told, "run_id": ""}, lead="")
        self.refresh(self._offset)
        if wrote:
            self.wrote.emit()

    def _undone(self, result: Document) -> None:
        undone = undo_result(result)
        if not undone.left:
            self._undo_runs = []
        self._back = undone.back
        results = result.get("results") or ()
        self.status.setText(
            " ".join((undone.words or words.AUDIO_TRIM_NO_UNDO(), *_to_scan(results)))
        )
        self.refresh(self._offset)
        if undone.back:
            self.wrote.emit()
        if self._undo_runs:
            # 0.9.8: some songs are still trimmed: which, for the next Undo's list.
            runs = tuple(self._undo_runs)
            self._task(
                "reopen",
                lambda service: {
                    "open": unfinished_trims(service, {}),
                    "now": trims_now(service, runs),
                },
            )
        else:
            self._ask_open()

    def _ask_open(self) -> None:
        """Which trims are open now, after something went on with them or stopped."""

        self._task("open", lambda service: unfinished_trims(service, {}))

    def _change_run(self, phase: str, action: Callable[[ToolService, str], Document]) -> None:
        run_id = self._run.get("run_id")
        if isinstance(run_id, str):
            self._task(phase, lambda service: action(service, run_id))

    def _poll(self) -> None:
        if not self._work.busy:
            self._change_run("poll", lambda service, run_id: service.get_operation_run(run_id))

    def _pause(self) -> None:
        self._change_run("run", lambda service, run_id: service.pause_operation_run(run_id))

    def _continue(self) -> None:
        if self._refused(self._continue, lambda: self._run.get("run_id"), self.continue_button):
            return
        if self._trimming:
            self._check(self._trimmed_songs, str(self._run.get("run_id") or ""))
        else:
            self._change_run("run", resume_run)

    def _cancel(self) -> None:
        name = _TRIMMING() if self._trimming else _LOOKING()
        unit = "songs" if self._trimming else "files"
        if confirm_run_cancel(self, name, self._run, unit=unit, writes_files=self._trimming):
            self._send_cancel()

    def _send_cancel(self) -> None:
        self._change_run("run", lambda service, run_id: service.cancel_operation_run(run_id))

    # -- what can be done now ----------------------------------------------------------------

    @property
    def writing(self) -> bool:
        return self._trimming and self._run.get("status") in _ACTIVE

    def _update(self, *_args: object) -> None:
        state = self._run.get("status")
        running, paused = state in _ACTIVE, state in _RESUMABLE
        asking = self._work.busy and self._work.phase not in _QUIET
        controls = self._run.get("controls") or {}
        stopping = (self._run.get("progress") or {}).get("stop_requested")
        self.run_controls.setVisible(running or paused)
        self.pause_button.setEnabled(
            running and not asking and not stopping and bool(controls.get("pause", True))
        )
        self.continue_button.setEnabled(
            paused and not asking and bool(controls.get("resume", True))
        )
        self.cancel_button.setEnabled((running or paused) and not asking and stopping != "cancel")
        self.find_button.setEnabled(not running and not asking and not (paused and self._trimming))
        self.scope.setEnabled(not running)
        self.read_again.setVisible(self.scope.currentData() == "paths")
        self.read_again.setEnabled(not running)

        songs = self._chosen()
        cuts = sum(1 for item in songs if self._cut(item) is not None)
        dismissed = self.shown.currentData() == "dismissed"
        free = not asking and not running and not (paused and self._trimming)
        self.trim_button.setEnabled(free and cuts > 0)
        text = words.AUDIO_TRIM_TRIM_COUNT(n=cuts) if cuts > 1 else words.AUDIO_TRIM_TRIM()
        self.trim_button.setText(text)
        self.trim_button.setAccessibleName(text)
        waiting = sum(
            1
            for item in songs
            if item["state"] == "new" and item.get("request") is not None and self._cuts.waits(item)
        )
        tip = words.AUDIO_TRIM_TRIM_HELP()
        if waiting:
            tip = ((tip + " " if cuts else "") + words.AUDIO_TRIM_HELD(n=waiting)).lstrip()
        elif songs and not cuts:
            tip = words.AUDIO_TRIM_NO_AVAILABLE()
        self.trim_button.setToolTip(tip)
        self.dismiss_button.setText(
            words.AUDIO_TRIM_BRING_BACK() if dismissed else words.AUDIO_TRIM_DISMISS()
        )
        self.dismiss_button.setAccessibleName(self.dismiss_button.text())
        self.dismiss_button.setVisible(self.shown.currentData() != "trimmed")
        self.dismiss_button.setEnabled(bool(songs) and not asking)
        self.again_button.setEnabled(bool(songs) and self.find_button.isEnabled())
        self.undo_button.setVisible(bool(self._undo_runs))
        self.undo_button.setEnabled(free)
        if self.job.controls.writes_files != self._trimming:
            self.job.controls = JobControls(
                pause=True, stop=True, continue_after_stop=True, writes_files=self._trimming
            )
        self.job.update(self._run)

    def shutdown(self) -> None:
        self._closed = True
        self._reading_sound.set()
        self.job.update({})
        self._timer.stop()
        for runner in (self._work, self._reader, self._sound):
            runner.close()


def _so_far(trimmed: int, half: int, back: int) -> str:
    """What a trim did before it stopped, and what was undone since."""

    if not (trimmed or half):
        return words.AUDIO_TRIM_NONE_CHANGED()
    parts = (
        words.AUDIO_TRIM_COUNT_TRIMMED(n=trimmed) if trimmed else "",
        words.AUDIO_TRIM_COUNT_WAIT(n=half) if half else "",
        words.AUDIO_TRIM_COUNT_BACK(n=back) if back else "",
    )
    undo = words.AUDIO_TRIM_UNDO_ACTIVITY() if trimmed else ""
    return words.AUDIO_TRIM_SO_FAR(parts=", ".join(part for part in parts if part), undo=undo)


def _looked(state: str, result: Document, error: str) -> str:
    """One look in a sentence or two."""

    if not result:
        return error or words.AUDIO_TRIM_EARLY()
    read = int(result.get("read") or 0) + int(result.get("reused") or 0)
    found = int(result.get("found") or 0)
    parts = [
        words.AUDIO_TRIM_CANCELLED() if state == "cancelled" else "",
        words.AUDIO_TRIM_FINDINGS(files=words.AUDIO_TRIM_COUNT_FILES(n=read), n=found),
    ]
    problems = int(result.get("unreadable") or 0) + int(result.get("not_checked") or 0)
    if problems:
        named = [name for name, _message in _problems(result)]
        parts.append(
            words.AUDIO_TRIM_PROBLEM_EXAMPLE(n=problems, name=named[0])
            if named
            else words.AUDIO_TRIM_PROBLEM(n=problems)
        )
    away = int(result.get("unreachable") or 0)
    if away:
        parts.append(words.AUDIO_TRIM_AWAY(n=away))
    changed = int(result.get("changed_or_unavailable") or 0) - away
    if changed > 0:
        parts.append(words.AUDIO_TRIM_CHANGED(n=changed))
    if result.get("not_supported"):
        parts.append(words.AUDIO_TRIM_UNSUPPORTED(n=int(result["not_supported"])))
    parts.append(str(result.get("radio_check_message") or ""))
    parts.append(error)
    return " ".join(part for part in parts if part)


def _problems(result: Mapping[str, Any]) -> list[tuple[str, str]]:
    """The songs a look could not read or check, by file name, each with its reason."""

    return [
        (Path(str(item["path"])).name, str(item["message"]))
        for item in result.get("problems") or ()
    ]


def _refusal(item: Mapping[str, Any]) -> str:
    return str(item.get("error") or item.get("message") or "")


def _why_not(items: Sequence[Mapping[str, Any]]) -> str:
    """What the trim tool has against songs it was ready to trim before, or nothing."""

    refused = [item for item in items if item["status"] == "refused" and _refusal(item)]
    if not refused:
        return ""
    for item in refused:
        if item.get("reason") in _SETTINGS:
            return _refusal(item)
    first = f"{Path(str(refused[0]['path'])).name}: {_refusal(refused[0])}"
    if len(refused) == 1:
        return first
    return words.AUDIO_TRIM_REFUSALS(n=len(refused), first=first)


def _plain(error: str) -> str:
    """The first line of an error, without the name of its class: what happened."""

    first = re.sub(r"^\([\w.]+\)\s*", "", error.strip().partition("\n")[0]).rstrip(". ")
    return f"{first[:1].upper()}{first[1:]}." if first else ""


def _duration(reason: str, seconds: float) -> str:
    label = {
        "silence": words.AUDIO_TRIM_SILENCE_LENGTH,
        "previous_song": words.AUDIO_TRIM_PREVIOUS_LENGTH,
        "next_song": words.AUDIO_TRIM_NEXT_LENGTH,
    }.get(reason)
    duration = seconds_text(seconds)
    return label(seconds=duration) if label else f"{duration} s"


def _change_rows(item: Mapping[str, Any], song: Mapping[str, Any]) -> list[ChangeRow]:
    """What the confirmation shows for one song: its length, and what goes at each end."""

    path = str(item["path"])
    name = song_name(song) if song else Path(path).name
    removed = item["removed"]
    before, after = float(item["length_before_seconds"]), float(item["length_after_seconds"])
    rows = [
        ChangeRow(name, words.AUDIO_TRIM_LENGTH(), _minutes(before), _minutes(after), tooltip=path)
    ]
    for side in _SIDES:
        seconds, reason = float(removed[f"{side}_seconds"]), removed[f"{side}_reason"]
        if not reason or seconds <= 0:
            continue
        overlap = float(song.get(f"overlap_{side}_seconds") or 0.0) if song else 0.0
        after_text = words.AUDIO_TRIM_REMOVED()
        if reason != "silence" and overlap >= 0.1:
            after_text = (
                words.AUDIO_TRIM_OVERLAP_START if side == "start" else words.AUDIO_TRIM_OVERLAP_END
            )(seconds=seconds_text(overlap))
        rows.append(
            ChangeRow(
                name,
                words.AUDIO_EDGE_START() if side == "start" else words.AUDIO_EDGE_END(),
                _duration(reason, seconds),
                after_text,
                tooltip=path,
            )
        )
    for change in (item.get("plan") or {}).get("tag_changes") or ():
        done = (
            words.AUDIO_TRIM_REMOVED()
            if change["action"] == "removed"
            else words.AUDIO_TRIM_NEW_LENGTH()
        )
        rows.append(ChangeRow(name, str(change["name"]), None, done, tooltip=str(change["reason"])))
    if item.get("library_note"):
        rows.append(
            ChangeRow(
                name, words.AUDIO_TRIM_REVIEW(), None, str(item["library_note"]), tooltip=path
            )
        )
    return rows


def _to_hear(count: int) -> str:
    """Among several songs, the ones that only a person can judge."""

    if not count:
        return ""
    return words.AUDIO_TRIM_LISTEN_ONE() if count == 1 else words.AUDIO_TRIM_LISTEN_MANY(n=count)


def _players(ready: Sequence[Mapping[str, Any]]) -> str:
    """How far off a cut MP3 is in a player that ignores its gapless header, or nothing."""

    found = [item["header_ignored"] for item in ready if item.get("header_ignored")]
    if not found:
        return ""
    start = max(one["silence_before_ms"] + one["old_audio_before_ms"] for one in found)
    end = max(one["old_audio_after_ms"] for one in found)
    return words.AUDIO_TRIM_GAPLESS(
        start=seconds_text(start / 1000, 2), end=seconds_text(end / 1000, 2)
    )


def _to_scan(items: Sequence[Mapping[str, Any]]) -> list[str]:
    """The songs whose file is right while the Library has the old one, as when it was locked."""

    told = [item.get("registration") or {} for item in items]
    count = sum("error" in one or one.get("scan", "done") != "done" for one in told)
    if not count:
        return []
    return [words.AUDIO_TRIM_RESCAN(n=count)]


def _minutes(seconds: float) -> str:
    minutes, rest = divmod(round(seconds, 1), 60)
    value = f"{int(minutes)}:{rest:04.1f}"
    return value.replace(".", display_locale().decimalPoint()) if viewing_draft() else value


__all__ = ["AudioTrimPage"]
