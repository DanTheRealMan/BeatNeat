"""Sync to Plex: compare, tick the tracks, update Plex, and see what still needs you.

0.9.9: the page moved to the redesigned tool page (``ToolShell``). It shows what the controller
found and passes on what the person asks for; ``PlexSyncController`` compares, plans and updates
on the window's sync job. The page keeps one comparison until the person updates Plex, compares
again or chooses another scope:

* 0.9.10: a chosen scope lists its tracks at once, read from the library off the window's thread:
  what is compared stands there before anybody compares it. A scope that the person chose, of up
  to ``AT_ONCE`` tracks, is then compared by itself, because a comparison only reads;
* with nothing selected in Library no scope is chosen when the page opens, so an empty selection
  never compares the whole library (0.9.8). The scope that the person chose last stays chosen;
* every change is listed (``plex_sync_rows.py``), and "Plex already matches" appears only when a
  sync would do nothing and every track of the scope was compared in full; what was not is
  counted in the headline and listed with its reason (chip "Not compared");
* Update Plex sends the ticked tracks. The controller first compares them once more (the "plan"):
  Plex may have split an album since, and a merge has no Undo. Its confirmation lists exactly
  what is sent. Leaving the page meanwhile gives the plan up;
* after the update the list holds only the files that still need you.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal, cast

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QHideEvent, QShowEvent
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QWidget,
)

from beatneat import work_wait
from beatneat.application.job_progress import percent_of
from beatneat.db.engine import SessionFactory
from beatneat.db.left_out_files import LeftOutFiles
from beatneat.db.sync_tracks import PART, ListedTracks
from beatneat.messages import current_catalog, display_time, using_catalog
from beatneat.ui import messages_pages, messages_tools_plex
from beatneat.ui import messages_settings as defaults
from beatneat.ui import review_messages as msg
from beatneat.ui.action_availability import report_blocker, set_action_blocker
from beatneat.ui.gui_thread_priority import long_lived_build
from beatneat.ui.job_choices import CancelQuestion, cancel_after_asking
from beatneat.ui.journal_time import journal_time_text
from beatneat.ui.plex_sync_rows import (
    ALL,
    ARTIST_ITEM,
    CHIPS,
    KEPT,
    MATCHES,
    NEW,
    OTHER_COVER,
    STAYS,
    UNREAD,
    Left,
    SyncReview,
    SyncRow,
    beside_text,
    cancelled_review,
    chip_text,
    found_text,
    left_of_comparison,
    left_out_text,
    needs_review,
    not_compared_yet,
    plex_field_value,
    read_back,
    split_albums,
    still_split,
)
from beatneat.ui.plex_sync_table import SyncTable
from beatneat.ui.search_clear import enable_search_clear
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.table_widgets import attach_empty_state
from beatneat.ui.tool_action_bar import set_kind
from beatneat.ui.tool_chips import CountChip, CountChips
from beatneat.ui.tool_header import PAGE_TOUCHES
from beatneat.ui.tool_inspector import InspectorAction, WhyInspector
from beatneat.ui.tool_left_open import LeftOpen, files_left_out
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
Tell = Callable[[int], object]
# ``read_songs(folders, tracks, tell)``: the tracks of saved folders, or these, and what the scan
# says of the folders (as ``not_compared`` of a comparison does). ``tell``: how many it has.
ReadSongs = Callable[
    [tuple[Path, ...], tuple[Path, ...], Tell], tuple[ListedTracks, Sequence[dict[str, Any]]]
]

# One comparison takes this many tracks (``AutomationService._plex_folder_records``).
# Up to so many tracks are compared as soon as the person chose them.
AT_ONCE: Final = 2_000
_AT_ONCE_MS: Final = 700
TRACKS, FOLDERS, LIBRARY = "tracks", "folders", "library"
_NAMED_FOLDERS: Final = 3
_SEARCH_MS: Final = 200
_SEARCH_WIDTH: Final = 420
_JOB_MS: Final = 400
# So long without news, the running line says how long the job waits instead of a time left.
_SILENT_SECONDS: Final = 10
_LOG_LINES: Final = 500


def excluded_drift(
    before: SyncReview, off: set[tuple[int, str]], result: Mapping[str, Any]
) -> list[str]:
    """Report only observed changes, using the verified full values from the same fresh read."""
    verification = result.get("verification")
    if not isinstance(verification, Mapping):
        return []
    fresh: dict[str, Mapping[str, Any] | None] = {}
    for reply in verification.get("items") or ():
        if isinstance(reply, Mapping) and isinstance(path := reply.get("source_path"), str):
            fresh[path] = reply if path not in fresh else None
    changed = []
    for row in before.sent:
        for track in row.tracks:
            if (track, row.chip) not in off:
                continue
            old = before.tracks[track]
            item = fresh.get(old.path)
            previous = (old.prior_values or old.item.get("differences") or {}).get(row.chip)
            if not item or not isinstance(previous, (list, tuple)) or len(previous) != 2:
                continue
            full = item.get("full_comparison_differences")
            known = {"different", "synchronized"}
            gaps = item.get("not_compared") or {}
            if (
                not isinstance(full, Mapping)
                or item.get("status") not in known
                or item.get("full_comparison_status", item.get("status")) not in known
                or not isinstance(gaps, Mapping)
                or ("artwork" if row.chip == "artwork" else "tags") in gaps
            ):
                continue
            expected = item.get("excluded_expected", item.get("expected"))
            pair = full.get(row.chip)
            if isinstance(pair, (list, tuple)) and len(pair) == 2:
                current = pair[1]
            elif (
                row.chip not in full
                and isinstance(expected, Mapping)
                and row.chip in expected
                and expected[row.chip] == previous[0]
            ):
                current = previous[0]
            else:
                continue
            if previous[1] != current:
                was = plex_field_value(row.chip, previous[1])
                now = plex_field_value(row.chip, current)
                changed.append(f"{row.title} · {row.label} ({was} → {now})")
    return changed


class PlexSyncForm(ToolShell):
    """The Sync to Plex page."""

    settings_requested = Signal()
    library_requested = Signal()

    def __init__(
        self,
        controller: PlexSyncController,
        *,
        session_factory: SessionFactory | None = None,
        count_tracks: Callable[[tuple[Path, ...]], int] | None = None,
        count_left_out: Callable[[tuple[Path, ...]], LeftOutFiles] | None = None,
        read_songs: ReadSongs | None = None,
        row_actions: RowActions | None = None,
    ) -> None:
        """``count_tracks`` says how many tracks the folders hold, ``count_left_out`` how many
        files a comparison leaves out, and ``read_songs`` which tracks a scope has (all off the
        window's thread); ``row_actions`` gives the detail pane's buttons for a file."""

        self.phase: SyncPhase = ""
        self._filtered = False
        self._progress_start = 0.0
        self._progress_count = (0, 0)
        self._heard_at = 0.0  # when the job last said something
        self._last_step = ""  # its step in the service's own words
        super().__init__(
            form_title("Sync to Plex"),
            "plex",
            description=msg.PLEX_SYNC_SUBTITLE(),
            touches=PAGE_TOUCHES["plex_sync"],
            writing=lambda: self.phase == "execute",
            running=lambda: self.busy,
        )
        self._controller = controller
        self._count_tracks = count_tracks
        self._count_left_out = count_left_out
        self._read_songs = read_songs
        self._row_actions = row_actions
        # The tracks of the chosen scope before any comparison; None while they are read.
        self.songs: SyncReview | None = None
        self._songs_failed = ""
        self._paths: tuple[Path, ...] = ()  # the selected tracks that ``songs`` lists
        self._began = self._seconds_each = 0.0  # the comparison, and what it took for a track
        self._had = 0  # how many tracks were compared before a stopped comparison went on
        self._chip_chosen = False  # the person looks at one chip while the comparison runs
        self._reading = -1  # how many tracks of the scope are read so far; -1: none is read
        # Whether a comparison follows the list: "" (no), "auto" (a small scope), "now".
        self._next: Literal["", "auto", "now"] = ""
        self._chosen_scope = ""  # the card that the person chose last
        self.prepared = False
        self._rebuild = False
        self._rebuild_off: set[tuple[str, str]] = set()
        self._tracks = 0
        self._roots: tuple[Path, ...] = ()
        self._all_roots: tuple[Path, ...] = ()
        self._counts: dict[str, int] = {}
        self._left_out: dict[str, LeftOutFiles] = {}
        self._setup = ""  # what is missing before anything can be compared
        self.review: SyncReview | None = None
        self._compared: datetime | None = None
        # A comparison made while an automatic update is paused: it only shows.
        self._look_only = False
        self._done = False
        # The ticked tracks that the running update goes without, with the reason.
        self._left: Mapping[int, Left] = {}
        self._reviewed: SyncReview | None = None  # what the finished update was about
        self._chosen_count = 0
        self._nothing_sent = False
        self._last_line = ""  # the newest line of the running step
        self._stopped_at: int | None = None
        self._paused_phase: SyncPhase = "preview"
        self._paused_off: set[tuple[int, str]] = set()
        # A paused update has sent a part, and no comparison has shown yet what is left.
        self.part_sent = False
        self._failed = False  # an update ended early because of a failure, not of Cancel
        self._still_open = ""  # after an update: what stands against "Nothing needs you."

        self.scope_cards = ScopeCards()
        self.scope_cards.changed.connect(lambda _value: self._scope_chosen(by_hand=True))
        self.coverage = CoverageLine()
        self.add_scope(self.scope_cards, self.coverage)
        self.compare_preset = QComboBox()
        self.compare_preset.setAccessibleName(defaults.TOOL_SYNC_COMPARE())
        self.compare_preset.setObjectName("plexSyncPreset")
        for key, title in (
            ("both", defaults.TOOL_BOTH),
            ("tags", defaults.TOOL_TAGS),
            ("covers", defaults.TOOL_COVERS),
            ("custom", defaults.TOOL_CUSTOM),
        ):
            self.compare_preset.addItem(title(), key)
        self.compare_preset.currentIndexChanged.connect(self._preset_changed)
        self.compare_preset.currentIndexChanged.connect(self.header.refresh_effective)
        self.preset_settings = QPushButton(defaults.TOOL_DEFAULT())
        self.preset_settings.setProperty("kind", "quiet")
        self.exclusions = QLabel()
        self.exclusions.setWordWrap(True)
        self.exclusions.setTextFormat(Qt.TextFormat.PlainText)
        self.exclusions.hide()
        self.add_scope(
            QLabel(defaults.TOOL_RUN() + " · " + defaults.TOOL_SYNC_COMPARE()),
            self.compare_preset,
            self.preset_settings,
            self.exclusions,
        )

        self.chips = CountChips()
        self.search = QLineEdit()
        self.search.setObjectName("plexSyncSearch")
        self.search.setPlaceholderText(msg.PLEX_SYNC_SEARCH())
        self.search.setAccessibleName(msg.PLEX_SYNC_SEARCH())
        enable_search_clear(self.search)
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
        self.chips.chosen.connect(lambda _value: self._chip_clicked())

        self.table = SyncTable(lambda: self.busy, session_factory=session_factory)
        self.table.rows.listed.connect(self._listed)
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
            targets=lambda: (self.review, frozenset(self.table.rows.off)),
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
        self._reader = TaskRunner(self, asked=False)
        self._reader.succeeded.connect(self._songs_read)
        self._reader.failed.connect(self._songs_unread)
        self._reader.progress.connect(self._songs_so_far)
        self._auto_timer = QTimer(self)
        self._auto_timer.setSingleShot(True)
        self._auto_timer.setInterval(_AT_ONCE_MS)
        self._auto_timer.timeout.connect(self._compare_by_itself)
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
        self,
        tracks: int,
        roots: tuple[Path, ...],
        all_roots: tuple[Path, ...] = (),
        *,
        filtered: bool = False,
        explicit_tracks: bool = False,
    ) -> None:
        """Open with the selected tracks and the saved folders; a running or paused sync stays.

        0.9.8: with nothing selected in Library no scope is chosen, so Compare waits (it used
        to compare every Scan Scope folder: the whole library at a click)."""

        if self.busy or self._controller.owns_tool_job(self):
            self.refresh()
            return
        was = self.scope_cards.value(), self.chosen_roots()
        self._filtered = filtered
        self._tracks, self._roots = tracks, roots
        self._all_roots = all_roots if len(all_roots) > len(roots) else ()
        self._counts, self._left_out = {}, {}
        self.scope_cards.blockSignals(True)
        self.scope_cards.set_choices(self._choices())
        self.scope_cards.set_value(TRACKS if explicit_tracks else self._scope_to_open(was))
        self.scope_cards.blockSignals(False)
        same = was == (self.scope_cards.value(), self.chosen_roots())
        if not same or was[0] in {"", TRACKS}:
            self._scope_chosen(by_hand=False)
        else:
            self._read_setup()
            self.refresh()
        self._read_counts()

    def _scope_to_open(self, was: tuple[str, tuple[Path, ...]]) -> str:
        """The card to open with: the one that the person chose last, else the selected tracks."""

        usable = {TRACKS: self._tracks, FOLDERS: self._roots, LIBRARY: self._all_roots}
        chosen = self._chosen_scope
        if chosen == FOLDERS and usable[LIBRARY] and was[1] == self._all_roots:
            return LIBRARY  # folders were chosen in Library since: the same folders as before
        if chosen == LIBRARY and not usable[LIBRARY]:
            chosen = FOLDERS
        return chosen if usable.get(chosen) else TRACKS if self._tracks else ""

    def _read_setup(self) -> None:
        """Say what a comparison still needs, with the way to it. 0.9.10: that stays on the page
        whatever is chosen, until it is met: choosing a card wiped it off, and left an empty list
        with a button that was off."""

        self._setup = self._controller.setup_reason()
        settings = (msg.PLEX_SYNC_OPEN_SETTINGS(), self.settings_requested.emit)
        if self._setup:
            self.outcome.show_need(self._setup, actions=(settings,))
            return
        again = (msg.PLEX_SYNC_TRY_AGAIN(), self.compare)
        if problem := self._controller.connection_problem():
            self.outcome.show_need(problem, "danger", (again, settings))
        elif not self.scope_cards.value() or self._none_selected():
            library = (msg.PLEX_SYNC_GO_TO_LIBRARY(), self.library_requested.emit)
            self.outcome.show_need(
                msg.PLEX_SYNC_FILTERED() if self._filtered else msg.PLEX_SYNC_NONE_SELECTED(),
                actions=(library,),
            )
        elif self.songs is not None and self.scope_cards.value() and not self._scope_count():
            library = (msg.PLEX_SIDECARS_OPEN_LIBRARY(), self.library_requested.emit)
            self.outcome.show_need(msg.PLEX_SYNC_NO_TRACKS(), actions=(library,))
        elif self._songs_failed:
            reason = msg.PLEX_SYNC_SONGS_FAILED(reason=self._songs_failed)
            self.outcome.show_need(
                reason, "danger", ((msg.PLEX_SYNC_TRY_AGAIN(), self._list_songs),)
            )
        else:
            self.outcome.show_need("")

    def _none_selected(self) -> bool:
        return self.scope_cards.value() == TRACKS and not self._tracks

    def _choices(self) -> list[ScopeChoice]:
        if self.prepared:
            return [
                ScopeChoice(
                    TRACKS,
                    messages_tools_plex.PLEX_SYNC_AFTER_WRITES(),
                    messages_pages.CONTENT_PREPARE_NOTE(),
                )
            ]
        every = msg.PLEX_SYNC_ALL_FOLDERS()
        choices = [
            ScopeChoice(
                TRACKS,
                msg.PLEX_SYNC_TRACKS_CARD(),
                msg.PLEX_SYNC_TRACKS_NOTE() if self._tracks else msg.PLEX_SYNC_TRACKS_NONE(),
            ),
            ScopeChoice(
                FOLDERS,
                msg.PLEX_SYNC_CHOSEN_FOLDERS() if self._all_roots else every,
                _folder_names(self._roots) or msg.PLEX_SYNC_NO_FOLDERS(),
            ),
        ]
        if self._all_roots:
            choices.append(ScopeChoice(LIBRARY, every, _folder_names(self._all_roots)))
        return choices

    def selection_changed(self, tracks: int) -> None:
        """0.9.8: Library's selection changed since the page showed its count: show the new
        one, and compare nothing until Compare is clicked again."""

        self._show_selection(tracks)
        self._scope_chosen(by_hand=False)
        if tracks:
            self.tell(msg.TOOL_SYNC_SELECTION_CHANGED())

    def _show_selection(self, tracks: int) -> None:
        """The card of the selected tracks follows Library's selection."""

        if tracks == self._tracks:
            return
        chosen = self.scope_cards.value()
        self._tracks = tracks
        self.scope_cards.blockSignals(True)
        self.scope_cards.set_choices(self._choices())
        self.scope_cards.set_value(chosen)
        self.scope_cards.blockSignals(False)

    def chosen_roots(self) -> tuple[Path, ...]:
        """The folders of the chosen card; () for the selected tracks."""

        value = self.scope_cards.value()
        return self._all_roots if value == LIBRARY else self._roots if value == FOLDERS else ()

    def _scope_chosen(self, *, by_hand: bool) -> None:
        """Another scope: list its tracks. ``by_hand``: the person chose it, so a small one is
        compared next."""

        if by_hand:
            self._chosen_scope = self.scope_cards.value()
        self._rebuild = False
        self._rebuild_off.clear()
        self.songs = None
        self._forget()
        self._list_songs("auto" if by_hand else "")

    # The tracks of the scope --------------------------------------------------------------------

    @property
    def reading(self) -> bool:
        """The tracks of the scope are read, or a comparison follows them at once."""

        return self._reading >= 0 or self._next == "now"

    def _list_songs(self, then: Literal["", "auto", "now"] = "") -> None:
        """Read which tracks the chosen scope has. ``then``: whether a comparison follows."""

        read, value = self._read_songs, self.scope_cards.value()
        self._auto_timer.stop()
        self.songs, self._songs_failed, self._next = None, "", then
        self._read_setup()
        chosen = read is not None and value == TRACKS
        self._paths = self._controller.selected_tracks() if chosen else ()
        folders, paths = self.chosen_roots(), self._paths
        if read is None or not (folders or paths):
            self._reading = -1
            self._reader.discard()
            self.refresh()
            return
        catalog = current_catalog()

        def work(progress: Callable[[int, int, str], None]) -> object:
            with long_lived_build(), using_catalog(catalog):
                songs, gaps = read(folders, paths, lambda done: progress(done, 0, ""))
                return not_compared_yet(songs, gaps)

        self._reading = 0

        def start() -> None:
            self._reader.start("songs", work)

        self._reader.replace_when_idle(start)
        self.refresh()

    def _songs_so_far(self, _phase: str, done: int, _total: int, _text: str) -> None:
        self._reading = done
        self.empty_state.refresh()

    def _songs_read(self, _phase: str, result: object) -> None:
        then, self._next = self._next, ""
        self.songs, self._reading = cast(SyncReview, result), -1
        if self.review is None:
            self._show_review(None)
        self._read_setup()
        self.refresh()
        if then == "now":
            self.compare()
        elif then == "auto" and 0 < len(self.songs.songs) <= AT_ONCE:
            self._auto_timer.start()

    def _songs_unread(self, _phase: str, reason: str) -> None:
        self._reading, self._next = -1, ""
        self._songs_failed = reason
        self._read_setup()
        self.refresh()

    def _compare_by_itself(self) -> None:
        """The person chose a small scope: compare it. Anything that stands in the way, or asks a
        question, waits for Compare."""

        waits = self.busy or self.review is not None or not self.isVisible()
        if not (waits or self._scope_blocker()) and self._controller.compares_at_once():
            self.compare()

    def _forget(self) -> None:
        """Another scope: the comparison and its card go."""

        self._auto_timer.stop()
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

        left_out = self._count_left_out

        def work(_progress: object) -> object:
            asked = {value: roots for value, roots in wanted.items() if roots}
            return (
                wanted,
                {value: count(roots) for value, roots in asked.items()},
                {value: left_out(roots) for value, roots in asked.items()} if left_out else {},
            )

        self._counter.start("count", work)

    def _counted(self, _phase: str, result: object) -> None:
        wanted, counts, left_out = cast(
            "tuple[dict[str, tuple[Path, ...]], dict[str, int], dict[str, LeftOutFiles]]", result
        )
        if wanted == {FOLDERS: self._roots, LIBRARY: self._all_roots}:
            self._counts, self._left_out = counts, left_out
            self.refresh()

    def _scope_count(self) -> int | None:
        """How many tracks the chosen scope holds; None while that is not known."""

        if self.songs is not None:
            return len(self.songs.songs)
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
        if self._none_selected():
            return msg.PLEX_SYNC_NONE_SELECTED()
        return msg.PLEX_SYNC_NO_TRACKS() if self._scope_count() == 0 else ""

    def _coverage_text(self) -> str:
        """What the chosen folders cover, in one line (the card counts the selected tracks)."""

        value = self.scope_cards.value()
        if not value:
            return msg.PLEX_SYNC_CHOOSE()
        count = self._scope_count()
        if value == TRACKS:
            return ""
        folders = _folder_names(self.chosen_roots(), full=True)
        covers = folders if count is None else f"{msg.PLEX_SYNC_TRACKS(n=count)} · {folders}"
        if count == 0:
            covers = msg.PLEX_SYNC_NO_TRACKS()
        left_out = self._left_out.get(value, LeftOutFiles())
        said = files_left_out(left_out.unreachable, left_out.gone)
        return f"{covers.rstrip('.')}. {said}" if said else covers

    # What the controller reports ----------------------------------------------------------------

    def compare(self, *, look_only: bool = False) -> None:
        """Compare the chosen scope. It only reads. A connection that nobody tested yet is tested
        first (``PlexSyncController``)."""

        if self._setup:
            self._read_setup()  # its card says what is missing, with the way to the settings
            if self._setup:
                return
        running = msg.TOOL_SYNC_OTHER_SYNC() if self.busy else ""
        if report_blocker(self._scope_blocker() or running, self.tell):
            return
        self._auto_timer.stop()
        if self._read_songs is not None and self.songs is None:
            if self._reading < 0:
                self._list_songs("now")
            self._next = "now"  # the list comes first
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
            self._chosen_scope = scope
            self.scope_cards.set_value(scope)
            self.compare()

    def compares_in_parts(self) -> SyncReview | None:
        """The tracks that the next comparison takes part by part: the ones that a stopped one
        left, or all of a long list. None: one comparison does for all."""

        if (rest := self._rest()) is not None:
            return rest
        songs = self.songs
        return songs if songs is not None and len(songs.songs) > PART else None

    def _rest(self) -> SyncReview | None:
        """A comparison that was stopped before it came to all tracks."""

        review = self.review
        left = review is not None and not review.ended and review.compared and review.waiting
        return review if left else None

    def begin(self, phase: SyncPhase, songs: SyncReview | None = None) -> None:
        """A comparison, a plan or an update starts. ``songs``: a comparison in parts, with what
        its earlier parts found."""

        self.phase = phase
        if phase == "execute" and self.part_sent and self.review and self.review.ended:
            self._show_review(self._reviewed)
            for row in self.table.rows.review.sent:
                if (row.tracks[0], row.chip) in self._paused_off:
                    self.table.rows.tick(row, False)
                elif row.kind == "split":
                    self.table.rows.tick(row, True)
        self._stopped_at = None
        self._paused_phase = "execute" if phase == "execute" else "preview"
        self.tell("")
        self.outcome.set_log(False)
        self.log.clear()
        if phase == "preview":
            self._began, self._had = time.monotonic(), songs.compared if songs else 0
            self._left = {}
            self._chip_chosen = False
            if self.review is None or songs is not self.review:
                self._show_review(songs if self._had else None)
            self._look_only = self._done = False
        self._progress_start = self._heard_at = self._now()
        count = self._scope_count() if phase == "preview" else len(self.table.rows.chosen)
        self._progress_count = (0, count or 0)
        bar = self.run_line.progress_bar
        bar.setRange(0, count or 0)
        bar.setValue(0)
        self._last_line = self._last_step = ""
        self.run_line.progress_label.setText("")
        self.run_line.progress_label.hide()
        self._job_timer.start()
        self.refresh()

    def progress(self, text: str, done: int = 0, total: int = 0) -> None:
        """Keep one count and one time estimate even when the service changes stage."""
        self._heard_at, self._last_step = self._now(), text
        text = _plain_step(text)

        if text != self._last_line:
            self._last_line = text
            self.run_line.progress_label.setText(text)
            self.run_line.progress_label.setVisible(bool(text))
            self.log.appendPlainText(text)
        if total > 0:
            self._progress_count = (min(done, total), total)
            self.run_line.progress_bar.setRange(0, total)
            self.run_line.progress_bar.setValue(min(done, total))
        self._refresh_run()

    def _end(self) -> None:
        self.phase = ""
        self._job_timer.stop()
        self.outcome.set_log(not self.log.document().isEmpty())

    def show_comparison(self, review: SyncReview, *, look_only: bool = False) -> None:
        """List the comparison for the person to choose from.

        ``look_only``: an automatic update is paused, so this page can't update Plex now."""

        self._end()
        self._read_setup()
        self._compared = datetime.now(UTC)
        if self._began and review.compared > self._had:
            self._seconds_each = (time.monotonic() - self._began) / (review.compared - self._had)
        self._began, self._had = 0.0, 0
        if self.songs is not None and not review.songs:
            review = review.about(self.songs.songs)
        self._look_only, self._done = look_only, False
        self._show_review(review)
        self._preset_changed()
        self._rebuild_off.clear()
        if look_only:
            self.tell(msg.PLEX_SYNC_LOOK_ONLY(), actions=(self._continue_update(),))
        self.refresh()
        self._focus_on(self.table if review.rows else self.compare_button)

    def show_part(self, review: SyncReview) -> None:
        """A part of a long comparison is done: its rows join the list, which stays where the
        person looks at it."""

        if not self._chip_chosen and self.chips.value() == UNREAD and review.count(ALL):
            self._show_review(review)
        else:
            self.review = review
            self.table.rows.grow(review)
            self._show_chips(review, self.chips.value() or ALL)
        self.refresh()

    def tell_stopped(self, reason: str) -> None:
        """A long comparison ended early: what it found is listed. ``reason``: it failed."""

        text = f"{reason} {msg.PLEX_SYNC_LISTED_SO_FAR()}" if reason else ""
        rest = msg.PLEX_SYNC_COMPARE_REST(n=len(self.review.waiting) if self.review else 0)
        self.tell(
            text or msg.PLEX_SYNC_STOPPED_EARLY(),
            "danger" if reason else "neutral",
            ((rest, self.compare),),
        )

    def keep_comparison(self, text: str, tone: Tone = "neutral", detail: str = "") -> None:
        """A plan or its confirmation ended without an update: the ticks stay. ``detail`` is the
        technical reason of a failure, for the log."""

        if self.busy:
            self._end()
        self._log(detail)
        self._read_setup()
        self.tell(text, tone)
        self.refresh()

    def show_setup_needed(self) -> None:
        """Plex is not set up, or its connection failed: say so, with the way to its settings."""

        self.show_result("")
        self._read_setup()
        self.refresh()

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
            self._read_setup()
            # What is wrong with the connection stays; anything else is said once.
            known = text == self._controller.connection_problem()
            again = () if known else ((msg.PLEX_SYNC_TRY_AGAIN(), self.compare),)
            self.tell("" if known else text, "danger", again)
        elif ending == "paused":
            if phase == "execute" and result and "sent_paths" in result:
                self._reviewed = self.review
                self._paused_off = self.table.rows.off.copy()
                self._show_review(cancelled_review(result, self.review))
            # What a pause leaves in pieces, the rest of the update can't put together.
            self.tell(split_albums(result or {}).text())
        else:
            self.tell(text)
        self.refresh()
        self._focus_on(self.outcome if text else self.run_line.continue_button)

    def show_stopped(self, result: dict[str, Any], text: str, *, failure: str = "") -> None:
        """0.9.10: an update that was cancelled, or that a ``failure`` ended (its technical
        reason, for the log): how far it came, and what became of each track. Only matching
        read-backs count as verified."""

        before = self._comparison()
        self._log(failure)
        self._failed = failure != ""
        self._end()
        self._show_review(cancelled_review(result, before))
        self._reviewed, self._stopped_at = before, PAGE_APPLY
        self._look_only = self._done = self.part_sent = False
        again = (msg.PLEX_SYNC_COMPARE_AGAIN(), self.compare)
        self.tell(text, "danger" if failure else "neutral", (again,))
        self.refresh()
        self._focus_on(self.outcome)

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
        back = read_back(result, before)
        silent, kept = len(back.unread), len(back.kept)
        artists = before.count(ARTIST_ITEM) if before is not None else 0
        excluded = {before.tracks[t].path for t in self._left} if before else set()
        already = set(result.get("matched_before_send") or ()) - excluded
        selected = {before.tracks[t].path for t in self.table.rows.chosen} if before else set()
        shown = len(((back.matched - excluded) | already) & selected)
        self._chosen_count = len(selected)
        no_send = bool(
            before
            and not (
                result.get("sent_paths")
                or result.get("part_sent_paths")
                or result.get("targeted_scan_count")
                or result.get("library_scan_fallback_count")
            )
            and (self._left or already)
            and all(before.tracks[t].path in already for t in self.table.rows.chosen)
        )
        self._nothing_sent = no_send
        answered = back.checked | back.unread
        missing = number("track_count") > len(answered) or (
            before is not None
            and any(
                before.tracks[t].path not in answered and before.tracks[t].path not in already
                for t in self.table.rows.chosen
            )
        )
        receipts = result.get("sync_rows") or ()
        doubtful = any(row["state"] == "unconfirmed" for row in receipts)
        held = any(row["state"] == "unsent" and row["field"] == "artwork" for row in receipts)
        uncertain = missing or not (back.checked or already)
        self._log(text)
        parts = []
        if no_send and shown and not self._left:
            parts.append(msg.PLEX_SYNC_MATCHES(n=shown))
        elif 0 < shown < len(selected):
            parts.append(msg.PLEX_SYNC_DONE_PART(confirmed=shown, n=len(selected)))
        elif shown:
            parts.append(msg.PLEX_SYNC_DONE(n=shown))
        elif no_send:
            parts.append(msg.PLEX_SYNC_LEFT_NOTHING())
        elif back.checked and (needs or not back.open):
            parts.append(msg.PLEX_SYNC_DONE_NONE())
        if back.checked:
            parts.append(msg.PLEX_SYNC_DONE_READ(time=display_time(datetime.now(UTC))))
        if no_send and self._left:
            parts.append(f"{msg.PLEX_SYNC_COMPARE_AGAIN()}.")
        elif uncertain:
            parts.append(msg.PLEX_SYNC_INCOMPLETE())
        if doubtful:
            parts.append(msg.PLEX_SYNC_UNCONFIRMED())
        if held:
            parts.append(msg.PLEX_SYNC_COVER_HELD())
        if needs:
            parts.append(msg.PLEX_SYNC_DONE_NEEDS(n=needs))
        if silent:
            parts.append(msg.PLEX_SYNC_DONE_UNREAD(n=silent))
        if kept:
            parts.append(msg.PLEX_SYNC_KEEPS(n=kept))
        if artists:
            parts.append(msg.PLEX_SYNC_APART_N(n=artists))
        if failed:
            parts.append(msg.PLEX_SYNC_DONE_FAILED(n=failed))
        if split := still_split(result, before):
            parts.append(msg.PLEX_SYNC_DONE_SPLIT(n=len(split)))
            for album in split:
                self._log(str(album.get("message") or ""))
        if own := split_albums(result).text():
            parts.append(own)
        if before is not None and self._left:
            parts.append(left_out_text(before, self._left))
        # 0.9.9: what was not ticked, and what nobody compared, is no part of "Nothing needs you."
        left, matters = left_of_comparison(result, before, self.table.rows.chosen.union(self._left))
        if before and self.table.rows.off:
            # A verified title does not account for an unticked date on the same track.
            chosen = self.table.rows.chosen
            skipped = sum(
                not self.table.rows.ticked(row) and all(t in chosen for t in row.tracks)
                for row in before.sent
            )
            if skipped:
                left = " ".join(filter(None, (left, msg.PLEX_SYNC_UNSENT_CHANGES(n=skipped))))
                matters = True
        if before is not None:
            drift = excluded_drift(before, self.table.rows.off, result)
            if drift:
                left = " ".join(
                    (left, messages_tools_plex.SYNC_CHANGED_OUTSIDE(), " · ", ", ".join(drift))
                ).strip()
                matters = True
        if back.skipped:
            parts.append(
                messages_tools_plex.SYNC_STILL_DIFFERENT()
                + f" · {sum(map(len, back.skipped.values())):,}"
            )
        parts += [left] if left else []
        if before is not None and before.gone:
            parts.append(files_left_out(0, before.gone))
        if not no_send:
            parts.append(msg.PLEX_SYNC_DONE_KEPT())
        self._done, self._look_only, self.part_sent = True, False, False
        still = [msg.PLEX_SYNC_KEEPS(n=kept)] if kept else []
        if uncertain:
            still.append(msg.PLEX_SYNC_INCOMPLETE())
        self._reviewed, self._still_open = before, " ".join([*still, *([left] if matters else [])])
        listed = needs_review(result, before, self._left, verified=back.matched, selected=selected)
        self._show_review(listed)
        clear = not (
            any(row.kind != "sent" for row in listed.rows)
            or silent
            or self._still_open
            or back.skipped
            or failed
            or needs
        )

        actions: Sequence[tuple[str, Callable[[], object]]] = ()
        if artists and self._row_actions is not None:
            artist = next((row for row in listed.rows if row.kind == "artist"), None)
            if artist is not None:
                actions = tuple(
                    (action.text, action.run) for action in self._row_actions(Path(), artist)
                )
        self.tell(" ".join(parts), "danger" if failed else "ok" if clear else "neutral", actions)
        self.refresh()
        self._focus_on(self.outcome)

    def tell(
        self,
        text: str,
        tone: Tone = "neutral",
        actions: Sequence[tuple[str, Callable[[], object]]] = (),
    ) -> None:
        """Say something in the result card; no text hides it."""

        self.outcome.show_outcome(text, tone, actions)

    def _log(self, text: str) -> None:
        if text:
            self.log.appendPlainText(_plain_step(text))
            self.outcome.set_log(True)

    # The list -----------------------------------------------------------------------------------

    def everything_chosen(self) -> bool:
        """Whether every change is ticked: then the whole scope is synced, with the scan of its
        folders."""

        return self.review is not None and not self.table.rows.off

    def keep_rest(self, review: SyncReview, text: str) -> None:
        """Plex matches the ticked tracks by now: list the other changes, still not ticked."""

        self._show_review(review)
        self.table.rows.tick_all(False)
        self.keep_comparison(text)

    def _scans_only_all(self) -> bool:
        """A comparison of folders of which not everything is ticked: Plex scans only those of
        tracks that it doesn't list yet."""

        return self.scope_cards.value() != TRACKS and not self.everything_chosen()

    def leave_out(self, left: Mapping[int, Left]) -> None:
        """The update goes without these ticked tracks: they changed since the comparison, could
        not be compared again, or could not be reached."""

        self._left = left
        whys = {
            Left.CHANGED: msg.PLEX_SYNC_WHY_LEFT,
            Left.UNREAD: msg.PLEX_SYNC_WHY_UNREAD_AGAIN,
            Left.AWAY: msg.PLEX_SYNC_WHY_NOT_REACHED,
            Left.UNCONFIRMED: msg.PLEX_SYNC_LIST_UNSTABLE,
        }
        for reason, why in whys.items():
            if tracks := [track for track, held in left.items() if held is reason]:
                self.table.rows.leave_out(tracks, why())

    def show_new_list(self, review: SyncReview) -> None:
        """All that was ticked changed: list the new comparison. Nothing in it is confirmed."""

        self.show_comparison(review)
        self.table.rows.leave_out(review.changing, msg.TOOL_PAGE_NOT_CONFIRMED())
        self.tell(msg.PLEX_SYNC_NEW_LIST())

    def _show_review(self, review: SyncReview | None) -> None:
        self.review = review
        shown = review or self.songs or SyncReview()
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self._search_timer.stop()
        # Nothing would change: open on what was not compared, or on what stays in Plex.
        opens = ALL if review is not None else UNREAD
        if not shown.count(ALL):
            opens = next((chip for chip in (*STAYS, MATCHES) if shown.count(chip)), ALL)
        self.table.show_review(shown, opens, start_empty=self.prepared)
        self._show_exclusions()
        self._show_chips(shown, opens)
        self._show_why()

    def _show_chips(self, shown: SyncReview, opens: str) -> None:
        tips = {
            KEPT: msg.PLEX_SYNC_KEPT_TIP(),
            MATCHES: msg.PLEX_SYNC_MATCHING_TIP(),
            UNREAD: msg.PLEX_SYNC_UNREAD_TIP(),
            ARTIST_ITEM: msg.PLEX_SYNC_APART_TIP(),
            OTHER_COVER: msg.PLEX_SYNC_OTHER_COVER_TIP(),
        }
        always = {ALL, MATCHES, UNREAD, NEW} if shown.songs and not shown.ended else {ALL}
        chips = [key for key in shown.chips if key not in CHIPS]
        chips = [key for key in CHIPS if key in always or shown.count(key)] + chips
        self.chips.blockSignals(True)
        self.chips.set_chips([CountChip(key, chip_text(key), tips.get(key, "")) for key in chips])
        self.chips.set_counts({key: shown.count(key) for key in chips})
        self.chips.set_value(opens)
        self.chips.blockSignals(False)

    def _chip_clicked(self) -> None:
        self._chip_chosen = True
        self.search.clear()
        self._search_timer.stop()
        self._filter()

    def _filter(self) -> None:
        chip = self.chips.value() if self.review is not None else UNREAD
        self.table.rows.set_filter(chip or ALL, self.search.text())
        self.table.show_columns()

    def _listed(self) -> None:
        """The list was filtered or sorted."""

        self.empty_state.refresh()
        if self.table.rows.rowCount():
            self.table.selectRow(0)
        self._show_why()

    def settings_changed(self, preset: str) -> None:
        from PySide6.QtCore import QSignalBlocker

        if self.busy or self.paused:
            return
        if self.compare_preset.currentData() != preset:
            self._rebuild_off.clear()
        elif self.review and not self._done:
            # Row numbers can change on a fresh read. Keep the excluded file and field.
            self._rebuild_off = {
                (self.review.tracks[index].path, field) for index, field in self.table.rows.off
            }
        self._rebuild = self._rebuild or bool(self.review and not self._done)
        with QSignalBlocker(self.compare_preset):
            self.compare_preset.setCurrentIndex(self.compare_preset.findData(preset))
        if self._rebuild:
            self._forget()
            self.refresh()

    def rebuild_if_needed(self) -> None:
        if not self._rebuild or self.busy or self.paused:
            return
        self._rebuild = False
        if (
            self.scope_cards.value() == TRACKS
            and self._paths
            and self._controller.selected_tracks() != self._paths
        ):
            return
        self._read_setup()
        if not self._setup and not self._scope_blocker():
            self.compare()

    def _preset_changed(self) -> None:
        review = self.review
        if review is None or self.busy or self._done or self.paused or self.prepared:
            return
        rows = self.table.rows
        preset = self.compare_preset.currentData()
        # Reuse the table's counts and omission keys, in one notification even for a large album.
        rows._reset_ticks()
        rows._set_ticks(
            (
                (track, row.chip)
                for row in review.sent
                if row.kind != "split"
                and (
                    preset == "custom"
                    or (
                        self._rebuild_off
                        and any(
                            (review.tracks[t].path, row.chip) in self._rebuild_off
                            for t in row.tracks
                        )
                    )
                    or (preset == "covers" and row.chip != "artwork")
                    or (preset == "tags" and row.chip == "artwork")
                )
                for track in row.tracks
            ),
            False,
        )

    def _show_exclusions(self) -> None:
        review = self.review
        lines: list[str] = []
        if review and not self._done:
            off = self.table.rows.off
            if off:
                names = dict.fromkeys(
                    row.label
                    for row in review.sent
                    if any((i, row.chip) in off for i in row.tracks)
                )
                lines.extend(
                    (
                        messages_tools_plex.SYNC_EXCLUDED() + " · " + ", ".join(names),
                        messages_tools_plex.SYNC_REFRESH_WARNING(),
                    )
                )
            if review.linked:
                lines.append(
                    messages_tools_plex.SYNC_LINKED_COVERS() + f" · {len(review.linked):,}"
                )
        self.exclusions.setText("\n".join(lines))
        self.exclusions.setVisible(bool(lines))

    def _show_ticks(self) -> None:
        self._show_exclusions()
        self.refresh()
        if self.table.rows.left:  # the pane says why a tick is gone
            self._show_why()

    def _tick_all(self) -> None:
        rows = self.table.rows
        rows.tick_all(bool(rows.off))

    def _empty_text(self) -> str:
        """Why the list is empty."""

        if self._reading >= 0:
            so_far = f": {msg.PLEX_SYNC_SONGS_SO_FAR(n=self._reading)}" if self._reading else "…"
            return msg.PLEX_SYNC_READING_SONGS() + so_far
        if self.busy or self.table.rows.listing:
            return ""
        if self.table.rows.searching:
            return msg.PLEX_SYNC_SEARCH_NONE()
        if self.review is None:
            if self._read_songs is not None and not self._scope_count():
                return msg.PLEX_SYNC_LISTED_HERE()
            return msg.PLEX_SYNC_COMPARE_FIRST()
        if self.review.rows and not self._done:
            return msg.TOOL_PAGE_CHIP_EMPTY()
        if not self._done:
            return msg.TOOL_PAGE_FACT_NOTHING()
        return self._still_open or msg.PLEX_SYNC_DONE_CLEAR()

    def _show_why(self) -> None:
        """The selected row in full, with what else changes for the same track."""

        row, review = self.table.selected(), self.review or self.songs
        if row is None or review is None:
            self.why.show_why(None)
            return
        track = review.tracks[row.tracks[0]] if row.tracks else None
        several = row.kind in {"split", "artist"}  # not about one file
        path = row.path or (track.path if track is not None and not several else "")
        item = track.item if track is not None else {}
        facts: list[tuple[str, str]] = []
        changes: tuple[tuple[str, Change], ...] = ()
        if row.kind in {"unread", "cover", "song"}:
            pass  # the text says why
        elif row.left_out:
            now = msg.PLEX_SYNC_PLEX_ARTIST_NOW() if row.kind == "artist" else row.label
            facts += [(now, row.plex_value), (msg.PLEX_SYNC_COLUMN_FILE(), row.file_value)]
        elif not review.ended:
            changes = tuple(
                (other.label, Change(other.plex_value, other.result))
                for other in self.table.same_track()
                if not other.left_out
            )
        if not review.ended and review.compared and row.kind != "song":
            facts.append((msg.PLEX_SYNC_COMPARED(), self._compared_at()))
            if row.kind == "split":
                facts.append((row.where, ", ".join(review.tracks[t].title for t in row.tracks)))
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
            if item.get(key) and not several
        )
        actions = (
            tuple(self._row_actions(Path(path), row))
            if self._row_actions is not None
            and (
                row.kind in {"artist", "song"}
                or (track is not None and track.is_file and path != "")
            )
            else ()
        )
        self.why.show_why(
            Why(
                title=row.title,
                path=path,
                text=row.why,
                changes=changes,
                facts=tuple(facts),
                note=self.table.rows.why_left(row) or self._together_note(review, row),
                technical=technical,
            ),
            actions,
            writes=not (review.ended or row.left_out),
        )

    @staticmethod
    def _together_note(review: SyncReview, row: SyncRow) -> str:
        """What is ticked with this row, and why."""

        if row.left_out:
            return ""
        if row.chip == "artwork" and row.tracks[0] in review.linked:
            album = row.album or row.where
            return msg.PLEX_SYNC_COVERS_TOGETHER(n=len(review.linked[row.tracks[0]]), album=album)
        return ""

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
            cancel_after_asking(
                self,
                self._controller.sync_job,
                question=CancelQuestion(
                    title=msg.TOOL_PAGE_PLEX(), text=msg.PLEX_SYNC_STOP(), detail=""
                ),
            )
        self.refresh()

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)
        if not event.spontaneous() and self.phase == "plan":
            # Its confirmation would open over a page that is not about it.
            self._controller.leave_tool_plan(self)
        if not event.spontaneous():
            self._auto_timer.stop()
            self.search.clear()
            self._search_timer.stop()
            if self.table.rows.searching:
                self._filter()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if event.spontaneous():
            return
        if not (self.busy or self.paused):
            self._show_selection(self._controller.selected_track_count())
            if (
                self._read_songs is not None
                and self.scope_cards.value() == TRACKS
                and self._controller.selected_tracks() != self._paths
            ):
                self._scope_chosen(by_hand=False)  # Library's selection changed meanwhile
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

    def _comparison(self) -> SyncReview | None:
        """The comparison that the page is about, also while it lists what an update left."""

        shown = self.review
        return self._reviewed if shown is not None and shown.ended else shown

    def left_open(self) -> LeftOpen:
        """What stands against "all is well": what was not compared, and the tracks for which
        Plex keeps its own value. With either, Check and Review are not called done."""

        review = self._comparison()
        if review is None:
            return LeftOpen()
        return LeftOpen(unread=review.unanswered, unsolved=len(review.kept))

    def _facts(self) -> dict[int, str]:
        count = self._scope_count()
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
        elif self.review and self.review.ended and not (self._done or self._failed):
            facts[PAGE_APPLY] = msg.PLEX_SYNC_STEP_CANCELLED()
        if (review := self._comparison()) is not None:
            found = len(review.sent)
            facts[PAGE_CHECK] = msg.TOOL_PAGE_FACT_READ(n=review.read)
            says = [msg.PLEX_SYNC_CHANGES(n=found)] if found else []
            if self._done and review.changing:
                says = [msg.PLEX_SYNC_CHOSEN(chosen=self._chosen_count, n=len(review.changing))]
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
        listed = review or self.songs
        self.filters.setVisible(
            listed is not None
            and bool(listed.rows or listed.songs)
            and not self._done
            and self.phase != "execute"
        )
        self.compare_preset.setEnabled(not (self.prepared or self.paused or self.busy))
        self.preset_settings.setEnabled(not (self.busy or self.paused))
        self.table.setEnabled(self.phase not in {"plan", "execute"})
        self.chips.setVisible(review is not None)
        self.empty_state.refresh()

    def _refresh_scope(self) -> None:
        locked = self.busy or self.paused
        self.scope_cards.set_counts(
            {TRACKS: self._tracks, **self._counts} if self._tracks else self._counts
        )
        for value, card in self.scope_cards.cards.items():
            # Selected tracks can be chosen without any: the page then says how to select some.
            card.setEnabled((value != FOLDERS or bool(self._roots)) and not locked)
        self.coverage.show_text(self._coverage_text())
        self.coverage.setToolTip("\n".join(str(root) for root in self.chosen_roots()))

    def _refresh_summary(self) -> None:
        review, summary = self.review, self.summary
        summary.setVisible(self.phase != "preview" and not self.paused)
        if review is None:
            songs = self.songs.songs if self.songs is not None else ()
            headline = (
                msg.PLEX_SYNC_WAITING_N(n=len(songs)) if songs else msg.PLEX_SYNC_NOT_COMPARED()
            )
            note = " ".join(filter(None, (msg.PLEX_SYNC_START(), self._time_text(len(songs)))))
        elif review.ended and not self._done:
            ended = msg.PLEX_SYNC_UPDATE_STOPPED if self._failed else msg.PLEX_SYNC_CANCELLED_ONLY
            headline, note = ended(), msg.PLEX_SYNC_LOOK_AGAIN()
        elif self._done:
            needs = sum(row.kind != "sent" for row in review.rows)
            headline = (
                msg.PLEX_SYNC_DONE_LIST(n=needs)
                if needs
                else self._still_open or msg.PLEX_SYNC_DONE_CLEAR()
            )
            note = ""
        else:
            chosen = len(self.table.rows.chosen)
            headline = (
                msg.PLEX_SYNC_CONFIRM(n=chosen)
                if self.phase == "execute" and chosen
                else found_text(review, chosen=chosen)
            )
            note = msg.PLEX_SYNC_READ_AT(n=review.read, time=self._compared_at())
            if beside := beside_text(review):
                note += f". {beside}"
            if not review.sends:
                note = f"{note.rstrip('.')}. {msg.PLEX_SYNC_UPDATES_OFF()}"
            if review.gone:
                note = f"{note.rstrip('.')}. {files_left_out(0, review.gone)}"
        summary.headline_label.setText(headline)
        summary.note_label.setText(note)
        summary.note_label.setVisible(bool(note))
        count = self._scope_count()
        button = self.compare_button
        rest = self._rest()
        button.setText(
            msg.PLEX_SYNC_COMPARE_REST(n=len(rest.waiting))
            if rest is not None
            else msg.PLEX_SYNC_COMPARE_AGAIN()
            if review is not None
            else msg.PLEX_SYNC_COMPARE_TRACKS(n=count)
            if count
            else msg.PLEX_SYNC_COMPARE()
        )
        button.setAccessibleName(button.text())
        set_action_blocker(button, self._scope_blocker(), enabled=not self.busy)
        set_kind(button, "primary" if review is None or review.ended else "plain")

    def _time_text(self, tracks: int) -> str:
        """How long a comparison of so many tracks takes, from the last one's speed ("": there
        was none)."""

        seconds = self._seconds_each * tracks
        if not seconds:
            return ""
        minutes = math.ceil(seconds / 60)
        return msg.PLEX_SYNC_MINUTES(n=minutes) if minutes > 1 else msg.PLEX_SYNC_SHORT()

    def _now(self) -> float:
        """The job's own clock."""

        progress = getattr(self._controller.sync_job, "progress", None)
        return time.monotonic() if progress is None else progress.clock()

    def _time_left(self, done: int, total: int) -> str:
        """0.9.10: the time left. Once nothing came for a while, how long that has been and what
        the job waits for: an estimate from before says nothing about a silent server."""

        from beatneat.ui.home_running import eta_words

        quiet = int(self._now() - self._heard_at)
        if quiet > _SILENT_SECONDS:
            progress = getattr(self._controller.sync_job, "progress", None)
            waits_for = "" if progress is None else progress.snapshot().waiting
            if waits_for == work_wait.DRIVE:
                return msg.WORK_WAIT(reason=msg.WORK_DRIVE(), n=quiet)
            if waits_for == work_wait.PLEX or "plex" in self._last_step.casefold():
                return msg.WORK_WAIT(reason=msg.WORK_PLEX(), n=quiet)
            return msg.WORK_QUIET(n=quiet)
        if not (done and total):
            return msg.PLEX_SYNC_ESTIMATING()
        elapsed = max(0.0, self._now() - self._progress_start)
        return eta_words(elapsed * (total - done) / done)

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
        if self.busy:
            done, total = self._progress_count
            left = self._time_left(done, total)
            count = (
                msg.PLEX_SYNC_PROGRESS(
                    done=done, total=total, percent=percent_of(done, total, live=True) or 0
                )
                if total
                else ""
            )
            text = " · ".join(filter(None, (count, left, self._last_line)))
            line.progress_label.setText(text)
            line.progress_label.setAccessibleName(text)
            line.progress_label.show()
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
        ready = review is not None and not review.ended and review.changes_plex
        changes = self.table.rows.ticked_rows if ready else 0
        waiting = self.table.rows.waiting_merges
        label = msg.PLEX_SYNC_UPDATE()
        why, enabled = "", False
        if ready and review is not None:
            says = []
            new = self.table.rows.ticked_new
            only_scans = review.folders > 0 and (
                not review.changing or (not review.sends and new == changes > 0)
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
            merges = len(review.chips.get("split", ())) - waiting
            if merges:
                says.append(msg.PLEX_SYNC_MERGES_TICKED(n=merges))
            if waiting:
                others = msg.PLEX_SYNC_MERGES_OTHERS if merges else msg.PLEX_SYNC_MERGES_UNTICKED
                says.append(others(n=waiting))
            if apart := self.table.rows.parted:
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
                if review is None or (review.ended and not self._done)
                else msg.PLEX_SYNC_LEFT_NOTHING()
                if self._done and self._nothing_sent
                else msg.PLEX_SYNC_SENT()
                if self._done
                else msg.TOOL_PAGE_WHY_NOTHING()
                if review.proven
                else msg.TOOL_PAGE_WHY_OPEN()
            )
        if enabled and self.table.rows.partial_move():
            why, enabled = msg.PLEX_SYNC_PAIR(), False
        bar.set_apply(label, why, enabled=enabled)
        if not ready or review is None or not review.changing:
            bar.set_selection("")
        else:
            bar.set_selection(msg.PLEX_SYNC_CHOSEN(chosen=len(chosen), n=len(review.changing)))
        several = ready and review is not None and (len(review.sent) > 1 or bool(review.merging))
        bar.all_button.setVisible(several)
        bar.all_button.setEnabled(not self.busy)
        bar.all_button.setText(
            msg.TOOL_PAGE_CHOOSE_NONE() if self.everything_chosen() else msg.TOOL_PAGE_CHOOSE_ALL()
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


def _plain_step(text: str) -> str:
    """The service wraps its message in a stage name, positions and an estimate."""
    if "settling metadata" in text.casefold():
        return msg.PLEX_SYNC_SETTLING()
    if "enrich" in text.casefold() and "artist" in text.casefold():
        return msg.PLEX_SYNC_STEP_ARTIST()
    if " · ETA " in text:
        parts = text.rsplit(" · ", 2)[0].split(" · ", 1)
        text = parts[-1]
    if "root scan" in text.casefold() or "fallback scan" in text.casefold():
        return msg.PLEX_SYNC_STEP_SCAN()
    if "_" in text:
        return msg.PLEX_SYNC_WHY_NEEDS()
    return text


def _folder_names(folders: Sequence[Path], *, full: bool = False) -> str:
    """The folders by name: the first of them, and how many more there are."""

    names = [str(folder) if full else folder.name or str(folder) for folder in folders]
    shown, more = ", ".join(names[:_NAMED_FOLDERS]), len(names) - _NAMED_FOLDERS
    return msg.PLEX_SYNC_MORE_FOLDERS(names=shown, n=more) if more > 0 else shown


__all__ = ["AT_ONCE", "FOLDERS", "LIBRARY", "TRACKS", "PlexSyncForm"]
