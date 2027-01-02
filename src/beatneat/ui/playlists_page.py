"""The Playlists page: Arrange, Build, Copies and History on one page (0.9.11).

Arrange picks playlists of any program and shows what three switches do to them: Remove repeats,
Shuffle and Spread. The new order is worked out here while the switches move
(``playlist_arrange_model``), and nothing is asked for or changed. Only the amber button writes:
the server checks each playlist once more, the page compares the server's order with the one on
screen, asks one question, and then says what the program that wrote has answered.

Build is the recipe builder that was a page of its own (``PlexPlaylistsDialog``). Copies has the
playlists that BeatNeat copied to other programs, and which it renews every night (0.9.12).
History lists every change with what can still be done about it.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from functools import cached_property
from secrets import randbits
from time import monotonic
from typing import TYPE_CHECKING, Any, Final

from PySide6.QtCore import QEvent, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QAction, QKeySequence, QResizeEvent, QShortcut, QShowEvent
from PySide6.QtWidgets import QApplication, QBoxLayout, QPushButton, QVBoxLayout, QWidget

from beatneat.application.playlist_contract import Document, SpreadBy
from beatneat.db.engine import SessionFactory
from beatneat.messages import Message, current_catalog, using_catalog
from beatneat.ui import review_messages as words
from beatneat.ui.action_availability import report_blocker
from beatneat.ui.audio_progress import run_line
from beatneat.ui.closing import window_closing
from beatneat.ui.deferred_layout import deferred_layout_timer
from beatneat.ui.playlist_arrange_client import (
    PlaylistClient,
    PlaylistsRead,
    Stop,
    require_writer,
)
from beatneat.ui.playlist_arrange_history import ArrangeHistory, choice_actions, shown_name
from beatneat.ui.playlist_arrange_model import (
    ARTIST,
    ReadPlaylist,
    ShownPlaylist,
    change_words,
    notice_text,
    notice_words,
    playlist_words,
    shown,
)
from beatneat.ui.playlist_arrange_questions import (
    Ending,
    Tone,
    as_change,
    change_question,
    ending,
    refusal,
    settle_question,
)
from beatneat.ui.playlist_board import ManyPlaylists, OnePlaylist
from beatneat.ui.playlist_builder_parts import WarningRow
from beatneat.ui.playlist_copies_view import NightlyCopiesView
from beatneat.ui.playlist_copy_dialog import Kind, PlaylistCopyDialog, ask_copy_name
from beatneat.ui.playlist_picker import PlaylistPicker, can_open, where_words
from beatneat.ui.playlist_switches import SwitchPanel
from beatneat.ui.segmented_choice import SegmentedChoice
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.tool_action_bar import set_kind
from beatneat.ui.tool_header import PAGE_TOUCHES
from beatneat.ui.tool_shell import ToolShell
from beatneat.ui.tool_status_line import OutcomeCard, ago
from beatneat.ui.tool_steps import PAGE_APPLY, PAGE_CHECK, PAGE_DONE, PAGE_REVIEW, PAGE_SCOPE
from beatneat.ui.write_confirmation import WriteConfirmationSpec, confirm_write

if TYPE_CHECKING:
    from beatneat.ui.plex_playlists_dialog import PlexPlaylistsDialog
    from beatneat.ui.tool_server_service import ToolService

ARRANGE: Final = "arrange"
BUILD: Final = "build"
COPIES: Final = "copies"
HISTORY: Final = "history"
_ARRANGED: Final = "arranged"
_BUILT: Final = "built"
_WRITES: Final = frozenset({"execute", "settle"})
# How a playlist ended that nothing was written to.
_NOTHING: Final = frozenset({"stopped", "refused"})
# What only a setting can cure.
_RECOVERY: Final = frozenset({"no_recovery_folder", "recovery_inside"})
# A decision about an unfinished change need not wait for these.
_LISTING: Final = frozenset({"opening", "list", "copies"})
# What the switch to writing calls these steps (``write_blocker``).
_ACTION: Final = "change playlists"
MOST_AT_ONCE: Final = 100
# Several moves of the slider become one picture.
DRAW_DELAY_MS: Final = 80


class _ArrangeBody(QWidget):
    """The switches on the left and what they do on the right; in a narrow window below."""

    # A window 1,080 wide has room for both.
    WIDE_LETTERS = 100

    def __init__(self, panel: SwitchPanel, one: OnePlaylist, many: ManyPlaylists) -> None:
        super().__init__()
        self.setObjectName("playlistArrange")
        self.panel = panel
        self.one = one
        self.many = many
        self._line = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self._line.setContentsMargins(0, 0, 0, 0)
        self._line.setSpacing(14)
        self._line.addWidget(panel)
        right = QWidget()
        column = QVBoxLayout(right)
        column.setContentsMargins(0, 0, 0, 0)
        column.addWidget(one)
        column.addWidget(many)
        self._line.addWidget(right, 1)
        self._settle = deferred_layout_timer(self, self._arrange)

    @property
    def wide(self) -> bool:
        return self._line.direction() == QBoxLayout.Direction.LeftToRight

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._settle.start()

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.LayoutRequest:
            self._settle.start()  # what stands in it changed
        return super().event(event)

    def _arrange(self) -> None:
        letter = self.fontMetrics().averageCharWidth()
        wide = self.width() >= self.WIDE_LETTERS * letter
        self.panel.setMinimumWidth(max(280, 40 * letter) if wide else 0)
        self.panel.setMaximumWidth(max(280, 40 * letter) if wide else 16_777_215)
        direction = QBoxLayout.Direction.LeftToRight if wide else QBoxLayout.Direction.TopToBottom
        if self._line.direction() != direction:
            self._line.setDirection(direction)
        # The splitter of the page doesn't ask how high lines are that wrap. Without this the
        # picture would give them its room. The page scrolls instead.
        height = self._line.heightForWidth(self.width())
        if self.minimumHeight() != height:
            self.setMinimumHeight(height)


class _HistoryBody(QWidget):
    """Both kinds of changes: those of Arrange, and those of Build under its own words."""

    def __init__(self, arranged: ArrangeHistory) -> None:
        super().__init__()
        self.setObjectName("playlistsHistory")
        self.column = QVBoxLayout(self)
        self.column.setContentsMargins(0, 0, 0, 0)
        self.column.setSpacing(10)
        self.kind = SegmentedChoice(
            words.LISTS_HISTORY_KIND(),
            (
                (_ARRANGED, words.LISTS_HISTORY_ARRANGED()),
                (_BUILT, words.LISTS_HISTORY_BUILT()),
            ),
        )
        self.column.addWidget(self.kind)
        self.column.addWidget(arranged, 1)


class PlaylistsPage(ToolShell):
    """``build`` makes the recipe builder; it is made when Build is opened for the first time."""

    # Open Settings at this field.
    settings_requested = Signal(str)
    # The builder was made: the window connects what it asks for.
    builder_made = Signal()
    recovery_changed = Signal(object)

    def __init__(
        self,
        service_factory: Callable[[], ToolService],
        *,
        build: Callable[[], PlexPlaylistsDialog] | None = None,
        session_factory: SessionFactory | None = None,
        confirm: Callable[[QWidget, WriteConfirmationSpec], bool] = confirm_write,
        ask_name: Callable[[QWidget, str], str | None] = ask_copy_name,
        run_copy: Callable[[PlaylistCopyDialog], object] = PlaylistCopyDialog.exec,
        seed: Callable[[], int] = lambda: randbits(32),
        draw_delay: int = DRAW_DELAY_MS,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(
            words.LISTS_TITLE(),
            "plex",
            parent=parent,
            description=words.LISTS_WHAT(),
            touches=PAGE_TOUCHES["playlists"],
            writing=lambda: (
                self._runner.phase in _WRITES
                or self._builder_writes
                or (self._copying is not None and self._copying.writing)
            ),
            # Reading the list is no step a person began: Escape leaves then too.
            running=lambda: (
                (self._runner.busy and self._runner.phase not in _LISTING) or self._builder_runs
            ),
        )
        self.header.touches.set_tip("files", words.LISTS_FILES_TIP())
        self.header.touches.set_tip("can_undo", words.LISTS_FACT_UNDO())
        self._factory, self.build, self._confirm = service_factory, build, confirm
        self._ask_name, self._run_copy = ask_name, run_copy
        self._copying: PlaylistCopyDialog | None = None
        self._builder: PlexPlaylistsDialog | None = None
        self._stop = Stop()
        self._told_to_wait = ""
        self._listed: PlaylistsRead | None = None
        self._list_problem = ""
        # Playlists that were not there any more when they were opened.
        self._gone: set[str] = set()
        self._playlists: list[ReadPlaylist] = []
        self._open: str | None = None
        self._items: list[ShownPlaylist] = []
        self._drawn: object = None
        self._done_change: Document | None = None
        # How the last write ended, until the page shows something else again.
        self._ended: Ending | None = None
        self._told_unfinished = False
        self._reading = self._reading_number = 0
        # The keys were on this page when the playlist was opened, so they go on in it.
        self._keys_here = False
        # What the facts of the read songs are about.
        self._field: SpreadBy = ARTIST
        # What the last write set out to do, for the step Review.
        self._did = ""
        # The picked playlists that this write could not include, with the reasons.
        self._left_out: list[tuple[str, Mapping[str, Any]]] = []
        self._copy_name: str | None = None

        self._since = self._last_update = monotonic()
        self._progress_text = ""
        self._clock = QTimer(self)
        self._clock.setInterval(1000)
        self._clock.timeout.connect(self._waiting_for_answer)
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._finished)
        self._runner.failed.connect(self._failed)
        self._runner.progress.connect(self._show_progress)
        self._drawer = TaskRunner(self, asked=False)
        self._drawer.succeeded.connect(self._drew)
        self._drawer.failed.connect(self._draw_failed)
        self._draw_timer = QTimer(self)
        self._draw_timer.setSingleShot(True)
        self._draw_timer.setInterval(draw_delay)
        self._draw_timer.timeout.connect(self._draw)

        from beatneat.ui import messages_tools_plex as menus

        self.views = SegmentedChoice(
            words.LISTS_VIEW(),
            (
                (ARRANGE, words.LISTS_ARRANGE()),
                (BUILD, menus.LIST_BUILD_UPDATE()),
                (COPIES, words.LISTS_COPIES()),
                (HISTORY, words.LISTS_HISTORY()),
            ),
        )
        self.views.chosen.connect(self.show_view)
        header = self.header.layout()
        if header is not None:
            header.addWidget(self.views)
            from beatneat.ui.wrapping_row import WrappingRowLayout

            repeat_line = QWidget()
            links = WrappingRowLayout(repeat_line)
            links.setContentsMargins(0, 0, 0, 0)
            for title, open_page in (
                (menus.LIST_CHECK_REPEATS, self.turn_on_repeats),
                (
                    menus.LIST_REPEAT_RULES,
                    lambda: self.settings_requested.emit("plex_playlist_repeat_keep"),
                ),
            ):
                button = QPushButton(title())
                button.setProperty("kind", "quiet")
                button.setProperty("actionIcon", "none")
                button.clicked.connect(open_page)
                links.addWidget(button)
            header.addWidget(repeat_line)
            self.views.setContentsMargins(0, 8, 0, 0)
        self._problems = QWidget()
        self._problems.setObjectName("playlistProblems")
        self._problem_rows = QVBoxLayout(self._problems)
        self._problem_rows.setContentsMargins(0, 0, 0, 0)
        self._problem_rows.setSpacing(6)
        self.add_filters(self._problems)

        self.picker = PlaylistPicker(session_factory)
        self.picker.opened.connect(lambda ref: self.open_playlists([ref]))
        self.picker.picked_changed.connect(self.refresh)
        self._seed = seed
        self._arrange_session = session_factory
        self.arranged = ArrangeHistory(session_factory)
        self.arranged.chosen.connect(self._decide)
        self.copies = NightlyCopiesView(session_factory)
        self.copies.chosen.connect(self._renew_every_night)
        self.copies.decided.connect(self._decide)
        self.history_body = _HistoryBody(self.arranged)
        self.history_body.kind.chosen.connect(self._show_history_kind)
        self.set_body(self.picker)

        self.recovery = OutcomeCard()
        self.recovery.close_button.hide()
        self.add_scope(self.recovery)
        self.scope.hide()
        self._open_changes: list[Document] = []
        self._recovery_text = ""
        self.outcome.changed.connect(self._keep_recovery)
        self.outcome.close_button.clicked.connect(self._keep_recovery)
        self.find_files = self.summary.settings_button
        self.find_files.setText(words.LISTS_FIND_FILES())
        self.find_files.setAccessibleName(words.LISTS_FIND_FILES())
        self.find_files.clicked.connect(
            lambda: self.settings_requested.emit("playlist_index_check_mode")
        )
        self.find_files.show()
        self.summary.check_button.setText(words.LISTS_READ_AGAIN())
        self.summary.check_button.setAccessibleName(words.LISTS_READ_AGAIN())
        # The next step is the button in the bar, so this one is quiet.
        set_kind(self.summary.check_button, "")
        self.summary.check_button.clicked.connect(lambda _checked=False: self._look_again())
        self.run_line.pause_button.hide()
        self.run_line.cancel_button.clicked.connect(lambda _checked=False: self._cancel())
        self._build_bar()
        self.refresh()

    # Making the page ------------------------------------------------------------------------------
    @cached_property
    def arrange_body(self) -> _ArrangeBody:
        """Build the editing controls only when the person opens a playlist."""
        panel = SwitchPanel(self._seed)
        one = OnePlaylist(self._arrange_session)
        many = ManyPlaylists()
        panel.changed.connect(self._switches_changed)
        panel.field_changed.connect(self._field_changed)
        panel.others_wanted.connect(self._leave_playlist)
        one.kept.connect(self._keep_in_place)
        many.opened.connect(self._open_one)
        return _ArrangeBody(panel, one, many)

    @property
    def panel(self) -> SwitchPanel:
        return self.arrange_body.panel

    @property
    def one(self) -> OnePlaylist:
        return self.arrange_body.one

    @property
    def many(self) -> ManyPlaylists:
        return self.arrange_body.many

    def _build_bar(self) -> None:
        row = self.bar.buttons.layout()
        self.arrange_button = QPushButton()
        self.arrange_button.setObjectName("playlistArrangeButton")
        self.arrange_button.setProperty("kind", "primary")
        self.arrange_button.setProperty("actionIcon", "none")
        self.arrange_button.clicked.connect(
            lambda _checked=False: self.open_playlists(
                [str(playlist["playlist"]) for playlist in self.picker.picked]
            )
        )
        self.copy_button = QPushButton(words.LISTS_COPY_BUTTON())
        self.copy_button.setObjectName("playlistCopyButton")
        self.copy_button.setProperty("actionIcon", "none")
        if row is not None:
            row.addWidget(self.copy_button)
            row.addWidget(self.arrange_button)
            # The amber button stays the last one.
            row.removeWidget(self.bar.apply_button)
            row.addWidget(self.bar.apply_button)
        self.file_action = QAction(words.LISTS_FILE_ACTION(), self)
        self.file_action.triggered.connect(lambda _checked=False: self._export("file"))
        self.program_action = QAction(words.LISTS_PROGRAM_ACTION(), self)
        self.program_action.triggered.connect(lambda _checked=False: self._export("program"))
        self.bar.more_menu.addAction(self.file_action)
        self.bar.more_menu.addAction(self.program_action)
        self.bar.done.hint_label.setText(words.LISTS_UNDO_HINT())
        self.on_write(self.bar.apply_button, _ACTION, self._change, self._shown_now)
        self.on_write(self.copy_button, _ACTION, self._save_copy, self._shown_now)
        self.on_write(self.bar.undo_button, _ACTION, self._undo, self._shown_now)

    # The four views -------------------------------------------------------------------------------
    @property
    def view(self) -> str:
        return self.views.value()

    @property
    def builder(self) -> PlexPlaylistsDialog | None:
        """The recipe builder, made on the first call."""

        if self._builder is None and self.build is not None:
            builder = self._builder = self.build()
            builder.header.hide()
            # This page has the views; the builder's own switch would be a second one.
            builder.view.hide()
            builder.history_chosen.connect(self._builder_went_to)
            builder.settings_requested.connect(self.settings_requested)
            builder.help_requested.connect(self.help_requested)
            for key in builder.findChildren(
                QShortcut, options=Qt.FindChildOption.FindDirectChildrenOnly
            ):
                # Two pages that both take Escape would cancel each other out.
                if key.key() == QKeySequence(Qt.Key.Key_Escape):
                    key.setEnabled(False)
            self.refresh_write_access()
            self.builder_made.emit()
        return self._builder

    @property
    def _builder_writes(self) -> bool:
        return self._builder is not None and self._builder.writing

    @property
    def _builder_runs(self) -> bool:
        builder = self._builder
        return builder is not None and builder._running is not None and builder._running()

    def show_view(self, view: str) -> None:
        self.views.set_value(view)
        if self._shows_builder and not self.arranged.open_count:
            self.outcome.hide()  # it was about Arrange
        if view == BUILD and self.builder is not None:
            self.builder.view.set_value("builder")
            self.builder._refresh_page()
        elif view == HISTORY:
            self._show_history_kind(self.history_body.kind.value())
        elif view == COPIES and self._listed is not None:
            # A night can have passed since the list was read.
            self._start("copies", lambda client: client.copies())
        self.refresh()

    def _show_history_kind(self, kind: str) -> None:
        self.history_body.kind.set_value(kind)
        if kind == _BUILT and self.builder is not None:
            self.builder.view.set_value("history")
            self.builder._refresh_page()
        self.refresh()

    def _builder_went_to(self, history: bool) -> None:
        """The builder leads to one of its own changes, or back: this page's switch follows."""

        if history and self.view == BUILD:
            self.views.set_value(HISTORY)
            self._show_history_kind(_BUILT)
        elif not history and self.view == HISTORY and self._shows_builder:
            self.views.set_value(BUILD)
            self.refresh()

    @property
    def _shows_builder(self) -> bool:
        return self.view == BUILD or (
            self.view == HISTORY and self.history_body.kind.value() == _BUILT
        )

    # Opening --------------------------------------------------------------------------------------
    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if self._listed is None and not self._list_problem and not self._runner.busy:
            QTimer.singleShot(0, self._first_read)
        elif not event.spontaneous() and self.outcome.isHidden():
            self._tell_unfinished()  # it still waits for a decision

    @Slot()
    def _first_read(self) -> None:
        """BeatNeat's own record first: a change that stopped halfway stands on the page before
        the list is read, which can take long when Plex is slow."""

        if self._listed is None and not self._runner.busy:
            self._start("opening", lambda client: client.changes())

    def turn_on_repeats(self) -> None:
        """The page takes the place of Plex playlist repeats: its name leads here."""

        self.show_view(ARRANGE)
        self.panel.repeats.setChecked(True)

    def refresh_write_access(self) -> None:
        super().refresh_write_access()
        if self._builder is not None:
            self._builder.write_blocker = self.write_blocker
            self._builder.refresh_write_access()

    # Reading --------------------------------------------------------------------------------------
    def _start(
        self, phase: str, work: Callable[[PlaylistClient], object], *, writer: bool = False
    ) -> None:
        """One step off the window's thread, with this window's language and a service of now."""

        if self._runner.busy or window_closing(self):
            return
        catalog, factory = current_catalog(), self._factory
        stop = self._stop = Stop()
        self._told_to_wait = ""

        def run(progress: Progress) -> object:
            with using_catalog(catalog):
                service = factory()
                if writer:
                    require_writer(service, words.LISTS_WRITER_CHANGED)
                return work(PlaylistClient(service, progress, stop))

        self._since = self._last_update = monotonic()
        self._progress_text = ""
        self._clock.start()
        self._runner.start(phase, run)
        self.refresh()

    def _busy_reason(self) -> str:
        return words.LISTS_WAIT() if self._runner.busy else ""

    def _tell_to_wait(self, reason: str) -> None:
        """A click while a step still runs: said beside that step, and gone with it."""

        self._told_to_wait = reason
        self._show_running(True)

    def read_list(self) -> None:
        self._list_problem = ""
        self._forget_ending()
        self._start("list", lambda client: client.overview())

    def _look_again(self) -> None:
        """Read again: what the card said was about before. A change that waits is said again."""

        if not self._open_changes:
            self.outcome.hide()
        self._told_unfinished = False
        self.read_list()

    def open_playlists(self, playlists: Sequence[str]) -> None:
        """Read these playlists and show them with the switches."""

        if not playlists or len(playlists) > MOST_AT_ONCE:
            return
        if report_blocker(self._busy_reason(), self._tell_to_wait):
            return
        self._forget_ending()
        self.outcome.hide()
        self._playlists, self._items, self._open = [], [], None
        self._drawn = None
        here = QApplication.focusWidget()
        self._keys_here = here is not None and self.isAncestorOf(here)
        self._read_again(playlists)

    def _read_again(self, playlists: Sequence[str]) -> None:
        field, self._reading = self.panel.spread_by, len(playlists)
        self._start("read", lambda client: (field, client.read(playlists, field)))

    def _field_changed(self) -> None:
        """Another artist, genre or mood to spread by: the songs' facts are read again."""

        self._forget_ending()
        self.panel.turn_on_spread()
        if self._playlists:
            self._read_again([playlist.ref for playlist in self._playlists])

    def _facts_not_read(self) -> None:
        """The songs' facts are still those of the choice before, so the choice goes back."""

        if self._playlists:
            self.panel.show_field(self._field)
            self._draw()

    def _take_playlists(self, documents: Sequence[Document], field: SpreadBy) -> None:
        before = {playlist.ref: playlist for playlist in self._playlists}
        self._playlists = [
            before[document["playlist"]].read_again(document)
            if document["playlist"] in before
            else ReadPlaylist(document)
            for document in documents
        ]
        self._field = field
        # Other facts give another order for the same songs.
        self._reading_number += 1
        single = self._playlists[0] if len(self._playlists) == 1 else None
        if single is not None:
            self._open = single.ref
            if not single.entries and single.blocked is not None:
                # Nothing to look at: the list with the reason is the better place. How a change
                # ended stays on its card.
                gone = single.blocked["code"] == "gone"
                if self._ended is None:
                    text = notice_words(single.blocked)[0] if gone else notice_text(single.blocked)
                    self.outcome.show_outcome(
                        words.LISTS_LINE(name=single.name, text=text), "danger"
                    )
                self._playlists, self._open = [], None
                if gone:
                    self._forget_gone(single.ref)
        self._items = []
        self._drawn = None
        self._draw()

    def _forget_gone(self, playlist: str) -> None:
        """Take it off the list. The check for playlist files would only do so the next time."""

        if self._listed is None:
            return
        self._gone.add(playlist)
        self._listed = self._still_there(self._listed)
        self.picker.show_playlists(self._listed.playlists)

    def _still_there(self, listed: PlaylistsRead) -> PlaylistsRead:
        rows = [row for row in listed.playlists if row["playlist"] not in self._gone]
        return replace(listed, playlists=rows)

    def _leave_playlist(self) -> None:
        """Back to all picked playlists, or from there to the list."""

        if self._runner.busy:
            return
        self._forget_ending()
        if self._open is not None and len(self._playlists) > 1:
            self._open = None
        else:
            self._playlists, self._items, self._open = [], [], None
        self.outcome.hide()
        self.refresh()
        self._focus_start()

    def _focus_start(self) -> None:
        """Where the keys go on after the page showed something else."""

        (self.panel.repeats if self._playlists else self.picker.table).setFocus()

    def _open_one(self, playlist: str) -> None:
        self._open = playlist
        self.refresh()
        self.panel.others.setFocus()

    # The switches ---------------------------------------------------------------------------------
    def _switches_changed(self) -> None:
        self._forget_ending()
        self._draw_timer.start()
        self.refresh()

    def _keep_in_place(self, entry: str, on: bool) -> None:
        self._forget_ending()
        self._playlists = [
            playlist.with_pin(entry, on=on) if playlist.ref == self._open else playlist
            for playlist in self._playlists
        ]
        self._draw()
        self.refresh()

    def _wanted(self) -> object:
        """What the order on screen must belong to."""

        return (
            self.panel.switches,
            self._reading_number,
            tuple((item.ref, item.digest, item.pinned) for item in self._playlists),
        )

    @property
    def _drawing(self) -> bool:
        return bool(self._playlists) and self._drawn != self._wanted()

    def _draw(self) -> None:
        self._draw_timer.stop()
        if not self._playlists or self._drawer.busy or not self._drawing:
            return
        if self._field != self.panel.spread_by:
            return  # the facts for it are being read
        wanted, playlists, switches = self._wanted(), self._playlists, self.panel.switches
        self._drawer.start(
            "draw", lambda _progress: (wanted, [shown(item, switches) for item in playlists])
        )

    def _drew(self, _phase: str, result: object) -> None:
        wanted, items = result if isinstance(result, tuple) else (None, [])
        if wanted != self._wanted():
            # The switches moved on meanwhile. The old picture stays until the new one is ready.
            self._draw()
            return
        self._drawn, self._items = wanted, items
        self._show_items()
        self.refresh()

    def _draw_failed(self, _phase: str, message: str) -> None:
        self.outcome.show_outcome(message, "danger")

    @property
    def _in_view(self) -> list[ShownPlaylist]:
        if self._open is None:
            return self._items
        return [item for item in self._items if item.playlist.ref == self._open]

    def _show_items(self) -> None:
        on = self.panel.switches.on
        items = self._in_view
        if self._open is None:
            self.many.show_items(items, after=on)
        elif items:
            self.one.show_item(items[0], self.panel.spread_by, after=on)
        self.panel.show_result(items)

    # Changing -------------------------------------------------------------------------------------
    def _shown_now(self) -> object:
        """What a click is about. After the switch to writing the same click goes on only for
        the same playlists, pins and switches."""

        return (self.view, self._open, self._wanted(), self._done_change)

    def _can_change(self) -> list[ShownPlaylist]:
        return [item for item in self._in_view if item.playlist.blocked is None and item.changes]

    def _change(self) -> None:
        if not self._drawing and self.panel.switches.on:
            self._preview(self._can_change(), None)

    def _save_copy(self) -> None:
        items = self._in_view
        if len(items) != 1 or self._drawing:
            return
        name = self._ask_name(self, items[0].playlist.name)
        if name:
            self._preview(items, name)

    def _preview(self, items: Sequence[ShownPlaylist], copy_name: str | None) -> None:
        if not items or self._runner.busy:
            return
        self.outcome.hide()
        self._forget_ending()
        self._copy_name = copy_name
        chosen, switches = [item.playlist for item in items], self.panel.switches
        self._start(
            "preview",
            lambda client: (list(items), client.preview(chosen, switches, copy_name)),
            writer=True,
        )

    def _previewed(self, items: Sequence[ShownPlaylist], answer: Document) -> None:
        if answer.get("cancelled") or answer.get("status") == "cancelled":
            self.outcome.show_outcome(words.LISTS_CANCELLED())
            return
        found = {str(row["playlist"]): row for row in answer["playlists"]}
        pairs = [(item, found[item.playlist.ref]) for item in items if item.playlist.ref in found]
        stopped = [(item.playlist, row["blocked"]) for item, row in pairs if row["blocked"]]
        ready = [(item, row) for item, row in pairs if row["status"] == "ready"]
        if any(row.get("order") != item.order for item, row in pairs if not row["blocked"]):
            # The server knows more than this page did. Never confirm what was not on screen.
            self.outcome.show_outcome(words.LISTS_MOVED_ON())
            self._read_again([playlist.ref for playlist in self._playlists])
            return
        if not ready:
            if stopped:
                self._say_blocked(stopped)
            else:
                self.outcome.show_outcome(words.LISTS_WHY_SAME())
            return
        left_out = [(playlist.name, notice) for playlist, notice in stopped]
        if self._copy_name is None:
            left_out += [
                (item.playlist.name, item.playlist.blocked)
                for item in self._in_view
                if item.playlist.blocked is not None
            ]
        if self.write_refused(_ACTION, self._change, self.bar.apply_button.text(), self._shown_now):
            return
        if window_closing(self) or not self._confirm(
            self, change_question(ready, left_out, self._copy_name)
        ):
            self.outcome.show_outcome(words.LISTS_DECLINED())
            return
        self._did, self._left_out = change_words([item for item, _row in ready]), left_out
        previews = [row for _item, row in ready]
        self._start("execute", lambda client: client.execute(previews), writer=True)

    def _say_blocked(self, rows: Sequence[tuple[ReadPlaylist, Mapping[str, Any]]]) -> None:
        """Why nothing can be changed. A change that is only not possible yet is no alarm."""

        codes = {notice["code"] for _playlist, notice in rows}
        actions: list[tuple[str, Callable[[], object]]] = []
        if "changed" in codes:
            refs = [playlist.ref for playlist in self._playlists]
            actions.append((words.LISTS_READ_AGAIN(), lambda: self._read_again(refs)))
        if codes & _RECOVERY:
            actions.append(
                (
                    words.LISTS_OPEN_SETTINGS(),
                    lambda: self.settings_requested.emit("backup_directory"),
                )
            )
        if "open_change" in codes:
            actions.append((words.LISTS_DONE_HISTORY(), lambda: self.show_view(HISTORY)))
        tone: Tone = "neutral" if codes <= {"not_yet", "changed"} else "danger"
        self.outcome.show_outcome(refusal(rows), tone, tuple(actions))

    def _undo(self) -> None:
        if self._done_change is not None:
            self._decide(self._done_change, "undo", asked=True)

    def _decide(self, change: Mapping[str, Any], choice: str, *, asked: bool = False) -> None:
        """Undo, Continue, Put the old order back, or Keep: ``asked`` when the click has already
        asked whether this window may write."""

        if self._runner.busy and self._runner.phase not in _LISTING:
            return
        button = words.LISTS_LINE(name=shown_name(change), text=choice)
        if not asked and self.write_refused(
            _ACTION, lambda: self._decide(change, choice), button, lambda: dict(change)
        ):
            return
        spec = settle_question(change, choice)
        if window_closing(self) or (spec is not None and not self._confirm(self, spec)):
            return
        if self._runner.phase in _LISTING:
            self._runner.leave_read()  # the list is read again after the change
        self._copy_name, self._did, self._left_out = None, "", []
        self._start("settle", lambda client: [client.settle(change, choice)], writer=True)

    def _wrote(self, rows: Sequence[Document]) -> None:
        """Say what the writer answered, then read everything again: the switches would move the
        songs once more, so they go off."""

        end = self._ended = ending(rows, self._left_out)
        changes = [change for row in rows if (change := as_change(row)) is not None]
        done = [change for change in changes if change["state"] == "done"]
        waiting = [change for change in changes if change["state"] == "open"]
        self._done_change = done[0] if len(done) == 1 and len(rows) == 1 else None
        actions: list[tuple[str, Callable[[], object]]] = []
        if len(waiting) == 1:
            actions += choice_actions(waiting[0], self._decide)
        elif waiting or len(done) > 1 or (not end.finished and _in_history(rows)):
            actions.append((words.LISTS_DONE_HISTORY(), lambda: self.show_view(HISTORY)))
        if end.finished and self.view == ARRANGE:
            actions.append((words.LISTS_DONE_OTHER(), self._another))
        self.outcome.show_outcome(end.text, end.tone, tuple(actions))
        self.outcome.setFocus()
        # The change that just stopped is on the card already.
        self._told_unfinished = True
        if any(row["status"] not in _NOTHING for row in rows):
            self.panel.switch_off()
        self._playlists = [ReadPlaylist(item.document) for item in self._playlists]
        self._start("journal", lambda client: client.changes())

    def _reread(self) -> None:
        refs = [playlist.ref for playlist in self._playlists]
        field = self.panel.spread_by
        self._start("again", lambda client: (client.overview(), (field, client.read(refs, field))))

    def _another(self) -> None:
        self._playlists, self._items, self._open = [], [], None
        self.picker.set_picked([])
        self._forget_ending()
        self.outcome.hide()
        self.refresh()
        self._focus_start()

    def _forget_ending(self) -> None:
        """The page shows something else now, so how the last change ended is over; its Undo
        stays in History."""

        self._ended = None
        self._done_change = None

    def _renew_every_night(self, copy_id: str, on: bool) -> None:
        """The person's choice for one copy. Until it is saved, the checkbox shows what is."""

        if self._runner.busy or self.write_refused(
            _ACTION,
            lambda: self._renew_every_night(copy_id, on),
            words.LISTS_COPIES_TICK(),
            lambda: self.copies.current,
        ):
            self.copies.follow()
            return
        self.outcome.hide()
        self._start(
            "every_night", lambda client: client.renew_every_night(copy_id, on), writer=True
        )

    def _export(self, kind: Kind) -> None:
        """The playlist as a file or in another program. The window asks and writes itself."""

        items, listed = self._in_view, self._listed
        if len(items) != 1 or self._drawing or listed is None:
            return
        if report_blocker(self._busy_reason(), self._tell_to_wait):
            return
        action = self.file_action if kind == "file" else self.program_action
        if self.write_refused(_ACTION, lambda: self._export(kind), action.text(), self._shown_now):
            return
        dialog = self._copying = PlaylistCopyDialog(
            items[0], self._factory, listed.targets or [], kind, parent=self
        )
        dialog.settings_requested.connect(self.settings_requested)
        try:
            self._run_copy(dialog)
        finally:
            self._copying = None
            dialog.shutdown()
            dialog.deleteLater()
        if dialog.written is not None and (kind == "program" or dialog.written.get("change_id")):
            self._start("list", lambda client: client.overview())  # History has one more change

    # Steps that ended -----------------------------------------------------------------------------
    def _finished(self, phase: str, result: Any) -> None:
        if self._stop.ended() and phase in {"read", "preview", "list", "again"}:
            if phase == "again":
                self._playlists, self._items, self._open = [], [], None
                self._list_problem = words.LISTS_CANCELLED()
            else:
                self.outcome.show_outcome(words.LISTS_CANCELLED())
                if phase == "read":
                    self._facts_not_read()
        elif phase == "journal":
            self._record_changes(result)
            self._reread()
        elif phase == "opening":
            self._record_changes(result)
            self._tell_unfinished()
            self.read_list()
        elif phase == "list":
            self._take_list(result)
        elif phase in {"copies", "every_night"}:
            self.copies.show_copies(result)
        elif phase == "read":
            field, documents = result
            if not documents:
                self.outcome.show_outcome(words.LISTS_CANCELLED())
                self._facts_not_read()
            elif field == self.panel.spread_by:
                self._take_playlists(documents, field)
            else:
                self._read_again([str(document["playlist"]) for document in documents])
        elif phase == "preview":
            self._previewed(*result)
        elif phase == "again":
            listed, (field, documents) = result
            self._take_list(listed)
            if documents:
                self._take_playlists(documents, field)
        else:
            self._wrote(result)
        self.refresh()
        if phase == "read" and self._keys_here and not self._runner.busy:
            self._keys_here = False
            self._focus_start()

    def _failed(self, phase: str, message: str) -> None:
        if phase == "journal":
            self._reread()
        elif phase == "opening":
            self.read_list()  # which says it when the changes can't be read
        elif phase == "list":
            self._list_problem = message
        elif phase == "copies":
            self.copies.show_copies(None, message)
        elif phase == "again":
            # The answer of the change stays on its card. What the page showed is out of date.
            self._list_problem = message
            self._playlists, self._items, self._open = [], [], None
        else:
            self.outcome.show_outcome(message, "danger")
            if phase == "read":
                self._facts_not_read()
            elif self._listed is None:
                self.read_list()  # the decision came before the list
        self.refresh()

    def _take_list(self, listed: PlaylistsRead) -> None:
        if self._listed is not None and self._listed.files_checked_at != listed.files_checked_at:
            self._gone.clear()  # that check has looked for them itself
        listed = self._still_there(listed)
        self._listed, self._list_problem = listed, ""
        self.picker.show_playlists(listed.playlists)
        if listed.changes is not None:
            self._record_changes(listed.changes)
        else:
            self.arranged.show_changes(None, listed.changes_problem)
        self.copies.show_copies(listed.copies, listed.copies_problem)
        self._show_problems(listed.problems)
        if not self._told_unfinished:
            self._tell_unfinished()

    def _record_changes(self, changes: list[Document]) -> None:
        self.arranged.show_changes(changes)
        self._open_changes = [row for row in changes if row["state"] == "open"]
        self.recovery_changed.emit(self._open_changes)
        if not self._open_changes:
            if self._recovery_text and self.outcome.message_label.text() == self._recovery_text:
                self.outcome.hide()
            self._recovery_text = ""
            self.scope.hide()
            return
        first = self._open_changes[0]
        self._recovery_text = (
            f"{words.LISTS_UNFINISHED(name=shown_name(first))} {playlist_words(first['message'])}"
        )
        self.recovery.show_outcome(
            self._recovery_text, "danger", choice_actions(first, self._decide)
        )
        self._keep_recovery()

    def _keep_recovery(self) -> None:
        duplicate = (
            not self.outcome.isHidden() and self.outcome.message_label.text() == self._recovery_text
        )
        self.scope.setVisible(bool(self._open_changes) and not duplicate)
        self.outcome.close_button.setVisible(not duplicate or not self._open_changes)

    def _tell_unfinished(self) -> None:
        """A change that stopped halfway waits for a decision: nothing goes on by itself. It is
        said each time the page opens."""

        waiting = self._open_changes
        if not waiting:
            return
        self._told_unfinished = True
        if len(waiting) == 1:
            first = waiting[0]
            detail = playlist_words(first["message"])
            text = f"{words.LISTS_UNFINISHED(name=shown_name(first))} {detail}"
            self.outcome.show_outcome(
                text, "danger", tuple(choice_actions(waiting[0], self._decide))
            )
        else:
            self.outcome.show_outcome(
                words.LISTS_UNFINISHED_MANY(n=len(waiting)),
                "danger",
                ((words.LISTS_DONE_HISTORY(), lambda: self.show_view(HISTORY)),),
            )

    def _show_problems(self, problems: Sequence[Document]) -> None:
        """Each program that could not be read, by name. The list is not complete then."""

        while (item := self._problem_rows.takeAt(0)) is not None:
            if (widget := item.widget()) is not None:
                widget.hide()
                widget.deleteLater()
        for problem in problems:
            row = WarningRow()
            row.text.setText(notice_text(problem))
            row.text.setAccessibleName(row.text.text())
            row.button.setText(words.LISTS_OPEN_SETTINGS())
            settings = problem["code"] in {"not_set_up", "not_checked", "access_refused"}
            row.button.setVisible(settings)
            field = "plex_enabled" if problem["program"] == "plex" else "playlist_index_check_mode"
            row.button.clicked.connect(
                lambda _checked=False, name=field: self.settings_requested.emit(name)
            )
            self._problem_rows.addWidget(row)

    def _show_progress(self, _phase: str, done: int, total: int, message: str) -> None:
        self.run_line.progress_bar.setRange(0, max(0, total))
        self.run_line.progress_bar.setValue(max(0, min(done, total)))
        if not self._stop.asked.is_set():
            now = monotonic()
            self._last_update = now
            if total > 1:
                eta = (now - self._since) * (total - done) / done if done else None
                detail = run_line(done, total, unit="songs", eta_seconds=eta)
                message = " · ".join(filter(None, (message, detail)))
            self._progress_text = message
            self.run_line.progress_label.setText(message)

    def _waiting_for_answer(self) -> None:
        seconds = int(monotonic() - self._last_update)
        if seconds >= 2 and not self._stop.ended():
            wait = words.LISTS_WAITING(seconds=str(seconds))
            self.run_line.progress_label.setText(
                " · ".join(filter(None, (self._progress_text, wait)))
            )

    def _cancel(self) -> None:
        self._stop.asked.set()
        self.run_line.progress_label.setText(words.LISTS_STOPPING())
        self.run_line.cancel_button.setEnabled(False)

    # Showing it all -------------------------------------------------------------------------------
    def refresh(self) -> None:
        """Set every part from what the page knows. Nothing is asked here."""

        builder = self._shows_builder and self._builder is not None
        busy = self._runner.busy
        self._show_body()
        self._keep_recovery()
        unfinished = self.arranged.open_count
        self.views.set_words(
            HISTORY,
            words.LISTS_HISTORY_OPEN(n=unfinished) if unfinished else words.LISTS_HISTORY(),
        )
        self.steps.setVisible(not builder)
        self.bar.setVisible(not builder and self.view == ARRANGE)
        if builder:
            for part in (self.notice, self.summary, self.filters):
                part.hide()
            # What became of a change that was decided on here.
            self._show_running(busy and self._runner.phase in _WRITES)
            return
        super().refresh_write_access()
        picking = self.view == ARRANGE and not self._playlists
        self.steps.setVisible(self.view == ARRANGE)
        self._show_running(busy)
        self.summary.setVisible(picking and self._runner.phase != "read")
        listed = self._listed
        self.filters.setVisible(picking and listed is not None and bool(listed.problems))
        self._show_summary()
        self.arranged.set_ready(not busy)
        self.copies.set_ready(not busy)
        if self._playlists:
            self.panel.set_ready(self._runner.phase not in _WRITES)
            self.one.set_locked(busy)
            self._show_named()
        self._show_bar(busy)
        self._show_steps()

    def _show_body(self) -> None:
        builder = self._builder
        if self.view == HISTORY:
            body: QWidget = self.history_body
        elif self.view == COPIES:
            body = self.copies
        elif self._shows_builder and builder is not None:
            body = builder
        else:
            body = self.arrange_body if self._playlists else self.picker
        if self.body is not body:
            # The frame lets go of the page before, so the builder moves only after this.
            self.set_body(body)
        if self.view == HISTORY:
            built = self._shows_builder and builder is not None
            self.arranged.setVisible(not built)
            if builder is not None and built:
                self.history_body.column.addWidget(builder, 1)
                builder.show()
            elif builder is not None and builder.parent() is self.history_body:
                builder.setParent(None)
        if not self._playlists:
            return
        alone = self._open is not None
        self.one.setVisible(alone and bool(self._in_view))
        self.many.setVisible(not alone)

    def _show_running(self, busy: bool) -> None:
        phase = self._runner.phase
        self.run_line.setVisible(busy)
        if not busy:
            self._clock.stop()
            self.run_line.progress_label.clear()
            self.run_line.progress_bar.setRange(0, 0)
            return
        self.run_line.cancel_button.setEnabled(not self._stop.asked.is_set())
        self.run_line.cancel_button.setVisible(phase not in {"journal", "copies", "every_night"})
        names = [playlist.name for playlist in self._playlists]
        if phase == "execute":
            copied = self._copy_name
            title = (
                words.LISTS_WRITING(name=copied or names[0])
                if len(self._can_change()) <= 1 and (copied or names)
                else words.LISTS_WRITING_MANY(n=len(self._can_change()))
            )
            self.run_line.set_step(
                title, self._told_to_wait or words.LISTS_WRITING_NOTE(), writes=True
            )
        elif phase == "settle":
            self.run_line.set_step(
                words.LISTS_SETTLING(),
                self._told_to_wait or words.LISTS_WRITING_NOTE(),
                writes=True,
            )
        elif phase == "preview":
            title = _counted(
                words.LISTS_PREVIEWING_ONE, words.LISTS_PREVIEWING, len(self._can_change())
            )
            self.run_line.set_step(
                title, self._told_to_wait or words.LISTS_PREVIEWING_NOTE(), writes=False
            )
        elif phase == "read":
            title = _counted(words.LISTS_READING_ONE, words.LISTS_READING, self._reading)
            self.run_line.set_step(title, self._told_to_wait, writes=False)
        elif phase in {"copies", "every_night"}:
            saving = phase == "every_night"
            title = words.LISTS_COPIES_SAVING() if saving else words.LISTS_COPIES_READING()
            self.run_line.set_step(title, self._told_to_wait, writes=False)
        else:
            self.run_line.set_step(words.LISTS_READING_LIST(), self._told_to_wait, writes=False)

    def _show_summary(self) -> None:
        listed, count = self._listed, 0
        if listed is not None:
            count = len(listed.playlists)
        busy = self._runner.busy
        self.summary.check_button.setEnabled(not busy)
        if self._list_problem:
            headline, about = words.LISTS_NOT_READ(), self._list_problem
        elif listed is None:
            headline, about = words.LISTS_READING_LIST(), ""
        else:
            parts = []
            if listed.problems:
                parts.append(words.LISTS_SOME_MISSING())
            # No playlist and a program that did not answer: that is not "none".
            nothing = not count and not listed.problems
            headline = words.LISTS_NONE() if nothing else words.LISTS_COUNT(n=count)
            if nothing:
                parts.append(words.LISTS_NONE_NOTE())
            if listed.files_checked_at and (when := _moment(listed.files_checked_at)):
                parts.append(words.LISTS_FILES_AGE(when=ago(when)))
            about = " ".join(parts)
        self.summary.headline_label.setText(headline)
        self.summary.note_label.setText(about)
        self.summary.note_label.setVisible(bool(about))

    def _show_named(self) -> None:
        """What is arranged, on the panel of the switches."""

        if self._open is None:
            songs = sum(playlist.count for playlist in self._playlists)
            self.panel.show_playlists(
                words.LISTS_COUNT(n=len(self._playlists)), words.PLEX_PLAYLISTS_SONGS(n=songs)
            )
            self.panel.others.setText(words.LISTS_OTHERS())
            return
        playlist = next(item for item in self._playlists if item.ref == self._open)
        listed = self._listed.playlists if self._listed is not None else []
        row = next((row for row in listed if row["playlist"] == playlist.ref), None)
        parts = [] if row is None else [where_words(row)]
        parts.append(words.PLEX_PLAYLISTS_SONGS(n=playlist.count))
        self.panel.show_playlists(playlist.name, " · ".join(parts))
        several = len(self._playlists)
        self.panel.others.setText(
            words.LISTS_BACK_TO_ALL(n=several) if several > 1 else words.LISTS_OTHERS()
        )

    def _show_bar(self, busy: bool) -> None:
        arranging = bool(self._playlists)
        bar = self.bar
        self.arrange_button.setVisible(not arranging)
        bar.apply_button.setVisible(arranging)
        bar.done.setVisible(self._done_change is not None and not busy)
        if not arranging:
            self.copy_button.hide()
            bar.more_button.hide()
            self._show_picked(busy)
            return
        items, changing = self._in_view, self._can_change()
        single = self._open is not None
        waiting = busy or self._drawing
        copies = single and bool(items) and items[0].playlist.copies
        importing = (
            single
            and bool(items)
            and (items[0].playlist.blocked or {}).get("code") == "import_only"
        )
        self.copy_button.setText(
            words.LISTS_SAVE_M3U8() if importing else words.LISTS_COPY_BUTTON()
        )
        self.copy_button.setVisible(copies)
        self.copy_button.setEnabled(not waiting)
        # A playlist that can't be changed can still become a file.
        files = self._listed is not None and self._listed.targets is not None
        bar.more_button.setVisible(
            files and single and bool(items) and bool(items[0].playlist.entries)
        )
        bar.more_button.setEnabled(not waiting)
        blocked = items[0].playlist.blocked if single and items else None
        # A playlist that only its own program can change has no amber button at all.
        bar.apply_button.setVisible(blocked is None)
        on = self.panel.switches.on
        why = self._why_not(items, changing, blocked, busy=busy)
        enabled = not why and not waiting
        if not why:
            left = len(items) - len(changing)
            why = words.LISTS_WHY_SOME(n=left) if left else words.LISTS_WHY_READY()
        bar.set_apply(
            _counted(
                words.LISTS_CHANGE_BUTTON_ONE,
                words.LISTS_CHANGE_BUTTON,
                1 if single else len(changing),
            ),
            why,
            enabled=enabled,
        )
        name = items[0].playlist.name if single and items else ""
        # A copy of a playlist that can't be changed gets the order on screen too.
        moved = [item for item in items if item.changes] if single else changing
        said = change_words(moved) if on and moved else ""
        bar.set_selection(" · ".join(part for part in (name, said) if part))

    def _why_not(
        self,
        items: Sequence[ShownPlaylist],
        changing: Sequence[ShownPlaylist],
        blocked: Mapping[str, Any] | None,
        *,
        busy: bool,
    ) -> str:
        if busy:
            return words.LISTS_WHY_BUSY()
        if blocked is not None:
            return notice_text(blocked)
        if not self.panel.switches.on:
            return words.LISTS_WHY_SWITCH()
        if self._drawing:
            return words.LISTS_WHY_WAIT()
        if changing:
            return ""
        if items and not any(item.playlist.entries for item in items):
            return words.LISTS_WHY_EMPTY()
        if items and all(item.playlist.blocked is not None for item in items):
            return words.LISTS_WHY_NONE_CAN()
        return words.LISTS_WHY_SAME()

    def _show_picked(self, busy: bool) -> None:
        picked = [row for row in self.picker.picked if can_open(row)]
        count = len(picked)
        self.arrange_button.setText(
            _counted(words.LISTS_PICK_BUTTON_ONE, words.LISTS_PICK_BUTTON, count)
        )
        self.arrange_button.setEnabled(0 < count <= MOST_AT_ONCE and not busy)
        self.bar.set_selection(words.LISTS_PICKED(n=count) if count else words.LISTS_PICK_NONE())
        if count > MOST_AT_ONCE:
            why = words.LISTS_PICK_TOO_MANY(n=MOST_AT_ONCE)
        elif not count:
            why = words.LISTS_PICK_HINT()
        else:
            why = words.LISTS_PICK_EACH() if count > 1 else words.LISTS_PICK_SAFE()
        self.bar.set_why(why)
        self.arrange_button.setAccessibleDescription(why)

    def _show_steps(self) -> None:
        phase, playlists = self._runner.phase, self._playlists
        listed = self._listed
        picked = len(playlists) or len(self.picker.picked)
        facts = {
            PAGE_SCOPE: words.LISTS_FACT_PLAYLISTS(n=picked) if picked else words.LISTS_FACT_PICK()
        }
        # A step that left something open never shows the green check.
        partial = set()
        if listed is not None and any(row["code"] != "not_set_up" for row in listed.problems):
            partial.add(PAGE_SCOPE)
        if playlists:
            if len(playlists) == 1:
                facts[PAGE_SCOPE] = playlists[0].name
            songs = sum(len(playlist.entries) for playlist in playlists)
            facts[PAGE_CHECK] = words.LISTS_FACT_READ(n=songs)
            if any(item.unknown or len(item.entries) < item.count for item in playlists):
                partial.add(PAGE_CHECK)
            facts[PAGE_REVIEW] = self._reviewed()
        facts[PAGE_DONE] = words.LISTS_FACT_UNDO()
        ended = self._ended
        if phase in _WRITES or phase == "preview":
            step, stopped = PAGE_APPLY, False
        elif ended is not None:
            # Done with a part left out is not the same as done.
            arrived = ended.finished or (ended.some and ended.tone == "neutral")
            step, stopped = (PAGE_DONE, False) if arrived else (PAGE_APPLY, True)
            if not ended.finished:
                partial.add(PAGE_APPLY)
        elif phase == "read":
            step, stopped = PAGE_CHECK, False
        elif playlists:
            step, stopped = PAGE_REVIEW, False
        else:
            step, stopped = PAGE_SCOPE, False
        self.steps.set_facts(facts)
        self.steps.set_current(step, stopped=stopped, partial=partial)

    def _reviewed(self) -> str:
        if self._ended is not None and self._ended.some:
            return self._did
        if not self.panel.switches.on or not self._items:
            return words.LISTS_FACT_REVIEW()
        return change_words(self._in_view if self._open is not None else self._can_change())

    # Leaving --------------------------------------------------------------------------------------
    def shutdown(self) -> None:
        self._stop.closing.set()
        self._draw_timer.stop()
        self._clock.stop()
        for runner in (self._runner, self._drawer):
            runner.discard()
        if self._builder is not None:
            self._builder.shutdown()
        if self._copying is not None:
            self._copying.shutdown()


def _in_history(rows: Sequence[Document]) -> bool:
    """Whether History has something about them: a playlist nothing happened to isn't there."""

    return any(row["status"] not in _NOTHING or row.get("choices") for row in rows)


def _counted(one: Message, several: Message, count: int) -> str:
    """ "Change playlist" for one (or none yet), "Change 3 playlists" for several."""

    return one() if count <= 1 else several(n=count)


def _moment(text: str) -> datetime | None:
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


__all__ = ["ARRANGE", "BUILD", "HISTORY", "PlaylistsPage"]
