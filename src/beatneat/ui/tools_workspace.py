"""The Tools workspace (0.8.9, Activity and Tools): every maintenance tool in one place.

The list (``ui/tools_list_page.py``) shows the tools in groups, each row with its name, what it
does, what it touches and its state as a badge. The Library check-up has its own page
(``ui/tools_checkup.py``). A converted tool opens the five-step page (``ui/tool_run.py``) in this
workspace; the others open today's window or action, so every capability stays reachable.

The badges are read off the GUI thread in the desktop application
(``application/tool_states.py``); a tool's audit from Tools is remembered as interface state
(``ui-tool-audits-v1``) so its badge says when it last ran and what it found, and the tools opened
last are too (``ui-tools-recent-v1``).

0.8.37 (part RD2, 6A stage 2): the duplicate-copies tool lives in Duplicates (its More menu)
and opens the five-step page here with Back returning to Duplicates (``open_tool``'s
``origin``); the Plex tools open their pages from this list (shown once Plex is set up).

0.8.34 (part SB): in the desktop application the page opens before its groups, which follow the
first frame (``widgets_built`` hands each to the window, which gives it what every page's widgets
get); a group's rows are built when it unfolds, the check-up's page when it opens and the five-step
page when the first tool opens. Building everything at the
first open blocked the window for 0.3-1.2 s on a production-size library. ``rows``, ``groups`` and
``run_page`` build what is still missing when they are asked for.

0.9.9: the list is the page; the groups fold and the search opens tools. A tool opened from the
list while another one runs waits on the list, which says so.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QLabel, QStackedWidget, QVBoxLayout, QWidget

from beatneat.application.deep_check_facts import DeepCheckFacts, read_deep_check_facts
from beatneat.application.library_checkup import CheckupRunOverview, read_checkup_run_overview
from beatneat.application.tool_states import ToolState, read_tool_states
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, database_path_of
from beatneat.db.library_checkup_repository import CheckupRepository
from beatneat.db.ui_state_repository import (
    RecentToolsRepository,
    ToolAuditRecord,
    ToolAuditRepository,
    kept_recent_tools,
)
from beatneat.ui import review_messages as m
from beatneat.ui.media_servers_page import OVERVIEW, TASK
from beatneat.ui.navigation_history import Place
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.tool_adapters_folder_art import FolderArtworkTool
from beatneat.ui.tool_catalog import ADAPTERS, TOOL_GROUPS, TOOLS_BY_KEY, resolve_tool
from beatneat.ui.tool_form_page import ToolFormPage
from beatneat.ui.tool_run import ToolAdapter, ToolRunPage, audit_key
from beatneat.ui.tool_shell import ToolShell
from beatneat.ui.tool_words import tool_name
from beatneat.ui.tools_checkup import LibraryCheckup
from beatneat.ui.tools_list import ToolGroupPanel, ToolListRow
from beatneat.ui.tools_list_page import ListActions, RunningTool, ToolsListPage
from beatneat.ui.write_confirmation import WriteConfirmationSpec, confirm_write

if TYPE_CHECKING:
    from beatneat.ui.audio_leveling_page import AudioLevelingPage
    from beatneat.ui.audio_trim_page import AudioTrimPage
    from beatneat.ui.checkup_job import CheckupJob
    from beatneat.ui.format_conversion_page import FormatConversionPage
    from beatneat.ui.genres_page import GenresPage
    from beatneat.ui.research_page import ResearchPage
    from beatneat.ui.tempo_key_page import TempoKeyPage
    from beatneat.ui.window_jobs import WindowJob
    from beatneat.ui.write_access_question import WriteBlocked


@dataclass(frozen=True, slots=True)
class ToolsCallbacks:
    """What Tools asks the window for."""

    # Open today's window or action of a tool (its ToolEntry key).
    open_dialog: Callable[[str], None]
    # Open a Help topic (its key).
    show_help: Callable[[str], None]
    open_plex_setup: Callable[[], None]
    # A tool wrote or undid files: the window refreshes Library, Review, Home and Activity.
    wrote: Callable[[str], None]
    # 0.8.10: open Duplicates, where the duplicate tools are (its More menu).
    open_duplicates: Callable[[], None] | None = None
    open_activity: Callable[[], None] | None = None
    register_job: Callable[[WindowJob[QObject]], None] | None = None
    make_folder_art: Callable[[], ToolAdapter] = FolderArtworkTool
    review_past_removals: Callable[[], None] | None = None
    # 0.8.58: open the confidence model's refit preview (the check-up's refit finding).
    open_refit_preview: Callable[[], None] | None = None
    open_missing_covers: Callable[[], None] | None = None
    # 0.9.1: Trim song starts and ends plays stretches of a song and shows its copies.
    play_part: Callable[[Path, float, float], None] | None = None
    stop_playback: Callable[[], None] | None = None
    show_in_library: Callable[[Sequence[Path], str], None] | None = None
    # 0.9.9: search Help, add a music folder, open the deep check's setting, and whether the
    # background server writes (it then runs the check-up). A button without its action hides.
    search_help: Callable[[str], None] | None = None
    add_music_folder: Callable[[], None] | None = None
    open_deep_check_setting: Callable[[], None] | None = None
    server_writes: Callable[[], bool] = lambda: False
    # 0.9.9: a finished tool leads on to a view of the window (Review's Approved).
    open_place: Callable[[Place], None] | None = None


@dataclass(frozen=True, slots=True)
class _PendingTool:
    key: str
    adapter: ToolAdapter
    filters: Mapping[str, Any] | None
    origin: tuple[str, Callable[[], None]] | None
    audit_on_open: bool
    # 0.9.9: asked for from the list, which stays open and says what waits.
    from_list: bool = False


# A tool that keeps no history of its runs (0.8.36, V-04).
NO_HISTORY_STATE = ToolState(
    "not_started",
    "No saved result",
    "This tool keeps no record of past runs; open it to see what it would change.",
)
_LEVELING_RUN_STATE = ToolState(
    "not_started",
    "No saved result",
    "Audio leveling records measurement and apply progress in Operation runs.",
)
_TRIM_STATE = ToolState(
    "not_started",
    "No saved result",
    "Open the tool to see the songs found at its last look.",
)
_TEMPO_KEY_RUN_STATE = ToolState(
    "not_started",
    "No saved result",
    "BPM and key records measurement progress in Operation runs.",
)


class ToolsWorkspace(QWidget):
    """The tool list, the check-up, and the page of the tool that is open."""

    # 0.8.34 (part SB): widgets added after the page was built (a group, the five-step page).
    widgets_built = Signal(QObject)
    # 0.8.61: another page (or another tool on the five-step page) is shown: Back and Forward
    # record it (``place`` and ``restore_place``, ui/navigation_places.py).
    place_changed = Signal()

    def __init__(
        self,
        session_factory: SessionFactory,
        service_factory: Callable[[], Any],
        callbacks: ToolsCallbacks,
        *,
        plex_enabled: Callable[[], bool],
        defer_reads: Callable[[], bool],
        checkup_job: CheckupJob | None = None,
        automatic_checkup: Callable[[], bool] = lambda: False,
        tool_service_factory: Callable[[], Any] | None = None,
        read_tool_service_factory: Callable[[], Any] | None = None,
        genres_write_blocked: WriteBlocked | None = None,
        genre_order_on: Callable[[], bool] = lambda: True,
        audit_writes_allowed: Callable[[], bool] = lambda: True,
        checkup_tool_enabled: Callable[[str], bool] = lambda _key: True,
        desktop_deep_settings: Callable[[], UserSettings | None] = lambda: None,
        confirm: Callable[[QWidget, WriteConfirmationSpec], bool] = confirm_write,
        tool_write_blocker: Callable[[str, Callable[[], None]], str | None] | None = None,
        page_service_factory: Callable[[], Any] | None = None,
        write_blocked: WriteBlocked | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("toolsPage")
        # 0.9.8: the five-step page's steps that write ask, in a read-only window, whether to
        # switch to writing (``ToolRunPage``'s ``write_blocker``).
        self._tool_write_blocker = tool_write_blocker
        self._session_factory = session_factory
        self._callbacks = callbacks
        self._plex_enabled = plex_enabled
        self._defer_reads = defer_reads
        self._desktop_deep_settings = desktop_deep_settings
        self._closed = False
        self._duplicate_counts = (0, 0)
        # The tools used last (None until they are read; ``_early`` were opened before that).
        self._recent: tuple[str, ...] | None = None
        self._early: tuple[str, ...] = ()
        self._recent_saved: tuple[str, ...] = ()
        self._recent_runner = TaskRunner(self)
        self._recent_runner.busy_changed.connect(self._save_recent)
        self._opening_from_list = False
        self._states: dict[str, ToolState] = {}
        self._checkup_overview: CheckupRunOverview | None = None
        self._states_runner = TaskRunner(self)
        self._states_runner.succeeded.connect(self._on_states)
        self._states_runner.failed.connect(self._on_states_failed)
        self._states_wanted = False
        # How many approvals a failed Apply left behind: the list shows that tool only for them.
        self._approvals_runner = TaskRunner(self)
        self._approvals_runner.succeeded.connect(self._on_approvals)
        self._approvals_runner.busy_changed.connect(self._start_approvals_count)
        self._approvals_wanted = True
        self._service_factory = service_factory
        self._tool_service_factory = tool_service_factory or service_factory
        self._read_tool_service_factory = read_tool_service_factory or service_factory
        # 0.9.8 (owner ruling): the audio pages (leveling, trim, tempo and key, mood, conversion)
        # open in a read-only window. Their reads use this service (the server's while it writes,
        # else this window's); each click that writes asks ``write_blocked`` first.
        self._page_service_factory = page_service_factory or self._tool_service_factory
        self._write_blocked = write_blocked
        # 0.9.8 (owner ruling): Genres opens in a read-only window; its clicks ask.
        self._genres_write_blocked = genres_write_blocked
        self._genre_order_on = genre_order_on
        self._audit_writes_allowed = audit_writes_allowed
        self._confirm = confirm
        self._constructed = False
        self._run_page: ToolRunPage | None = None
        self._tool_forms: list[ToolFormPage | ToolShell] = []
        self._conversion_page: FormatConversionPage | None = None
        self._audio_leveling_page: AudioLevelingPage | None = None
        self._audio_trim_page: AudioTrimPage | None = None
        self._tempo_key_page: TempoKeyPage | None = None
        self._mood_page: TempoKeyPage | None = None
        self._genres_page: GenresPage | None = None
        self._folder_art: ToolAdapter | None = None
        # The tool whose saved result held when its last write began ("": none).
        self._held_before_write = ""
        self._pending: _PendingTool | None = None
        # 0.8.37 (6A stage 2): a tool opened from another workspace (Duplicates > More) goes
        # back there: the workspace's name and how to open it.
        self._origin: tuple[str, Callable[[], None]] | None = None
        self._job_origins: dict[QWidget, tuple[str, Callable[[], None]] | None] = {}
        # Where the tool that the window opens now was asked for (``_open_own_page``).
        self._opened_from: tuple[str, Callable[[], None]] | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 16, 24, 12)
        layout.setSpacing(0)
        self.pages = QStackedWidget()
        self.pages.setObjectName("toolsPages")
        layout.addWidget(self.pages)

        self._checkup_job = checkup_job
        self._checkup = LibraryCheckup(
            self._request_checkup,
            self._review_checkup,
            checks_on_opening=self.checks_on_opening,
            job=checkup_job,
            automatic=automatic_checkup,
            tool_enabled=checkup_tool_enabled,
            open_refit=callbacks.open_refit_preview,
            open_missing_covers=callbacks.open_missing_covers,
            open_deep_settings=callbacks.open_deep_check_setting,
            write_blocker=tool_write_blocker,
            server_writes=callbacks.server_writes,
            later=bool(defer_reads()),
        )
        self._checkup.back_requested.connect(self.show_list)
        if checkup_job is not None:
            checkup_job.results_changed.connect(self.refresh_states)
        self._states_runner.busy_changed.connect(self._checkup.set_reading)
        self.list_page = ToolsListPage(
            self._checkup,
            ListActions(
                open_tool=lambda key: self._open_from_list(key),
                open_action=callbacks.open_dialog,
                open_plex_setup=callbacks.open_plex_setup,
                show_running=self._show_running,
                dont_wait=lambda: self._set_pending(None),
                show_checkup=self.show_checkup,
                open_duplicates=(
                    None if callbacks.open_duplicates is None else self._open_duplicate_checkup
                ),
                search_help=callbacks.search_help,
                add_folder=callbacks.add_music_folder,
                write_blocker=tool_write_blocker,
            ),
            plex_enabled=plex_enabled,
            running=self._running_tool,
            # 0.8.34 (part SB): built progressively in the desktop application.
            progressive=bool(defer_reads()),
        )
        self.list_page.built.connect(self._list_part_built)
        self._finder = self.list_page.finder
        self.pages.addWidget(self.list_page)
        self.pages.addWidget(self._checkup)
        find_shortcut = QShortcut(QKeySequence("Ctrl+K"), self)
        find_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        find_shortcut.activated.connect(self.list_page.focus_finder)
        self.pages.currentChanged.connect(lambda index: find_shortcut.setEnabled(index == 0))
        self.pages.currentChanged.connect(lambda _index: self.place_changed.emit())
        self._constructed = True

    def _list_part_built(self, part: QObject) -> None:
        if self._constructed:
            self.widgets_built.emit(part)

    def _request_checkup(self) -> None:
        if not self._closed:
            self._states_wanted = True
            self._start_states_read()

    def _review_checkup(self, key: str) -> None:
        # Back from the tool returns to the check-up it was opened from.
        origin = None
        if self.pages.currentWidget() is self._checkup:
            origin = (m.TOOLS_CHECK_TITLE(), self.show_checkup)
        self.open_tool(key, audit_on_open=self.checks_on_opening(key), origin=origin)

    def checks_on_opening(self, key: str) -> bool:
        """0.9.9: whether opening a tool can start its check: the shared page has its adapter,
        and the person has no scope to choose first. A tool with a page or a window of its own
        opens there and checks when it is asked to."""

        key, _filters = resolve_tool(key)
        adapter = self._folder_art_tool() if key == "folder_art" else ADAPTERS.get(key)
        return callable(getattr(adapter, "audit", None)) and not any(
            choice.kind == "cards" for choice in getattr(adapter, "filters", ())
        )

    def show_checkup(self) -> None:
        """The Library check-up's page."""

        if self._closed:
            return
        self._build_checkup()
        self._set_pending(None)
        self._set_origin(None)
        self.pages.setCurrentWidget(self._checkup)

    def show_duplicate_checkup_counts(self, groups: int, past_removals: int) -> None:
        self._duplicate_counts = groups, past_removals
        self.list_page.show_duplicates(groups, past_removals)

    def _build_checkup(self) -> None:
        if self._checkup.build():
            self._list_part_built(self._checkup)

    def _open_duplicate_checkup(self) -> None:
        groups, past_removals = self._duplicate_counts
        callback = self._callbacks.open_duplicates
        if not groups and past_removals and self._callbacks.review_past_removals is not None:
            callback = self._callbacks.review_past_removals
        if callback is not None:
            callback()

    # Building (0.8.34) -----------------------------------------------------------------------

    @property
    def rows(self) -> dict[str, ToolListRow]:
        return self.list_page.rows

    @property
    def groups(self) -> dict[str, ToolGroupPanel]:
        return self.list_page.groups

    def undone_elsewhere(self, operations: Collection[str]) -> None:
        if self._run_page is not None:
            self._run_page.undone_elsewhere(operations)

    @property
    def run_page(self) -> ToolRunPage:
        """The five-step page (built the first time it is asked for)."""

        page = self._run_page
        if page is None:
            page = self._run_page = ToolRunPage(
                self._read_tool_service_factory,
                write_service_factory=self._tool_service_factory,
                confirm=self._confirm,
                session_factory=self._session_factory,
                write_blocker=self._tool_write_blocker,
            )
            page.back_requested.connect(self._back)
            page.help_requested.connect(self._callbacks.show_help)
            page.full_tool_requested.connect(self._callbacks.open_dialog)
            page.audited.connect(self._remember_audit)
            page.recounted.connect(self._recount_audit)
            page.wrote.connect(self._wrote)
            page.busy_changed.connect(self._on_run_busy_changed)
            page.confirmation_closed.connect(lambda: self._on_run_busy_changed(False))
            page.open_requested.connect(lambda key: self.open_tool(key))
            if self._callbacks.open_place is not None:
                page.place_requested.connect(self._callbacks.open_place)
            self.pages.addWidget(page)
            if self._closed:
                page.shutdown()  # asked for after the window closed: closed as well
            elif self._constructed:
                self.widgets_built.emit(page)
        return page

    def refresh_write_access(self) -> None:
        """0.9.9: whether this window writes changed: the redesigned pages say so."""

        if self._closed:
            return
        if self._run_page is not None:
            self._run_page.refresh_write_access()
        self.list_page.refresh_write_access()
        self._checkup.refresh_write_access()
        for page in self._tool_forms:
            if isinstance(page, ToolShell):
                page.refresh_write_access()

    def show_tool_form(
        self,
        page: ToolFormPage | ToolShell,
        origin: tuple[str, Callable[[], None]] | None,
    ) -> None:
        """Show a form that keeps its own job, choices and results."""

        if self._closed:
            return
        if (
            isinstance(page, ToolShell)
            and page.write_blocker is None
            and (page.changes_something or page.check_writes)
        ):
            page.write_blocker = self._tool_write_blocker
            page.refresh_write_access()
        if self.pages.indexOf(page) < 0:
            page.back_requested.connect(self._back)
            page.help_requested.connect(self._callbacks.show_help)
            self._tool_forms.append(page)
            self.pages.addWidget(page)
            self.widgets_built.emit(page)
        self._set_pending(None)
        self._activate_job_page(page, origin)
        if isinstance(page, ToolFormPage):
            page.form.show()

    def show_format_conversion(
        self,
        paths: Sequence[Path],
        settings: UserSettings,
        *,
        origin: tuple[str, Callable[[], None]] | None = None,
        selection_count: int | None = None,
    ) -> None:
        from beatneat.ui.format_conversion_page import FormatConversionPage

        if self._conversion_page is None:
            page = FormatConversionPage(
                self._page_service_factory,
                write_blocked=self._write_blocked,
                confirm=self._confirm,
                session_factory=self._session_factory,
            )
            page.back_requested.connect(self._back)
            page.wrote.connect(lambda: self._wrote("lossless"))
            self._conversion_page = page
            self.pages.addWidget(page)
            self.widgets_built.emit(page)
        self._set_pending(None)
        self._conversion_page.open_selection(
            paths, settings, audit_on_open=origin is not None, selection_count=selection_count
        )
        self._activate_job_page(self._conversion_page, origin)

    def show_look_alikes(self, page: QWidget) -> None:
        """Display the shared fingerprint comparison."""

        self._set_pending(None)
        self._set_origin(None)
        if self.pages.indexOf(page) < 0:
            self.pages.addWidget(page)
            self.widgets_built.emit(page)
        self._activate_job_page(page, None)

    def show_audio_leveling(
        self,
        paths: Sequence[Path],
        settings: UserSettings,
        *,
        origin: tuple[str, Callable[[], None]] | None = None,
        method: str | None = None,
        selection_count: int | None = None,
    ) -> None:
        from beatneat.ui.audio_leveling_page import AudioLevelingPage

        if self._closed:
            return
        if self._audio_leveling_page is None:
            page = AudioLevelingPage(
                self._page_service_factory,
                write_blocked=self._write_blocked,
                confirm=self._confirm,
                session_factory=self._session_factory,
            )
            page.back_requested.connect(self._back)
            page.wrote.connect(lambda: self._wrote("audio_leveling"))
            self._audio_leveling_page = page
            self.pages.addWidget(page)
            self.widgets_built.emit(page)
        self._set_pending(None)
        self._audio_leveling_page.open_selection(
            paths,
            settings,
            audit_on_open=origin is not None,
            method=method,
            selection_count=selection_count,
        )
        self._activate_job_page(self._audio_leveling_page, origin)

    def show_audio_trim(
        self,
        paths: Sequence[Path],
        settings: UserSettings,
        *,
        selection_count: int | None = None,
    ) -> None:
        """0.9.1: Trim song starts and ends, with the songs its last look found."""

        from beatneat.ui.audio_trim_page import AudioTrimPage

        if self._closed:
            return
        page = self._audio_trim_page
        if page is None:
            page = AudioTrimPage(
                self._page_service_factory,
                write_blocked=self._write_blocked,
                confirm=self._confirm,
                session_factory=self._session_factory,
            )
            page.back_requested.connect(self._back)
            page.wrote.connect(lambda: self._wrote("audio_trim"))
            callbacks = self._callbacks
            for signal, callback in (
                (page.play_requested, callbacks.play_part),
                (page.stop_requested, callbacks.stop_playback),
                (page.library_requested, callbacks.show_in_library),
                (page.duplicates_requested, callbacks.open_duplicates),
                (page.activity_requested, callbacks.open_activity),
            ):
                if callback is not None:
                    signal.connect(callback)
            self._audio_trim_page = page
            self.pages.addWidget(page)
            self.widgets_built.emit(page)
        self._set_pending(None)
        page.open_selection(paths, settings, selection_count=selection_count)
        self._activate_job_page(page, None)

    def show_trim_playback(self, message: str, active: bool) -> None:
        if self._audio_trim_page is not None:
            self._audio_trim_page.set_playback(message, active)

    def show_tempo_key(
        self,
        paths: Sequence[Path],
        settings: UserSettings,
        *,
        selection_count: int,
        mood: bool = False,
        origin: tuple[str, Callable[[], None]] | None = None,
        recorded_mood: tuple[Path, str] | None = None,
        run_id: str | None = None,
    ) -> None:
        from beatneat.ui.tempo_key_page import TempoKeyPage

        if self._closed:
            return
        page = self._mood_page if mood else self._tempo_key_page
        if page is None:
            page = TempoKeyPage(
                self._page_service_factory,
                write_blocked=self._write_blocked,
                confirm=self._confirm,
                mood=mood,
                session_factory=self._session_factory,
            )
            page.back_requested.connect(self._back)
            page.wrote.connect(lambda: self._wrote("mood" if mood else "tempo_key"))
            if mood:
                self._mood_page = page
            else:
                self._tempo_key_page = page
            self.pages.addWidget(page)
            self.widgets_built.emit(page)
        self._set_pending(None)
        page.open_selection(
            paths,
            settings,
            selection_count=selection_count,
            audit_on_open=origin is not None and recorded_mood is None and run_id is None,
        )
        self._activate_job_page(page, origin)
        if recorded_mood is not None:
            page.open_recorded_mood_preview(*recorded_mood)
        if run_id is not None:
            # 0.8.64: Home's overnight suggestions open that run's results.
            page.open_run_results(run_id)

    @property
    def run_page_built(self) -> bool:
        return self._run_page is not None

    def show_genres(self) -> GenresPage:
        from beatneat.ui.genres_page import GenresPage

        if self._genres_page is None:
            page = GenresPage(
                self._service_factory,
                register_job=self._callbacks.register_job,
                session_factory=self._session_factory,
                write_blocked=self._genres_write_blocked,
                genre_order_on=self._genre_order_on,
            )
            page.back_requested.connect(self._back)
            page.help_requested.connect(self._callbacks.show_help)
            page.wrote.connect(lambda: self._wrote("genres"))
            self._genres_page = page
            self.pages.addWidget(page)
            self.widgets_built.emit(page)
        self._set_pending(None)
        self._set_origin(None)
        self._activate_job_page(self._genres_page, None)
        return self._genres_page

    def show_research(
        self, page: ResearchPage, *, origin: tuple[str, Callable[[], None]] | None
    ) -> None:
        if self.pages.indexOf(page) == -1:
            page.back_requested.connect(self._back)
            self.pages.addWidget(page)
            self.widgets_built.emit(page)
        self._set_pending(None)
        origin = origin or self._opened_from
        page.set_origin(None if origin is None else origin[0])
        self._activate_job_page(page, origin)
        page.refresh_job()

    def complete(self) -> None:
        """Build every group, the check-up and the five-step page now (the tour's stops, tests)."""

        _ = self.rows
        self._build_checkup()
        _ = self.run_page

    # The list --------------------------------------------------------------------------------

    def show_list(self) -> None:
        # A tool that was asked for on the list still waits there.
        if self._pending is None or not self._pending.from_list:
            self._set_pending(None)
        self._set_origin(None)
        self.pages.setCurrentIndex(0)
        self.refresh_states()

    def show_job(self, job: WindowJob[QObject]) -> bool:
        """Show the existing page that owns a job without reopening its scope."""

        if self._checkup_job is not None and self._checkup_job.job is job:
            self.show_checkup()
            return True
        bar = job.bar
        for index in range(self.pages.count()):
            page = self.pages.widget(index)
            if page is not None and (
                getattr(page, "job", None) is job
                or (isinstance(bar, QWidget) and page.isAncestorOf(bar))
            ):
                self._activate_job_page(page, self._job_origins.get(page))
                return True
        return False

    def _activate_job_page(
        self, page: QWidget, origin: tuple[str, Callable[[], None]] | None
    ) -> None:
        origin = origin or self._opened_from
        self._job_origins[page] = origin
        self._origin = origin
        if isinstance(page, (ToolRunPage, ToolFormPage, ToolShell)):
            page.set_origin(None if origin is None else origin[0])
        self.pages.setCurrentWidget(page)
        # The five-step page may show another tool without changing page.
        self.place_changed.emit()

    def _back(self) -> None:
        """Back: to the workspace the tool was opened from (0.8.37), else to the list."""

        origin = self._origin
        self.show_list()
        if origin is not None:
            origin[1]()

    def _set_origin(self, origin: tuple[str, Callable[[], None]] | None) -> None:
        self._origin = origin
        if self._run_page is not None or origin is not None:
            self.run_page.set_origin(None if origin is None else origin[0])

    # Back and Forward (0.8.61) ---------------------------------------------------------------

    def place(self) -> tuple[str, str]:
        """The page shown, as Back and Forward record it: its key ("list", "tool:<tool>" for
        the five-step page, "page:<index>" for a page with its own form) and its title ("" for
        the list). 0.9.9: a tool with tasks names the one that shows ("tool:<tool>/<task>")."""

        page = self.pages.currentWidget()
        if page is None or self.pages.currentIndex() <= 0:
            return "list", ""
        if page is self._run_page:
            adapter = self._run_page.adapter
            if adapter is None:
                return "list", ""
            return f"tool:{_tool_place(adapter)}", _tool_title(adapter)
        return f"page:{self.pages.indexOf(page)}", _page_title(page)

    def restore_place(self, key: str) -> None:
        """Show the page ``key`` names (``place``) again, as it is now: Back and Forward never
        start an audit, write, reopen a page's files or open a tool's window. The key of a tool
        that became part of another shows that one. The five-step
        page shows its tool again (step 1 when another tool is on it and nothing runs); a page
        that cannot be shown leaves the list shown."""

        if self._closed:
            return
        if key.startswith("tool:"):
            asked, _, task = key.removeprefix("tool:").partition("/")
            tool, start = resolve_tool(asked)
            task = task or str(start.get(TASK) or "")
            page = self._run_page
            now = "" if page is None or page.adapter is None else _tool_place(page.adapter)
            if page is not None and now.partition("/")[0] == tool:
                # What its check found stays. Another task of the tool opens on the same page.
                self._set_pending(None)
                if task and now != f"{tool}/{task}" and not page.busy:
                    page.set_filter_values({TASK: task})
                self._activate_job_page(page, self._job_origins.get(page))
                return
            if (page is None or not page.busy) and (tool in ADAPTERS or tool == "folder_art"):
                self._open(
                    tool, filters=(start or None) if task in {"", OVERVIEW} else {TASK: task}
                )
                return
        elif key.startswith("page:"):
            index = int(key.removeprefix("page:")) if key[5:].isdecimal() else -1
            shown = self.pages.widget(index) if index > 0 else None
            if shown is not None and shown is not self._run_page:
                self._set_pending(None)
                self._activate_job_page(shown, self._job_origins.get(shown))
                return
        self.show_list()

    def update_plex_visibility(self) -> None:
        self.list_page.refresh()
        if self._states:
            self._checkup.show_results(
                self._states,
                plex_enabled=bool(self._plex_enabled()),
                overview=self._checkup_overview,
            )

    def _open_from_list(self, key: str) -> None:
        """A row or a search result: while another tool runs, the list stays open and says what
        waits (also when the tool opens through the window)."""

        self._opening_from_list = True
        try:
            self.open_tool(key)
        finally:
            self._opening_from_list = False

    def open_tool(
        self,
        key: str,
        *,
        filters: Mapping[str, Any] | None = None,
        origin: tuple[str, Callable[[], None]] | None = None,
        adapter: ToolAdapter | None = None,
        audit_on_open: bool = False,
    ) -> None:
        """Open a tool: its five-step page, or its window. ``filters`` fill the page's filters
        (0.8.36: a tool opened from Library's selection, its artist or its folder); ``origin``
        (0.8.37) is the workspace the page's Back returns to (its name, how to open it).
        A scoped tool can supply its own adapter and start the audit once the page opens.
        0.9.9: the key of a tool that became part of another opens that one, at its scope."""

        self._note_recent(resolve_tool(key)[0])
        self._open(
            key, filters=filters, origin=origin, adapter=adapter, audit_on_open=audit_on_open
        )

    def _open(
        self,
        key: str,
        *,
        filters: Mapping[str, Any] | None = None,
        origin: tuple[str, Callable[[], None]] | None = None,
        adapter: ToolAdapter | None = None,
        audit_on_open: bool = False,
    ) -> None:
        """``open_tool`` without remembering the tool as used (Back and Forward, a wait that
        ended)."""

        origin = origin or self._opened_from
        asked = key
        key, start = resolve_tool(asked)
        if start:
            filters = {**start, **(filters or {})}
        if key == "genres":
            self._open_own_page(self.show_genres, origin)
            return
        # 0.9.8: a tool opened on a selection or with filters is about other tracks than the
        # last audit was: that audit's note is not shown.
        scoped = adapter is not None or bool(filters)
        if adapter is None:
            adapter = self._folder_art_tool() if key == "folder_art" else ADAPTERS.get(key)
        if adapter is None:
            self._open_own_page(lambda: self._callbacks.open_dialog(asked), origin)
            return
        if (self.run_page.busy or self.run_page.confirming) and (
            self.run_page.adapter is not adapter or filters is not None or audit_on_open
        ):
            # 0.8.34 (part SB): one tool runs at a time. The busy tool stays on the page with a
            # line saying the requested tool opens when it ends (and Stop ends an audit
            # sooner); it then opens by itself. Before, Tools showed the busy tool silently.
            self._set_pending(
                _PendingTool(
                    key,
                    adapter,
                    dict(filters) if filters else None,
                    origin,
                    audit_on_open,
                    self._opening_from_list,
                )
            )
            if self._opening_from_list:
                self.list_page.refresh_running()
                return
            self._activate_job_page(self.run_page, self._job_origins.get(self.run_page))
            return
        self._set_pending(None)
        last = None if audit_on_open or scoped else self._last_audit(audit_key(adapter))
        if self.run_page.adapter is not adapter:
            self.run_page.open_tool(adapter, last_audit=last)
        if filters and not self.run_page.busy:
            self.run_page.set_filter_values(filters)
        self._activate_job_page(self.run_page, origin)
        if audit_on_open:
            self.run_page.audit()

    def _open_own_page(
        self, show: Callable[[], object], origin: tuple[str, Callable[[], None]] | None
    ) -> None:
        """Open a tool that has a page or a window of its own. The window's openers don't know
        where the person came from: a page they show here takes ``origin`` for its Back."""

        before, self._opened_from = self._opened_from, origin
        try:
            show()
        finally:
            self._opened_from = before

    def _folder_art_tool(self) -> ToolAdapter:
        """0.9.8: one Folder artwork tool for the page: opened again, it keeps its folders and
        the decisions made on them (a new tool each time lost them)."""

        if self._folder_art is None:
            self._folder_art = self._callbacks.make_folder_art()
        return self._folder_art

    @property
    def pending_tool(self) -> str | None:
        """The tool that opens when the running one ends (0.8.34)."""

        return None if self._pending is None else self._pending.key

    def _set_pending(self, pending: _PendingTool | None) -> None:
        self._pending = pending
        if pending is None and self._run_page is None:
            return
        self.run_page.show_waiting(None if pending is None else pending.adapter.name)

    def _running_tool(self) -> RunningTool | None:
        """0.9.9: what the list says while a tool runs on the shared page."""

        page = self._run_page
        if page is None or not page.busy or page.adapter is None:
            return None
        kind: Literal["check", "write", "other"] = "other"
        if page.writing:
            kind = "write"
        elif page.audit_run.running:
            kind = "check"
        waiting = self._pending
        return RunningTool(
            tool_name(page.adapter.key, page.adapter.name),
            kind,
            page.job.line(),
            "" if waiting is None else tool_name(waiting.key, waiting.adapter.name),
        )

    def _show_running(self) -> None:
        if self._run_page is not None:
            self._activate_job_page(self._run_page, self._job_origins.get(self._run_page))

    def _note_before_write(self, page: ToolRunPage) -> None:
        """0.9.9: whether the saved result still held when a write or an Undo began. Then the
        files changed by BeatNeat itself, and the page's new count is the result as of now."""

        self._held_before_write = ""
        if page.adapter is None:
            return
        key = audit_key(page.adapter)
        try:
            with self._session_factory() as session:
                last = ToolAuditRepository(session).load_all().get(key)
                changed_at = CheckupRepository(session).file_clock().changed_at
        except Exception:
            return
        if last is not None and last.whole and not last.older_than(changed_at):
            self._held_before_write = key

    def _on_run_busy_changed(self, busy: bool) -> None:
        page = self._run_page
        if busy and page is not None and page._runner.phase in {"apply", "undo"}:
            self._note_before_write(page)
        if self.pages.currentIndex() == 0:
            self.list_page.refresh_running()
        if not busy and self._pending is not None:
            # The runner reports idle before it delivers the step's result: open the tool
            # after that (an Apply's result starts its audit again, which keeps it waiting).
            QTimer.singleShot(0, self, self._open_pending)

    def _open_pending(self) -> None:
        pending = self._pending
        if pending is None or self._closed or self._run_page is None:
            return
        if self._run_page.busy or self._run_page.confirming:
            return
        shown = self.pages.currentWidget()
        if shown is not self._run_page and not (pending.from_list and shown is self.list_page):
            self._set_pending(None)
            return
        self._open(
            pending.key,
            adapter=pending.adapter,
            filters=pending.filters,
            origin=pending.origin,
            audit_on_open=pending.audit_on_open,
        )

    @property
    def writing(self) -> bool:
        return any(
            page is not None and page.writing
            for page in (
                self._run_page,
                self._genres_page,
                self._audio_trim_page,
                self._tempo_key_page,
                self._mood_page,
                *self._tool_forms,
            )
        )

    def show_sample(self) -> Callable[[], None]:
        """The tour's five-steps stop: Artist names before its audit (nothing runs or writes)."""

        page = self.run_page
        if page.adapter is None and not page.busy:
            page.open_tool(ADAPTERS["artist_names"], last_audit=None)
        previous = self.pages.currentIndex()
        self.pages.setCurrentWidget(self.run_page)

        def remove() -> None:
            self.pages.setCurrentIndex(previous)

        return remove

    # Badges ----------------------------------------------------------------------------------

    def refresh_states(self) -> None:
        if self._closed:
            return
        self._approvals_wanted = True
        self.update_plex_visibility()
        self.list_page.refresh_write_access()
        self._checkup.refresh_write_access()
        if not self._defer_reads() and self._desktop_deep_settings() is None:
            self._apply_states(*_read_hub_state(self._session_factory))
            return
        self._states_wanted = True
        self._start_states_read()

    def _start_states_read(self) -> None:
        if self._closed or self._states_runner.busy or not self._states_wanted:
            return
        self._states_wanted = False
        factory = self._session_factory
        deep_settings = self._desktop_deep_settings()
        self._states_runner.start(
            "tools", lambda _progress: _read_hub_state(factory, deep_settings)
        )

    def _on_states(self, _phase: str, result: object) -> None:
        if isinstance(result, tuple) and not self._closed:
            self._apply_states(*result)
        self._start_states_read()

    def _on_states_failed(self, _phase: str, _message: str) -> None:
        if not self._closed:
            self._checkup.read_failed()
            self.list_page.states_failed()
            self._start_approvals_count()
        self._start_states_read()

    def _apply_states(
        self,
        states: Mapping[str, ToolState],
        overview: CheckupRunOverview,
        deep_due: datetime | None = None,
        refit: Mapping[str, Any] | None = None,
        deep: DeepCheckFacts | None = None,
        recent: tuple[str, ...] = (),
    ) -> None:
        self._checkup_overview = overview
        if deep is not None:
            self._checkup.set_deep_facts(deep)
            if self._checkup_job is not None:
                self._checkup_job.follow(deep.unfinished)
        if self._recent is None:
            self._recent = self._recent_saved = recent
            for key in reversed(self._early):
                self._note_recent(key)
        settings = self._desktop_deep_settings()
        self._checkup.set_deep_due(
            deep_due
            if settings is not None
            and deep_due is not None
            and settings.library_checkup_deep_schedule == deep_due.strftime("%H:%M")
            else None
        )
        # 0.8.36 (V-04): a tool the read has no state for says so in words.
        known = {entry.key for group in TOOL_GROUPS for entry in group.tools}
        self._states = (
            {key: NO_HISTORY_STATE for key in known}
            | {
                "audio_leveling": _LEVELING_RUN_STATE,
                "audio_trim": _TRIM_STATE,
                "tempo_key": _TEMPO_KEY_RUN_STATE,
            }
            | dict(states)
        )
        self._checkup.show_results(
            states,
            plex_enabled=bool(self._plex_enabled()),
            overview=overview,
        )
        self._checkup.show_refit(refit)
        self.list_page.show_states(self._states, self._recent)
        self._start_approvals_count()

    def _start_approvals_count(self, busy: bool = False) -> None:
        """Count them each time the states are read, after them (also when that failed): a
        failed Apply loses approvals at any time, and a library with many undone writes needs a
        moment for the count."""

        if busy or self._closed or not self._approvals_wanted:
            return
        factory = self._session_factory
        if not self._defer_reads():
            self._approvals_wanted = False
            self.list_page.show_approvals(_waiting_approvals(factory))
        elif self._approvals_runner.start(
            "approvals", lambda _progress: _waiting_approvals(factory)
        ):
            self._approvals_wanted = False

    def _on_approvals(self, _phase: str, waiting: object) -> None:
        if not self._closed and (waiting is None or isinstance(waiting, int)):
            self.list_page.show_approvals(waiting)

    def state(self, key: str) -> ToolState | None:
        return self._states.get(key)

    def _note_recent(self, key: str) -> None:
        """0.9.9: ``key`` is the tool used last. A window that does not write remembers it
        until it closes."""

        if key not in TOOLS_BY_KEY or self._closed:
            return
        if self._recent is None:
            self._early = kept_recent_tools((key, *self._early))
            return
        self._recent = kept_recent_tools((key, *self._recent))
        self.list_page.set_recent(self._recent)
        self._save_recent()

    def _save_recent(self, busy: bool = False) -> None:
        recent = self._recent
        if (
            busy
            or self._closed
            or recent is None
            or recent == self._recent_saved
            or not self._audit_writes_allowed()
        ):
            return
        factory = self._session_factory
        if not self._defer_reads():
            self._recent_saved = recent
            _save_recent_tools(factory, recent)
        elif self._recent_runner.start(
            "recent", lambda _progress: _save_recent_tools(factory, recent)
        ):
            self._recent_saved = recent

    def _last_audit(self, key: str) -> tuple[datetime, str] | None:
        try:
            with self._session_factory() as session:
                record = ToolAuditRepository(session).load_all().get(key)
        except Exception:
            return None
        return None if record is None else (record.at, record.summary)

    def _recount_audit(self, key: str, found: int, summary: str) -> None:
        """0.9.9: a write changed what the last check found. Its time stays: only the rows of
        that write were read again."""

        self._remember_audit(key, found, summary, checked=False)

    def _remember_audit(self, key: str, found: int, summary: str, *, checked: bool = True) -> None:
        # The server check-up saves its own results. Standalone reads in a read-only
        # window keep their findings on the page without a local database write.
        if not self._audit_writes_allowed():
            return
        # 0.9.9: a folder, one artist, chosen tracks or a run that ended at its limit never stand
        # for the tool. The last check of everything stays.
        if not self.run_page.checked_whole:
            return
        try:
            with self._session_factory.begin() as session:
                # Tools and deep check-ups share a document. Lock before reading its other keys.
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")
                audits = ToolAuditRepository(session)
                last = None if checked else audits.load_all().get(key)
                if last is None and not checked:
                    return  # no check of this tool was saved
                now = datetime.now(UTC)
                left = self.run_page.left_open
                record = ToolAuditRecord(
                    now if last is None else last.at,
                    max(0, found),
                    summary,
                    unread=left.unread,
                    unsolved=left.unsolved,
                    holds=None
                    if last is None
                    else now
                    if self._held_before_write == key
                    else last.holds,
                )
                audits.save(key, record)
        except Exception:
            return
        self.refresh_states()

    def _wrote(self, key: str) -> None:
        self._callbacks.wrote(key)
        self.refresh_states()

    def shutdown(self) -> None:
        self._closed = True
        self._pending = None
        self.list_page.close_page()
        self._states_wanted = False
        self._states_runner.discard()
        self._recent_runner.discard()
        self._approvals_runner.discard()
        self._checkup.shutdown()
        if self._run_page is not None:
            self._run_page.shutdown()
        if self._conversion_page is not None:
            self._conversion_page.shutdown()
        if self._audio_leveling_page is not None:
            self._audio_leveling_page.shutdown()
        if self._audio_trim_page is not None:
            self._audio_trim_page.shutdown()
        if self._tempo_key_page is not None:
            self._tempo_key_page.shutdown()
        if self._mood_page is not None:
            self._mood_page.shutdown()
        if self._genres_page is not None:
            self._genres_page.shutdown()


