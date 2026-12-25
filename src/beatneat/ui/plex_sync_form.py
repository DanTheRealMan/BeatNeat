"""Sync to Plex: compare, tick the tracks, update Plex, and see what still needs you.

0.9.9: the page moved to the redesigned tool page (``ToolShell``). It shows what the controller
found and passes on what the person asks for; ``PlexSyncController`` compares, plans and updates
on the window's sync job. The page keeps one comparison until the person updates Plex, compares
again or chooses another scope:

* Compare reads the chosen scope. With nothing selected in Library no scope is chosen, so an
  empty selection never compares the whole library (0.9.8);
* every change is listed (``plex_sync_rows.py``), and "Plex already matches" appears only when a
  sync would do nothing and every track of the scope was compared in full; what was not is
  counted in the headline and listed with its reason (chip "Not compared");
* Update Plex sends the ticked tracks. The controller first compares them once more (the "plan"):
  Plex may have split an album since, and a merge has no Undo. Its confirmation lists exactly
  what is sent. Leaving the page meanwhile gives the plan up;
* after the update the list holds only the files that still need you.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal, cast

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QHideEvent, QShowEvent
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLineEdit, QPlainTextEdit, QWidget

from beatneat.db.engine import SessionFactory
from beatneat.messages import display_time
from beatneat.ui import review_messages as msg
from beatneat.ui.action_availability import report_blocker, set_action_blocker
from beatneat.ui.job_choices import cancel_after_asking
from beatneat.ui.journal_time import journal_time_text
from beatneat.ui.plex_sync_rows import (
    ALL,
    KEPT,
    NEW,
    UNREAD,
    SyncReview,
    SyncRow,
    chip_text,
    found_text,
    left_of_comparison,
    left_out_text,
    needs_review,
    read_back,
    still_split,
)
from beatneat.ui.plex_sync_table import SyncTable
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.table_widgets import attach_empty_state
from beatneat.ui.tool_action_bar import set_kind
from beatneat.ui.tool_chips import CountChip, CountChips
from beatneat.ui.tool_inspector import InspectorAction, WhyInspector
from beatneat.ui.tool_left_open import LeftOpen
from beatneat.ui.tool_model import Change, Why
from beatneat.ui.tool_run_labels import form_title
from beatneat.ui.tool_scope import CoverageLine, ScopeCards, ScopeChoice
from beatneat.ui.tool_shell import ToolShell
from beatneat.ui.tool_status_line import Tone
from beatneat.ui.tool_steps import PAGE_APPLY, PAGE_CHECK, PAGE_DONE, PAGE_REVIEW, PAGE_SCOPE

if TYPE_CHECKING:
    from beatneat.ui.plex_sync_controller import PlexSyncController

SyncPhase = Literal["", "preview", "plan", "execute"]
SyncEnding = Literal["", "done", "paused", "failed"]
RowActions = Callable[[Path, SyncRow], Sequence[InspectorAction]]

# One comparison takes this many tracks (``AutomationService._plex_folder_records``).
MAX_TRACKS: Final = 100_000
TRACKS, FOLDERS, LIBRARY = "tracks", "folders", "library"
_SEARCH_MS: Final = 200
_SEARCH_WIDTH: Final = 420
_JOB_MS: Final = 400
_LOG_LINES: Final = 500


class PlexSyncForm(ToolShell):
    """The Sync to Plex page."""

    settings_requested = Signal()

    def __init__(
        self,
        controller: PlexSyncController,
        *,
        session_factory: SessionFactory | None = None,
        count_tracks: Callable[[tuple[Path, ...]], int] | None = None,
        row_actions: RowActions | None = None,
    ) -> None:
        """``count_tracks`` says how many tracks the folders hold (read off the window's
        thread); ``row_actions`` gives the detail pane's buttons for a file."""

        self.phase: SyncPhase = ""
        super().__init__(
            form_title("Sync to Plex"),
            "plex",
            description=msg.PLEX_SYNC_SUBTITLE(),
            touches=("plex", "no_undo"),
            writing=lambda: self.phase == "execute",
            running=lambda: self.busy,
        )
        self._controller = controller
        self._count_tracks = count_tracks
        self._row_actions = row_actions
        self._tracks = 0
        self._roots: tuple[Path, ...] = ()
        self._all_roots: tuple[Path, ...] = ()
        self._counts: dict[str, int] = {}
        self._setup = ""
        self.review: SyncReview | None = None
        self._compared: datetime | None = None
        # A comparison made while an automatic update is paused: it only shows.
        self._look_only = False
        self._done = False
        # The ticked tracks that the running update goes without: they changed meanwhile, or
        # (``_left_unread``) could not be compared again.
        self._left: frozenset[int] = frozenset()
        self._left_unread: frozenset[int] = frozenset()
        self._reviewed: SyncReview | None = None  # what the finished update was about
        self._last_line = ""  # the newest line of the running step
        self._setup_told = False  # the result card says what Plex still needs
        self._stopped_at: int | None = None
        self._paused_phase: SyncPhase = "preview"
        # A paused update has sent a part, and no comparison has shown yet what is left.
        self.part_sent = False
        self._still_open = ""  # after an update: what stands against "Nothing needs you."

        self.scope_cards = ScopeCards()
        self.scope_cards.changed.connect(lambda _value: self._scope_chosen())
        self.coverage = CoverageLine()
        self.add_scope(self.scope_cards, self.coverage)

        self.chips = CountChips()
        self.search = QLineEdit()
        self.search.setObjectName("plexSyncSearch")
        self.search.setPlaceholderText(msg.PLEX_SYNC_SEARCH())
        self.search.setAccessibleName(msg.PLEX_SYNC_SEARCH())
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(_SEARCH_WIDTH)
        search_row = QWidget()
        row = QHBoxLayout(search_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.search, 1)
        row.addStretch(0)
        self.add_filters(self.chips, search_row)
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(_SEARCH_MS)
        self._search_timer.timeout.connect(self._filter)
        self.search.textChanged.connect(lambda _text: self._search_timer.start())
        self.chips.chosen.connect(lambda _value: self._filter())

        self.table = SyncTable(lambda: self.busy, session_factory=session_factory)
        self.table.rows.ticks_changed.connect(self._show_ticks)
        self.table.selectionModel().currentRowChanged.connect(lambda *_rows: self._show_why())
        self.empty_state = attach_empty_state(self.table, self._empty_text)
        self.set_body(self.table)
        self.why = WhyInspector()
        self.set_inspector(self.why)
        self.log = QPlainTextEdit()
        self.log.setObjectName("plexSyncLog")
        self.log.setAccessibleName(msg.PLEX_SYNC_LOG())
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(_LOG_LINES)
        self.log.setMaximumHeight(140)
        self.log.hide()
        self.add_below(self.log)
        self.outcome.log_toggled.connect(self.log.setVisible)

        self.compare_button = self.summary.check_button
        self.compare_button.clicked.connect(lambda: self.compare())
        self.compare_button.setToolTip(msg.PLEX_SYNC_COMPARE_TIP())
        self.apply_button = self.bar.apply_button
        self.on_write(
            self.apply_button,
            "synchronize Plex",
            lambda: controller.apply_tool_preview(self),
            targets=lambda: (self.review, frozenset(self.table.rows.chosen)),
        )
        self.bar.all_button.clicked.connect(self._tick_all)
        line = self.run_line
        line.pause_button.setToolTip(msg.PLEX_SYNC_PAUSE_TIP())
        line.cancel_button.setToolTip(msg.PLEX_SYNC_CANCEL_TIP())
        line.pause_button.clicked.connect(self._pause)
        line.continue_button.clicked.connect(self._continue)
        line.cancel_button.clicked.connect(self._cancel)
        self._job_timer = QTimer(self)
        self._job_timer.setInterval(_JOB_MS)
        self._job_timer.timeout.connect(self._refresh_run)
        self._counter = TaskRunner(self, asked=False)
        self._counter.succeeded.connect(self._counted)
        self.set_scope(0, ())

    @property
    def busy(self) -> bool:
        return self.phase != ""

    @property
    def paused(self) -> bool:
        """A pause left this page's comparison or update for Continue."""

        return not self.busy and self._controller.owns_tool_job(self)

    # Scope ------------------------------------------------------------------------------------

    def set_scope(
        self, tracks: int, roots: tuple[Path, ...], all_roots: tuple[Path, ...] = ()
    ) -> None:
        """Open with the selected tracks and the saved folders; a running or paused sync stays.

        0.9.8: with nothing selected in Library no scope is chosen, so Compare waits (it used
        to compare every Scan Scope folder: the whole library at a click)."""

        if self.busy or self._controller.owns_tool_job(self):
            self.refresh()
            return
        self._tracks, self._roots = tracks, roots
        self._all_roots = all_roots if len(all_roots) > len(roots) else ()
        self._counts = {}
        self.scope_cards.set_choices(self._choices())
        self._forget()
        if tracks:
            self.scope_cards.set_value(TRACKS)
        self._read_setup()
        self.refresh()
        self._read_counts()

    def _read_setup(self) -> None:
        """Say at once what Plex still needs, with its settings; the card goes once it is set up."""

        self._setup = self._controller.setup_reason()
        if self._setup:
            settings = (msg.PLEX_SYNC_OPEN_SETTINGS(), self.settings_requested.emit)
            self.tell(self._setup, actions=(settings,))
            self._setup_told = True
        elif self._setup_told:
            self.tell("")

    def _choices(self) -> list[ScopeChoice]:
        folders = msg.PLEX_SYNC_FOLDERS_NOTE(n=len(self._roots))
        choices = [
            ScopeChoice(
                TRACKS,
                msg.PLEX_SYNC_TRACKS_CARD(),
                msg.PLEX_SYNC_TRACKS_NOTE() if self._tracks else msg.PLEX_SYNC_TRACKS_NONE(),
            ),
            ScopeChoice(
                FOLDERS,
                msg.PLEX_SYNC_FOLDERS_CARD(),
                folders if self._roots else msg.PLEX_SYNC_FOLDERS_NONE(),
            ),
        ]
        if self._all_roots:
            every = msg.PLEX_SYNC_FOLDERS_NOTE(n=len(self._all_roots))
            choices.append(ScopeChoice(LIBRARY, msg.PLEX_SYNC_LIBRARY_CARD(), every))
        return choices

    def selection_changed(self, tracks: int) -> None:
        """0.9.8: Library's selection changed since the page showed its count: show the new
        one, and compare nothing until Compare is clicked again."""

        self._show_selection(tracks)
        self._forget()
        if tracks:
            self.tell(msg.TOOL_SYNC_SELECTION_CHANGED())
        self.refresh()

    def _show_selection(self, tracks: int) -> None:
        """The card of the selected tracks follows Library's selection."""

        if tracks == self._tracks:
            return
        chosen = self.scope_cards.value()
        self._tracks = tracks
        self.scope_cards.blockSignals(True)
        self.scope_cards.set_choices(self._choices())
        if chosen != TRACKS or tracks:
            self.scope_cards.set_value(chosen)
        self.scope_cards.blockSignals(False)

    def chosen_roots(self) -> tuple[Path, ...]:
        """The folders of the chosen card; () for the selected tracks."""

        value = self.scope_cards.value()
        return self._all_roots if value == LIBRARY else self._roots if value == FOLDERS else ()

    def _scope_chosen(self) -> None:
        self._forget()
        self.refresh()

    def _forget(self) -> None:
        """Another scope: the comparison and its card go."""

        self._controller.clear_tool_preview(self)
        self._show_review(None)
        self._look_only = self._done = self.part_sent = False
        self._stopped_at = None
        self.tell("")
        self.outcome.set_log(False)
        self.log.clear()

    def _read_counts(self) -> None:
        """Count the folders' tracks off the window's thread; a newer scope reads again."""

        if self._count_tracks is not None and self._roots:
            self._counter.replace_when_idle(self._start_count)

    def _start_count(self) -> None:
        count = self._count_tracks
        wanted = {FOLDERS: self._roots, LIBRARY: self._all_roots}
        if count is None:
            return

        def work(_progress: object) -> object:
            return wanted, {value: count(roots) for value, roots in wanted.items() if roots}

        self._counter.start("count", work)

    def _counted(self, _phase: str, result: object) -> None:
        wanted, counts = cast("tuple[dict[str, tuple[Path, ...]], dict[str, int]]", result)
        if wanted == {FOLDERS: self._roots, LIBRARY: self._all_roots}:
            self._counts = counts
            self.refresh()

    def _scope_count(self) -> int | None:
        """How many tracks the chosen scope holds; None while that is not known."""

        value = self.scope_cards.value()
        return self._tracks if value == TRACKS else self._counts.get(value)

    def _scope_blocker(self) -> str:
        """Why Compare waits ("" when it can run)."""

        if self._setup:
            return msg.PLEX_SYNC_SETUP()
        if self.paused:
            return msg.TOOL_PAGE_WHY_PAUSED()
        if not self.scope_cards.value():
            return msg.PLEX_SYNC_CHOOSE()
        if (count := self._scope_count()) is not None and count > MAX_TRACKS:
            return msg.PLEX_SYNC_TOO_MANY(n=count, limit=MAX_TRACKS)
        return msg.PLEX_SYNC_NO_TRACKS() if count == 0 else ""

    def _coverage_text(self) -> str:
        """What the chosen folders cover, in one line (the card counts the selected tracks)."""

        value = self.scope_cards.value()
        if not value:
            return msg.PLEX_SYNC_CHOOSE()
        count = self._scope_count()
        if count is not None and count > MAX_TRACKS:
            return msg.PLEX_SYNC_TOO_MANY(n=count, limit=MAX_TRACKS)
        if value == TRACKS:
            return ""
        if count == 0:
            return msg.PLEX_SYNC_NO_TRACKS()
        folders = msg.TOOL_SYNC_FOLDER_COUNT(n=len(self.chosen_roots()))
        return folders if count is None else f"{msg.PLEX_SYNC_TRACKS(n=count)} · {folders}"

    # What the controller reports ----------------------------------------------------------------

    def compare(self, *, look_only: bool = False) -> None:
        """Compare the chosen scope. It only reads."""

        if self._setup:
            self._read_setup()  # its card says what is missing, with the way to the settings
            if self._setup:
                return
        running = msg.TOOL_SYNC_OTHER_SYNC() if self.busy else ""
        if report_blocker(self._scope_blocker() or running, self.tell):
            return
        folders = self.scope_cards.value() != TRACKS
        self._controller.preview_tool_scope(
            self,
            folders,
            self.chosen_roots(),
            tracks=None if folders else self._tracks,
            look_only=look_only,
        )

    def compare_scope(self, scope: str) -> None:
        """Library's menu asks for this scope: compare it at once, unless a sync runs or waits
        here for Continue."""

        if not (self.busy or self.paused):
            self.scope_cards.set_value(scope)
            self.compare()

    def begin(self, phase: SyncPhase) -> None:
        """A comparison, a plan or an update starts."""

        self.phase = phase
        self._stopped_at = None
        self._paused_phase = "execute" if phase == "execute" else "preview"
        self.tell("")
        self.outcome.set_log(False)
        self.log.clear()
        if phase == "preview":
            self._left = self._left_unread = frozenset()
            self._show_review(None)
            self._look_only = self._done = False
        bar = self.run_line.progress_bar
        bar.setRange(0, 0)
        self._last_line = ""
        self.run_line.progress_label.setText("")
        self.run_line.progress_label.hide()
        self._job_timer.start()
        self.refresh()

    def progress(self, text: str, done: int = 0, total: int = 0) -> None:
        """The service's own words for the current step; the log keeps them all."""

        if text != self._last_line:
            self._last_line = text
            self.run_line.progress_label.setText(text)
            self.run_line.progress_label.setVisible(bool(text))
            self.log.appendPlainText(text)
        if total > 0:
            self.run_line.progress_bar.setRange(0, total)
            self.run_line.progress_bar.setValue(min(done, total))
        self._refresh_run()

    def _end(self) -> None:
        self.phase = ""
        self._job_timer.stop()
        self.outcome.set_log(not self.log.document().isEmpty())

    def show_comparison(self, review: SyncReview, *, look_only: bool = False) -> None:
        """List a comparison, with every track that would change ticked, but no split album.
        ``look_only``: an automatic update is paused, so this page can't update Plex now."""

        self._end()
        self._compared = datetime.now(UTC)
        self._look_only, self._done = look_only, False
        self._show_review(review)
        if look_only:
            self.tell(msg.PLEX_SYNC_LOOK_ONLY(), actions=(self._continue_update(),))
        self.refresh()
        self._focus_on(self.table if review.rows else self.compare_button)

    def keep_comparison(self, text: str, tone: Tone = "neutral", detail: str = "") -> None:
        """A plan or its confirmation ended without an update: the ticks stay. ``detail`` is the
        technical reason of a failure, for the log."""

        if self.busy:
            self._end()
        self._log(detail)
        self.tell(text, tone)
        self.refresh()

    def show_setup_needed(self, text: str) -> None:
        """Plex is not set up: say what is missing, and offer its settings."""

        self.show_result(text)
        self._read_setup()

    def show_paused_update(self, files: int) -> None:
        """An automatic update is paused: ask here whether to go on or only to compare."""

        self._show_review(None)
        self._look_only = self._done = False
        self.outcome.set_log(False)
        self.tell(
            msg.PLEX_SYNC_PAUSED_UPDATE(n=files),
            actions=(
                self._continue_update(),
                (msg.PLEX_SYNC_COMPARE_ONLY(), lambda: self.compare(look_only=True)),
            ),
        )
        self.refresh()
        self._focus_on(self.outcome)

    def _continue_update(self) -> tuple[str, Callable[[], object]]:
        return (
            msg.PLEX_SYNC_CONTINUE_UPDATE(),
            lambda: self._controller.continue_paused_update(self),
        )

    def show_result(
        self,
        text: str,
        *,
        verified: bool = False,
        ending: SyncEnding = "",
        result: dict[str, Any] | None = None,
        detail: str = "",
    ) -> None:
        """How a comparison or an update ended, unless it found something to review.

        ``verified``: Plex was read back after the update, and ``result`` says what it shows.
        ``detail`` is the technical reason of a failure, for the log."""

        phase = self.phase
        self._end()
        if verified and result is not None:
            self._show_done(result, text)
            return
        self._stopped_at = None
        self.part_sent = ending == "paused" and (self.part_sent or phase == "execute")
        if ending != "paused":
            self._show_review(None)
        if ending == "failed":
            self._stopped_at = PAGE_APPLY if phase == "execute" else PAGE_CHECK
            self._log(detail)
            self.tell(text, "danger", ((msg.PLEX_SYNC_TRY_AGAIN(), self.compare),))
        elif ending == "paused":
            self.tell("")
        else:
            self.tell(text)
        self.refresh()
        self._focus_on(self.outcome if text else self.run_line.continue_button)

    def show_cancelled(self) -> None:
        """A paused comparison or update was cancelled: nothing is left to continue."""

        sent = self.part_sent
        self.show_result(msg.PLEX_SYNC_CANCELLED_SENT() if sent else msg.PLEX_SYNC_CANCELLED())

    def _show_done(self, result: dict[str, Any], text: str) -> None:
        """What Plex shows now: how many tracks match, the files that still need you, and those
        that were not read back in full or for which Plex keeps its own value."""

        def number(key: str, other: int = 0) -> int:
            value = result.get(key)
            return value if isinstance(value, int) and not isinstance(value, bool) else other

        before = self.review
        failed = number("failed_count")
        needs = number("attention_count")
        tracks = number("track_count", before.compared if before is not None else 0)
        silent, kept = read_back(result)
        shown = max(0, tracks - needs - silent - kept)
        self._log(text)
        parts = []
        if shown:
            parts.append(msg.PLEX_SYNC_DONE(n=shown))
        elif needs or not (silent or kept):
            parts.append(msg.PLEX_SYNC_DONE_NONE())
        if shown or needs or kept or not silent:
            parts.append(msg.PLEX_SYNC_DONE_READ(time=display_time(datetime.now(UTC))))
        if needs:
            parts.append(msg.PLEX_SYNC_DONE_NEEDS(n=needs))
        if silent:
            parts.append(msg.PLEX_SYNC_DONE_UNREAD(n=silent))
        if kept:
            parts.append(msg.PLEX_SYNC_KEEPS(n=kept))
        if failed:
            parts.append(msg.PLEX_SYNC_DONE_FAILED(n=failed))
        if split := still_split(result, before):
            parts.append(msg.PLEX_SYNC_DONE_SPLIT(n=len(split)))
            for album in split:
                self._log(str(album.get("message") or ""))
        if before is not None and self._left:
            parts.append(left_out_text(before, self._left, self._left_unread))
        # 0.9.9: what was not ticked, and what nobody compared, is no part of "Nothing needs you."
        left, matters = left_of_comparison(result, before, self.table.rows.chosen | self._left)
        parts += [left] if left else []
        parts.append(msg.PLEX_SYNC_DONE_KEPT())
        self._done, self._look_only, self.part_sent = True, False, False
        still = [msg.PLEX_SYNC_KEEPS(n=kept)] if kept else []
        self._reviewed, self._still_open = before, " ".join([*still, *([left] if matters else [])])
        listed = needs_review(result, before, self._left, self._left_unread)
        self._show_review(listed)
        clear = not (listed.rows or silent or self._still_open)
        self.tell(" ".join(parts), "danger" if failed else "ok" if clear else "neutral")
        self.refresh()
        self._focus_on(self.outcome)

    def tell(
        self,
        text: str,
        tone: Tone = "neutral",
        actions: Sequence[tuple[str, Callable[[], object]]] = (),
    ) -> None:
        """Say something in the result card; no text hides it."""

        self._setup_told = False
        self.outcome.show_outcome(text, tone, actions)

    def _log(self, text: str) -> None:
        if text:
            self.log.appendPlainText(text)
            self.outcome.set_log(True)

    # The list -----------------------------------------------------------------------------------

    def everything_chosen(self) -> bool:
        """Whether every change is ticked: then the whole scope is synced, with the scan of its
        folders."""

        return self.review is not None and self.table.rows.chosen >= self.review.changing

    def keep_rest(self, review: SyncReview, text: str) -> None:
        """Plex matches the ticked tracks by now: list the other changes, still not ticked."""

        self._show_review(review)
        self.table.rows.tick_all(False)
        self.keep_comparison(text)

    def _scans_only_all(self) -> bool:
        """A comparison of folders of which not everything is ticked: Plex scans only those of
        tracks that it doesn't list yet."""

        return self.scope_cards.value() != TRACKS and not self.everything_chosen()

    def leave_out(self, left: frozenset[int], unread: frozenset[int] = frozenset()) -> None:
        """The update goes without these ticked tracks: they changed since the comparison, or
        could not be compared again (``unread``)."""

        self._left, self._left_unread = left, unread
        if changed := left - unread:
            self.table.rows.leave_out(changed, msg.PLEX_SYNC_WHY_LEFT())
        if unread:
            self.table.rows.leave_out(unread, msg.PLEX_SYNC_WHY_UNREAD_AGAIN())

    def show_new_list(self, review: SyncReview) -> None:
        """All that was ticked changed: list the new comparison. Nothing in it is confirmed."""

        self.show_comparison(review)
        self.table.rows.leave_out(review.changing, msg.TOOL_PAGE_NOT_CONFIRMED())
        self.tell(msg.PLEX_SYNC_NEW_LIST())

    def _show_review(self, review: SyncReview | None) -> None:
        self.review = review
        shown = review or SyncReview()
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self._search_timer.stop()
        self.table.show_review(shown)
        tips = {KEPT: msg.PLEX_SYNC_KEPT_TIP(), UNREAD: msg.PLEX_SYNC_UNREAD_TIP()}
        self.chips.set_chips(
            [CountChip(key, chip_text(key), tips.get(key, "")) for key in shown.chips]
        )
        self.chips.set_counts({key: len(rows) for key, rows in shown.chips.items()})
        if shown.rows and not shown.chips.get(ALL):
            # Nothing would change: open on what was not compared, or on what Plex keeps.
            self.chips.set_value(UNREAD if shown.chips.get(UNREAD) else KEPT)
        self._show_why()

    def _filter(self) -> None:
        self.table.rows.set_filter(self.chips.value() or ALL, self.search.text())
        if self.table.rows.rowCount():
            self.table.selectRow(0)
        self._show_why()

    def _show_ticks(self) -> None:
        self.refresh()
        if self.table.rows.left:  # the pane says why a tick is gone
            self._show_why()

    def _tick_all(self) -> None:
        rows = self.table.rows
        rows.tick_all(not rows.chosen >= rows.review.changing)

    def _empty_text(self) -> str:
        """Why the list is empty."""

        if self.busy:
            return ""
        if self.table.rows.searching:
            return msg.PLEX_SYNC_SEARCH_NONE()
        if self.review is None:
            return msg.PLEX_SYNC_COMPARE_FIRST()
        if self.review.rows:
            return msg.TOOL_PAGE_CHIP_EMPTY()
        if not self._done:
            return msg.TOOL_PAGE_FACT_NOTHING()
        return self._still_open or msg.PLEX_SYNC_DONE_CLEAR()

    def _show_why(self) -> None:
        """The selected row in full, with what else changes for the same track."""

        row, review = self.table.selected(), self.review
        if row is None or review is None:
            self.why.show_why(None)
            return
        track = review.tracks[row.tracks[0]] if row.tracks else None
        path = track.path if track is not None and row.kind != "split" else ""
        item = track.item if track is not None else {}
        needs = row.kind == "needs"
        facts: list[tuple[str, str]] = []
        changes: tuple[tuple[str, Change], ...] = ()
        if row.kind == "unread":
            pass  # no value was read: the text says why
        elif row.left_out:
            facts += [
                (row.label, row.plex_value),
                (msg.PLEX_SYNC_COLUMN_FILE(), row.file_value),
            ]
        elif row.kind == "artist":
            facts += [
                (msg.PLEX_SYNC_PLEX_ARTIST_NOW(), row.plex_value),
                (msg.PLEX_SYNC_COLUMN_FILE(), row.file_value),
            ]
        elif not needs:
            changes = tuple(
                (other.label, Change(other.plex_value, other.result))
                for other in review.rows
                if other.tracks == row.tracks and not other.left_out and other.kind != "artist"
            )
        if not needs:
            facts.append((msg.PLEX_SYNC_COMPARED(), self._compared_at()))
            if row.kind == "field":
                clears = review.blanks == "clear_plex"
                blanks = msg.PLEX_SYNC_BLANKS_CLEAR if clears else msg.PLEX_SYNC_BLANKS_KEEP
                facts.append((msg.PLEX_SYNC_BLANKS(), blanks()))
        technical = tuple(
            (name(), str(item[key]))
            for key, name in (
                ("rating_key", msg.PLEX_SYNC_PLEX_ITEM),
                ("plex_path", msg.PLEX_SYNC_PLEX_PATH),
                ("match_diagnostic", msg.PLEX_SYNC_PLEX_FOUND),
            )
            if item.get(key) and row.kind != "split"
        )
        actions = (
            tuple(self._row_actions(Path(path), row))
            if self._row_actions is not None and track is not None and track.is_file and path
            else ()
        )
        self.why.show_why(
            Why(
                title=row.title,
                path=path,
                text=row.why,
                changes=changes,
                facts=tuple(facts),
                note=self.table.rows.why_left(row)
                or self._together_note(review, row, len(changes) > 1),
                technical=technical,
            ),
            actions,
            writes=not (needs or row.left_out),
        )

    @staticmethod
    def _together_note(review: SyncReview, row: SyncRow, several: bool) -> str:
        """What is ticked with this row, and why."""

        if row.left_out:
            return ""
        if any(track in review.merging for track in row.tracks):
            return msg.PLEX_SYNC_ALBUM_TOGETHER()
        if any(track in review.linked for track in row.tracks):
            return msg.PLEX_SYNC_COVERS_TOGETHER()
        return msg.PLEX_SYNC_TOGETHER() if several else ""

    # The running step ---------------------------------------------------------------------------

    def _pause(self) -> None:
        self._controller.sync_job.pause()
        self._refresh_run()

    def _continue(self) -> None:
        if not self.busy:
            self._controller.sync_job.continue_()
        self.refresh()

    def _cancel(self) -> None:
        """Cancel asks first, except while only the chosen tracks are compared once more."""

        if self.phase == "plan":
            self._controller.sync_job.cancel()
        else:
            cancel_after_asking(self, self._controller.sync_job)
        self.refresh()

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)
        if not event.spontaneous() and self.phase == "plan":
            # Its confirmation would open over a page that is not about it.
            self._controller.leave_tool_plan(self)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if event.spontaneous():
            return
        if not (self.busy or self.paused):
            self._show_selection(self._controller.selected_track_count())
            self._read_setup()
        self.refresh()

    # State --------------------------------------------------------------------------------------

    def step(self) -> int:
        if self.phase in {"plan", "execute"}:
            return PAGE_APPLY
        if self.phase == "preview":
            return PAGE_CHECK
        if self.paused:
            return PAGE_APPLY if self._paused_phase == "execute" else PAGE_CHECK
        if self._stopped_at is not None:
            return self._stopped_at
        if self._done:
            return PAGE_DONE
        return PAGE_SCOPE if self.review is None else PAGE_REVIEW

    def _compared_at(self) -> str:
        """When the shown comparison was made, with its date when that was not today."""

        moment = self._compared
        if moment is None:
            return ""
        today = moment.astimezone().date() == datetime.now().astimezone().date()
        return display_time(moment) if today else journal_time_text(moment)

    def left_open(self) -> LeftOpen:
        """What stands against "all is well": what was not compared, and the tracks for which
        Plex keeps its own value. With either, Check and Review are not called done."""

        review = self._reviewed if self._done else self.review
        if review is None:
            return LeftOpen()
        return LeftOpen(unread=review.unanswered, unsolved=len(review.kept))

    def _facts(self) -> dict[int, str]:
        review, count = self.review, self._scope_count()
        value = self.scope_cards.value()
        card = self.scope_cards.cards.get(value)
        scope = msg.TOOL_PAGE_FACT_CHOOSE()
        if value == TRACKS:
            scope = msg.TOOL_SYNC_TRACK_COUNT(n=count or 0)
        elif card is not None:
            scope = msg.PLEX_SYNC_TRACKS(n=count) if count is not None else card.choice.title
        facts = {
            PAGE_SCOPE: scope,
            PAGE_CHECK: msg.TOOL_PAGE_FACT_READS(),
            PAGE_APPLY: msg.TOOL_PAGE_PLEX(),
            PAGE_DONE: msg.PLEX_SYNC_STEP_DONE(),
        }
        if self.phase == "preview":
            facts[PAGE_CHECK] = msg.TOOL_PAGE_FACT_CHECKING()
        elif self.paused:
            facts[self.step()] = msg.TOOL_PAGE_FACT_PAUSED()
        elif self.phase:
            words = {"plan": msg.TOOL_PAGE_FACT_PLANNING, "execute": msg.TOOL_PAGE_FACT_WRITING}
            facts[PAGE_APPLY] = words[self.phase]()
        if (review := self._reviewed if self._done else review) is not None:
            found = len(review.chips.get(ALL, ()))
            facts[PAGE_CHECK] = msg.TOOL_PAGE_FACT_READ(n=review.read)
            says = [msg.TOOL_PAGE_FACT_FOUND(n=found)] if found else []
            if review.unanswered:
                says.append(msg.TOOL_PAGE_UNREAD(n=review.unanswered))
            elif not found:
                says.append(msg.PLEX_SYNC_KEPT() if review.kept else msg.TOOL_PAGE_FACT_NOTHING())
            facts[PAGE_REVIEW] = " · ".join(says)
        return facts

    def refresh(self) -> None:
        """Every control follows the page's state."""

        step = self.step()
        self.steps.set_current(
            step,
            stopped=self._stopped_at == step and not self.busy,
            partial={PAGE_CHECK, PAGE_REVIEW} if self.left_open() else (),
        )
        self.steps.set_facts(self._facts())
        self._refresh_scope()
        self._refresh_summary()
        self._refresh_run()
        self._refresh_bar()
        review = self.review
        self.filters.setVisible(review is not None and bool(review.rows) and not self._done)
        self.empty_state.refresh()

    def _refresh_scope(self) -> None:
        locked = self.busy or self.paused
        self.scope_cards.set_counts(
            {TRACKS: self._tracks, **self._counts} if self._tracks else self._counts
        )
        usable = {TRACKS: bool(self._tracks), FOLDERS: bool(self._roots)}
        for value, card in self.scope_cards.cards.items():
            card.setEnabled(usable.get(value, True) and not locked)
        self.coverage.show_text(self._coverage_text())
        self.coverage.setToolTip("\n".join(str(root) for root in self.chosen_roots()))

    def _refresh_summary(self) -> None:
        review, summary = self.review, self.summary
        summary.setVisible(self.phase != "preview" and not self.paused)
        if review is None:
            headline, note = msg.PLEX_SYNC_NOT_COMPARED(), msg.PLEX_SYNC_START()
        elif self._done:
            headline = (
                msg.PLEX_SYNC_DONE_LIST(n=len(review.rows))
                if review.rows
                else self._still_open or msg.PLEX_SYNC_DONE_CLEAR()
            )
            note = ""
        else:
            headline = found_text(review)
            note = msg.PLEX_SYNC_READ_AT(n=review.read, time=self._compared_at())
            if not review.sends:
                note += ". " + msg.PLEX_SYNC_UPDATES_OFF()
        summary.headline_label.setText(headline)
        summary.note_label.setText(note)
        summary.note_label.setVisible(bool(note))
        count = self._scope_count()
        button = self.compare_button
        button.setText(
            msg.PLEX_SYNC_COMPARE_AGAIN()
            if review is not None
            else msg.PLEX_SYNC_COMPARE_TRACKS(n=count)
            if count
            else msg.PLEX_SYNC_COMPARE()
        )
        button.setAccessibleName(button.text())
        set_action_blocker(button, self._scope_blocker(), enabled=not self.busy)
        set_kind(button, "primary" if review is None or self._done else "plain")

    def _refresh_run(self) -> None:
        """The running line follows the job: it may be paused from the window's job strip."""

        line, job, paused = self.run_line, self._controller.sync_job, self.paused
        line.setVisible(self.busy or paused)
        if not (self.busy or paused):
            return
        planning = self.phase == "plan"
        title, note = {
            "preview": (msg.PLEX_SYNC_COMPARING(), msg.TOOL_PAGE_RUN_NOTE()),
            "plan": (
                msg.PLEX_SYNC_PLANNING_ALL()
                if self.everything_chosen()
                else msg.PLEX_SYNC_PLANNING(n=len(self.table.rows.chosen)),
                msg.TOOL_PAGE_RUN_NOTE(),
            ),
            "execute": (msg.PLEX_SYNC_UPDATING(), msg.TOOL_PAGE_RUN_NOTE_WRITES()),
            "": (msg.PLEX_SYNC_PAUSED(), msg.PLEX_SYNC_PAUSED_NOTE()),
        }[self.phase]
        writes = self.phase == "execute" or (paused and self._paused_phase == "execute")
        line.set_step(title, note, writes=writes)
        line.progress_bar.setVisible(self.busy)
        line.pause_button.setVisible(self.busy and not planning)
        line.pause_button.setEnabled(job.can_pause())
        line.continue_button.setVisible(paused)
        line.continue_button.setEnabled(job.can_continue())
        line.cancel_button.setText(msg.CANCEL() if planning else msg.TOOL_RUN_CANCEL())
        line.cancel_button.setEnabled(job.can_cancel())

    def _refresh_bar(self) -> None:
        bar, review = self.bar, self.review
        chosen = self.table.rows.chosen
        ready = review is not None and not self._done and review.changes_plex
        changes = review.changes(chosen) if review is not None and ready else ()
        label = msg.PLEX_SYNC_UPDATE()
        why, enabled = "", False
        if ready and review is not None:
            says = []
            new = sum(review.rows[index].tracks[0] in chosen for index in review.chips.get(NEW, ()))
            only_scans = review.folders > 0 and (
                not review.changing or (not review.sends and new == len(changes) > 0)
            )
            part = self._scans_only_all()
            if only_scans:
                # Of a part, only its comparison before the question knows the folders.
                label = (
                    msg.PLEX_SYNC_CONFIRM_BUTTON_SCAN()
                    if part
                    else msg.PLEX_SYNC_SCAN_FOLDERS(n=review.folders)
                )
            elif chosen:
                label = msg.PLEX_SYNC_UPDATE_TRACKS(n=len(chosen))
            enabled = bool(chosen) or not review.changing
            # Merges first: they have no Undo, and one that is not ticked needs its reason.
            merges = review.albums(chosen)
            waiting = review.albums(review.merging.keys() - chosen)
            if merges:
                says.append(msg.PLEX_SYNC_MERGES_TICKED(n=merges))
            if waiting:
                others = msg.PLEX_SYNC_MERGES_OTHERS if merges else msg.PLEX_SYNC_MERGES_UNTICKED
                says.append(others(n=waiting))
            if apart := review.parted(chosen):
                says.append(msg.PLEX_SYNC_PARTED(n=apart))
            if not enabled and not waiting:
                says.append(msg.PLEX_SYNC_CHOOSE_TRACKS())
            if part:
                some = new or (chosen and not review.sends)
                says.append(
                    (msg.PLEX_SYNC_SOME_FOLDERS if some else msg.PLEX_SYNC_NO_FOLDER_SCAN)()
                )
            if only_scans:
                says.append(msg.PLEX_SYNC_SENDS_NOTHING())
            elif chosen:
                says.append(msg.PLEX_SYNC_SENDS())
            if new and not only_scans:
                says.append(msg.PLEX_SYNC_WAITS(n=new))
            says.append(msg.PLEX_SYNC_BAR_NO_UNDO())
            why = " ".join(says)
        if self.busy:
            why, enabled = "", False
        elif self.paused:
            why, enabled = msg.TOOL_PAGE_WHY_PAUSED(), False
        elif self._look_only:
            why, enabled = msg.PLEX_SYNC_LOOK_ONLY(), False
        elif not ready:
            why = (
                msg.PLEX_SYNC_COMPARE_FIRST()
                if review is None
                else msg.PLEX_SYNC_SENT()
                if self._done
                else msg.TOOL_PAGE_WHY_NOTHING()
                if review.proven
                else msg.TOOL_PAGE_WHY_OPEN()
            )
        bar.set_apply(label, why, enabled=enabled)
        if not ready or review is None or not review.changing:
            bar.set_selection("")
        elif chosen:
            bar.set_selection(
                f"{msg.PLEX_SYNC_CHOSEN(n=len(chosen))} · {msg.PLEX_SYNC_CHANGES(n=len(changes))}"
            )
        else:
            bar.set_selection(msg.TOOL_PAGE_NONE_CHOSEN())
        several = ready and review is not None and len(review.changing) > 1
        bar.all_button.setVisible(several)
        bar.all_button.setEnabled(not self.busy)
        bar.all_button.setText(
            msg.TOOL_PAGE_CHOOSE_NONE()
            if review is not None and chosen >= review.changing
            else msg.TOOL_PAGE_CHOOSE_ALL()
        )

    def _focus_on(self, widget: Any) -> None:
        """Move the focus to what the person waits for: only from inside the page, and never
        from a field they type in."""

        focus = QApplication.focusWidget()
        if (
            focus is not None
            and not isinstance(focus, QLineEdit)
            and (focus is self or self.isAncestorOf(focus))
            and not widget.isHidden()
        ):
            widget.setFocus(Qt.FocusReason.OtherFocusReason)


__all__ = ["FOLDERS", "LIBRARY", "MAX_TRACKS", "TRACKS", "PlexSyncForm"]
