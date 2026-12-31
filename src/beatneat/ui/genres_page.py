"""Tools > Tags and names > Genres: check, decide by group, repair and undo.

0.9.9: the page stands on the shared tool frame (``ToolShell``).

* **Check** makes the plan off the GUI thread (``library.genres.repair.plan``) and shows what it
  found as cards, one for each kind of fix (``genre_groups``). A tick takes a group into the
  repair. The tracks that no source can help are a card without a tick.
* **Look at** opens a group's tracks in pages (``genre_group_view``). The pane beside them says
  why a track changes and lets the person choose its genres and their order. The choices of all
  groups are kept until the next check.
* **Repair** reads the tracks of the ticked groups again (``.preview``), shows the one write
  confirmation and runs ``.execute`` in batches. **Pause** ends after the batch being written and
  keeps the rest of the confirmed repair, so the repair lets go of the Library. **Continue**
  repairs the rest with the same confirmation. **Cancel** asks first and forgets the rest. What
  was written stays, with its Undo.
* Only the groups that a repair took wait for a new check then. The others stay ready with their
  ticks and choices, and Undo makes a group ready again: the preview reads every track anyway.

0.8.22: the repair is a ``WindowJob`` (key ``genre_repair``) and joins the main window's activity
strip. It keeps running while the person uses other tools. Every batch uses the existing metadata
transaction with verified backup, journal and Undo.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cached_property
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Any, Final

from PySide6.QtCore import QObject, QSignalBlocker, QTimer, Signal, Slot
from PySide6.QtGui import QHideEvent, QResizeEvent, QShowEvent
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.job_progress import ScopeProgress
from beatneat.application.write_history_progress import watching_history
from beatneat.db.engine import SessionFactory
from beatneat.db.left_out_files import LeftOutFiles
from beatneat.domain.genre_hierarchy import HIERARCHY_SOURCE
from beatneat.domain.genre_restore import SOURCE_LABELS
from beatneat.ui import review_messages as words
from beatneat.ui import run_capacity
from beatneat.ui.action_availability import ask_at_click, report_blocker, set_action_blocker
from beatneat.ui.deferred_layout import deferred_layout_timer
from beatneat.ui.genre_group_view import GenrePane, GroupTracks
from beatneat.ui.genre_groups import GenreGroup, GroupCards, Part, read_groups
from beatneat.ui.genre_repair_text import (
    GENRE_JOINER,
    all_clear,
    backup_size,
    counts_of,
    duration_text,
    evidence_text,
    label_of,
    left_open,
    nothing_found,
    progress_text,
    read_text,
    recovery_text,
    result_text,
    unchecked_lines,
)
from beatneat.ui.job_choices import confirm_cancel
from beatneat.ui.messages_tools_tags import TAGS_HISTORY
from beatneat.ui.playlists_left_words import playlists_left_words
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.tool_action_bar import set_kind
from beatneat.ui.tool_scope import SongScope
from beatneat.ui.tool_shell import ToolShell
from beatneat.ui.tool_status_line import ago
from beatneat.ui.tool_steps import PAGE_APPLY, PAGE_CHECK, PAGE_DONE, PAGE_REVIEW, PAGE_SCOPE
from beatneat.ui.whole_check_tool import away_text
from beatneat.ui.window_jobs import JobControls, WindowJob
from beatneat.ui.window_widgets import set_counted_progress
from beatneat.ui.wrapping_row import WrappingRowLayout
from beatneat.ui.write_access_question import SameClick, WriteBlocked
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec, confirm_write

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService
    from beatneat.ui.tool_header import Touch

SAMPLE_ROWS: Final = 6
# What the check looks for: the genre rules, or the order of several genres.
FIX_RULES: Final = "rules"
FIX_ORDER: Final = "order"
# A new line for every so many earlier writes read (a multiple of the 128 of each checkpoint).
_HISTORY_STEP: Final = 5_120


class PauseToken:
    """The repair's pause and end, shared with its thread (thread-safe), with the time paused."""

    def __init__(self) -> None:
        self._stop = threading.Event()
        self._running = threading.Event()
        self._running.set()
        self._lock = threading.Lock()
        self._paused_at: float | None = None
        self.paused_seconds = 0.0

    def stop(self) -> None:
        self._stop.set()
        self.resume()

    def stopped(self) -> bool:
        return self._stop.is_set()

    def pause(self) -> None:
        if self._stop.is_set():
            return
        with self._lock:
            if self._paused_at is None:
                self._paused_at = time.monotonic()
        self._running.clear()

    def resume(self) -> None:
        with self._lock:
            if self._paused_at is not None:
                self.paused_seconds += time.monotonic() - self._paused_at
                self._paused_at = None
        self._running.set()

    @property
    def paused(self) -> bool:
        return not self._running.is_set() and not self._stop.is_set()

    def is_cancelled(self) -> bool:
        """Between batches: wait while paused; True when the repair should stop."""

        while not self._running.wait(0.1):
            if self._stop.is_set():
                return True
        return self._stop.is_set()


@dataclass(slots=True, eq=False)
class _Run:
    """One confirmed repair, also over a pause: what it takes, and whether it wrote."""

    # None: not known, so all of the check.
    parts: frozenset[Part] | None = None
    # When its first batch began.
    since: datetime | None = None
    wrote: bool = False
    # Whether files had changed since the check when it began.
    before: bool = False


