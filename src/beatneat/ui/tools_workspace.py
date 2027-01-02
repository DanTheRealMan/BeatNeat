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
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QLabel, QStackedLayout, QStackedWidget, QVBoxLayout, QWidget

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
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.tool_adapters_folder_art import FolderArtworkTool
from beatneat.ui.tool_catalog import ADAPTERS, TOOLS_BY_KEY, resolve_tool
from beatneat.ui.tool_directory import ToolDirectory
from beatneat.ui.tool_form_page import ToolFormPage
from beatneat.ui.tool_places import TOOL_PLACES
from beatneat.ui.tool_run import ToolAdapter, ToolRunPage, audit_key
from beatneat.ui.tool_shell import ToolShell
from beatneat.ui.tool_words import tool_name
from beatneat.ui.tools_checkup import LibraryCheckup
from beatneat.ui.tools_list import ToolGroupPanel, ToolListRow
from beatneat.ui.tools_list_page import ListActions, RunningTool
from beatneat.ui.window_widgets import WorkspaceStack
from beatneat.ui.write_confirmation import WriteConfirmationSpec, confirm_write

if TYPE_CHECKING:
    from beatneat.ui.checkup_job import CheckupJob
    from beatneat.ui.earlier_changes_page import EarlierChangesPage
    from beatneat.ui.genres_page import GenresPage
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.mood_page import MoodPage
    from beatneat.ui.research_page import ResearchPage
    from beatneat.ui.sound_steps import SoundSteps
    from beatneat.ui.sound_trim import SoundTrim
    from beatneat.ui.sound_workshop import SoundLeveling, SoundWorkshop
    from beatneat.ui.split_album_page import SplitAlbumPage
    from beatneat.ui.tempo_key_workbench import TempoKeyWorkbench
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
    # 0.9.10: open a tool (its key) for these files.
    open_for_files: Callable[[str, tuple[Path, ...]], None] | None = None
    selected_files: Callable[[], tuple[Path, ...]] = tuple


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
        # Count approvals left behind by a failed Apply for the tool's badge.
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
        self.moved_pages: dict[str, ToolRunPage] = {}
        self._built_ahead: dict[str, ToolRunPage] = {}  # not opened yet (``build_ahead``)
        self._rows_came = False  # the list got rows since the last part was built
        self._tried_ahead: set[str] = set()
        self._announced: set[ToolRunPage] = set()  # ``widgets_built`` was sent for these
        self._tool_forms: list[ToolFormPage | ToolShell] = []
        self._sound_workshop: SoundWorkshop | None = None
        self._sound_steps_page: SoundSteps | None = None
        self._sound_leveling_page: SoundLeveling | None = None
        self._audio_trim_page: SoundTrim | None = None
        self._tempo_key_page: TempoKeyWorkbench | None = None
        self._mood_page: MoodPage | None = None
        self._split_album_page: SplitAlbumPage | None = None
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
        # 0.9.13: not a plain stack, which measures every page that it keeps, shown or not.
        self.pages: QStackedWidget = WorkspaceStack()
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
        self.list_page = ToolDirectory(
            self._checkup,
            ListActions(
                open_tool=lambda key: self._open_from_list(key),
                open_action=self._open_shortcut,
                open_plex_setup=callbacks.open_plex_setup,
                show_running=self._show_running,
                dont_wait=lambda: self._set_pending(None),
                show_checkup=self.show_checkup,
                save_view_allowed=audit_writes_allowed,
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
        self.list_page.checkup_panel.bind_view(session_factory)
        self._finder = self.list_page.finder
        self.pages.addWidget(self.list_page)
        self.pages.addWidget(self._checkup)
        self.pages.currentChanged.connect(lambda _index: self.place_changed.emit())
        self._constructed = True

    def _list_part_built(self, part: QObject) -> None:
        if self._constructed:
            self.widgets_built.emit(part)
            # The first group now starts open. Preparing a tool just because its rows
            # appeared would interrupt the progressive build of the other three groups.
            if isinstance(part, ToolGroupPanel) and part.key == TOOL_PLACES["artist_names"].group:
                part.fold_asked.connect(lambda _key: self._artist_group_toggled(part))

    def _artist_group_toggled(self, group: ToolGroupPanel) -> None:
        if group.open and self._defer_reads():
            QTimer.singleShot(20, self, lambda: self._prepare_tags_page(group))

    def _prepare_tags_page(self, group: ToolGroupPanel) -> None:
        if not self._closed and self.list_page.isVisible() and group.open:
            _ = self.run_page

    def _request_checkup(self) -> None:
        if not self._closed:
            self._states_wanted = True
            self._start_states_read()

    def _review_checkup(self, key: str) -> None:
        # Back from the tool returns to the check-up it was opened from.
        origin = None
        if self.pages.currentWidget() is self._checkup:

            def back_to_checkup() -> None:
                self._return_to_tools()
                self.show_checkup()

            origin = (m.TOOLS_CHECK_TITLE(), back_to_checkup)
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

    def conversion_failed_in_activity(self, operation: str, reason: str) -> None:
        for page in self._tool_forms:
            if isinstance(page, ToolShell) and page in (
                self._sound_steps_page,
                self._sound_leveling_page,
                self._audio_trim_page,
            ):
                page.undone_elsewhere((operation,))

    def undone_elsewhere(self, operations: Collection[str]) -> None:
        for run in self._run_pages():
            run.undone_elsewhere(operations)
        for form in self._tool_forms:
            if isinstance(form, ToolShell):
                form.undone_elsewhere(operations)

    def _run_pages(self) -> tuple[ToolRunPage, ...]:
        shared = (self._run_page,) if self._run_page is not None else ()
        return (*shared, *self.moved_pages.values(), *self._built_ahead.values())

    def open_run_pages(self) -> tuple[ToolRunPage, ...]:
        """The shared page and the moved tools' own pages that have been opened."""

        return tuple(p for p in self._run_pages() if p not in self._built_ahead.values())

    def _busy_page(self) -> ToolRunPage | None:
        return next((p for p in self._run_pages() if p.busy or p.confirming), None)

    def _make_run_page(self, parent: QWidget | None = None) -> ToolRunPage:
        page = ToolRunPage(
            self._read_tool_service_factory,
            write_service_factory=self._tool_service_factory,
            confirm=self._confirm,
            session_factory=self._session_factory,
            write_blocker=self._tool_write_blocker,
            parent=parent,
        )
        page.help_requested.connect(self._callbacks.show_help)
        page.full_tool_requested.connect(self._callbacks.open_dialog)
        page.audited.connect(
            lambda key, found, text: self._remember_audit(key, found, text, source=page)
        )
        page.recounted.connect(
            lambda key, found, text: self._remember_audit(
                key, found, text, checked=False, source=page
            )
        )
        page.wrote.connect(self._wrote)
        page.busy_changed.connect(lambda busy: self._on_run_busy_changed(busy, page))
        page.confirmation_closed.connect(lambda: self._on_run_busy_changed(False, page))
        page.open_requested.connect(lambda key: self.open_tool(key))
        page.open_filtered_requested.connect(
            lambda key, filters: self.open_tool(key, filters=filters)
        )
        if self._callbacks.open_place is not None:
            page.place_requested.connect(self._callbacks.open_place)
        if self._callbacks.open_for_files is not None:
            page.files_requested.connect(self._callbacks.open_for_files)
        return page

    @property
    def run_page(self) -> ToolRunPage:
        """The five-step page (built the first time it is asked for)."""

        page = self._run_page
        if page is None:
            page = self._run_page = self._make_run_page(self.pages)
            page.back_requested.connect(self._back)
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
        for run in self._run_pages():
            run.refresh_write_access()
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
        if isinstance(page, ToolShell):
            from beatneat.ui.guide_tasks import TASK_TOPICS
            from beatneat.ui.tool_preferences import page_key

            key = page_key(page)
            if key == "sound_leveling":
                key = "audio_leveling"
            if key in TASK_TOPICS:
                page.help_topic = TASK_TOPICS[key]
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

    def show_look_alikes(self, page: QWidget) -> None:
        """Display the shared fingerprint comparison."""

        self._set_pending(None)
        self._set_origin(None)
        if self.pages.indexOf(page) < 0:
            self.pages.addWidget(page)
            self.widgets_built.emit(page)
        self._activate_job_page(page, None)

    def trim_page(self) -> SoundTrim:
        """The Sound workshop's page for cutting silence alone, with the songs that the last look
        found (0.9.1)."""

        from beatneat.ui.sound_trim import SoundTrim

        page = self._audio_trim_page
        if page is None:
            page = self._audio_trim_page = SoundTrim(
                self._page_service_factory,
                write_blocked=self._write_blocked,
                confirm=self._confirm,
                session_factory=self._session_factory,
            )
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
        return page

    def show_trim_playback(self, message: str, active: bool) -> None:
        if self._audio_trim_page is not None:
            self._audio_trim_page.set_playback(message, active)

    @property
    def run_page_built(self) -> bool:
        return self._run_page is not None

    def show_genres(self, *, origin: tuple[str, Callable[[], None]] | None = None) -> GenresPage:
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
        self._activate_job_page(self._genres_page, origin)
        if self._opening_from_list:
            self._genres_page.open_selection(self._callbacks.selected_files())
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
        if self.current_moved_page() is not None:
            self._return_to_tools()
        # A tool that was asked for on the list still waits there.
        if self._pending is None or not self._pending.from_list:
            self._set_pending(None)
        self._set_origin(None)
        self.pages.setCurrentIndex(0)
        self.refresh_states()

    def find_tool(self) -> None:
        """The list with the keys in its search (Ctrl+K, from anywhere in the window)."""

        if self.pages.currentIndex() != 0:
            self.show_list()
        self.list_page.focus_finder()

    def show_job(self, job: WindowJob[QObject]) -> bool:
        """Show the existing page that owns a job without reopening its scope."""

        if self._checkup_job is not None and self._checkup_job.job is job:
            self.show_checkup()
            return True
        bar = job.bar
        for run in self.moved_pages.values():
            if run.job is job or (isinstance(bar, QWidget) and run.isAncestorOf(bar)):
                self._show_moved(run, self._job_origins.get(run))
                return True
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

        moved = self.current_moved_page()
        if moved is not None and moved.adapter is not None:
            return f"tool:{_tool_place(moved.adapter)}", _tool_title(moved.adapter)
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
            if tool in self.moved_pages:
                saved = self.moved_pages[tool]
                self._show_moved(saved, self._job_origins.get(saved))
                return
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
                if self._sound_workshop is not None:
                    self._sound_workshop.restore(shown)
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

    def _open_shortcut(self, action: str) -> None:
        for entry in TOOLS_BY_KEY.values():
            if entry.shortcut and entry.shortcut.action == action:
                self._note_recent(entry.key)
                break
        self._callbacks.open_dialog(action)

    def _open_from_list(self, key: str) -> None:
        """A row or a search result: while another tool runs, the list stays open and says what
        waits (also when the tool opens through the window)."""

        self._opening_from_list = True
        try:
            from beatneat.ui.selection_tools import FILE_AUDITS

            if (
                (key in FILE_AUDITS or key in {"changed_files", "look_alikes"})
                and self._callbacks.open_for_files
                and (paths := self._callbacks.selected_files())
            ):
                self._callbacks.open_for_files(key, paths)
            else:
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
        busy = self._busy_page()
        if busy is not None and (
            busy.adapter is not adapter or filters is not None or audit_on_open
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
            self._show_running()
            return
        self._set_pending(None)
        if key in TOOL_PLACES and TOOL_PLACES[key].page in ("activity", "review"):
            from beatneat.ui.main_window import MainWindow

            window = self.window()
            if isinstance(window, MainWindow):
                self._open_moved(window, adapter, filters, origin, audit_on_open, scoped)
                return
        last = None if audit_on_open or scoped else self._last_audit(audit_key(adapter))
        if self.run_page.adapter is not adapter:
            self.run_page.open_tool(adapter, last_audit=last)
        if filters and not self.run_page.busy:
            self.run_page.set_filter_values(filters)
        self._activate_job_page(self.run_page, origin)
        if audit_on_open:
            self.run_page.audit()

    def current_moved_page(self) -> ToolRunPage | None:
        return next((p for p in self.moved_pages.values() if p.isVisibleTo(self.window())), None)

    def _open_moved(
        self,
        window: MainWindow,
        adapter: ToolAdapter,
        filters: Mapping[str, Any] | None,
        origin: tuple[str, Callable[[], None]] | None,
        audit: bool,
        scoped: bool,
    ) -> None:
        key = adapter.key
        page, unopened = self.moved_pages.get(key), False
        if page is None:
            page = self._built_ahead.pop(key, None)
            unopened = page is not None
            page = page or self._make_moved_page(window, key)
            self.moved_pages[key] = page
        if unopened or page.adapter is not adapter:
            last = None if audit or scoped else self._last_audit(audit_key(adapter))
            if page.adapter is adapter:
                page.show_last_check(last)  # what was read ahead can be hours old
            else:
                page.open_tool(adapter, last_audit=last)
        if filters and not page.busy:
            page.set_filter_values(filters)
        self._show_moved(page, origin)
        self._announce(page)
        if audit and self.current_moved_page() is page:
            page.audit()

    def _make_moved_page(self, window: MainWindow, key: str) -> ToolRunPage:
        stack = self._moved_stack(window, key)
        page = self._make_run_page(stack if isinstance(stack, QWidget) else stack.parentWidget())
        # Its own name: the window keeps one job for each name.
        page.job.key = f"{page.job.key}:{key}"
        page.back_requested.connect(self._back_from_moved)
        window.track_menu_controller.attach_tool_run(page, "toolRun_" + key)
        return page

    def _announce(self, page: ToolRunPage) -> None:
        """Register a moved page's widgets and job exactly once, when its tool opened (a failed
        first build is tried again)."""

        if page not in self._announced:
            self._announced.add(page)
            self.widgets_built.emit(page)

    def build_ahead(self) -> bool:
        """Build one more part of the page that most tools share, or of a moved tool's own page,
        out of view. False: nothing is left. The window calls it while it is idle: built at the
        first click, each of these pages made that click several times as long."""

        from beatneat.ui.main_window import MainWindow

        window = self.window()
        if self._closed or not isinstance(window, MainWindow):
            return False
        if self.list_page.isVisible() and self.list_page.waiting_groups:
            self._rows_came = True
            return True  # its own groups come first, each in a turn of the window
        if self._rows_came:
            self._rows_came = False
            return True  # the last of them may have come just now: one stop after the other
        if self._run_page is None:
            _ = self.run_page
            return True
        for page in (self._run_page, *self._built_ahead.values()):
            if page.adapter is None and page.prepare_look():
                return True
        for key, page in self._built_ahead.items():
            if key not in self._tried_ahead:
                self._tried_ahead.add(key)
                with suppress(Exception):  # its click opens it anew, and says what is wrong
                    page.open_tool(ADAPTERS[key], last_audit=None)
                return True
            if page.adapter is not None and page not in self._announced:
                self._announce(page)
                return True
        for key, place in TOOL_PLACES.items():
            if place.page in {"activity", "review"} and not (
                key in self.moved_pages or key in self._built_ahead
            ):
                self._built_ahead[key] = self._make_moved_page(window, key)
                return True
        return False

    def build_own_page(self) -> bool:
        """Build the page of Research or of the Sound workshop out of view, one in each call.
        False: both are there. The window does that right after its start, as 0.9.12 did. They
        are larger than any part of ``build_ahead``."""

        from beatneat.ui.main_window import MainWindow
        from beatneat.ui.tools_open_audio import prepare_sound_steps

        window = self.window()
        if self._closed or not isinstance(window, MainWindow):
            return False
        if window._research_workspace is None:
            _ = window.research_workspace
        elif self._sound_steps_page is None:
            prepare_sound_steps(window.tools_wiring)
        else:
            return False
        return True

    def _switch_repair(self, key: str) -> None:
        current = self.current_moved_page()
        if current is None:
            return
        origin = self._job_origins.get(current)
        kept = self.moved_pages.get(key)
        # A tab revisits the page as it was left, including an exact selection.
        self.open_tool(key, origin=origin, adapter=kept.adapter if kept else None)

    def _moved_stack(self, window: MainWindow, key: str) -> QStackedWidget | QStackedLayout:
        """Where a moved tool's page stands. It is built there: a finished page that moves into
        a window is styled anew, which took longer than all of its building."""

        if TOOL_PLACES[key].page != "activity":
            return window.review_workspace.pages
        return self._earlier_changes(window).pages

    def _earlier_changes(self, window: MainWindow) -> EarlierChangesPage:
        from beatneat.ui.earlier_changes_page import EarlierChangesPage

        activity = window.activity_workspace
        if activity.earlier_changes is None:
            activity.earlier_changes = EarlierChangesPage(
                window, self._switch_repair, parent=activity.pages
            )
            activity.pages.addWidget(activity.earlier_changes)
        return activity.earlier_changes

    def _show_moved(
        self,
        page: ToolRunPage,
        origin: tuple[str, Callable[[], None]] | None,
    ) -> None:
        from beatneat.ui.main_window import MainWindow
        from beatneat.ui.tool_preferences import adapter_fields

        window = self.window()
        if not isinstance(window, MainWindow) or page.adapter is None:
            return
        key = page.adapter.key
        self._job_origins[page] = origin
        page.set_origin(None if origin is None else origin[0])
        if page._view is not None:
            page._view.shell.header.set_settings(
                adapter_fields(page.adapter),
                window._user_settings,
                window.navigation_controller.setup_open_settings,
            )
        window.tools_wiring.suggest_for(page)
        if TOOL_PLACES[key].page == "activity":
            activity = window.activity_workspace
            earlier = self._earlier_changes(window)
            earlier.show_part(key, page)
            activity.pages.setCurrentWidget(earlier)
            target = Workspace.ACTIVITY
        else:
            stack = window.review_workspace.pages
            if stack.indexOf(page) < 0:
                page.setContentsMargins(16, 16, 16, 0)
                stack.addWidget(page)
            stack.setCurrentWidget(page)
            target = Workspace.REVIEW
        window.navigation_controller.show_moved_tool(target, has_origin=origin is not None)

    def _return_to_tools(self) -> None:
        from beatneat.ui.main_window import MainWindow

        window = self.window()
        if isinstance(window, MainWindow):
            window.navigation.setCurrentRow(Workspace.TOOLS)

    def _back_from_moved(self) -> None:
        from beatneat.ui.main_window import MainWindow

        window = self.window()
        current = self.current_moved_page()
        if not isinstance(window, MainWindow) or current is None:
            return
        origin = self._job_origins.get(current)
        self._set_pending(None)
        if origin is None:
            self._return_to_tools()
        else:
            origin[1]()
            if self.current_moved_page() is current:
                if window.navigation.currentRow() == Workspace.ACTIVITY:
                    window.activity_workspace.show_feed()
                else:
                    window.review_workspace.pages.setCurrentIndex(0)

    def repair_defaults_changed(self, settings: UserSettings, changed: list[str]) -> None:
        """Invalidate even a hidden plan when its restoration rules change."""
        from beatneat.ui.tool_preferences import FIELDS

        for key, page in self.moved_pages.items():
            if not set(changed).intersection(FIELDS.get(key, ())):
                continue
            page._leave_plan()
            page._preview = None
            page._preview_service = None
            if page.busy and page._runner.phase == "audit":
                page._rules_changed_during_check = True
            if page._audit_summary is not None:
                page._list_outdated = True
            page._update()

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
        busy = self._busy_page()
        for page in self._run_pages():
            if page.waiting or page is busy:
                page.show_waiting(pending.adapter.name if pending and page is busy else None)

    def _running_tool(self) -> RunningTool | None:
        """0.9.9: what the list says while a tool runs on the shared page."""

        page = self._busy_page()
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
        page = self._busy_page()
        if page is not None:
            if page is self._run_page:
                self._return_to_tools()
                self._activate_job_page(page, self._job_origins.get(page))
            else:
                self._show_moved(page, self._job_origins.get(page))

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

    def _on_run_busy_changed(self, busy: bool, page: ToolRunPage) -> None:
        if busy and page._runner.phase in {"apply", "undo"}:
            self._note_before_write(page)
        if self.pages.currentIndex() == 0:
            self.list_page.refresh_running()
        if not busy and self._pending is not None:
            # The runner reports idle before it delivers the step's result: open the tool
            # after that (an Apply's result starts its audit again, which keeps it waiting).
            QTimer.singleShot(0, self, self._open_pending)

    def _open_pending(self) -> None:
        pending = self._pending
        if pending is None or self._closed:
            return
        if self._busy_page() is not None:
            return
        shown = self.pages.currentWidget()
        if (
            self.current_moved_page() is None
            and shown is not self._run_page
            and not (pending.from_list and shown is self.list_page)
        ):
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
                *self._run_pages(),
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
        self._states = (
            {key: NO_HISTORY_STATE for key in TOOLS_BY_KEY}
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

    def _remember_audit(
        self,
        key: str,
        found: int,
        summary: str,
        *,
        checked: bool = True,
        source: ToolRunPage | None = None,
    ) -> None:
        # The server check-up saves its own results. Standalone reads in a read-only
        # window keep their findings on the page without a local database write.
        if not self._audit_writes_allowed():
            return
        # 0.9.9: a folder, one artist, chosen tracks or a run that ended at its limit never stand
        # for the tool. The last check of everything stays.
        page = source or self.run_page
        if not page.checked_whole:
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
                left = page.left_open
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
        for run in self._run_pages():
            run.shutdown()
        for sound in (self._sound_workshop, self._sound_steps_page, self._sound_leveling_page):
            if sound is not None:
                sound.shutdown()
        if self._audio_trim_page is not None:
            self._audio_trim_page.shutdown()
        if self._tempo_key_page is not None:
            self._tempo_key_page.shutdown()
        if self._mood_page is not None:
            self._mood_page.shutdown()
        if self._split_album_page is not None:
            self._split_album_page.shutdown()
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
