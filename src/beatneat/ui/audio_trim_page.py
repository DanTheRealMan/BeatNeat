"""Tools > Trim song starts and ends: hear and see each song, then trim the marked ones (0.9.1).

0.9.10: the page stands on the shared tool frame (``ToolShell``) and has three views:

* **where to look**: the Library, the tracks selected there or the files that could not be read,
  the job that looks, and how many songs it found (``ui/audio_trim_overview.py``);
* **one song after the other** (``ui/audio_trim_detail.py``): the sound of its two ends with the
  line where it is cut. T marks it to trim, N keeps it as it is, S skips it, J and K go on and
  back, U takes the mark off and Space plays what goes. The keys act only while a song is shown
  and never while a person types in a field;
* **the trim**: its songs and what became of each, with Undo.

Looking reads files and changes none. **Trim** asks the trim tool for a preview of the marked
songs, shows it, asks, and starts the trim as an operation run. A song with another copy in the
Library can't be marked until a person ticks **Trim this file anyway**. The page cuts nothing
itself and knows only :class:`~beatneat.ui.audio_trim_work.SongTrimmer`.

Reading the list, reading the sound, the decisions and everything else have a worker each:
choosing the next song never waits for the sound of the last one. The list follows while a look
runs, and a new reading of it changes neither the song shown nor the marks.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from datetime import datetime
from os.path import normcase
from pathlib import Path
from threading import Event
from typing import Any, Final, Literal

from PySide6.QtCore import QElapsedTimer, QPoint, QSignalBlocker, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QHideEvent, QKeyEvent, QResizeEvent, QShowEvent
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.audio.quality_analysis import resolve_ffmpeg
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.left_out_files import left_out_files
from beatneat.messages import display_number
from beatneat.ui import review_messages as words
from beatneat.ui.audio_progress import run_line
from beatneat.ui.audio_tool_page import AudioToolPage, StepStop, inside
from beatneat.ui.audio_trim_detail import (
    CONFIDENCE_NAMES,
    KEYS,
    TrimDetail,
    song_name,
)
from beatneat.ui.audio_trim_overview import TrimOverview, TrimResults, TrimRow, trim_row
from beatneat.ui.audio_trim_words import (
    about_settings,
    can_wait,
    change_rows,
    left_open,
    left_out,
    looked,
    named,
    notice,
    plain,
    players,
    problems_of,
    refusal,
    so_far,
    to_hear,
    to_scan,
    undo_title,
    why_not,
)
from beatneat.ui.audio_trim_work import (
    DISMISS,
    EXECUTE,
    FIND,
    FINDINGS,
    CutBook,
    Document,
    Finding,
    ServiceTrimmer,
    SongTrimmer,
    TrimMarks,
    last_unread,
    left_unread,
    read_levels,
    sure_songs,
    trimmed_parts,
    trims_now,
    unfinished_trims,
    unread_of,
    when,
)
from beatneat.ui.job_choices import confirm_run_cancel, run_start_choice
from beatneat.ui.job_controls import OperationRunJob
from beatneat.ui.messages_tools_audio import SOUND_TRIM_BACK
from beatneat.ui.repair_undo_words import undo_result
from beatneat.ui.review_keys import text_input_has_focus
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.toast import announce
from beatneat.ui.tool_chips import CountChip, CountChips
from beatneat.ui.tool_header import PAGE_TOUCHES
from beatneat.ui.tool_left_open import UNREACHABLE, LeftOpen
from beatneat.ui.tool_scope import CoverageLine, ScopeCards, ScopeChoice
from beatneat.ui.tool_server_service import (
    FROM_DATABASE,
    ToolServerService,
    ToolService,
    continue_run,
    look_at_run,
    start_run,
    stop_run,
)
from beatneat.ui.tool_status_line import Tone, ago
from beatneat.ui.tool_steps import PAGE_APPLY, PAGE_CHECK, PAGE_DONE, PAGE_REVIEW, PAGE_SCOPE
from beatneat.ui.trim_waveform import Side, TrimWaveform
from beatneat.ui.whole_check_tool import away_text
from beatneat.ui.window_jobs import JobControls
from beatneat.ui.wrapping_row import WrappingRowLayout
from beatneat.ui.write_access_question import WriteBlocked
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec, confirm_write

# The findings read at once.
_PAGE: Final = 100
_ACTIVE: Final = frozenset({"queued", "running", "pausing", "cancelling"})
_RESUMABLE: Final = frozenset({"paused", "interrupted"})
# The page's own looks at a run and the journal: what a person asks for goes before them.
_QUIET: Final = frozenset({"poll", "last", "open", "reopen"})
_SIDES: Final[tuple[Side, ...]] = ("start", "end")
_LOOKING: Final = words.AUDIO_TRIM_LOOKING
_TRIMMING: Final = words.AUDIO_TRIM_TRIMMING
_REASON_CHOICES: Final = (
    (words.AUDIO_TRIM_ANY_REASON, ""),
    (words.AUDIO_TRIM_SILENCE, "silence"),
    (words.AUDIO_TRIM_PREVIOUS, "previous_song"),
    (words.AUDIO_TRIM_NEXT, "next_song"),
    (words.AUDIO_TRIM_COMPARE, "compare"),
)
# The chips above a song: the songs to decide, all or by how sure a cut is, and the decided ones.
_CHIPS: Final = (
    ("new", words.AUDIO_TRIM_DECIDE),
    *CONFIDENCE_NAMES.items(),
    ("dismissed", words.TRIM_KEPT),
    ("trimmed", words.AUDIO_TRIM_TRIMMED),
)
_DECIDED: Final = frozenset({"dismissed", "trimmed"})
# A song whose trim is still open: the row below says why, in Activity's words.
_UNFINISHED: Final = frozenset({"ORIGINAL_RECOVERED", "STAGED", "STARTED"})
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
type _View = Literal["overview", "listen", "results"]


class AudioTrimPage(AudioToolPage):
    """Look for songs to trim, listen to them one by one, and trim the marked ones."""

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
        super().__init__(
            words.AUDIO_TRIM_TITLE(),
            "trim-songs",
            description=words.TRIM_SUBTITLE(),
            touches=PAGE_TOUCHES["audio_trim"],
            writing=self._writes_now,
            running=self._runs_now,
            write_blocked=write_blocked,
        )
        # The look keeps what it finds, so it needs writing too (owner ruling of 0.9.8: the page
        # opens in a window that only reads, and each click that writes asks).
        self.check_writes = True
        self._factory = service_factory
        self._session_factory = session_factory
        self._confirm = confirm
        self._trimmer = trimmer
        self._levels = levels
        self._service: ToolService | None = None
        self._selected: tuple[Path, ...] = ()
        self._selection_count = 0
        self._ffmpeg: str | None = None
        self._cuts = CutBook()
        self._marks = TrimMarks(self._cuts)
        # The list: the findings of one page of it, and which of them is shown.
        self._items: list[Document] = []
        self._offset = self._total = self._row = 0
        self._goto: int | None = None
        # For a screen reader: what was decided, and whether another song shows since then.
        self._said: list[str] = []
        self._moved_on = False
        self._state = "new"
        self._current: Document | None = None
        # The songs to decide by how sure a cut is, and what else the last reading said.
        self._found: dict[str, int] = {}
        # What the last read of the list said, or why it could not be read.
        self._listed: Document = {}
        self._empty_text = ""
        self._measured = self._unreadable = 0
        self._looked_at: datetime | None = None
        # The files that the looks got no answer for, by reason. The earlier looks are asked each
        # time the page opens.
        self._unread: dict[str, int] = {}
        self._ask_unread = True
        self._view: _View = "overview"
        self._run: Document = {}
        self._trimming = False
        # The songs (by path) that this trim leaves out, each with its reason.
        self._left: dict[str, str] = {}
        # 0.9.10: the same for the songs of a paused trim that may be trimmed later, its table
        # before the last Continue, and what an interrupted trim before it did.
        self._later: dict[str, str] = {}
        self._shown_before: tuple[TrimRow, ...] = ()
        self._earlier: list[Document] = []
        # The step a person waits for, in words, whether it writes, and its Cancel.
        self._doing = ""
        self._doing_writes = False
        self._step = StepStop()
        # What the person agreed to, and the stopped trims that were spoken of.
        self._agreed: list[Document] = []
        self._told: set[str] = set()
        self._trimmed_songs: list[Document] = []
        self._undo_runs: list[str] = []
        # 0.9.8: the songs the Undo puts back (its confirmation lists them).
        self._undo_paths: list[str] = []
        self._trim_paths: dict[str, str] = {}
        self._undo_count = 0
        # How many songs of these were undone when it was last said, and whether the page was just
        # opened, so that showing it reads nothing twice.
        self._back = 0
        self._opening = self._answered = False
        # The decisions that are still to be written down, and the last one, to take it back.
        self._decisions: list[tuple[int, bool]] = []
        self._last_kept: Document | None = None
        # The songs kept as they are that a reading from before the decision may still offer.
        self._kept: set[int] = set()
        self._lost_focus = False
        # The song whose sound is shown.
        self._heard: object = None
        self._reading_sound = Event()
        self._closed = False

        self._work = TaskRunner(self)
        self._work.succeeded.connect(self._finished)
        self._work.failed.connect(self._failed)
        self._work.progress.connect(self._step_progress)
        self._work.busy_changed.connect(self._update)
        self._reader = TaskRunner(self)
        self._reader.succeeded.connect(self._show_page)
        self._reader.failed.connect(self._list_failed)
        self._counter = TaskRunner(self)
        self._counter.succeeded.connect(self._show_away)
        self._decider = TaskRunner(self)
        self._decider.succeeded.connect(self._decided)
        self._decider.failed.connect(self._not_decided)
        self._sound = TaskRunner(self)
        self._sound.succeeded.connect(self._show_sound)
        self._sound.failed.connect(self._sound_failed)
        self._list_read = QElapsedTimer()
        self._to_song = QTimer(self, singleShot=True, interval=0)
        self._to_song.timeout.connect(self._scroll_to_song)
        self._song_at = -1  # where the page was scrolled to for the song
        self.page_scroll.verticalScrollBar().rangeChanged.connect(self._page_grew)
        self._timer = QTimer(self, interval=500)
        self._timer.timeout.connect(self._poll)

        self._build_scope()
        self._build_filters()
        self._build_body(session_factory)
        self._build_problems()
        self._connect_steps()
        self._update()

    # -- building ----------------------------------------------------------------------------

    def _build_scope(self) -> None:
        self.scope_cards = ScopeCards()
        self.read_again = QCheckBox(words.AUDIO_TRIM_AGAIN())
        self.read_again.setObjectName("audioTrimReadAgain")
        self.read_again.setMinimumHeight(24)
        self.read_again.setToolTip(words.AUDIO_TRIM_AGAIN_HELP())
        self.coverage = CoverageLine()
        self.coverage.show_text(words.TRIM_COVERAGE())
        self.add_scope(self.scope_cards, self.read_again, self.coverage)
        self._show_scopes()
        self.scope_cards.set_value("library")

    def _show_scopes(self) -> None:
        """The cards of where to look; the unreadable files only while there are any."""

        choices = [
            ScopeChoice("library", words.TOOL_MEASURE_LIBRARY(), words.TRIM_LIBRARY_NOTE()),
            ScopeChoice("paths", words.TRIM_SELECTED(), words.TRIM_SELECTED_NOTE()),
        ]
        chosen = self.scope_cards.value()
        if self._unreadable or chosen == "unreadable":
            choices.append(
                ScopeChoice("unreadable", words.TRIM_UNREADABLE(), words.TRIM_UNREADABLE_NOTE())
            )
        if [choice.value for choice in choices] != list(self.scope_cards.cards):
            self.scope_cards.set_choices(choices)
            self.scope_cards.set_value(chosen)
        counts = {"paths": self._selection_count, "unreadable": self._unreadable}
        self.scope_cards.set_counts({key: count for key, count in counts.items() if count})

    def _build_filters(self) -> None:
        self.chips = CountChips([CountChip(value, text()) for value, text in _CHIPS])
        self.chips.chosen.connect(lambda _value: self.refresh(at=0))
        self.reason = QComboBox()
        self.reason.setObjectName("audioTrimReason")
        self.reason.setAccessibleName(words.TRIM_SHOW_ONLY())
        self.reason.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        for text, value in _REASON_CHOICES:
            self.reason.addItem(text(), value)
        self.reason.currentIndexChanged.connect(lambda _index: self.refresh(at=0))
        choice = QWidget()
        pair = QHBoxLayout(choice)
        pair.setContentsMargins(0, 0, 0, 0)
        pair.setSpacing(8)
        label = QLabel(words.TRIM_SHOW_ONLY())
        label.setBuddy(self.reason)
        pair.addWidget(label)
        pair.addWidget(self.reason)
        row = QWidget()
        line = WrappingRowLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(8)
        line.addWidget(self.chips)
        line.addWidget(choice)
        self.add_filters(row)

    def _build_body(self, session_factory: SessionFactory | None) -> None:
        body = QWidget()
        body.setObjectName("audioTrimViews")
        column = QVBoxLayout(body)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(12)
        self.stopped = QFrame()
        self.stopped.setObjectName("toolPageSummary")
        row = QVBoxLayout(self.stopped)
        row.setContentsMargins(12, 8, 12, 8)
        self.stopped_text = QLabel()
        self.stopped_text.setObjectName("toolPageMessage")
        self.stopped_text.setAccessibleName(words.AUDIO_TRIM_LAST())
        self.stopped_text.setWordWrap(True)
        self.stopped_text.setTextFormat(Qt.TextFormat.PlainText)
        self.activity_button = QPushButton(words.AUDIO_TRIM_ACTIVITY())
        self.activity_button.setObjectName("audioTrimActivity")
        self.activity_button.setProperty("actionIcon", "none")
        self.activity_button.setToolTip(words.AUDIO_TRIM_ACTIVITY_HELP())
        self.activity_button.clicked.connect(self.activity_requested)
        row.addWidget(self.stopped_text)
        row.addWidget(self.activity_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.stopped.hide()
        self.overview = TrimOverview()
        self.overview.listen_requested.connect(self.listen)
        self.detail = TrimDetail()
        self.results = TrimResults(session_factory)
        for part in (self.stopped, self.overview, self.detail, self.results):
            column.addWidget(part)
        self.detail.cut_changed.connect(self._cut_moved)
        self.detail.cut_reset.connect(self._cut_reset)
        self.detail.anyway_chosen.connect(self._trim_anyway)
        self.detail.play_requested.connect(self._play)
        self.detail.stop_requested.connect(self.stop_requested)
        self.detail.copies_requested.connect(self._show_copies)
        self.detail.duplicates_requested.connect(self.duplicates_requested)
        self.detail.step_requested.connect(self.step)
        self.detail.overview_button.clicked.connect(self.show_overview)
        self.results.overview_requested.connect(self.show_overview)
        self.detail.mark_button.clicked.connect(self.mark)
        self.detail.unmark_button.clicked.connect(self.unmark)
        self.detail.keep_button.clicked.connect(self.keep)
        self.detail.skip_button.clicked.connect(lambda: self.step(1))
        self.detail.take_back.clicked.connect(self._take_back)
        self.set_body(body)

    def _build_problems(self) -> None:
        """The files a look could not read, each with its reason, shown when asked."""

        self.problems = QLabel()
        self.problems.setObjectName("audioTrimProblems")
        self.problems.setTextFormat(Qt.TextFormat.PlainText)
        self.problems.setWordWrap(True)
        self.problems.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.problems.hide()
        self.add_below(self.problems)
        self.outcome.log_toggled.connect(self.problems.setVisible)

    def _connect_steps(self) -> None:
        self.find_button = self.summary.check_button
        self.find_button.setText(words.AUDIO_TRIM_FIND())
        self.find_button.setAccessibleName(words.AUDIO_TRIM_FIND())
        self.find_button.setToolTip(words.AUDIO_TRIM_FIND_HELP())
        self.on_write(
            self.find_button,
            "trim songs",
            self._find,
            lambda: (self.scope_cards.value(), self._selected),
        )
        self.trim_button = self.bar.apply_button
        self.on_write(self.trim_button, "trim songs", self._preview, self._marked_paths)
        self.undo_button = self.bar.undo_button
        self.undo_button.setToolTip(words.AUDIO_TRIM_UNDO_HELP())
        self.on_write(
            self.undo_button, "undo this trim", self._undo, lambda: tuple(self._undo_runs)
        )
        self.bar.all_button.setToolTip(words.TRIM_MARK_SURE_TIP())
        self.bar.all_button.clicked.connect(self._mark_sure)
        menu = self.bar.more_menu
        self.again_action = menu.addAction(words.TRIM_AGAIN())
        self.again_action.setToolTip(words.AUDIO_TRIM_LOOK_HELP())
        self.again_action.triggered.connect(self._look_again)
        self.clear_action = menu.addAction(words.TRIM_CLEAR())
        self.clear_action.triggered.connect(self._clear_marks)
        self.pause_button = self.run_line.pause_button
        self.continue_button = self.run_line.continue_button
        self.cancel_button = self.run_line.cancel_button
        self.cancel_button.setAccessibleName(words.AUDIO_TRIM_CANCEL())
        self.scope_cards.changed.connect(self._update)
        self.scope_cards.changed.connect(self._count_away)
        self.pause_button.clicked.connect(self._pause)
        self.continue_button.clicked.connect(self._continue)
        self.cancel_button.clicked.connect(self._cancel)
        self.job = OperationRunJob(
            "audio_trim",
            words.AUDIO_TRIM_TITLE(),
            pause=self.pause_button,
            continue_=self.continue_button,
            cancel=self.cancel_button,
            send_cancel=self._send_cancel,
            unit="files",
        )

    # -- opening -----------------------------------------------------------------------------

    def open_selection(
        self,
        selected: Sequence[Path],
        settings: UserSettings,
        *,
        selection_count: int | None = None,
        explicit: bool = False,
    ) -> None:
        """Show the page. It offers the Library's selection first when that is more than the one
        track Library always marks; what a running job reads stays."""

        if self._closed:
            return
        self._ffmpeg = resolve_ffmpeg(settings.ffmpeg_executable)
        self._selected = tuple(selected)
        count = len(self._selected) if selection_count is None else selection_count
        self._selection_count = count
        self._show_scopes()
        if not self._working():
            self.scope_cards.set_value("paths" if count > 1 or (explicit and count) else "library")
            self._service, self._answered = None, False
            if not self._asked():
                # The results of the last trim, or one song, would hide where to look.
                self.show_overview()
        self._opening = not self.isVisible()
        self.refresh()
        self._count_away()
        self._ask_unread = True
        if not self._run:
            self._ask_last()
        self._update()

    def showEvent(self, event: QShowEvent) -> None:
        """Songs can be undone in Activity while the page is away."""

        super().showEvent(event)
        if event.spontaneous() or self._closed:
            return
        self.fit_body.start()
        opening, self._opening = self._opening, False
        asked = self._work.busy and self._work.phase not in _QUIET
        if self._answered and not (opening or asked or self._working() or self.resuming_part):
            self.refresh()
            self._ask_last()

    def hideEvent(self, event: QHideEvent) -> None:
        """What this page plays ends with it: Back, or another page. A window that is only
        minimized goes on, and so does a song that was started in another place."""

        super().hideEvent(event)
        if not (event.spontaneous() or self._closed):
            self._stop_playing()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self.fit_body.start()

    def _ask_last(self) -> None:
        last, runs, ask = self._last_runs, tuple(self._undo_runs), self._ask_unread

        def look(service: ToolService) -> Document:
            told = {**last(service), "now": trims_now(service, runs)}
            return {**told, "unread": last_unread(service)} if ask else told

        self._task("last", look)

    def _follow_undo_paths(self, now: Mapping[str, Any]) -> None:
        """0.9.8: the Undo's list follows the songs still trimmed (an Undo here that left some,
        or one in Activity, put others back)."""

        if self._undo_runs and now["runs"] == tuple(self._undo_runs) and now.get("paths"):
            self._undo_paths = list(now["paths"])
            self._undo_count = len(self._undo_paths)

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
            self._undo_count = trimmed + int(now["open"])
        elif not now["open"]:
            self._undo_runs = []
        self._tell_results_back(now)
        self.say(" ".join(part for part in parts if part), "ok")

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
            "looked_at": look.get("finished_at"),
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
            f"{lead} {so_far(trimmed, half, back)}".strip() if new else "",
            *still_open[:_NAMED],
            words.AUDIO_TRIM_MORE(n=more) if more > 0 else "",
        )
        self.stopped_text.setText("\n".join(line for line in lines if line))

    def _working(self) -> bool:
        return self._run.get("status") in _ACTIVE | _RESUMABLE

    def _asked(self) -> bool:
        """A person waits for a call."""

        return self._work.busy and self._work.phase not in _QUIET

    def _runs_now(self) -> bool:
        return self._asked() or self._run.get("status") in _ACTIVE

    def _writes_now(self) -> bool:
        return (
            (self._trimming and self._run.get("status") in _ACTIVE)
            or (self._work.busy and self._work.phase in {"trim", "undo"})
            or self._decider.busy
        )

    # -- the views ---------------------------------------------------------------------------

    def show_overview(self) -> None:
        """Where to look, and all songs to decide."""

        self._stop_playing()
        self._view = "overview"
        if self.chips.value() != "new" or self.reason.currentIndex():
            with QSignalBlocker(self.chips), QSignalBlocker(self.reason):
                self.chips.set_value("new")
                self.reason.setCurrentIndex(0)
            self.refresh(at=0)
        self._update()

    def listen(self) -> None:
        """One song after the other, from the one that was shown last."""

        self._view = "listen"
        self.say("")
        self._update()
        self._show_song()
        self.detail.take_focus()
        self._song_at = self.page_scroll.verticalScrollBar().value()
        self._to_song.start()

    def _scroll_to_song(self) -> None:
        """In a small window: the song and its two ends, and not the steps above them."""

        content, bar = self.page_scroll.widget(), self.page_scroll.verticalScrollBar()
        if content is not None and self._view == "listen":
            bar.setValue(self.detail.mapTo(content, QPoint(0, 0)).y())
            self._song_at = bar.value()

    def _page_grew(self) -> None:
        """The page gets its height in steps: the song is shown again until somebody scrolls."""

        if self._view == "listen" and self.page_scroll.verticalScrollBar().value() == self._song_at:
            self._to_song.start()

    # -- the list ----------------------------------------------------------------------------

    def refresh(self, *, at: int | None = None) -> None:
        """Read the list again; the newest request wins. ``at``: the place in the list to show
        then; without it the song shown stays."""

        if self._closed:
            return
        if at is not None:
            self._goto = at
        place = self._offset if self._goto is None else self._goto
        chip = self.chips.value()
        arguments: Document = {
            "limit": _PAGE,
            "offset": max(0, place - place % _PAGE),
            "state": chip if chip in _DECIDED else "new",
            "reasons": [self.reason.currentData()] if self.reason.currentData() else [],
            "confidences": [chip] if chip in CONFIDENCE_NAMES else [],
        }
        factory = self._factory

        def start() -> None:
            self._reader.start("list", lambda _progress: factory().invoke(FINDINGS, arguments))

        self._reader.replace_when_idle(start)

    @Slot(str, object)
    def _show_page(self, _phase: str, result: Document) -> None:
        if self._closed or self._decider.busy or self._decisions:
            # A decision made since this was asked for: the list is read again after it.
            return
        total, offset = int(result["total"]), int(result["offset"])
        if offset and offset >= total:
            self.refresh(at=max(0, total - 1))
            return
        goto, self._goto = self._goto, None
        shown = None if self._current is None else self._current["id"]
        self._items, self._offset, self._total = list(result["items"]), offset, total
        self._state = str(result["state"])
        self._measured = int(result["measured_files"])
        self._unreadable = int(result["unreadable_files"])
        self._list_read.start()
        self._marks.follow(self._items)
        self._show_counts(result["counts"])
        self._show_scopes()
        self._listed, self._empty_text = result, ""
        self._say_away("library", result)
        near = self._row if goto is None else goto - offset
        at = (
            next((row for row, item in enumerate(self._items) if item["id"] == shown), None)
            if goto is None
            else None
        )
        self._row = max(0, min(near, len(self._items) - 1)) if at is None else at
        self._show_song()
        self._update()

    @Slot(str, str)
    def _list_failed(self, _phase: str, message: str) -> None:
        self._list_read.start()
        self._items, self._total, self._row, self._goto = [], 0, 0, None
        self._found, self._listed, self._empty_text = {}, {}, message
        self._show_song()
        self._update()

    def _show_counts(self, counts: Mapping[str, Mapping[str, int]]) -> None:
        sure = {key: int(counts["confidences"].get(key, 0)) for key in CONFIDENCE_NAMES}
        if self._state == "new":
            self._found = sure
        chips = {value: count for value, _text in _CHIPS if (count := self.chips.count(value))}
        chips[self._state] = sum(sure.values())
        if self._state == "new":
            chips.update(sure)
        self.chips.set_counts(chips)
        for index, (label, key) in enumerate(_REASON_CHOICES):
            number = counts["reasons"].get(key, 0) if key else 0
            self.reason.setItemText(
                index, words.AUDIO_TRIM_FILTER_COUNT(label=label(), n=number) if number else label()
            )

    def _why_empty(self) -> str:
        """Why no song is shown. "Nothing to trim" only when each file got an answer."""

        result = self._listed
        if self._empty_text or not result:
            return self._empty_text
        looking = not self._trimming and self._run.get("status") in _ACTIVE | _RESUMABLE
        left = self._left_open()
        if not (result["measured_files"] or left):
            if looking:
                return _NOTHING_YET()
            return words.TRIM_NONE_READ() if self._look_attempted() else _NOT_LOOKED()
        if sum(result["counts"]["confidences"].values()):
            return words.AUDIO_TRIM_FILTERED()
        if result["state"] == "dismissed":
            return words.AUDIO_TRIM_NOT_DISMISSED()
        if result["state"] == "trimmed":
            return words.AUDIO_TRIM_NOT_TRIMMED()
        read = words.AUDIO_TRIM_FILES_READ(n=int(result["measured_files"]))
        if looking or not left:
            return (words.AUDIO_TRIM_PENDING() if looking else words.AUDIO_TRIM_NO_CUT()) + read
        return f"{words.AUDIO_TRIM_PENDING()}{read} {left.words()}."

    def _look_attempted(self) -> bool:
        return self._looked_at is not None or bool(self._run and not self._trimming)

    def _left_open(self) -> LeftOpen:
        """The files that the looks got no answer for: they could not be reached or read, or they
        changed. The songs left alone on purpose are not among them. Once there was a look, the
        files that the last scan could not reach are: no look opens them."""

        left = left_open(self._unread, self._unreadable)
        away = int(self._listed.get("out_of_reach_count") or 0)
        if not away or not (self._measured or left):
            return left
        away = max(away, self._unread.get("unreachable", 0))
        return left_open({**self._unread, "unreachable": away}, self._unreadable)

    @Slot()
    def _count_away(self, *_args: object) -> None:
        """Before a look: the files of the scope that it can't open. The list's answer has the
        numbers of the whole Library; the chosen tracks are counted off the window's thread."""

        scope, selected, factory = self.scope_cards.value(), self._selected, self._session_factory
        self._say_away(scope, self._listed if scope == "library" else {})
        if scope != "paths" or not selected or factory is None:
            return

        def count(_progress: Progress) -> tuple[tuple[Path, ...], Document]:
            with factory() as session:
                return selected, left_out_files(session, tracks=selected).document()

        def start() -> None:
            self._counter.start("away", count)

        self._counter.replace_when_idle(start)

    @Slot(str, object)
    def _show_away(self, _phase: str, result: tuple[tuple[Path, ...], Document]) -> None:
        selected, numbers = result
        if not self._closed and selected == self._selected:
            self._say_away("paths", numbers)

    def _say_away(self, scope: str, numbers: Mapping[str, Any]) -> None:
        if scope == self.scope_cards.value():
            said = (words.TRIM_COVERAGE(), away_text(numbers))
            self.coverage.show_text("\n".join(part for part in said if part))

    # -- the song that is shown --------------------------------------------------------------

    @property
    def place(self) -> int:
        """Which song of the list is shown, from 1; 0 when there is none."""

        return self._offset + self._row + 1 if self._items else 0

    def step(self, by: int) -> None:
        """To the next song, or back to the one before it."""

        place = self.place - 1 + by
        if not self._items or place < 0:
            return
        if place >= self._total:
            self.detail.say(words.TRIM_SAME_END())
            self._said.append(words.TRIM_SAME_END())
            self._speak()
            return
        self.detail.say("")
        self._moved_on = True
        if self._offset <= place < self._offset + len(self._items):
            self._row = place - self._offset
            self._show_song()
            self._update()
        else:
            self.refresh(at=place)

    def _show_song(self) -> None:
        self._choose(self._items[self._row] if self._items else None)
        self.detail.show_place(self.place, self._total)

    def _places(self, item: Finding) -> dict[Side, float | None]:
        return {side: self._cuts.place(item, side) for side in _SIDES}

    def _moved(self, item: Finding) -> dict[Side, bool]:
        return {side: self._cuts.moved(item, side) for side in _SIDES}

    def _choose(self, item: Document | None) -> None:
        """Show a song. Its sound is read once the songs are listened to."""

        if self._view != "listen":
            self._reading_sound.set()
            self._current = item
            self._heard = None
            return
        if item is not None and self._heard is not None and item == self._current:
            # The same song from a new reading of the list: what it shows stays.
            self._current = item
            return
        self._reading_sound.set()
        if self._current is not None and (item is None or item["id"] != self._current["id"]):
            self._stop_playing()
        focus = QApplication.focusWidget()
        held = inside(self.detail, focus) or self._lost_focus
        self._current = item
        if item is None:
            self._sound.discard()
            self._heard = None
            self._lost_focus = held
            self.detail.clear(
                words.AUDIO_TRIM_READING() if self._reader.busy else self._why_empty()
            )
            return
        self._heard = item["id"]
        self.detail.show_finding(
            item, self._places(item), self._moved(item), chosen=self._cuts.chosen(item)
        )
        gone = focus is None or not (focus.isEnabled() and focus.isVisible())
        if held and (self._lost_focus or gone or isinstance(focus, TrimWaveform)):
            self.detail.take_focus()
        self._lost_focus = False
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
        if item is None or item["id"] != outcome[0] or self._closed or self._view != "listen":
            return
        self.detail.show_sound(
            outcome[1],
            self._places(item),
            {side: self._cuts.proposed(item, side) for side in _SIDES},
            self._moved(item),
        )

    @Slot(str, str)
    def _sound_failed(self, _phase: str, message: str) -> None:
        self.detail.show_sound_problem(notice(message))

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
        """A mark is for a cut: without one there is nothing to trim."""

        if item in self._marks and self._cuts.request(item) is None:
            self._marks.drop(str(item["path"]))
        self._update()

    @Slot(float, float)
    def _play(self, start: float, seconds: float) -> None:
        if self._current is not None:
            self.play_requested.emit(Path(self._current["path"]), start, seconds)

    def _stop_playing(self) -> None:
        if self.detail.playing:
            self.stop_requested.emit()

    def _show_copies(self) -> None:
        item = self._current
        if item is not None and item["other_copy"]:
            self.library_requested.emit(
                (Path(item["path"]), Path(item["other_copy"])), song_name(item)
            )

    def set_playback(self, message: str, active: bool) -> None:
        """What the player does with a song of this page; nothing while it plays another one."""

        if self.detail.playing != active or self.detail.playback.text() != message:
            self.detail.set_playback(message, active=active)
            self.fit_body.start()

    # -- deciding ----------------------------------------------------------------------------

    def keyPressEvent(self, event: QKeyEvent) -> None:
        """The keys of the song that is shown. A key reaches the page only when the part with the
        focus has no use for it, so typing in a field never decides anything."""

        if self._view == "listen" and self._key_pressed(event):
            event.accept()
            return
        super().keyPressEvent(event)

    def _key_pressed(self, event: QKeyEvent) -> bool:
        focus = QApplication.focusWidget()
        if (
            event.modifiers() != Qt.KeyboardModifier.NoModifier
            or text_input_has_focus(focus)
            or isinstance(focus, QComboBox)
            or self._current is None
        ):
            return False
        if event.key() == Qt.Key.Key_Space:
            if not event.isAutoRepeat():
                self._play_or_stop()
            return True
        steps = {KEYS["next"]: 1, KEYS["previous"]: -1}
        letter = event.text().upper()
        if letter in steps:
            self.step(steps[letter])
            return True
        actions: dict[str, Callable[[], None]] = {
            KEYS["mark"]: self.mark,
            KEYS["keep"]: self.keep,
            KEYS["skip"]: lambda: self.step(1),
            KEYS["unmark"]: self.unmark,
        }
        action = actions.get(letter)
        # A key that is held down decides about one song only.
        if action is not None and not event.isAutoRepeat():
            action()
        return action is not None

    def _play_or_stop(self) -> None:
        edge = self.detail.first_cut()
        if self.detail.playing:
            self.stop_requested.emit()
        elif edge is not None:
            edge.play_removed()

    def _why_no_mark(self, item: Finding) -> str:
        """Why this song can't be marked to trim; "" when it can."""

        if item["state"] != "new":
            return words.TRIM_MARK_DONE()
        if item.get("request") is not None and self._cuts.waits(item):
            return words.TRIM_MARK_WAITS()
        return "" if self._cuts.request(item) is not None else words.TRIM_MARK_NOTHING()

    def mark(self) -> None:
        """Into the next trim, and on to the next song. Nothing is written."""

        item = self._current
        if item is None:
            return
        if why := self._why_no_mark(item):
            self.detail.say(why)
            self._said = [why]
            self._speak()
            self.fit_body.start()
            return
        self._marks.add(item)
        self._said = [words.TRIM_MARKED()]
        self.step(1)
        self._update()

    def unmark(self) -> None:
        item = self._current
        if item is not None and item in self._marks:
            self._marks.drop(str(item["path"]))
            left = len(self._marks)
            self._said = [words.TRIM_COUNT_MARKED(n=left) if left else words.TRIM_NONE_MARKED()]
            self._update()

    def _clear_marks(self) -> None:
        self._marks.clear()
        self._update()

    def _shown_id(self) -> object:
        return None if self._current is None else self._current["id"]

    def keep(self) -> None:
        """Leave the song as it is, for good; or, for one that was, put it back among the songs
        to decide. The next song shows at once, and the decision is written meanwhile."""

        item = self._current
        if item is None or item["state"] == "trimmed":
            return
        name = self.detail.keep_button.text()
        if self.write_refused("trim songs", self.keep, name, self._shown_id):
            return
        restore = item["state"] == "dismissed"
        self._marks.drop(str(item["path"]))
        (self._kept.discard if restore else self._kept.add)(int(item["id"]))
        self._last_kept = None if restore else item
        label = words.TRIM_RETURNS if restore else words.TRIM_KEEPS
        self.detail.say(label(song=song_name(item)), can_take_back=not restore)
        self._said, self._moved_on = [label(song=song_name(item))], True
        del self._items[self._row]
        self._total -= 1
        if self._row >= len(self._items):
            self._goto = self.place - 1 if self._offset + self._row < self._total else None
            self._row = max(0, len(self._items) - 1)
        self._decide(int(item["id"]), restore)
        if self._goto is None:
            self._show_song()
        else:
            self._choose(None)
        self._update()

    def _take_back(self) -> None:
        item = self._last_kept
        if item is None or self.write_refused(
            "trim songs", self._take_back, words.TRIM_TAKE_BACK(), lambda: self._last_kept
        ):
            return
        self._last_kept = None
        self._kept.discard(int(item["id"]))
        self.detail.say(words.TRIM_RETURNS(song=song_name(item)))
        self._said = [words.TRIM_RETURNS(song=song_name(item))]
        self._speak()
        self._decide(int(item["id"]), True)

    def _decide(self, finding: int, restore: bool) -> None:
        self._decisions.append((finding, restore))
        self._write_decisions()

    def _write_decisions(self) -> None:
        """Write down the decisions that wait, those of one kind at once."""

        if self._decider.busy or not self._decisions or self._closed:
            return
        restore = self._decisions[0][1]
        ids: list[int] = []
        while self._decisions and self._decisions[0][1] == restore:
            ids.append(self._decisions.pop(0)[0])
        factory, arguments = self._factory, {"ids": ids, "restore": restore}
        self._decider.start("dismiss", lambda _progress: factory().invoke(DISMISS, arguments))

    @Slot(str, object)
    def _decided(self, _phase: str, _result: Document) -> None:
        if self._decisions:
            self._write_decisions()
        elif not self._closed:
            self.refresh()

    @Slot(str, str)
    def _not_decided(self, _phase: str, message: str) -> None:
        if self._closed:
            return
        self._decisions.clear()
        self._kept.clear()
        self._last_kept = None
        self.detail.say("")
        self.say(notice(message), "danger")
        self.refresh()

    def _mark_sure(self) -> None:
        """Mark every song that only loses exact silence, also on the pages not read yet."""

        if self._asked():
            return
        if not (self._decider.busy or self._decisions):
            # Every decision is written down, so this reading knows them all.
            self._kept.clear()
        self._task("sure", lambda service: {"items": sure_songs(service)})

    def _sure_read(self, found: Sequence[Document]) -> None:
        # A song that was kept a moment before, or meanwhile, can still be among them.
        found = [item for item in found if int(item["id"]) not in self._kept]
        marked = sum(self._marks.add(item) for item in found)
        waiting = sum(self._cuts.waits(item) for item in found)
        parts = [words.TRIM_SURE_MARKED(n=marked)]
        if waiting:
            parts.append(words.TRIM_SURE_LEFT(n=waiting))
        self.say(" ".join(parts), "ok")

    # -- looking -----------------------------------------------------------------------------

    def _look_again(self) -> None:
        item = self._current
        if item is None or self.write_refused(
            "trim songs", self._look_again, words.TRIM_AGAIN(), self._shown_id
        ):
            return
        self._look({"paths": [str(item["path"])], "again": True})

    def _find(self) -> None:
        scope = self.scope_cards.value()
        if scope == "unreadable":
            self._look({"only_unreadable": True})
            return
        selected = scope == "paths"
        if selected and (not self._selected or len(self._selected) != self._selection_count):
            self.say(words.AUDIO_TRIM_CHOOSE())
            return
        arguments: Document = {"paths": [str(path) for path in self._selected]} if selected else {}
        if selected and self.read_again.isChecked():
            arguments["again"] = True
        self._look(arguments)

    def _look(self, arguments: Document | Callable[[ToolService], Document]) -> None:
        """Start a look. ``arguments`` may be asked of the service first."""

        paused = ""
        if self._run.get("status") in _RESUMABLE and not self._trimming:
            choice = run_start_choice(self, _LOOKING(), self._run, unit="files")
            if choice == "continue":
                self._continue()
            if choice != "start_over":
                return
            paused = str(self._run.get("run_id") or "")

        def submit(service: ToolService) -> Document:
            if paused:
                stop_run(service, paused, "cancel")
            given = arguments(service) if callable(arguments) else arguments
            return start_run(service, FIND, given)

        self.say("")
        self._task("look", submit, doing=words.AUDIO_TRIM_STARTING_RUN())

    # -- trimming ----------------------------------------------------------------------------

    def _marked_paths(self) -> tuple[str, ...]:
        return tuple(str(item["path"]) for item in self._marks.songs())

    def _preview(self) -> None:
        """Preview all marked songs with their current cuts."""

        marked = (self._requested(item) for item in self._marks.songs())
        songs = [song for song in marked if song is not None]
        if songs and not self._asked():
            self._trimmed_songs, self._left = songs, {}
            self._later, self._earlier = {}, []
            self._check(songs)

    def _requested(self, item: Finding | None) -> Document | None:
        """A marked song with the request for its cut as it is now; None when it is not marked, or
        nothing would be cut from it."""

        request = None if item is None else self._cuts.request(item)
        if item is None or request is None:
            return None
        return {**self._as_cut(item), "request": request}

    def _go_on(self) -> None:
        """Continue a paused trim with the songs whose turn has not come, as they are marked
        now."""

        waiting = {normcase(row.path) for row in self.results.rows if row.waits}
        self._later = {}
        songs = []
        for index, song in enumerate(self._trimmed_songs):
            path = str(song["path"])
            if normcase(path) not in waiting:
                continue
            if (now := self._requested(self._marks.at(path))) is None:
                self._left[path] = words.TRIM_LEFT_UNMARKED()
                continue
            self._trimmed_songs[index] = now
            songs.append(now)
        paused_run = str(self._run.get("run_id") or "")
        if songs:
            self._check(songs, paused_run)
        else:
            self._nothing_to_trim(paused_run)

    def _check(self, songs: list[Document], paused_run: str = "") -> None:
        """Ask the trim tool what it would do; :meth:`_ask` shows the answer. A paused trim goes
        on the same way: the songs may have changed since, and the finished ones are left out."""

        asked = [item["request"] for item in songs]
        trimmer, step = self._trimmer, StepStop()
        self._step = step
        self.say("")
        self._followed(
            "preview",
            lambda service, progress: {
                **trimmer(service).preview(asked, step.controls(progress)),
                "requests": asked,
                "songs": songs,
                "paused_run": paused_run,
            },
            words.AUDIO_TRIM_CHECKING(n=len(asked)),
        )

    def _as_cut(self, item: Finding) -> Document:
        """The song for the confirmation. How much of it lies under the other song's crossfade
        is known for BeatNeat's own cut only."""

        moved = {f"overlap_{side}_seconds": 0.0 for side in _SIDES if self._cuts.moved(item, side)}
        return {**item, **moved}

    def _ask(self, preview: Document) -> None:
        """The preview in the confirmation every write has; nothing is written before its yes."""

        items = preview["items"]
        paused_run = str(preview.get("paused_run") or "")
        if preview.get("cancelled"):
            self.say(words.AUDIO_LEVEL_PAUSED() if paused_run else words.AUDIO_TRIM_NOTHING())
            return
        ready = [item for item in items if item["status"] == "ready"]
        if not ready and (why := about_settings(items)):
            # It says nothing about the songs, so their marks stay.
            self._nothing_to_trim(paused_run, why)
            return
        self._leave_out(items, paused_run)
        paths = {str(item["path"]) for item in ready}
        checked = [song for song in preview["songs"] if str(song["path"]) in paths]
        if changed := self._changed_since(checked):
            # What the person decided while the songs were checked holds. A confirmation is for
            # exactly the songs and cuts that were checked, so the others are checked once more.
            for path, why in changed.items():
                marked = paused_run and self._requested(self._marks.at(path)) is not None
                (self._later if marked else self._left)[path] = why
            rest = [song for song in checked if str(song["path"]) not in changed]
            if rest:
                self._check(rest, paused_run)
            else:
                self._nothing_to_trim(paused_run)
            return
        if not ready or not preview.get("confirmation_id"):
            self._nothing_to_trim(paused_run)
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
                        to_hear(unsure) if len(ready) > 1 else "",
                        players(ready),
                    )
                    if part
                ),
                tuple(
                    row
                    for item in ready
                    for row in change_rows(item, songs.get(str(item["path"]), {}))
                ),
                (
                    words.AUDIO_TRIM_COMPARE_AUDIO(),
                    words.AUDIO_TRIM_BACKUP(),
                    words.AUDIO_TRIM_PROMOTE(),
                ),
                confirm_label=words.AUDIO_TRIM_CONFIRM_LABEL(n=count),
                problems=tuple(named({**self._left, **self._later})),
                unchanged=(
                    words.AUDIO_TRIM_OTHER_TAGS() if tags else words.AUDIO_TRIM_TAGS(),
                    words.AUDIO_TRIM_COVERS(),
                    words.AUDIO_TRIM_NAMES(),
                ),
                reversibility=words.AUDIO_TRIM_ORIGINAL(),
                can_undo=True,
            ).for_files(item["path"] for item in ready),
        )
        if self._closed:
            return
        if not yes:
            lead = words.AUDIO_LEVEL_PAUSED() if paused_run else words.AUDIO_TRIM_NOTHING()
            self._say_left([lead])
            return
        self._shown_before = self.results.rows
        self._left.update(self._later)
        self._show_trim(paused_run)
        # A file that plays can't be replaced.
        self._stop_playing()
        self._view = "results"
        trimmer, requests = self._trimmer, preview["requests"]
        agreed = {str(item["path"]) for item in ready}
        self._agreed = [request for request in requests if str(request["path"]) in agreed]
        confirmation = str(preview["confirmation_id"])
        self._task(
            "trim",
            lambda service: trimmer(service).trim(requests, confirmation, paused_run),
            doing=words.AUDIO_TRIM_START_TRIM(),
            writes=True,
        )

    def _leave_out(self, items: Sequence[Document], paused_run: str) -> None:
        """Take the mark off each song that the trim tool leaves out, so that the marked songs
        after it get their turn, and keep the reason. 0.9.10: a song of a paused trim that may be
        trimmed later keeps its mark."""

        before: list[str] = []
        for item in items:
            path = str(item["path"])
            if item["status"] == "ready":
                continue
            if paused_run and can_wait(item):
                self._later[path] = refusal(item) or words.AUDIO_TRIM_REFUSED()
                continue
            self._marks.drop(path)
            if paused_run and item.get("reason") == "already_trimmed":
                # Done before the pause, and not left out.
                before.append(path)
            elif item["status"] == "refused":
                self._left[path] = refusal(item) or words.AUDIO_TRIM_REFUSED()
            else:
                self._left[path] = refusal(item) or words.TRIM_LEFT_DONE()
        if before:
            self.results.tell(dict.fromkeys(before, words.AUDIO_TRIM_TRIMMED()), changed=before)

    def _changed_since(self, songs: Sequence[Document]) -> dict[str, str]:
        """The songs whose mark or cut is not the one that was checked, each with what the person
        did meanwhile."""

        changed = dict[str, str]()
        for song in songs:
            path = str(song["path"])
            marked = self._requested(self._marks.at(path))
            if marked is None:
                changed[path] = words.TRIM_LEFT_UNMARKED()
            elif marked["request"] != song["request"]:
                changed[path] = words.TRIM_LEFT_MOVED()
        return changed

    def _say_left(self, parts: Sequence[str], tone: Tone = "neutral") -> None:
        """Say it, and name the songs that were left out."""

        left = named({**self._left, **self._later})
        more = len(left) - _NAMED
        extra = [words.TRIM_LEFT_MORE(n=more)] if more > 0 else []
        self.say(" ".join([*parts, *left[:_NAMED], *extra]), tone)
        self.problems.setText("\n".join(left))
        self.outcome.set_log(more > 0)

    def _nothing_to_trim(self, paused_run: str, why: str = "") -> None:
        """No song can be trimmed: say why for each, and end the trim that was paused. ``why``:
        what the settings lack. 0.9.10: a paused trim ends only when none of its songs can be
        trimmed later either."""

        if paused_run and (why or self._later):
            self._still_waits(why)
            return
        lead = words.AUDIO_TRIM_NO_MORE() if paused_run else words.AUDIO_TRIM_NOTHING()
        if why:
            self.say(f"{lead} {why}", "danger")
        elif self._left:
            self._say_left([lead], "danger")
        else:
            self.say(f"{lead} {words.AUDIO_TRIM_UNNECESSARY()}", "danger")
        if paused_run:
            self._send_cancel()
        self._update()

    def _still_waits(self, why: str) -> None:
        """A paused trim can't go on now: say why. Its songs keep their marks and wait, so that the
        next Continue asks for them again."""

        self.results.tell({path: left_out(reason) for path, reason in self._left.items()})
        lines = named(self._later)
        if not why:
            many = len(lines) > 1
            why = words.AUDIO_TRIM_REFUSALS(n=len(lines), first=lines[0]) if many else lines[0]
        self.say(words.AUDIO_TRIM_STILL_WAITS(why=why), "danger")
        self.problems.setText("\n".join((*named(self._left), *lines)))
        self.outcome.set_log(len(lines) > 1)
        self.focus_result()
        self._update()

    def _show_trim(self, paused_run: str) -> None:
        """The songs of this trim as they were asked for, before the first one is done. A trim
        that goes on after a pause keeps what became of the others."""

        rows = {normcase(row.path): row for row in (self.results.rows if paused_run else ())}
        for song in self._trimmed_songs:
            path = str(song["path"])
            row = rows.get(normcase(path))
            if row is None or row.waits:
                why = left_out(self._left[path]) if path in self._left else None
                rows[normcase(path)] = trim_row(song, CutBook(), why)
        self.results.show_rows(list(rows.values()))

    def _undo(self) -> None:
        runs = list(self._undo_runs)
        if not runs or self._asked():
            return
        yes = self._confirm(
            self,
            WriteConfirmationSpec(
                undo_title(self._undo_count),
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
            ).for_files(self._undo_paths, undo=True),
        )
        if yes and not self._closed:
            trimmer, step = self._trimmer, StepStop()
            self._step = step
            self.say("")
            self._stop_playing()
            self._followed(
                "undo",
                lambda service, progress: trimmer(service).undo(runs, step.controls(progress)),
                words.AUDIO_TRIM_RESTORING(),
                writes=True,
            )

    # -- calls and runs ----------------------------------------------------------------------

    def _task(
        self,
        phase: str,
        action: Callable[[ToolService], Document],
        *,
        doing: str = "",
        writes: bool = False,
    ) -> None:
        self._followed(phase, lambda service, _progress: action(service), doing, writes=writes)

    def _followed(
        self,
        phase: str,
        action: Callable[[ToolService, Progress], Document],
        doing: str,
        *,
        writes: bool = False,
    ) -> None:
        """One call off the window's thread. ``doing``: what the person waits for, in words."""

        service, factory = self._service, self._factory

        def work(progress: Progress) -> tuple[ToolService, Document]:
            active = service or factory()
            return active, action(active, progress)

        def start() -> None:
            self._work.start(phase, work)

        self._doing, self._doing_writes = doing, writes
        if self._work.busy and self._work.phase in _QUIET:
            # What a person asks for goes before the next look at the run.
            self._work.replace_when_idle(start)
        else:
            start()

    @Slot(str, int, int, str)
    def _step_progress(self, phase: str, done: int, total: int, text: str) -> None:
        """How far the check or the Undo is, song by song."""

        if phase not in {"preview", "undo"} or not total:
            return
        self.run_line.progress_bar.setRange(0, total)
        self.run_line.progress_bar.setValue(done)
        line = run_line(done, total, unit="songs")
        self.run_line.progress_label.setText(f"{line} · {text}" if done < total else line)

    @Slot(str, object)
    def _finished(self, phase: str, outcome: tuple[ToolService, Document]) -> None:
        if self._closed:
            return
        self._service, result = outcome
        self._answered = True
        if result.get(FROM_DATABASE):
            # Its server is gone: the next call looks for the one that writes now.
            self._service = None
        if phase in {"look", "trim"}:
            self._trimming = phase == "trim"
            self._undo_runs = [] if self._trimming else self._undo_runs
        if phase in {"look", "trim", "run", "poll"}:
            self._follow(result)
        elif phase in {"last", "ended"}:
            self._looked_at = when(result.get("looked_at")) or self._looked_at
            if "unread" in result:
                self._unread, self._ask_unread = result["unread"], False
            if phase == "ended":
                self._broke_off(result)
            else:
                self._tell_stopped(result["told"])
                self._tell_undone(result["now"])
            # 0.9.10: a trim that waits for Continue keeps its place; a look goes on after it.
            if result["look"] and not (self._trimming and self._working()):
                self._follow(result["look"], quiet=True)
        elif phase == "open":
            self._tell_interrupted(result)
        elif phase == "reopen":
            self._tell_stopped(result["open"])
            self._follow_undo_paths(result["now"])
            self._tell_results_back(result["now"])
        elif phase == "preview":
            self._ask(result)
        elif phase == "undo":
            self._undone(result)
        elif phase == "sure":
            self._sure_read(result["items"])
        self._update()

    @Slot(str, str)
    def _failed(self, phase: str, message: str) -> None:
        if self._closed:
            return
        if isinstance(self._service, ToolServerService):
            # The next call looks for the server again: it can have been started again since.
            self._service = None
        if phase == "poll":
            # One missed look at a run that goes on is not its end.
            return
        waits = phase == "trim" and self._trimming and self._run.get("status") in _RESUMABLE
        if phase not in {"last", "ended", "open", "reopen"}:
            said = notice(message)
            self.say(words.AUDIO_TRIM_STILL_WAITS(why=said) if waits else said, "danger")
            self.focus_result()
        if waits:
            # 0.9.10: Continue did not start it, so its songs wait as before.
            self.results.show_rows(self._shown_before)
            for path in self._later:
                self._left.pop(path, None)
            self._update()
            return
        if phase in {"trim", "ended"}:
            # The start may have arrived all the same, or the journal could not be read, so
            # nothing is said about the songs.
            self.results.tell({}, waiting=words.TRIM_RESULT_SEE())
        if phase in {"trim", "undo"}:
            self._ask_last()
        self._update()

    def _follow(self, run: Document, *, quiet: bool = False) -> None:
        """Show an operation run's state; ask again while it goes on. ``quiet``: a run that the
        page found when it opened; what was said last stays."""

        self._run = run
        state = str(run.get("status") or "")
        if state in _ACTIVE:
            self._timer.start()
            if not (self._trimming or self._reader.busy) and (
                not self._list_read.isValid() or self._list_read.hasExpired(_LIST_EVERY_MS)
            ):
                self.refresh()
            return
        self._timer.stop()
        problem = run.get("error") or {}
        error = str(problem.get("message") or "")
        if state in _RESUMABLE:
            # What was found until now is kept, and shown.
            self.refresh()
            if self._trimming:
                self._tell_songs(trimmed_parts(run))
                if state == "interrupted":
                    # It left no result: the journal knows what became of its songs.
                    self._task("open", lambda service: unfinished_trims(service, run))
            return
        parts = self._parts(run) if self._trimming else []
        if self._trimming and state == "cancelled" and not parts:
            # Before its first song, or after a stop that left no result.
            self._ended(run, words.AUDIO_TRIM_WAS_CANCELLED(), refused=False)
        elif self._trimming and state in {"failed", "refused"}:
            self._ended(run, plain(error), refused=problem.get("error") == "refused")
        elif self._trimming:
            self._trimmed(state, parts, error)
        else:
            self._unread = left_unread(self._unread, run)
            self._look_ended(state, run, error)
            self._looked_at = when(run.get("finished_at")) or self._looked_at
            self.refresh()
        if not quiet:
            self.focus_result()

    def _look_ended(self, state: str, run: Document, error: str) -> None:
        result = run.get("result") or {}
        wrong = state in {"failed", "refused"}
        well = state == "completed" and not unread_of(run)
        said = looked(state, result, error)
        if result:
            said = words.TRIM_THIS_CHECK(result=said)
        self.say(said, "danger" if wrong else "ok" if well else "neutral")
        problems = problems_of(result)
        self.problems.setText("\n".join(f"{name}: {message}" for name, message in problems))
        self.outcome.set_log(bool(problems))

    def say(
        self,
        text: str,
        tone: Tone = "neutral",
        actions: Sequence[tuple[str, Callable[[], object]]] = (),
    ) -> None:
        super().say(text, tone, actions)
        self.outcome.set_log(False)

    def _progress_text(self, state: str, progress: Document) -> str:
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
        elif state in _RUN_TEXT:
            error = str((self._run.get("error") or {}).get("message") or "")
            text = (error if state in _RESUMABLE else "") or _RUN_TEXT[state]()
        else:
            text = line
        if isinstance(self._service, ToolServerService) and state in _ACTIVE:
            return " · ".join(part for part in (words.HOME_RUNNING_SERVER(), text) if part)
        return text

    def _tell_songs(self, results: Sequence[Document], *, waiting: str | None = None) -> None:
        """What became of each song, in the table and for its mark. Only a song whose turn never
        came keeps it: one that failed would stand before the others in every trim."""

        told: dict[str, str] = {}
        changed: list[str] = []
        for item in (song for result in results for song in result.get("results") or ()):
            path, state = str(item.get("path") or ""), item.get("state")
            if state == "REPAIRED":
                told[path] = words.AUDIO_TRIM_TRIMMED()
                changed.append(path)
                self._marks.drop(path)
            elif state in _UNFINISHED:
                told[path] = words.TRIM_RESULT_OPEN()
                changed.append(path)
                self._marks.drop(path)
            elif state == "FAILED":
                why = str(item.get("error") or "").rstrip(".")
                told[path] = words.TRIM_RESULT_FAILED(why=why)
                self._marks.drop(path)
        self.results.tell(told, waiting=waiting, changed=changed)

    def _parts(self, run: Document) -> list[Document]:
        """The results of a trim, oldest first, with the ones of the interrupted trim that it
        continues."""

        parts = (*self._earlier, *trimmed_parts(run))
        return list({str(part["run_id"]): part for part in parts}.values())

    def _tell_interrupted(self, told: Document) -> None:
        """0.9.10: the songs of an interrupted trim as the journal has them, and which trims are
        open. The songs that it did not change wait for Continue."""

        self._tell_stopped({**told, "run_id": ""})
        if not (told["run_id"] and told["run_id"] == self._run.get("run_id")):
            return
        self._earlier = self._parts({"segments": [{"result": part} for part in told["parts"]]})
        self._tell_songs(told["parts"])
        self.results.tell(
            {
                path: words.TRIM_RESULT_BACK()
                for path, stands in told["songs"].items()
                if stands == "back"
            }
        )

    def _tell_results_back(self, now: Mapping[str, Any]) -> None:
        """The songs of the table that have their originals back since."""

        still = {normcase(str(path)) for path in now.get("paths") or ()}
        self.results.tell(
            {
                row.path: words.TRIM_RESULT_BACK()
                for row in self.results.rows
                if row.changed and normcase(row.path) not in still
            }
        )

    def _trimmed(self, state: str, results: Sequence[Document], error: str) -> None:
        done = sum(int(result.get("repaired_count") or 0) for result in results)
        songs = [item for result in results for item in result.get("results") or ()]
        failed = [item for item in songs if item.get("state") == "FAILED"]
        waiting = [item for item in songs if item.get("state") in _UNFINISHED]
        self._can_undo(results)
        self._tell_songs(results, waiting=words.TRIM_RESULT_SAME())
        parts = [words.AUDIO_TRIM_TRIMMED_COUNT(n=done)] if done else []
        if failed:
            # A trim fails only when the original was seen at its place.
            why = notice(str(failed[0].get("error") or "")).rstrip(".")
            parts.append(words.AUDIO_TRIM_FAILED(n=len(failed), why=why))
        if waiting:
            parts.append(words.AUDIO_TRIM_UNFINISHED(n=len(waiting)))
        parts.extend(to_scan(songs))
        left = named(self._left)
        if left:
            parts.extend((words.AUDIO_TRIM_LEFT_OUT(n=len(left)), *left[:_NAMED]))
        if len(left) > _NAMED:
            parts.append(words.TRIM_LEFT_MORE(n=len(left) - _NAMED))
        if state == "cancelled":
            parts.insert(0, words.AUDIO_TRIM_CANCELLED())
        if done:
            parts.append(words.TRIM_BACKUPS())
        actions: list[tuple[str, Callable[[], object]]] = []
        if done or waiting:
            actions.append((words.TRIM_SEE_ACTIVITY(), self.activity_requested.emit))
        if sum(self._found.values()) > done:
            actions.append((words.TRIM_GO_ON(), self.listen))
        self.say(
            " ".join(parts) or error or words.AUDIO_TRIM_NOTHING(),
            "danger" if failed or waiting or not done else "neutral" if left else "ok",
            actions,
        )
        self.outcome.show_files(
            (item.get("path") for item in songs if item.get("state") == "REPAIRED"),
            undo=bool(self._undo_runs),
        )
        self.refresh()
        if done or waiting:
            self.wrote.emit()
        # A look that was paused for this trim can go on now.
        self._trimming, self._run = False, {}
        self._ask_last()

    def _can_undo(self, results: Sequence[Document]) -> None:
        """The parts of a trim that changed a song, the newest first as any Undo goes."""

        self._back = 0
        self.results.overview_button.setText(words.TRIM_OVERVIEW())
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
        self._undo_count = len(self._undo_paths)

        self._trim_paths = {
            str(item["repair_id"]): str(item["path"])
            for result in results
            for item in result.get("results") or ()
            if item.get("repair_id") and item.get("path")
        }

    def _ended(self, run: Document, error: str, *, refused: bool) -> None:
        """A trim that ended with an error, or that was refused: ask the journal what was trimmed
        before that, and the trim tool what it has against the songs now."""

        parts = self._parts(run)
        self._can_undo(parts)
        self._tell_songs(parts)
        self._trimming, self._run = False, {}
        self.say(words.AUDIO_TRIM_HALTED(why=error).strip(), "danger")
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
        told, refusals = ended["told"], ended["refusals"]
        wrote = bool(told["trimmed"] or told["half"])
        self.say(
            (words.AUDIO_TRIM_HALTED if wrote else words.AUDIO_TRIM_NO_CHANGE)(
                why=why_not(refusals) or ended["error"]
            ).strip(),
            "danger",
        )
        became: dict[str, str] = {}
        if not about_settings(refusals):
            became = {
                str(item["path"]): left_out(refusal(item))
                for item in refusals
                if item["status"] == "refused"
            }
        # The journal knows every song that the trim had in hand.
        stands: Mapping[str, str] = told.get("songs") or {}
        for path, state in stands.items():
            became[path] = {
                "repaired": words.AUDIO_TRIM_TRIMMED,
                "open": words.TRIM_RESULT_OPEN,
                "back": words.TRIM_RESULT_BACK,
            }.get(state, words.TRIM_RESULT_SAME)()
        for path in became:
            self._marks.drop(path)
        self.results.tell(
            became,
            waiting=words.TRIM_RESULT_SAME(),
            changed=[path for path, state in stands.items() if state in {"repaired", "open"}],
        )
        self._tell_stopped(told if wrote else {**told, "run_id": ""}, lead="")
        self.refresh()
        if wrote:
            self.wrote.emit()

    def _undone(self, result: Document) -> None:
        undone = undo_result(result)
        stopped = bool(result.get("cancelled"))
        if not (undone.left or stopped):
            self._undo_runs = []
            self._tell_results_back({})
        self._back = undone.back
        if undone.back:
            self.results.overview_button.setText(SOUND_TRIM_BACK())
        results = result.get("results") or ()
        parts = (
            words.AUDIO_TRIM_CANCELLED() if stopped else "",
            undone.words or words.AUDIO_TRIM_NO_UNDO(),
            *to_scan(results),
        )
        self.say(" ".join(part for part in parts if part), "danger" if undone.left else "ok")
        self.outcome.show_files(
            item.get("path") or self._trim_paths.get(str(item.get("repair_id")))
            for item in results
            if item.get("state") == "UNDONE" or item.get("restored")
        )
        self.focus_result()
        self.refresh()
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
            self._change_run("poll", look_at_run)

    def _pause(self) -> None:
        self._change_run("run", lambda service, run_id: stop_run(service, run_id, "pause"))

    def _continue(self) -> None:
        if self.write_refused(
            "trim songs",
            self._continue,
            self.continue_button.text(),
            lambda: self._run.get("run_id"),
        ):
            return
        if self._trimming:
            self._go_on()
        else:
            self._change_run("run", continue_run)

    def _cancel(self) -> None:
        if self._asked():
            # The check or the Undo, between two songs; what is done stays done.
            self._step.cancel()
            self._update()
            return
        name = _TRIMMING() if self._trimming else _LOOKING()
        unit = "songs" if self._trimming else "files"
        if confirm_run_cancel(self, name, self._run, unit=unit, writes_files=self._trimming):
            self._send_cancel()

    def _send_cancel(self) -> None:
        self._change_run("run", lambda service, run_id: stop_run(service, run_id, "cancel"))

    # -- what can be done now ----------------------------------------------------------------

    def refresh_write_access(self) -> None:
        before = self.notice.isHidden()
        super().refresh_write_access()
        if before != self.notice.isHidden():
            self._update()

    def _update(self, *_args: object) -> None:
        if self._closed:
            return
        state = self._run.get("status")
        running, paused = state in _ACTIVE, state in _RESUMABLE
        asking = self._asked()
        self._show_run_line(running=running, paused=paused, asking=asking)
        self._show_view(running=running)
        blocked = running or asking or (paused and self._trimming)
        self.find_button.setEnabled(not blocked)
        self.scope.setEnabled(not running)
        self.read_again.setVisible(self.scope_cards.value() == "paths")
        self._show_bar(running=running, paused=paused, asking=asking)
        if not self.notice.isHidden():
            self.find_button.setEnabled(False)
            self.again_action.setEnabled(False)
            self.trim_button.setEnabled(False)
            self.undo_button.setEnabled(False)
            self.continue_button.setEnabled(False)
        self._show_steps(running=running, paused=paused)
        item = self._current
        if item is not None and self._view == "listen":
            self.detail.show_decision(
                state=str(item["state"]),
                marked=item in self._marks,
                why_not=self._why_no_mark(item),
            )
        if self.job.controls.writes_files != self._trimming:
            self.job.controls = JobControls(
                pause=True, stop=True, continue_after_stop=True, writes_files=self._trimming
            )
        self.job.update(self._run)
        self.job.say_why_off(self.undo_button)
        self._speak()
        self.fit_body.start()

    def _speak(self) -> None:
        """Say the decision and the song that shows now. The list goes on by itself while the
        focus stays on a control that is the same in every song: without this nobody who can't
        see the page knows which song the next key decides."""

        if self._goto is not None or not (self._said or self._moved_on):
            return  # the next songs are still being read
        said = [*self._said, *(self.detail.song_words() if self._moved_on else ())]
        self._said, self._moved_on = [], False
        parts = [part if part[-1] in ".!?…。" else f"{part}." for part in said if part]
        if parts:
            announce(self.detail, " ".join(parts))

    def _show_run_line(self, *, running: bool, paused: bool, asking: bool) -> None:
        line = self.run_line
        step = asking and bool(self._doing) and not running
        line.setVisible(step or running or paused)
        if step:
            fresh = line.title_label.text() != self._doing
            line.set_step(self._doing, "", writes=self._doing_writes)
            if fresh:
                line.progress_bar.setRange(0, 0)
                line.progress_label.setText("")
            for button in (self.pause_button, self.continue_button):
                button.hide()
                button.setEnabled(False)
            can_stop = self._work.phase in {"preview", "undo"}
            self.cancel_button.setVisible(can_stop)
            self.cancel_button.setEnabled(can_stop and not self._step.asked())
            return
        if not (running or paused):
            line.title_label.setText("")
            for button in (self.pause_button, self.continue_button, self.cancel_button):
                button.setEnabled(False)
            return
        state, progress = str(self._run["status"]), self._run.get("progress") or {}
        line.set_step(
            _TRIMMING() if self._trimming else _LOOKING(),
            words.TRIM_NOTE() if self._trimming else words.TRIM_LOOK_NOTE(),
            writes=self._trimming,
        )
        percent = progress.get("percent")
        line.progress_bar.setRange(0, 0 if percent is None and running else 100)
        if percent is not None:
            line.progress_bar.setValue(round(float(percent)))
        line.progress_label.setText(self._progress_text(state, progress))
        controls, stopping = self._run.get("controls") or {}, progress.get("stop_requested")
        self.pause_button.setVisible(running)
        self.continue_button.setVisible(paused)
        self.cancel_button.show()
        self.pause_button.setEnabled(
            running and not asking and not stopping and bool(controls.get("pause", True))
        )
        self.continue_button.setEnabled(
            paused and not asking and bool(controls.get("resume", True))
        )
        self.cancel_button.setEnabled(not asking and stopping != "cancel")

    def _show_view(self, *, running: bool) -> None:
        overview = self._view == "overview"
        self.scope.setVisible(overview)
        self.summary.setVisible(overview)
        self.filters.setVisible(self._view == "listen")
        self.overview.setVisible(overview)
        self.detail.setVisible(self._view == "listen")
        self.results.setVisible(self._view == "results")
        self.overview.show_found(self._found, self._why_empty())
        found = sum(self._found.values())
        looking = not self._trimming and (running or self._run.get("status") in _RESUMABLE)
        left = self._left_open()
        if not (self._measured or left):
            if looking:
                headline = _NOTHING_YET()
            elif self._look_attempted():
                headline = words.TRIM_NONE_READ()
            else:
                headline = words.TOOL_PAGE_NOT_CHECKED()
            parts = [words.AUDIO_TRIM_FIND_HELP()]
        else:
            count = words.TRIM_TO_DECIDE_SO_FAR if looking else words.TRIM_TO_DECIDE
            headline = count(n=found)
            parts = [words.TRIM_LIBRARY(files=words.AUDIO_TRIM_COUNT_FILES(n=self._measured))]
            if left and not (found or looking):
                headline = left.words()
            elif left:
                parts.append(left.words())
            if self._looked_at is not None:
                parts.append(words.TRIM_LAST_LOOK(when=ago(self._looked_at)))
        self.summary.headline_label.setText(headline)
        self.summary.note_label.setText(" · ".join(parts))

    def _show_bar(self, *, running: bool, paused: bool, asking: bool) -> None:
        marked = len(self._marks)
        waiting_trim = paused and self._trimming
        self.bar.set_selection(
            words.TRIM_COUNT_MARKED(n=marked) if marked else words.TRIM_NONE_MARKED()
        )
        if running:
            why = "" if self._trimming else words.TRIM_APPLY_LOOKING()
        elif waiting_trim:
            why = words.TRIM_APPLY_PAUSED()
        else:
            why = words.TRIM_APPLY_WHY() if marked else words.TRIM_APPLY_WAITS()
        free = not (running or asking or waiting_trim)
        self.bar.set_apply(
            words.TRIM_APPLY(n=marked) if marked else words.TRIM_APPLY_NONE(),
            why,
            enabled=free and marked > 0,
        )
        sure = self._found.get("sure", 0) if self._state == "new" else 0
        self.bar.all_button.setText(words.TRIM_MARK_SURE(n=sure))
        self.bar.all_button.setAccessibleName(words.TRIM_MARK_SURE(n=sure))
        self.bar.all_button.setVisible(sure > 0 and self._view != "results")
        self.bar.all_button.setEnabled(not asking)
        self.again_action.setVisible(self._view == "listen")
        self.again_action.setEnabled(self._current is not None and self.find_button.isEnabled())
        self.clear_action.setEnabled(marked > 0)
        self.bar.more_button.setVisible(
            self._view == "listen" or (marked > 0 and self._view == "overview")
        )
        can_undo = bool(self._undo_runs)
        self.bar.done.setVisible(can_undo and self._view != "listen")
        self.undo_button.setText(words.TRIM_UNDO(n=self._undo_count))
        self.undo_button.setEnabled(can_undo and free)

    def _show_steps(self, *, running: bool, paused: bool) -> None:
        """Where the person is, with a short fact below each step."""

        looking = (running or paused) and not self._trimming
        trimming = (running or paused) and self._trimming
        found, marked = sum(self._found.values()), len(self._marks)
        left = self._left_open()
        state = words.TOOL_PAGE_FACT_PAUSED() if paused else words.TOOL_PAGE_FACT_WRITING()
        checked = (
            words.TOOL_PAGE_FACT_CHECKED(when=ago(self._looked_at))
            if self._looked_at is not None
            else ""
        )
        trimmed = self._undo_count if self._undo_runs else 0
        facts = {
            PAGE_CHECK: state if looking else checked,
            PAGE_REVIEW: words.TRIM_FACT_MARKED(n=marked)
            if marked
            else words.TOOL_PAGE_FACT_FOUND(n=found)
            if found
            else left.words()
            if left.unread_reasons.get(UNREACHABLE)
            else left.short(),
            PAGE_APPLY: state if trimming else "",
            PAGE_DONE: words.TRIM_FACT_TRIMMED(n=trimmed) if trimmed else "",
        }
        self.steps.set_facts({step: fact for step, fact in facts.items() if fact})
        if trimming:
            current = PAGE_APPLY
        elif self._view == "results":
            current = PAGE_DONE
        elif self._view == "listen":
            current = PAGE_REVIEW
        elif looking:
            current = PAGE_CHECK
        else:
            current = PAGE_REVIEW if found or left else PAGE_SCOPE
        self.steps.set_current(
            current,
            stopped=paused and self._view != "listen",
            # Not every file got an answer: neither step may be called done.
            partial=(PAGE_CHECK, PAGE_REVIEW) if left else (),
        )

    def shutdown(self) -> None:
        self._closed = True
        self._reading_sound.set()
        self._step.cancel()
        self.job.update({})
        self._timer.stop()
        for runner in (self._work, self._reader, self._counter, self._sound, self._decider):
            runner.close()


__all__ = ["AudioTrimPage"]