class GenresPage(ToolShell):
    """The genre repair tool on the shared tool frame."""

    wrote = Signal()
    settings_requested = Signal()
    activity_requested = Signal()

    def __init__(
        self,
        service_factory: Callable[[], AutomationService],
        *,
        register_job: Callable[[WindowJob[QObject]], None] | None = None,
        parent: QWidget | None = None,
        session_factory: SessionFactory | None = None,
        write_blocked: WriteBlocked | None = None,
        genre_order_on: Callable[[], bool] = lambda: True,
    ) -> None:
        super().__init__(
            words.TOOLS_CATALOG_GENRES_NAME(),
            "tool-genres",
            description=words.GENRES_SUBTITLE(),
            touches=("files", "undo"),
            writing=lambda: self.running and self._runner.phase in {"execute", "undo"},
            running=lambda: self.running,
        )
        self.setParent(parent)
        # The check keeps its plan, so it needs writing too (owner ruling of 0.9.8: the page
        # opens in a window that only reads, and each click that writes asks).
        self.check_writes = True
        self._service_factory = service_factory
        # Reads work in a window that only reads (``connect_window``).
        self._read_factory = service_factory
        self._write_blocked = write_blocked
        # 0.9.8: the order check needs Settings > Genres > Genre order (else it is refused).
        self._genre_order_on = genre_order_on
        self._plan: Mapping[str, Any] | None = None
        self._checked_at: datetime | None = None
        # A repair or an Undo wrote since the check: what it found is no longer how the files are.
        self._written = False
        # A repair broke off, and the journal did not say yet what it wrote.
        self._in_doubt = False
        # What repairs took since the check: each group's tracks of one source. ``_run`` is the
        # repair that is prepared, runs or is paused.
        self._taken: set[Part] = set()
        self._run = _Run()
        # The repair of each batch that can be undone; those of an earlier check are not here.
        self._undo_runs: dict[str, _Run] = {}
        self._groups: tuple[GenreGroup, ...] = ()  # all of them, whatever the source filter says
        # Settings say whether a repair's backups stay for Undo; each check reads them.
        self._keeps_undo = True
        self._undo_ids: list[str] = []
        self._undo_counts: dict[str, int] = {}
        self._undo_details: dict[str, str] = {}
        self._current_genres: dict[str, Sequence[str]] = {}
        self._batch_records: dict[str, tuple[str, ...]] = {}
        self._omitted: dict[str, tuple[Part, int]] = {}
        self._continuation: tuple[str, int, bool] | None = None
        self._result: Mapping[str, Any] = {}  # of the last repair
        self._execution: tuple[str, int, bool] | None = None
        self._write_blocker: Callable[[], str | None] = lambda: None
        self._token: PauseToken | None = None
        self._counting = ScopeProgress()  # the step of a check that counts its tracks
        self._stopped_at: int | None = None
        # The page was left while its repair was being prepared: no question opens over another
        # tool.
        self._left = False
        self._closed = False
        self._can_open_activity = False
        # The picks: a record's genres in order, and its group.
        self._picks: dict[str, list[str]] = {}
        self._pick_groups: dict[str, str] = {}
        self._group = ""
        self._group_page = 0
        self._unread = 0
        # The tracks that no check compares, counted before one (``LeftOutFiles.document``).
        self._left_out: dict[str, int] = {}
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._on_succeeded)
        self._runner.failed.connect(self._on_failed)
        self._runner.progress.connect(self._on_progress)
        # A group's page and the number of unread tracks are only read, also during a repair.
        self._pages = TaskRunner(self)
        self._pages.succeeded.connect(self._on_page)
        self._pages.failed.connect(lambda _phase, message: self._show_page_failure(message))
        self._counter = TaskRunner(self)
        self._counter.succeeded.connect(self._on_counted)
        # After a repair that broke off: what the journal says it wrote.
        self._journal = TaskRunner(self, asked=False)
        self._journal.succeeded.connect(self._on_journal)
        self.job = self._make_job()
        self._clock = QTimer(self, interval=500)
        self._clock.timeout.connect(self._refresh_execution)
        register = register_job or getattr(parent, "register_tool_job", None)
        if callable(register):
            register(self.job)

        self._build_scope()
        self.cards = GroupCards()
        self.cards.changed.connect(self._update)
        self.cards.look_requested.connect(self.open_group)
        self.cards.source_changed.connect(self._show_cards)
        self._session_factory = session_factory
        self.views = QStackedWidget()
        self.views.setObjectName("genresViews")
        self.views.addWidget(self.cards)
        self.set_body(self.views)
        self._fit_views = deferred_layout_timer(self, self._fit)

        self.check_button = self.summary.check_button
        self.repair_button = self.bar.apply_button
        self.undo_button = self.bar.undo_button
        self.pause_button = self.run_line.pause_button
        self.continue_button = self.run_line.continue_button
        self.cancel_button = self.run_line.cancel_button
        self.check_button.clicked.connect(lambda: self.start_plan())
        self.on_write(self.repair_button, "repair genres", self.start_repair, self._targets)
        self.on_write(
            self.undo_button, "undo the genre repair", self.undo_last_batch, self._targets
        )
        self.bar.all_button.clicked.connect(self._tick_all)
        self.pause_button.clicked.connect(lambda: self.job.pause())
        self.pause_button.setToolTip(self.job.controls.pause_tooltip())
        self.continue_button.clicked.connect(lambda: self.job.continue_())
        self.continue_button.setToolTip(self.job.controls.continue_tooltip())
        self.cancel_button.clicked.connect(self._cancel)
        self._update()

    # A group's list and pane are built when the first group is opened, so the tool opens sooner.
    @cached_property
    def tracks(self) -> GroupTracks:
        tracks = GroupTracks(self._session_factory)
        tracks.back_requested.connect(self.show_groups)
        tracks.page_requested.connect(self._read_page)
        tracks.row_selected.connect(self._show_track)
        tracks.included.connect(self._include_song)
        self.views.addWidget(tracks)
        return tracks

    @cached_property
    def pane(self) -> GenrePane:
        pane = GenrePane()
        pane.picked.connect(self.set_choice)
        return pane

    def _make_job(self) -> WindowJob[QObject]:
        """0.8.22: the repair as a job with the shared controls and progress line."""

        return WindowJob(
            "genre_repair",
            label=words.GENRE_JOB.text,
            controls=JobControls(
                pause=True,
                stop=True,
                continue_after_stop=True,
                pause_note=(words.GENRE_PAUSE_NOTE()),
                stop_note=(words.GENRE_STOP_NOTE()),
                continue_note=words.GENRE_CONTINUE_NOTE(),
                writes_files=True,
            ),
            busy=lambda: self.running and self._runner.phase != "undo",
            on_stop=self.stop,
            on_continue=self._continue_repair,
            continue_ready=lambda: self._continuation is not None and not self.running,
            on_state=self._job_state_changed,
            on_cancel=self._cancel_token,
            on_discard=self._forget_continuation,
        )

    def _build_scope(self) -> None:
        """What the check looks for, the way to the rules, and the tracks to read first."""

        row = QWidget()
        line = WrappingRowLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(8)
        caption = QLabel(words.GENRES_LOOK_FOR())
        self.fix_choice = QComboBox()
        self.fix_choice.setObjectName("genresFixChoice")
        self.fix_choice.setAccessibleName(words.GENRES_LOOK_FOR())
        self.fix_choice.setToolTip(words.GENRES_LOOK_FOR_TIP())
        self.fix_choice.addItem(words.GENRES_RULES(), FIX_RULES)
        self.fix_choice.addItem(words.GENRES_ORDER(), FIX_ORDER)
        self.fix_choice.currentIndexChanged.connect(self._change_fix)
        caption.setBuddy(self.fix_choice)
        line.addWidget(caption)
        line.addWidget(self.fix_choice)
        self.settings_button = QPushButton(words.GENRES_SETTINGS())
        self.settings_button.setObjectName("genresSettingsButton")
        self.settings_button.setProperty("kind", "quiet")
        self.settings_button.setProperty("actionIcon", "none")
        self.settings_button.setToolTip(words.GENRES_SETTINGS_TIP())
        self.settings_button.clicked.connect(self.settings_requested)
        self.settings_button.hide()  # until a window can open Settings
        line.addWidget(self.settings_button)

        self.unread_card = QFrame()
        self.unread_card.setObjectName("toolPageSummary")
        strip = QHBoxLayout(self.unread_card)
        strip.setContentsMargins(12, 8, 12, 8)
        strip.setSpacing(12)
        lines = QVBoxLayout()
        lines.setSpacing(0)
        self.unread_label = QLabel()
        self.unread_label.setObjectName("toolPageMessage")
        self.unread_label.setWordWrap(True)
        lines.addWidget(self.unread_label)
        why = QLabel(words.GENRES_UNREAD_WHY())
        why.setObjectName("toolPageNote")
        why.setWordWrap(True)
        lines.addWidget(why)
        strip.addLayout(lines, 1)
        # 0.8.36 part LM: rows read before 0.8.36 hold their first genre only.
        self.read_button = QPushButton(words.GENRE_READ())
        self.read_button.setObjectName("genresReadButton")
        self.read_button.setToolTip(words.GENRE_READ_TIP())
        self.read_button.clicked.connect(self.start_read)
        strip.addWidget(self.read_button)
        self.unread_card.hide()
        self.songs = SongScope()
        self.songs.changed.connect(self._songs_changed)
        self.add_scope(self.songs, row, self.unread_card)

    # -- the window ----------------------------------------------------------------------------

    def connect_window(
        self,
        *,
        settings: Callable[[], object],
        activity: Callable[[], object],
        reads: Callable[[], AutomationService] | None = None,
    ) -> None:
        """What the page's ways out open, and the service that it reads with."""

        if reads is not None:
            self._read_factory = reads
        self.settings_requested.connect(settings)
        self.activity_requested.connect(activity)
        self.settings_button.show()
        self._can_open_activity = True

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._left = False
        wiring = getattr(self.window(), "tools_wiring", None)
        if wiring is not None and not self._can_open_activity:
            # Tools builds this page itself; what it asks of the window is connected here.
            from beatneat.ui.tools_open_tags import connect_genres_page

            connect_genres_page(wiring, self)
        self.count_unread()

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)
        if self.running and self._runner.phase == "preview":
            self._left = True

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._fit_views.start()

    def _fit(self) -> None:
        """The cards take the height they need: the page scrolls, not a box inside it."""

        height = 340
        if self.views.currentWidget() is self.cards:
            layout = self.cards.layout()
            width = max(1, self.splitter.width())
            height = 0 if layout is None else layout.heightForWidth(width)
        if self.views.minimumHeight() != height:
            self.views.setMinimumHeight(height)

    # -- state ---------------------------------------------------------------------------------

    @property
    def running(self) -> bool:
        return self._runner.busy

    @property
    def paused(self) -> bool:
        return self._token is not None and self._token.paused

    @property
    def _hierarchy_plan(self) -> bool:
        return (self._plan or {}).get("kind") == "hierarchy"

    @property
    def _single(self) -> bool:
        return ((self._plan or {}).get("settings") or {}).get("genre_values") == "single"

    def _busy_reason(self) -> str:
        if not self.running:
            return ""
        return {
            "plan": words.GENRES_WAIT_CHECK,
            "read": words.GENRE_WAIT_READ,
            "preview": words.GENRES_WAIT_AGAIN,
            "execute": words.GENRE_WAIT_EXECUTE,
            "undo": words.GENRE_WAIT_UNDO,
        }.get(self._runner.phase, words.GENRE_WAIT_OTHER)()

    def _start_blocker(self) -> str:
        """Why no check or read can start now: a step runs, or a paused repair goes first."""

        paused = words.TOOL_PAGE_WHY_PAUSED() if self._continuation is not None else ""
        return self._busy_reason() or paused

    def _step(self) -> int:
        phase = self._runner.phase if self.running else ""
        if self._stopped_at is not None and not phase:
            return self._stopped_at
        if phase in {"preview", "execute"} or self._continuation is not None:
            return PAGE_APPLY
        if phase == "undo" or (self._written and not phase and not self.cards.ticked()):
            return PAGE_DONE
        if phase in {"plan", "read"}:
            return PAGE_CHECK
        return PAGE_SCOPE if self._plan is None else PAGE_REVIEW

    def _facts(self) -> dict[int, str]:
        phase = self._runner.phase if self.running else ""
        found = sum(group.files for group in self._found())
        facts = {
            PAGE_SCOPE: self.songs.describe(words.GENRES_SCOPE()),
            PAGE_CHECK: words.TOOL_PAGE_FACT_READS(),
            PAGE_APPLY: words.TOOL_PAGE_FILES(),
            PAGE_DONE: (
                words.TOOL_PAGE_FACT_UNDO() if self._keeps_undo else words.TOOL_PAGE_FACT_NO_UNDO()
            ),
        }
        if phase in {"plan", "read"}:
            facts[PAGE_CHECK] = words.TOOL_PAGE_FACT_CHECKING()
        elif self._checked_at is not None:
            facts[PAGE_CHECK] = words.TOOL_PAGE_FACT_CHECKED(when=ago(self._checked_at))
        if self._plan is not None:
            facts[PAGE_REVIEW] = self._review_fact(self._plan, found)
        if phase == "preview":
            facts[PAGE_APPLY] = words.TOOL_PAGE_FACT_PLANNING()
        elif phase == "execute":
            facts[PAGE_APPLY] = words.TOOL_PAGE_FACT_WRITING()
        elif self._continuation is not None:
            facts[PAGE_APPLY] = words.TOOL_PAGE_FACT_PAUSED()
        return facts

    def _review_fact(self, plan: Mapping[str, Any], found: int) -> str:
        """What the check found and left open, as on the shared tool page."""

        if self._out_of_date() or (self._written and not found):
            return words.TOOL_PAGE_FACT_STALE()
        if not found and plan.get("status") == "stopped":
            return words.TOOL_PAGE_FACT_UNFINISHED()
        if not found and all_clear(plan):
            return words.TOOL_PAGE_FACT_NOTHING()
        left = left_open(plan).short()
        facts = [] if left and not found else [words.TOOL_PAGE_FACT_FOUND(n=found)]
        return " · ".join([*facts, *([left] if left else [])])

    def _update(self) -> None:
        """Every control follows the page's state."""

        wait = self._busy_reason()
        step = self._step()
        # Without an answer for every track, the steps behind get no green check.
        partial = self._plan is not None and not all_clear(self._plan)
        self.steps.set_current(
            step,
            stopped=self._stopped_at == step and not wait,
            partial={PAGE_CHECK, PAGE_REVIEW} if partial else (),
        )
        self.steps.set_facts(self._facts())
        ready = not wait and not self._closed
        self._update_check(self._start_blocker(), step)
        self.fix_choice.setEnabled(ready and self._continuation is None)
        set_action_blocker(self.read_button, self._start_blocker(), enabled=not self._closed)
        self.songs.setEnabled(ready and self._continuation is None)
        self.unread_card.setVisible(
            not self.songs.paths and bool(self._unread) and self._runner.phase != "read"
        )
        self.cards.set_ticks_enabled(ready and self._continuation is None, self._start_blocker())
        if self._group:
            self._offer_tracks()
            card = self.cards.cards.get(self._group)
            self.pane.order.setEnabled(
                ready and self._continuation is None and card is not None and card.group.ready
            )
        self.views.setVisible(self._plan is not None)
        self._update_run_line()
        self._update_bar(wait)

    def _update_check(self, wait: str, step: int) -> None:
        order = self.fix_choice.currentData() == FIX_ORDER
        summary = self.summary
        self.check_button.setText(
            words.TOOL_PAGE_CHECK() if self._plan is None else words.TOOL_PAGE_CHECK_AGAIN()
        )
        self.check_button.setToolTip(words.TOOL_PAGE_CHECK_TIP_KEEPS())
        off = words.GENRE_ORDER_OFF() if order and not self._genre_order_on() else ""
        set_action_blocker(
            self.check_button,
            wait or off,
            enabled=not self._closed,
        )
        set_kind(self.check_button, "primary" if step in {PAGE_SCOPE, PAGE_DONE} else "plain")
        if self._plan is None:
            summary.headline_label.setText(words.TOOL_PAGE_NOT_CHECKED())
            start = words.GENRES_START_ORDER() if order else words.GENRES_START()
            note = self.songs.describe(
                f"{start} {away_text(self._left_out)}".strip(),
                start if order else words.GENRES_SELECTED(),
            )
            summary.note_label.setText(off or note)
        else:
            summary.headline_label.setText(self._headline())
            summary.note_label.setText(self._check_note())
        summary.set_stale((off or words.TOOL_PAGE_STALE_SCOPE()) if self._out_of_date() else "")
        # A group's tracks take the room of what the check was asked and found.
        summary.setVisible(
            not self._group and (not self.running or self._runner.phase not in {"plan", "read"})
        )
        self.scope.setVisible(not self._group)

    def _out_of_date(self) -> bool:
        """Whether the result is no answer to what **Fix** asks for now."""

        order = self.fix_choice.currentData() == FIX_ORDER
        shown = self._plan is not None and self._continuation is None
        return shown and order != self._hierarchy_plan

    def _found(self) -> list[GenreGroup]:
        """Only the groups still available from this check."""

        return [group for group in self._groups if group.writable and group.ready]

    def _headline(self) -> str:
        groups = self._found()
        found = sum(group.files for group in groups)
        if self._written and not found:
            return words.GENRES_WHY_AGAIN()
        if not found:
            return nothing_found(self._plan or {})
        text = words.GENRES_FOUND_ORDER if self._hierarchy_plan else words.GENRES_FOUND
        headline = text(n=found)
        return (
            words.GENRES_IN_GROUPS(found=headline, n=len(groups)) if len(groups) > 1 else headline
        )

    def _check_note(self) -> str:
        plan = self._plan or {}
        stats = plan.get("stats") or {}
        parts = []
        if self._hierarchy_plan:
            parts.append(
                words.GENRE_CHECKED(
                    done=int(stats.get("examined") or 0),
                    total=int(stats.get("total") or 0),
                    count=int((plan.get("counts") or {}).get("fillable") or 0),
                )
            )
        elif (examined := int(stats.get("examined") or 0)) and plan.get("status") != "stopped":
            parts.append(words.GENRES_CHECKED(n=examined))
        parts += unchecked_lines(plan)
        if gone := int(stats.get("gone_count") or 0):
            parts.append(words.TAGS_GONE(n=gone))
        parts.append(
            words.GENRES_MAY_CHANGED()
            if self._in_doubt
            else words.GENRES_BEFORE()
            if self._written
            else words.GENRES_NOTHING_WRITTEN()
        )
        if not self._keeps_undo and any(group.ready for group in self._groups):
            parts.append(words.APPLY_BACKUP_NO_UNDO())
        note = " ".join(parts)
        when = self._checked_at
        return words.TOOL_PAGE_CHECKED(when=ago(when), note=note) if when is not None else note

    def _update_run_line(self) -> None:
        line = self.run_line
        phase = self._runner.phase if self.running else ""
        paused = self._continuation is not None and not phase
        line.setVisible(bool(phase) or paused)
        line.progress_bar.setVisible(bool(phase) or paused)
        line.pause_button.setVisible(phase == "execute")
        line.pause_button.setEnabled(self.job.can_pause())
        line.continue_button.setVisible(paused)
        line.continue_button.setEnabled(paused)
        line.cancel_button.setVisible(phase != "undo")
        line.cancel_button.setEnabled(self.job.can_cancel())
        asks = phase not in {"plan", "read", "preview"}
        line.cancel_button.setText(words.TOOL_RUN_CANCEL() if asks else words.CANCEL())
        line.cancel_button.setToolTip(
            self.job.controls.cancel_tooltip()
            if asks
            else words.TOOL_PAGE_PLAN_CANCEL_TIP()
            if phase == "preview"
            else words.GENRES_CHECK_CANCEL_TIP()
        )
        if paused:
            line.set_step(words.TOOL_PAGE_FACT_PAUSED(), "", writes=True)
            line.progress_label.setText(self.job.line())

    def _update_bar(self, wait: str) -> None:
        bar = self.bar
        ticked = self.cards.ticked()
        groups = [group for group in self.cards.groups if group.ready]
        omitted = self._excluded(ticked)
        count = sum(group.files for group in ticked) - len(omitted)
        chosen = ""
        if self._plan is not None:
            chosen = (
                words.GENRES_CHOSEN(
                    tracks=words.GENRES_TRACKS(n=count), groups=words.GENRES_GROUPS(n=len(ticked))
                )
                if count
                else words.TOOL_PAGE_NONE_CHOSEN()
            )
        bar.set_selection(chosen)
        why, enabled = "", False
        if wait:
            why = wait
        elif self._continuation is not None:
            why = words.TOOL_PAGE_WHY_PAUSED()
        elif self._plan is None:
            why = words.TOOL_PAGE_WHY_CHECK()
        elif self._out_of_date():
            why = words.TOOL_PAGE_STALE_SCOPE()
        elif self._written and not groups:
            why = words.GENRES_WHY_AGAIN()
        elif self._hierarchy_plan and self._plan.get("status") == "stopped":
            why = words.GENRES_WHY_PART()
        elif not groups:
            why = words.TOOL_PAGE_WHY_NOTHING()
        elif not count:
            why = words.GENRES_WHY_NEXT() if self._written else words.GENRES_WHY_CHOOSE()
        else:
            enabled = not self._closed
            why = " ".join(
                part
                for part in (
                    self._space(sum(g.size_bytes for g in ticked) - sum(omitted.values())),
                    words.GENRES_WHY_READY(),
                )
                if part
            )
        text = words.GENRES_REPAIR(n=count) if count else words.GENRES_REPAIR_NONE()
        bar.set_apply(text, why, enabled=enabled)
        bar.all_button.setVisible(len(groups) > 1)
        bar.all_button.setEnabled(not wait and self._continuation is None)
        bar.all_button.setText(
            words.TOOL_PAGE_CHOOSE_NONE()
            if len(ticked) == len(groups)
            else words.TOOL_PAGE_CHOOSE_ALL()
        )
        # 0.9.8: the last batch's Undo stays offered after a new check.
        bar.done.setVisible(bool(self._undo_ids) and self._continuation is None)
        self.undo_button.setText(words.GENRE_UNDO_LAST())
        set_action_blocker(self.undo_button, wait, enabled=bool(self._undo_ids))

    def open_selection(self, paths: tuple[Path, ...]) -> None:
        if not self._start_blocker() and not self._pages.busy:
            self.songs.offer(paths)

    def _songs_changed(self) -> None:
        self._change_fix(reset=True)

    def _change_fix(self, *, reset: bool = False) -> None:
        if reset or self._out_of_date():
            self._plan = None
            self._checked_at = None
            self._omitted.clear()
            self._groups = ()
            self._picks.clear()
            self._pick_groups.clear()
            self._taken.clear()
            self._undo_runs.clear()
            self.cards.show_groups(())
            self._written = False
            self._result = {}
            self.outcome.show_outcome("")
            self.show_groups()
        self._update()

    def _space(self, needed: int) -> str:
        """What the backups of the ticked groups need, and what is free for them."""

        recovery = (self._plan or {}).get("recovery") or {}
        if not needed or not recovery.get("folder"):
            return ""

        size = backup_size(needed)
        free = recovery.get("volume_free_bytes")
        limit = recovery.get("limit_bytes")
        if free is None and not limit:
            return words.GENRES_SPACE(size=size)
        available = max(0, int(limit or 0) - int(recovery.get("folder_bytes_now") or 0))
        if limit and (free is None or available < int(free)):
            room = available
            text = words.GENRES_SPACE_LIMIT(size=size, free=backup_size(room))
        else:
            room = int(free or 0)
            text = words.GENRES_SPACE_FREE(size=size, free=backup_size(room))
        return f"{text} {words.GENRE_FULL()}" if needed > room else text

    def _tick_all(self) -> None:
        groups = [group for group in self.cards.groups if group.ready]
        self.cards.tick_all(len(self.cards.ticked()) < len(groups))

    # -- writing: asked at the click -----------------------------------------------------------

    def _targets(self) -> tuple[object, ...]:
        """What a click is about. Read at the click and again before it starts again."""

        plan = self._plan
        return (
            None if plan is None else plan.get("plan_id"),
            self.fix_choice.currentData(),
            self.cards.source,
            tuple(group.key for group in self.cards.ticked()),
            tuple(sorted(self._omitted)),
            tuple((record, tuple(genres)) for record, genres in self._picks.items()),
            tuple(self._undo_ids),
        )

    def write_refused(
        self,
        action: str,
        retry: Callable[[], object],
        button: str,
        targets: Callable[[], object] | None = None,
    ) -> bool:
        """0.9.8 (owner ruling): a click while this window may not write says why and asks
        whether to switch it to writing; the click then starts again, unless what it was about
        changed."""

        def again() -> None:
            retry()

        about = targets or self._targets
        if self.write_blocker is None and self._write_blocked is not None:
            return self._write_blocked(action, SameClick(again, about, button))
        return super().write_refused(action, again, button, about)

    # -- check ---------------------------------------------------------------------------------

    def start_plan(self, *, compare_hierarchy: bool | None = None) -> bool:
        """Check off the GUI thread; ``compare_hierarchy``: the order of the genres (None: what
        the page's choice says)."""

        if compare_hierarchy is None:
            compare_hierarchy = self.fix_choice.currentData() == FIX_ORDER
        order = compare_hierarchy
        paths = self.songs.paths
        if self._closed or report_blocker(self._start_blocker(), self.outcome.show_outcome):
            return False
        if self.write_refused(
            "audit genres",
            lambda: self.start_plan(compare_hierarchy=order),
            words.TOOL_PAGE_CHECK(),
        ):
            return False
        with QSignalBlocker(self.fix_choice):
            self.fix_choice.setCurrentIndex(
                self.fix_choice.findData(FIX_ORDER if order else FIX_RULES)
            )
        factory = self._service_factory
        token = PauseToken()

        def work(progress: Callable[[int, int, str], None]) -> object:
            def history(records: int) -> None:
                if records % _HISTORY_STEP == 0:
                    progress(0, 0, TAGS_HISTORY(n=records))

            with watching_history(history):
                return factory().plan_genre_repair(
                    paths=paths or None,
                    compare_hierarchy=order,
                    limit=1,  # the cards say what it found; a group's rows are read when opened
                    is_cancelled=token.stopped,
                    progress=progress,
                    groups=True,
                )

        return self._start(
            "plan", work, token, words.GENRE_COMPARING() if order else words.GENRE_READING()
        )

    def start_read(self) -> bool:
        """Read the genres of the rows read before 0.8.36, off the GUI thread."""

        if self._closed or report_blocker(self._start_blocker(), self.outcome.show_outcome):
            return False
        if self.write_refused("read genres", self.start_read, words.GENRE_READ()):
            return False
        factory = self._service_factory
        token = PauseToken()

        def work(progress: Callable[[int, int, str], None]) -> object:
            return factory().read_genres(is_cancelled=token.stopped, progress=progress)

        return self._start("read", work, token, words.GENRE_READING_OLD())

    def _start(
        self,
        phase: str,
        work: Callable[[Callable[[int, int, str], None]], object],
        token: PauseToken | None,
        text: str,
    ) -> bool:
        """Start a step: its line stands where its result will."""

        if not self._runner.start(phase, work):
            return False
        self._token = token
        self._stopped_at = None
        self.outcome.show_outcome("")
        if phase != "undo":
            self.job.label = {"plan": words.GENRES_CHECKING(), "read": words.GENRE_READ()}.get(
                phase, words.GENRE_CHECKING()
            )
            self.job.begin(None)
            self.job.unit = "tracks"
        self._counting.reset()
        titles = {
            "plan": words.GENRES_CHECKING,
            "read": words.GENRE_READ,
            "preview": words.GENRE_CHECKING,
            "undo": words.GENRE_UNDO_TITLE,
        }
        note = "" if phase == "undo" else words.TOOL_PAGE_RUN_NOTE()
        self.run_line.set_step(titles[phase](), note, writes=phase == "undo")
        self.run_line.progress_bar.setRange(0, 0)
        self.run_line.progress_label.setText("" if phase == "preview" else text)
        self._update()
        return True

    def count_unread(self) -> None:
        """How many tracks list only their first genre, and whether a repair keeps its backups
        now (read off the GUI thread each time the page shows)."""

        if self._closed or self._counter.busy:
            return
        factory = self._read_factory

        def work(_progress: Callable[[int, int, str], None]) -> object:
            service = factory()
            return {**service.read_genres(count_only=True), "backups_kept": _backups_kept(service)}

        self._counter.start("unread", work)

    @Slot(str, object)
    def _on_counted(self, _phase: str, result: object) -> None:
        if self._closed or not isinstance(result, Mapping):
            return
        self._unread = int(result.get("remaining") or 0)
        self._left_out = {name: int(result.get(name) or 0) for name in LeftOutFiles().document()}
        self.unread_label.setText(words.GENRES_UNREAD(n=self._unread))
        kept = result.get("backups_kept")
        if kept is not None and not self.running:
            lost = self._keeps_undo and not kept
            self._show_undo(bool(kept))
            if lost:
                # What has no Undo is never chosen for the person.
                self.cards.untick([group.key for group in self._groups])
                self._show_cards()
        self._update()

    def show_plan(self, plan: Mapping[str, Any]) -> None:
        """Show what a check found: its groups, nothing chosen by hand yet."""

        self._plan = plan
        self._current_genres.clear()
        self._batch_records.clear()
        self._omitted.clear()
        self._picks, self._pick_groups = {}, {}
        self._written, self._taken, self._undo_runs = False, set(), {}
        self._in_doubt = False
        self._show_undo((plan.get("recovery") or {}).get("backups_kept") is not False)
        groups = read_groups(plan)
        self.cards.offer_sources(groups)
        # What has no Undo is never chosen for the person.
        self.cards.start_ticks(groups, ticked=self._keeps_undo)
        self._show_cards()
        self.show_groups()

    def _show_cards(self) -> None:
        """The cards of the chosen source: what repairs took since the check is marked."""

        plan = self._plan
        if plan is None:
            return
        self._groups = read_groups(plan, done=self._taken)
        self.cards.show_groups(read_groups(plan, source=self.cards.source, done=self._taken))
        self._fit_views.start()
        self._update()

    def _show_undo(self, kept: bool) -> None:
        touches: tuple[Touch, ...] = ("files", "undo" if kept else "no_undo")
        self._keeps_undo = kept
        if self.header.touches.touches != touches:
            self.header.touches.set_touches(touches)

    def _sources_of(self, groups: Sequence[GenreGroup]) -> list[str]:
        """The sources that a repair or a list of these groups is limited to; empty when nothing
        of the groups is filtered away or taken by a repair."""

        keys = {group.key for group in groups}
        every = {part for group in read_groups(self._plan or {}) for part in group.parts}
        wanted = {part for group in groups for part in group.parts}
        if wanted == {part for part in every if part[0] in keys}:
            return []
        return sorted({source for _key, source in wanted})

    # -- a group's tracks ----------------------------------------------------------------------

    def show_groups(self) -> None:
        """Back to the cards, to the group that was open."""

        last, self._group = self._group, ""
        self.set_inspector(None)
        self.views.setCurrentWidget(self.cards)
        self._fit_views.start()
        card = self.cards.cards.get(last)
        if card is not None and self.isVisible():
            card.look_button.setFocus()
        self._update()

    def open_group(self, key: str) -> None:
        """List a group's tracks, its first page first."""

        card = self.cards.cards.get(key)
        if card is None or self._closed:
            return
        self._group = key
        self.tracks.show_group(card.group)
        self.pane.show_row(None, self._picks, single=self._single)
        self.views.setCurrentWidget(self.tracks)
        self.set_inspector(self.pane)
        self._fit_views.start()
        self._read_page(0, self.tracks.page_size)
        if self.isVisible():
            self.tracks.table.setFocus()
        self._update()

    def _read_page(self, page: int, size: int) -> None:
        """0.9.8: a page of a kept plan is only read, so it asks nothing."""

        plan, group = self._plan, self._group
        if plan is None or not group or self._closed:
            return
        self._group_page = page
        if self._pages.busy:
            return  # its end reads the page that is wanted by then
        factory, plan_id = self._read_factory, str(plan["plan_id"])
        card = self.cards.cards.get(group)
        only = {} if card is None else self._only(self._sources_of([card.group]))

        def work(_progress: Callable[[int, int, str], None]) -> object:
            answer = factory().plan_genre_repair(
                plan_id=plan_id, group=group, limit=size, offset=page * size, **only
            )
            return (plan_id, group, page, size, answer)

        self._pages.start("page", work)

    @staticmethod
    def _only(sources: Sequence[str]) -> dict[str, Any]:
        return {"sources": list(sources)} if sources else {}

    @Slot(str, object)
    def _on_page(self, _phase: str, result: object) -> None:
        if self._closed or self._plan is None or not self._group:
            return
        if not isinstance(result, tuple):
            return
        plan_id, group, page, size, answer = result
        wanted = (str(self._plan["plan_id"]), self._group, self._group_page, self.tracks.page_size)
        if (plan_id, group, page, size) != wanted:
            self._read_page(self._group_page, self.tracks.page_size)
            return
        rows = []
        for row in answer.get("rows") or ():
            if genres := self._current_genres.get(str(row.get("record_id"))):
                row = {**row, "current_genres": genres, "written": True, "proposed": None}
            rows.append(row)
        self.tracks.show_page(rows, page, int(answer.get("rows_total") or 0), self._picks)
        self._offer_tracks()

    def _offer_tracks(self) -> None:
        if self._group:
            chosen = any(group.key == self._group for group in self.cards.ticked())
            self.tracks.offer_ticks(
                chosen and not self.running and self._continuation is None, set(self._omitted)
            )

    def _include_song(self, row: Mapping[str, Any], included: bool) -> None:
        record = str(row["record_id"])
        if included:
            self._omitted.pop(record, None)
        else:
            self._omitted[record] = (
                (self._group, str(row["source"])),
                int(row.get("size_bytes") or 0),
            )
        self._update()

    def _excluded(self, groups: Sequence[GenreGroup]) -> dict[str, int]:
        parts = {part for group in groups for part in group.parts}
        return {record: size for record, (part, size) in self._omitted.items() if part in parts}

    def _show_page_failure(self, message: str) -> None:
        if not self._closed:
            self.outcome.show_outcome(words.GENRES_PAGE_FAILED(detail=message), "danger")

    @Slot(object)
    def _show_track(self, row: object) -> None:
        self.pane.show_row(
            row if isinstance(row, Mapping) else None, self._picks, single=self._single
        )

    def set_choice(self, record: str, genres: Sequence[str]) -> None:
        """Keep the person's genres for a track, in order. None, or what the check found, goes
        back to the check's own."""

        row = next((row for row in self.tracks.rows if str(row.get("record_id")) == record), None)
        own = [str(value) for value in (row or {}).get("values") or ()]
        if genres and list(genres) != own:
            self._picks[record] = list(genres)
            self._pick_groups[record] = self._group
        else:
            self._picks.pop(record, None)
            self._pick_groups.pop(record, None)
        self.tracks.update_row(record, self._picks)
        if row is not None and row is self.tracks.selected():
            self._show_track(row)

    # -- repair --------------------------------------------------------------------------------

    def start_repair(self) -> bool:
        """Read the tracks of the ticked groups again, then ask once and repair them."""

        groups = self.cards.ticked()
        ticked = [group.key for group in groups]
        if self._closed or self.running or self._plan is None or not ticked or self._out_of_date():
            return False
        if self._continuation is not None:
            return False  # the paused repair goes on, or is cancelled, first
        if self.write_refused("repair genres", self.start_repair, self._repair_words()):
            return False
        factory, plan_id = self._service_factory, str(self._plan["plan_id"])
        token = PauseToken()
        options = self._only(self._sources_of(groups))
        omitted = self._excluded(groups)
        if len(omitted) >= sum(group.files for group in groups):
            return False
        if self._hierarchy_plan:
            options["is_cancelled"] = token.stopped
        elif picks := {
            record: list(genres)
            for record, genres in self._picks.items()
            if self._pick_groups.get(record) in ticked and record not in omitted
        }:
            options["genre_choices"] = picks
        self._run = _Run(frozenset(part for group in groups for part in group.parts))

        def work(progress: Callable[[int, int, str], None]) -> object:
            service = factory()
            if omitted:
                # Resolve only from the frozen plan. The existing paths preview binds the
                # remaining songs and checks their identity again before writing.
                paths: list[Path] = []
                total = sum(group.files for group in groups)
                for group in groups:
                    offset = 0
                    while offset < group.files:
                        if token.is_cancelled():
                            return {}
                        answer = service.plan_genre_repair(
                            plan_id=plan_id,
                            group=group.key,
                            limit=1000,
                            offset=offset,
                            sources=list(group.sources),
                        )
                        rows = answer.get("rows") or []
                        if not rows or answer.get("rows_total") != group.files:
                            raise ValueError(words.GENRES_CHANGED_LIST())
                        paths.extend(
                            Path(row["path"])
                            for row in rows
                            if str(row["record_id"]) not in omitted
                        )
                        offset += len(rows)
                        progress(len(paths), total, words.GENRES_CHECKING())
                if not paths or len(paths) != total - len(omitted):
                    raise ValueError(words.GENRES_CHANGED_LIST())
                options["paths"] = paths
            return service.preview_genre_repair(
                plan_id=plan_id, reasons=ticked, progress=progress, every_row=True, **options
            )

        self._left = False
        return self._start("preview", work, token, "")

    def confirmation_spec(
        self,
        preview: Mapping[str, Any],
        *,
        exact_paths: bool = False,
        synchronize_plex: bool = True,
    ) -> WriteConfirmationSpec:
        """The one write confirmation: the counts, a sample of each source, the backups. Every
        track is named when its change can't be undone."""

        count = int(preview.get("file_count") or 0)
        undo = bool((preview.get("undo") or {}).get("available", True))
        listed = SAMPLE_ROWS if undo else None
        rows: list[ChangeRow] = []
        source_labels = HIERARCHY_SOURCE if preview.get("kind") == "hierarchy" else SOURCE_LABELS
        for source, samples in (preview.get("samples") or {}).items():
            for sample in samples if exact_paths else list(samples)[:listed]:
                path = str(sample.get("path") or "")
                rows.append(
                    ChangeRow(
                        PureWindowsPath(path).name,
                        words.GENRE_FIELD(source=label_of(str(source), source_labels)),
                        GENRE_JOINER.join(sample.get("current_genres") or ())
                        or sample.get("current")
                        or None,
                        GENRE_JOINER.join(sample.get("values") or ())
                        or sample.get("proposed")
                        or None,
                        kind="genres",
                        tooltip=f"{path}\n{evidence_text(sample)}"
                        if exact_paths
                        else evidence_text(sample),
                    )
                )
        sources = counts_of(preview.get("by_source") or {}, source_labels)
        problems: list[str] = []
        recovery = preview.get("recovery") or {}
        if recovery.get("fits") is False:
            problems.append(recovery_text(recovery))
        problems += _left_out(preview)
        # 0.8.x (unreleased; over_long_paths): paths too long to keep, found before any write.
        fitted = list(preview.get("renamed_to_fit") or [])
        for item in fitted[:listed]:
            rows.append(
                ChangeRow(
                    str(item.get("from") or ""),
                    words.GENRE_SHORTENED(),
                    str(item.get("from") or "") or None,
                    str(item.get("to") or "") or None,
                    tooltip=f"{item.get('path')} → {item.get('target_path')}",
                )
            )
        fitted_count = int(preview.get("renamed_to_fit_count") or 0)
        renamed = (
            f" {words.GENRE_RENAME(n=fitted_count)} " + str(preview.get("rename_note") or "")
            if fitted_count
            else ""
        )
        if not undo:
            # Above the list too: below it, a long one hides the line.
            renamed += f" {words.APPLY_BACKUP_NO_UNDO()}"
        kept = words.GENRE_KEEP() if not fitted_count else words.GENRE_KEEP_RENAME()
        return WriteConfirmationSpec(
            title=words.GENRE_TITLE(n=count),
            summary=(
                f"{kept} {words.GENRE_SOURCES(sources=sources)} {recovery_text(recovery)}{renamed}"
            ),
            rows=tuple(rows),
            steps=(
                words.GENRE_BATCH(),
                words.GENRE_VERIFY(),
                words.GENRE_SYNC(provider="Plex") if synchronize_plex else words.GENRE_RECORD(),
            ),
            confirm_label=words.GENRE_CONFIRM(n=count),
            problems=tuple(problems),
            unchanged=(
                (words.GENRE_TAGS(), words.AUDIO_TRIM_NAMES(), words.TOOL_ADAPTER_AUDIO())
                if not fitted_count
                else (words.GENRE_TAGS(), words.GENRE_OTHER_NAMES(), words.TOOL_ADAPTER_AUDIO())
            ),
            reversibility=words.GENRE_REVERSIBLE() if undo else words.APPLY_BACKUP_NO_UNDO(),
            no_undo=not undo,
            can_undo=undo,
        )

    def confirm_preview(
        self,
        preview: Mapping[str, Any],
        *,
        exact_paths: bool = False,
        synchronize_plex: bool = True,
        write_blocker: Callable[[], str | None] | None = None,
    ) -> bool:
        """The one write confirmation, then the repair. The Assistant asks with a preview of its
        own (``exact_paths``) and its own ``write_blocker``."""

        if self._closed or self.running:
            return False
        confirmation = run_capacity.token(preview)
        if not confirmation:
            # What was left out and why; else there was nothing to repair.
            left_out = _left_out(preview)
            self.outcome.show_outcome(
                " ".join((*left_out, words.GENRE_NO_WRITE())) if left_out else words.GENRE_NONE()
            )
            return False
        blocked = write_blocker or (lambda: None)

        def refused() -> bool:
            if reason := blocked():
                self.outcome.show_outcome(reason, "danger")
                return True
            # The window may have stopped writing while the tracks were read.
            return write_blocker is None and self.write_refused(
                "repair genres", self.start_repair, self._repair_words()
            )

        if refused():
            return False
        shown = self._targets()
        if not confirm_write(
            self,
            run_capacity.recovery_question(
                self.confirmation_spec(
                    preview, exact_paths=exact_paths, synchronize_plex=synchronize_plex
                ),
                preview,
            ),
        ):
            self.outcome.show_outcome(words.TOOL_PAGE_PLAN_CANCELLED())
            return False
        if write_blocker is None and self._targets() != shown:
            self.outcome.show_outcome(words.TOOL_PAGE_PLAN_CHANGED())
            return False
        if refused():
            return False
        self._write_blocker = blocked
        if write_blocker is not None:
            self._run = _Run(self._parts_in(preview))  # the Assistant's own preview
        return self.start_execute(
            str(confirmation),
            int(preview.get("file_count") or 0),
            synchronize_plex=synchronize_plex,
        )

    def _parts_in(self, preview: Mapping[str, Any]) -> frozenset[Part]:
        """What a preview that the page did not make takes of this check, by its counts."""

        if self._plan is None or preview.get("plan_id") != self._plan.get("plan_id"):
            return frozenset()
        reasons, sources = preview.get("by_reason") or {}, preview.get("by_source") or {}
        return frozenset(
            (key, source)
            for group in self._groups
            for key, source in group.parts
            if key in reasons and source in sources
        )

    def start_execute(
        self,
        confirmation_id: str,
        total: int,
        *,
        synchronize_plex: bool = True,
        continuing: bool = False,
    ) -> bool:
        if self._closed or self.running:
            return False
        factory = self._service_factory
        token = PauseToken()

        def work(progress: Callable[[int, int, str], None]) -> object:
            return factory().execute_genre_repair(
                confirmation_id=confirmation_id,
                synchronize_plex=synchronize_plex,
                is_cancelled=token.is_cancelled,
                progress=progress,
            )

        if not self._runner.start("execute", work):
            return False
        self._token = token
        self._execution = (confirmation_id, total, synchronize_plex)
        if not continuing:
            self._run.before, self._run.since = self._written, datetime.now(UTC)
        self._written = True
        self._continuation = None
        self._stopped_at = None
        already_done = min(total, self.job.progress.done) if continuing else 0
        self.job.label = words.GENRE_JOB()
        self.job.unit = "files"
        self.job.begin(total, done=already_done)
        self._clock.start()
        self.outcome.show_outcome("")
        self.run_line.set_step(words.GENRE_JOB(), words.GENRES_RUN_NOTE(), writes=True)
        self.run_line.progress_bar.setRange(0, max(1, total))
        self.run_line.progress_bar.setValue(already_done)
        self.run_line.progress_label.setText(self.job.line())
        self._update()
        return True

    def _continue_repair(self) -> bool:
        if self._continuation is None:
            return False
        if self.write_refused("repair genres", self._continue_repair, self.continue_button.text()):
            return False
        if reason := ask_at_click(self._write_blocker()):
            self.outcome.show_outcome(str(reason), "danger")
            return False
        confirmation, total, sync = self._continuation
        return self.start_execute(confirmation, total, synchronize_plex=sync, continuing=True)

    def undo_last_batch(self) -> None:
        if self.running or not self._undo_ids or self._closed:
            return
        if self.write_refused(
            "undo the genre repair", self.undo_last_batch, self.undo_button.text().rstrip("…")
        ):
            return
        operation_id = self._undo_ids[-1]
        count = self._undo_counts.get(operation_id)
        summary = words.GENRES_UNDO_FILES(n=count) if count else words.GENRE_UNDO_SUMMARY()
        spec = WriteConfirmationSpec(
            title=words.GENRE_UNDO_TITLE(),
            summary=f"{summary} {self._undo_details.get(operation_id, '')}".strip(),
            rows=(),
            steps=(words.GENRE_UNDO_VERIFY(),),
            confirm_label=words.GENRE_UNDO_BATCH(),
        )
        if confirm_write(self, spec) and not self.running and self._undo_ids[-1:] == [operation_id]:
            factory = self._service_factory
            self._start(
                "undo",
                lambda _progress: factory().undo_genre_repair(operation_id),
                None,
                words.GENRE_UNDOING(),
            )

    # -- Pause, Continue and Cancel ------------------------------------------------------------

    def _escape(self) -> None:
        """Escape in a group goes back to the groups, there to Tools."""

        if self._group and not self.running:
            self.show_groups()
        else:
            super()._escape()

    def _cancel(self) -> None:
        """Cancel asks first, except while nothing is written yet."""

        if self.running and self._runner.phase != "execute":
            self.job.cancel()
            return
        progress = self.job.progress
        if confirm_cancel(
            self,
            self.job.label or "",
            done=progress.done if progress.started else 0,
            total=progress.total,
            unit=self.job.unit,
            writes_files=True,
            paused=self.job.state == "stopped",
        ):
            self.job.cancel()

    def _job_state_changed(self, state: str) -> None:
        phase = self._runner.phase if self.running else ""
        if state in {"stopping", "cancelling"}:
            if phase == "preview":
                ending = words.TOOL_PAGE_PLAN_CANCELLING
            elif phase in {"plan", "read"}:
                # 0.9.8: a check ends at once and shows what it read.
                ending = words.GENRES_ENDING
            else:
                ending = words.GENRE_PAUSING if state == "stopping" else words.GENRE_CANCELLING
            self.run_line.progress_label.setText(ending())
        self._update()

    def stop(self) -> None:
        """End after the batch being written, keeping the rest for Continue (0.8.61: what
        Pause does; the window closing too)."""

        if self._token is not None and self.running:
            self._token.stop()
            if self.job.state == "running":
                self.job.state = "stopping"
                self._job_state_changed("stopping")
        self._update()

    def _cancel_token(self) -> None:
        """0.8.61: Cancel (asked first): end after the batch being written."""

        if self._token is not None and self.running:
            self._token.stop()

    def _forget_continuation(self) -> None:
        """0.8.61: after a Cancel nothing is left to continue. A paused repair ends as one that
        was cancelled while it ran: its result, its Undo, and a new check for what is left."""

        paused, self._continuation = self._continuation is not None, None
        if paused and not self.running:
            self._take()
            self.outcome.show_outcome(result_text(self._result, cancelled=True))
            self._update()

    def _take(self) -> None:
        """The repair ended: the groups that it took wait for a new check, and the others stay
        ready. When it wrote nothing its groups stay ready too, but not chosen."""

        run = self._run
        parts = self._parts_of(run)
        if run.wrote:
            self._taken |= parts
        else:
            self._written = run.before
        # A group with tracks of another source, which a filter kept out, keeps its tick.
        waiting = {part[0] for group in self._groups for part in group.parts - parts}
        self.cards.untick({key for key, _source in parts} - waiting)
        self._show_cards()

    def _parts_of(self, run: _Run) -> frozenset[Part]:
        if run.parts is not None:
            return run.parts
        return frozenset(part for group in read_groups(self._plan or {}) for part in group.parts)

    # -- results -------------------------------------------------------------------------------

    def _step_seconds(self, done: int, total: int) -> float:
        """What the work so far takes at the pace of this step alone, 0 until that is known.
        The tracks counted before, or the earlier writes read in between, are no pace of it."""

        step = self._counting
        if not step.started or step.total != total or done < step.done:
            step.reset()
            step.start(total, done=done)
        step.advance(done, total)
        left = step.eta_seconds()
        return 0.0 if left is None or done >= total else left * done / (total - done)

    @Slot()
    def _refresh_execution(self) -> None:
        """Keep time from the job Activity reads, including long gaps between callbacks."""
        if self._closed or self.job.state != "running":
            self._clock.stop()
            return
        self.run_line.progress_label.setText(self.job.line())

    @Slot(str, int, int, str)
    def _on_progress(self, phase: str, done: int, total: int, text: str) -> None:
        if self._closed:
            return
        waiting = phase == "execute" and text == "updating Plex"
        if phase == "execute":
            self.job.progress.wait(words.WORK_PLEX.text if waiting else None)
            if not self._clock.isActive():
                self._clock.start()
        elif phase in {"plan", "read", "preview"}:
            self.job.progress.report(text if total <= 0 else "")
            if total <= 0:
                self.job.progress.set_total(None)
        if phase == "execute":
            # Also while it ends: the batch being written then counts too.
            done = max(self.job.progress.done, done)
        self.job.advance(done, total if total > 0 else None)
        set_counted_progress(
            self.run_line.progress_bar,
            done,
            total if total > 0 and not waiting else None,
            live=True,
        )
        if self.job.state in {"stopping", "cancelling"}:
            return
        label = self.run_line.progress_label
        if phase == "execute":
            # The shared line: the share of the whole repair and the smoothed time left.
            title = words.GENRES_UPDATING_PLEX if waiting else words.GENRE_JOB
            self.run_line.set_step(title(), words.GENRES_RUN_NOTE(), writes=True)
            label.setText(self.job.line())
        elif phase in {"plan", "preview"} and total > 0:
            seconds = self._step_seconds(done, total)
            label.setText(progress_text(done, total, seconds, noun="tracks", live=True))
        else:
            label.setText(text)

    def _end_reading_job(self, phase: str) -> bool:
        """A step that writes nothing ended; True when the person cancelled it."""

        cancelled = self._token is not None and self._token.stopped()
        if phase in {"plan", "read", "preview"} and self.job.state in {
            "running",
            "stopping",
            "cancelling",
        }:
            self.job.state = "finished"
            self.job.progress.pause()
        return cancelled

    @Slot(str, object)
    def _on_succeeded(self, phase: str, result: object) -> None:
        document: Mapping[str, Any] = result if isinstance(result, Mapping) else {}
        cancelled = self._end_reading_job(phase)
        if phase == "execute":
            self._clock.stop()
            self.job.progress.wait(None)
            stopped = document.get("status") == "stopped"
            forget = self.job.cancel_requested
            self._continuation = (
                self._execution if stopped and document.get("resume") and not forget else None
            )
            self._execution = None
            self.job.state = "finished" if forget or not stopped else "stopped"
            self.job.progress.pause()
        self._token = None
        if self._closed:
            return
        if phase == "plan":
            self._checked_at = datetime.now(UTC)
            self.show_plan(document)
            self._focus_results()
        elif phase == "preview":
            self._previewed(document, cancelled=cancelled)
        elif phase == "execute":
            self._repaired(document)
        elif phase == "read":
            left = int(document.get("remaining") or 0)
            self.outcome.show_outcome(read_text(document), "neutral" if left else "ok")
            self.count_unread()
        elif phase == "undo":
            operation_id = self._undo_ids.pop()
            self._undo_counts.pop(operation_id, None)
            self._undo_details.pop(operation_id, None)
            for record in self._batch_records.pop(operation_id, ()):
                self._current_genres.pop(record, None)
            undone = self._undo_runs.pop(operation_id, None)
            count = int(document.get("restored_count") or 0)
            playlists = playlists_left_words([document])
            self.outcome.show_outcome(
                f"{words.GENRE_RESTORED(n=count)} {playlists}".strip(),
                "neutral" if playlists else "ok",
            )
            # The check on the page is from before these files changed.
            self._written = self._plan is not None
            if undone is not None and undone not in self._undo_runs.values():
                # Every batch of that repair is undone: its groups are as the check found them.
                parts = self._parts_of(undone)
                self._taken -= parts
                self.cards.untick([key for key, _source in parts])
                self._show_cards()
            if self._group:
                self._read_page(self._group_page, self.tracks.page_size)
            self.wrote.emit()
        self._update()

    def _previewed(self, preview: Mapping[str, Any], *, cancelled: bool) -> None:
        """The tracks were read again: ask, unless the person cancelled or left the page."""

        if cancelled or self._left:
            self.outcome.show_outcome(
                words.TOOL_PAGE_PLAN_LEFT() if self._left else words.TOOL_PAGE_PLAN_CANCELLED()
            )
            return
        self._update()
        self.confirm_preview(preview)

    def _focus_results(self) -> None:
        """After a check the focus goes to the first group, only from inside the page."""

        focus = self.window().focusWidget()
        ticks = [card.tick for card in self.cards.cards.values() if card.tick is not None]
        if focus is not None and self.isAncestorOf(focus) and ticks:
            ticks[0].setFocus()

    def _repair_words(self) -> str:
        return self.repair_button.text().rstrip("…")

    def _repaired(self, document: Mapping[str, Any]) -> None:
        """Say what was written, what was left out and where to find it."""

        paused = self._continuation is not None
        self._result = document
        for batch in document.get("batches") or ():
            updates = batch.get("written_genres") or {}
            self._current_genres.update(updates)
            if key := batch.get("undo_operation_id"):
                self._batch_records[str(key)] = tuple(updates)
        undo = document.get("undo") or {}
        if undo.get("available"):
            batches = [str(key) for key in undo.get("operation_ids") or ()]
            self._undo_ids.extend(batches)
            for batch in document.get("batches") or ():
                if key := batch.get("undo_operation_id"):
                    self._undo_counts[str(key)] = int(batch.get("files") or 0)
                    if batch.get("songs") and batch.get("written_at"):
                        when = datetime.fromisoformat(batch["written_at"]).astimezone()
                        self._undo_details[str(key)] = words.GENRES_UNDO_WHEN(
                            when=when.strftime("%Y-%m-%d %H:%M:%S"),
                            songs=", ".join(batch["songs"][:3]),
                        )
            if self._plan is not None:
                self._undo_runs.update(dict.fromkeys(batches, self._run))
        outcomes = document.get("outcomes") or {}
        failed = int(outcomes.get("failed") or 0)
        left_out = failed + int(document.get("refused_count") or 0)
        actions = self._see_activity() if left_out else []
        written = int(document.get("written") or 0)
        if written:
            self._run.wrote = True
            self._show_undo(bool(undo.get("available", self._keeps_undo)))
        if not paused:
            self._take()
        if self._group:
            self._read_page(self._group_page, self.tracks.page_size)
        # Green only when all is well: every chosen track is written, and the check left none open.
        well = bool(written) and not paused and not left_out
        well = well and (self._plan is None or all_clear(self._plan))
        tone: Any = "danger" if failed else "ok" if well else "neutral"
        self.outcome.show_outcome(result_text(document, cancelled=not paused), tone, actions)
        if written:
            self.wrote.emit()

    @Slot(str, str)
    def _on_failed(self, phase: str, message: str) -> None:
        self._end_reading_job(phase)
        if phase == "execute":
            self._clock.stop()
            self.job.progress.wait(None)
            self._execution = None
            self.job.state = "stopped"
            self.job.progress.pause()
        self._token = None
        if self._closed:
            return
        if phase == "execute":
            # It may have written some of them. The next preview reads every track again.
            self._in_doubt = True
            self.cards.untick({key for key, _source in self._parts_of(self._run)})
            self._show_cards()
            self._ask_journal(message)
        self._stopped_at = {"plan": PAGE_CHECK, "execute": PAGE_APPLY}.get(phase)
        if phase == "plan":
            text = words.TOOL_PAGE_CHECK_FAILED(detail=message)
        elif phase == "preview":
            text = words.TOOL_PAGE_PLAN_FAILED(detail=message)
        elif phase == "read":
            text = words.GENRE_FAIL_READ(message=message)
        elif phase == "undo":
            text = f"{words.GENRE_FAIL_UNDO(message=message)} {words.GENRES_BROKE_UNKNOWN()}"
        else:
            text = f"{words.GENRE_FAIL_EXECUTE(message=message)} {words.GENRES_BROKE_UNKNOWN()}"
        actions = self._see_activity() if phase in {"execute", "undo"} else []
        self.outcome.show_outcome(text, "danger", actions)
        self._update()

    def _see_activity(self) -> list[tuple[str, Callable[[], object]]]:
        if not self._can_open_activity:
            return []
        return [(words.GENRES_SEE_ACTIVITY(), self.activity_requested.emit)]

    def _ask_journal(self, message: str) -> None:
        """Ask the journal, off the window's thread, what a repair wrote before it broke off."""

        factory, run = self._read_factory, self._run

        def work(_progress: Callable[[int, int, str], None]) -> object:
            from beatneat.db.genre_repair_repository import (
                genre_repair_open_writes_since,
                genre_repair_writes_since,
            )

            since = run.since or datetime.now(UTC)
            with factory().session_factory() as session:
                wrote = genre_repair_writes_since(session, since)
                return (run, message, wrote, *genre_repair_open_writes_since(session, since))

        self._journal.start("journal", work)

    @Slot(str, object)
    def _on_journal(self, _phase: str, result: object) -> None:
        if self._closed or not isinstance(result, tuple) or result[0] is not self._run:
            return
        run, message, count, broken, going = result
        if self.running or not self._in_doubt or going:
            return  # with a file still on its way, nobody knows yet what the repair did
        self._in_doubt = False
        changed = bool(count or broken)
        self._written = run.before or changed
        told = [words.GENRE_FAIL_EXECUTE(message=message)]
        if broken:
            told.append(words.TOOL_FILES_IN_DOUBT(n=broken))
        if count:
            told.append(words.GENRES_BROKE_WROTE(n=count))
        if not changed:
            told.append(words.GENRES_BROKE_NOTHING())
        self.outcome.show_outcome(" ".join(told), "danger", self._see_activity() if changed else [])
        self._update()

    def shutdown(self) -> None:
        """The main window is closing: stop the repair; later results go nowhere."""

        self._closed = True
        self._clock.stop()
        if self._token is not None:
            self._token.stop()
        for runner in (self._runner, self._pages, self._counter, self._journal):
            runner.discard()
        self.hide()