def _tool_place(adapter: ToolAdapter) -> str:
    """The tool on the five-step page, and which of its tasks shows when it has some."""

    tool, task = resolve_tool(adapter.key)[0], getattr(adapter, "place", None)
    return f"{tool}/{task()[0]}" if callable(task) else tool


def _tool_title(adapter: ToolAdapter) -> str:
    task = getattr(adapter, "place", None)
    return str(task()[1]) if callable(task) else adapter.name


def _page_title(page: QWidget) -> str:
    """A tool page's title (its heading, else its accessible name)."""

    heading = page.findChild(QLabel, "toolRunTitle")
    text = heading.text().strip() if heading is not None else ""
    return text or page.accessibleName().strip()


def _read_hub_state(
    factory: SessionFactory, deep_settings: UserSettings | None = None
) -> tuple[
    dict[str, ToolState],
    CheckupRunOverview,
    datetime | None,
    dict[str, Any] | None,
    DeepCheckFacts | None,
    tuple[str, ...],
]:
    states = read_tool_states(factory)
    cover = states.get("cover_facts")
    overview = read_checkup_run_overview(
        factory,
        current_scope_tracks=None if cover is None else cover.scope_tracks,
    )
    due = None
    if deep_settings is not None and (database := database_path_of(factory)) is not None:
        from beatneat.automation.checkup_operations import desktop_deep_checkup_due

        due = desktop_deep_checkup_due(database.parent, deep_settings)
    return (
        states,
        overview,
        due,
        _read_refit(factory),
        read_deep_check_facts(factory),
        _read_recent_tools(factory),
    )


def _waiting_approvals(factory: SessionFactory) -> int | None:
    """How many approvals of a failed Apply wait to be given back, from the database alone (the
    count of the window's notice); None when they can't be counted."""

    from beatneat.automation.rolled_back_approval_operations import RolledBackApprovalOperations

    try:
        return int(RolledBackApprovalOperations(factory).notice()["count"])
    except Exception:
        return None


def _read_recent_tools(factory: SessionFactory) -> tuple[str, ...]:
    with factory() as session:
        return RecentToolsRepository(session).load()


def _save_recent_tools(factory: SessionFactory, keys: tuple[str, ...]) -> None:
    """Remember the tools used last. It is a convenience: when it can't be saved, nothing else
    stops."""

    try:
        with factory.begin() as session:
            RecentToolsRepository(session).save(keys)
    except Exception:
        return


def _read_refit(factory: SessionFactory) -> dict[str, Any] | None:
    """The accuracy report's standing refit suggestion (0.8.58), or None (also on a failure:
    the check-up shows its other findings)."""

    from beatneat.application.accuracy_report import read_pending_refit

    try:
        return read_pending_refit(factory)
    except Exception:
        return None


__all__ = ["ToolsCallbacks", "ToolsWorkspace"]