def _backups_kept(service: object) -> bool | None:
    """Whether a repair would keep its backups for Undo now, as a check says it."""

    from beatneat.automation.genre_repair_operations import keeps_genre_backups

    settings = getattr(service, "_settings", None)
    return keeps_genre_backups(settings()) if callable(settings) else None


def _left_out(preview: Mapping[str, Any]) -> list[str]:
    """What a repair leaves out, and why."""

    lines = []
    if held := int(preview.get("hierarchy_held_count") or 0):
        lines.append(words.GENRE_HELD(n=held))
    if changed := int(preview.get("changed_since_plan") or 0):
        lines.append(words.GENRE_CHANGED(n=changed))
    for item in list(preview.get("path_skipped") or [])[:SAMPLE_ROWS]:
        lines.append(
            words.GENRE_SKIPPED(
                file=PureWindowsPath(str(item.get("path") or "")).name,
                reason=str(item.get("message") or item.get("reason")),
            )
        )
    skipped = int(preview.get("path_skipped_count") or 0)
    if skipped > SAMPLE_ROWS:
        lines.append(words.GENRE_SKIPPED_MORE(n=skipped - SAMPLE_ROWS))
    return lines


__all__ = [
    "GenresPage",
    "PauseToken",
    "duration_text",
    "evidence_text",
    "progress_text",
    "recovery_text",
    "result_text",
]
