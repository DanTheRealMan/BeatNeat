"""The Tools workspace (0.8.9, Activity and Tools): every maintenance tool in one place.

The list (``toolsList``) shows the tools in groups (**Plex**, shown when Plex is set up;
**Tags and names**; **Audio files**), each with its name, one line of what it does, its state as
a badge from the state vocabulary ("Never run", "4 to fix", "OK · 1 week ago", "1 damaged") and
**Open**. A converted tool opens the five-step page (``ui/tool_run.py``) in this workspace; the
others open today's window or action from their group, so every capability stays reachable.

The badges are read off the GUI thread in the desktop application
(``application/tool_states.py``); a tool's audit from Tools is remembered as interface state
(``ui-tool-audits-v1``) so its badge says when it last ran and what it found.

0.8.37 (part RD2, 6A stage 2): the duplicate-copies tool lives in Duplicates (its More menu)
and opens the five-step page here with Back returning to Duplicates (``open_tool``'s
``origin``); the Plex tools open their pages from this list (shown once Plex is set up).

0.8.34 (part SB): in the desktop application the page opens with its title and notes, and its
groups follow one per event-loop turn (``widgets_built`` hands each to the window, which gives it
what every page's widgets get); the five-step page is built when the first tool opens. Building
everything at the first open blocked the window for 0.3-1.2 s on a production-size library (8.8 s
beside the background reads of 0.8.33). ``rows``, ``groups`` and ``run_page`` build what is still
missing when they are asked for, so callers see the complete page.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QPaintEvent, QShortcut
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.library_checkup import CheckupRunOverview, read_checkup_run_overview
from beatneat.application.tool_states import ToolState, read_tool_states
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, database_path_of
from beatneat.db.ui_state_repository import ToolAuditRecord, ToolAuditRepository
from beatneat.ui import review_messages as m
from beatneat.ui.design_system import StateBadge
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.tool_adapters_folder_art import FolderArtworkTool
from beatneat.ui.tool_catalog import ADAPTERS, TOOL_GROUPS, TOOLS_BY_KEY, ToolEntry
from beatneat.ui.tool_form_page import ToolFormPage
from beatneat.ui.tool_run import ToolAdapter, ToolRunPage
from beatneat.ui.tool_words import badge_words, tool_description, tool_name
from beatneat.ui.tools_checkup import LibraryCheckup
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


@dataclass(frozen=True, slots=True)
class _PendingTool:
    key: str
    adapter: ToolAdapter
    filters: Mapping[str, Any] | None
    origin: tuple[str, Callable[[], None]] | None
    audit_on_open: bool


def tool_badge(state: ToolState) -> StateBadge:
    """A state badge with a tool's own words (the vocabulary's tone, emphasis and glyph).

    0.8.36 (V-04): the badge takes the width its words need, so it never shows only its glyph
    and an ellipsis beside a long description."""

    badge = StateBadge(state.state if state.state else "not_started")
    badge.setObjectName("toolStateBadge")
    text, tip = badge_words(state)
    badge.setText(text)
    badge.setAccessibleName(text)
    badge.setToolTip(tip)
    badge.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    return badge


# Before the badges are read, and for a tool that keeps no history of its runs (Genres plans
# when it opens): words, never a lone "…" (0.8.36, V-04).
READING_STATE = ToolState("not_started", "Reading…", "Reading the tool's state…")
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


class ToolListRow(QFrame):
    """One tool: name, what it does, its badge, Open."""

    def __init__(self, entry: ToolEntry, open_tool: Callable[[str], None]) -> None:
        super().__init__()
        self.entry = entry
        self.setObjectName(f"toolRow_{entry.key}")
        self.setProperty("toolRow", True)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 8, 16, 8)
        layout.setSpacing(12)
        words = QVBoxLayout()
        words.setSpacing(4)
        self._name = tool_name(entry.key, entry.name)
        self._what = tool_description(entry.key, entry.what)
        name = QLabel(self._name)
        name.setObjectName("toolRowName")
        name.setProperty("typeStyle", "bodyStrong")
        words.addWidget(name)
        what = QLabel(self._what)
        what.setObjectName("toolRowWhat")
        what.setProperty("typeStyle", "caption")
        what.setWordWrap(True)
        words.addWidget(what)
        layout.addLayout(words, 1)
        self.badge_box = QHBoxLayout()
        self.badge_box.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(self.badge_box)
        self.badge: StateBadge | None = None
        self.open_button = QPushButton(m.TOOLS_HUB_OPEN())
        self.open_button.setObjectName(f"toolOpen_{entry.key}")
        self.open_button.setProperty("actionIcon", "none")
        self.open_button.setAccessibleName(m.TOOLS_HUB_OPEN_TOOL(name=self._name))
        # 0.8.58: a tool that writes nothing opens in three steps (``ToolEntry.writes``).
        steps = m.TOOLS_HUB_STEPS if entry.writes else m.TOOLS_HUB_STEPS_READ
        tip = {
            "run": steps,
            "page": steps,
            "settings": m.TOOLS_HUB_OPEN_CONNECTIONS,
        }.get(entry.opens, m.TOOLS_HUB_OPEN_WINDOW)
        self.open_button.setToolTip(tip())
        self.open_button.clicked.connect(lambda: open_tool(entry.key))
        layout.addWidget(self.open_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.set_state(READING_STATE)

    def set_state(self, state: ToolState) -> None:
        if self.badge is not None:
            self.badge_box.removeWidget(self.badge)
            self.badge.hide()
            self.badge.deleteLater()
        self.badge = tool_badge(state)
        self.badge_box.addWidget(self.badge, 0, Qt.AlignmentFlag.AlignVCenter)
        self.setAccessibleName(f"{self._name}: {self._what}. {self.badge.text()}")


class ToolsWorkspace(QWidget):
    """The tool list, and the five-step page of the tool that is open."""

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
        self._states: dict[str, ToolState] = {}
        self._checkup_overview: CheckupRunOverview | None = None
        self._states_runner = TaskRunner(self)
        self._states_runner.succeeded.connect(self._on_states)
        self._states_runner.failed.connect(self._on_states_failed)
        self._states_wanted = False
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
        # 0.8.34 (part SB): built progressively in the desktop application (``defer_reads``).
        self._progressive = bool(defer_reads())
        self._constructed = False
        self._run_page: ToolRunPage | None = None
        self._tool_forms: list[ToolFormPage] = []
        self._conversion_page: FormatConversionPage | None = None
        self._audio_leveling_page: AudioLevelingPage | None = None
        self._audio_trim_page: AudioTrimPage | None = None
        self._tempo_key_page: TempoKeyPage | None = None
        self._mood_page: TempoKeyPage | None = None
        self._genres_page: GenresPage | None = None
        self._folder_art: ToolAdapter | None = None
        self._pending: _PendingTool | None = None
        # 0.8.37 (6A stage 2): a tool opened from another workspace (Duplicates > More) goes
        # back there: the workspace's name and how to open it.
        self._origin: tuple[str, Callable[[], None]] | None = None
        self._job_origins: dict[QWidget, tuple[str, Callable[[], None]] | None] = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 16, 24, 12)
        layout.setSpacing(0)
        self.pages = QStackedWidget()
        self.pages.setObjectName("toolsPages")
        layout.addWidget(self.pages)

        list_page = QWidget()
        list_page.setObjectName("toolsListPage")
        list_layout = QVBoxLayout(list_page)
        list_layout.setContentsMargins(0, 0, 0, 0)
        list_layout.setSpacing(12)
        title_row = QHBoxLayout()
        title_row.setSpacing(16)
        title = QLabel(m.NAV_TOOLS())
        title.setObjectName("toolsTitle")
        title.setAccessibleName(m.TOOLS_HUB_WORKSPACE())
        title_row.addWidget(title)
        title_row.addStretch(1)
        self._finder = QLineEdit()
        self._finder.setObjectName("toolsFinder")
        self._finder.setAccessibleName(m.TOOLS_HUB_FIND())
        self._finder.setPlaceholderText(m.TOOLS_HUB_PLACEHOLDER())
        self._finder.setClearButtonEnabled(True)
        self._finder.setMinimumWidth(200)
        self._finder.setMaximumWidth(360)
        title_row.addWidget(self._finder, 1)
        list_layout.addLayout(title_row)
        find_shortcut = QShortcut(QKeySequence("Ctrl+K"), self)
        find_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        find_shortcut.activated.connect(self._focus_finder)
        scroll = QScrollArea()
        scroll.setObjectName("toolsScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        content.setObjectName("toolsHubContent")
        content_layout = QVBoxLayout(content)
        self._content_layout = content_layout
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(16)
        self._checkup = LibraryCheckup(
            self._request_checkup,
            self._review_checkup,
            job=checkup_job,
            automatic=automatic_checkup,
            tool_enabled=checkup_tool_enabled,
            open_refit=callbacks.open_refit_preview,
            open_missing_covers=callbacks.open_missing_covers,
        )
        if checkup_job is not None:
            checkup_job.results_changed.connect(self.refresh_states)
        self._states_runner.busy_changed.connect(self._checkup.set_reading)
        content_layout.addWidget(self._checkup)
        # The Duplicates link and the Plex setup note go here, under the check-up and above
        # the folded catalog, so they show while the catalog is closed.
        notes_position = content_layout.count()
        self._all_tools = QToolButton()
        self._all_tools.setObjectName("toolsCatalogToggle")
        self._all_tools.setCheckable(True)
        self._all_tools.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self._all_tools.setArrowType(Qt.ArrowType.RightArrow)
        self._all_tools.setMinimumHeight(28)
        self._all_tools.toggled.connect(self._toggle_catalog)
        content_layout.addWidget(self._all_tools, 0, Qt.AlignmentFlag.AlignLeft)
        self._no_matches: QLabel | None = None
        self.list_widget = QWidget()
        self.list_widget.setObjectName("toolsList")
        self.list_widget.setAccessibleName(m.TOOLS_HUB_LIST())
        groups_layout = QVBoxLayout(self.list_widget)
        groups_layout.setContentsMargins(0, 0, 0, 0)
        groups_layout.setSpacing(16)
        self._groups_layout = groups_layout
        self._rows: dict[str, ToolListRow] = {}
        self._search_actions: dict[str, str] = {}
        self._groups: dict[str, QFrame] = {}
        self._group_notes: dict[str, QLabel] = {}
        # The groups still to build, in order (0.8.34).
        self._groups_to_build = list(TOOL_GROUPS)
        self._group_timer = QTimer(self)
        self._group_timer.setSingleShot(True)
        self._group_timer.setInterval(0)
        self._group_timer.timeout.connect(self._build_next_group)
        self._notes_built = False
        self.plex_note = QFrame()
        self.plex_note.setObjectName("toolsPlexSetupNote")
        note_layout = QHBoxLayout(self.plex_note)
        self._plex_note_layout = note_layout
        note_layout.setContentsMargins(16, 12, 16, 12)
        setup = QPushButton(m.TOOLS_HUB_SET_UP())
        setup.setObjectName("toolsPlexSetupButton")
        setup.setProperty("actionIcon", "none")
        setup.clicked.connect(callbacks.open_plex_setup)
        note_layout.addWidget(setup, alignment=Qt.AlignmentFlag.AlignRight)
        # The copy comparison still has its own workspace. While Duplicates is hidden from the
        # menu, this link (Review N groups) is how Tools leads there.
        self.duplicates_note = QFrame()
        self.duplicates_note.setObjectName("toolsDuplicatesNote")
        duplicates_layout = QHBoxLayout(self.duplicates_note)
        self._duplicates_note_layout = duplicates_layout
        duplicates_layout.setContentsMargins(16, 12, 16, 12)
        self.duplicates_button = QPushButton(m.TOOLS_HUB_DUPLICATES())
        self.duplicates_button.setObjectName("toolsDuplicatesButton")
        self.duplicates_button.setProperty("actionIcon", "none")
        self.duplicates_button.setToolTip(m.TOOLS_HUB_DUPLICATES_TIP())
        open_duplicates = callbacks.open_duplicates
        if open_duplicates is not None:
            self.duplicates_button.clicked.connect(self._open_duplicate_checkup)
        else:
            self.duplicates_note.hide()
        duplicates_layout.addWidget(self.duplicates_button, alignment=Qt.AlignmentFlag.AlignRight)
        content_layout.insertWidget(notes_position, self.duplicates_note)
        content_layout.insertWidget(notes_position + 1, self.plex_note)
        groups_layout.addStretch(1)
        content_layout.addWidget(self.list_widget)
        content_layout.addStretch(1)
        scroll.setWidget(content)
        self._scroll = scroll
        self._finder.textChanged.connect(self._filter_tools)
        list_layout.addWidget(scroll, 1)
        self.pages.addWidget(list_page)
        self.pages.currentChanged.connect(lambda index: find_shortcut.setEnabled(index == 0))
        self.pages.currentChanged.connect(lambda _index: self.place_changed.emit())
        if not self._progressive:
            self._build_hub_notes()
            self._finish_groups()
        self.update_plex_visibility()
        self._constructed = True

    def _focus_finder(self) -> None:
        self._finder.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self._finder.selectAll()

    def _toggle_catalog(self, opened: bool) -> None:
        if opened and self._progressive and not self._group_timer.isActive():
            self._group_timer.start()
        self._update_tool_visibility()

    def _filter_tools(self) -> None:
        if self._finder.text().strip():
            self._finish_groups()
        self._scroll.verticalScrollBar().setValue(0)
        self._update_tool_visibility()

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        # Build the hub notes after the first frame, then the catalog's groups once it is open,
        # one section per event turn.
        if (
            not self._closed
            and not self._group_timer.isActive()
            and (not self._notes_built or (self._all_tools.isChecked() and self._groups_to_build))
        ):
            self._group_timer.start()

    def _update_tool_visibility(self) -> None:
        query = self._finder.text().strip().casefold()
        terms = query.split()
        enabled = bool(self._plex_enabled())
        matches: set[str] = set()
        self._search_actions.clear()
        for key, entry in TOOLS_BY_KEY.items():
            if entry.requires_plex and not enabled:
                continue
            aliases = entry.search_aliases
            if shortcut := entry.shortcut:
                phrases = (shortcut.phrase.text, shortcut.phrase())
                aliases = (*aliases, *phrases)
                if query in (phrase.casefold() for phrase in phrases):
                    self._search_actions[key] = shortcut.action
            index = " ".join(
                (
                    entry.name,
                    entry.what,
                    tool_name(key, entry.name),
                    tool_description(key, entry.what),
                    *aliases,
                )
            ).casefold()
            if all(term in index for term in terms):
                matches.add(key)
        self._checkup.setVisible(not terms)
        catalog_open = self._all_tools.isChecked()
        self._all_tools.setVisible(not terms)
        self._all_tools.setText(m.TOOLS_HUB_ALL(count=len(matches)))
        self._all_tools.setArrowType(
            Qt.ArrowType.DownArrow if catalog_open else Qt.ArrowType.RightArrow
        )
        self._all_tools.setAccessibleDescription(
            m.TOOLS_HUB_HIDE() if catalog_open else m.TOOLS_HUB_SHOW()
        )
        self.list_widget.setVisible(catalog_open or bool(terms))
        no_matches = bool(terms) and not matches
        if no_matches and self._no_matches is None:
            self._no_matches = QLabel(m.TOOLS_HUB_NO_MATCH())
            self._no_matches.setObjectName("toolsCheckupDetail")
            position = self._content_layout.indexOf(self.list_widget)
            self._content_layout.insertWidget(position, self._no_matches)
        if self._no_matches is not None:
            self._no_matches.setVisible(no_matches)
        for key, row in self._rows.items():
            row.setVisible(key in matches)
        for group in TOOL_GROUPS:
            if (frame := self._groups.get(group.key)) is not None:
                frame.setVisible(bool(matches.intersection(tool.key for tool in group.tools)))
        self.plex_note.setVisible(not terms and not enabled)
        self.duplicates_note.setVisible(not terms and self._callbacks.open_duplicates is not None)

    def _request_checkup(self) -> None:
        if not self._closed:
            self._states_wanted = True
            self._start_states_read()

    def _review_checkup(self, key: str) -> None:
        self.open_tool(key, audit_on_open=True)

    def show_duplicate_checkup_counts(self, groups: int, past_removals: int) -> None:
        self._duplicate_counts = groups, past_removals
        if groups:
            text = m.TOOLS_HUB_GROUPS(n=groups)
        elif past_removals:
            text = m.TOOLS_HUB_REMOVALS(n=past_removals)
        else:
            text = m.TOOLS_HUB_DUPLICATES()
        self.duplicates_button.setText(text)
        self.duplicates_button.setAccessibleName(m.TOOLS_HUB_IN_DUPLICATES(action=text))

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
        self._finish_groups()
        return self._rows

    @property
    def groups(self) -> dict[str, QFrame]:
        self._finish_groups()
        return self._groups

    @property
    def group_notes(self) -> dict[str, QLabel]:
        self._finish_groups()
        return self._group_notes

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
            page.wrote.connect(self._wrote)
            page.busy_changed.connect(self._on_run_busy_changed)
            self.pages.addWidget(page)
            if self._closed:
                page.shutdown()  # asked for after the window closed: closed as well
            elif self._constructed:
                self.widgets_built.emit(page)
        return page

    def show_tool_form(
        self,
        page: ToolFormPage,
        origin: tuple[str, Callable[[], None]] | None,
    ) -> None:
        """Show a form that keeps its own job, choices and results."""

        if self._closed:
            return
        if self.pages.indexOf(page) < 0:
            page.back_requested.connect(self._back)
            page.help_requested.connect(self._callbacks.show_help)
            self._tool_forms.append(page)
            self.pages.addWidget(page)
            self.widgets_built.emit(page)
        self._set_pending(None)
        self._activate_job_page(page, origin)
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
        self.pages.setCurrentWidget(page)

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
        self.pages.setCurrentWidget(self._genres_page)
        return self._genres_page

    def show_research(
        self, page: ResearchPage, *, origin: tuple[str, Callable[[], None]] | None
    ) -> None:
        if self.pages.indexOf(page) == -1:
            page.back_requested.connect(self._back)
            self.pages.addWidget(page)
            self.widgets_built.emit(page)
        self._set_pending(None)
        page.set_origin(None if origin is None else origin[0])
        self._activate_job_page(page, origin)
        page.refresh_job()

    def complete(self) -> None:
        """Build every group and the five-step page now (the tour's stops, tests)."""

        self._finish_groups()
        _ = self.run_page

    def _finish_groups(self) -> None:
        self._group_timer.stop()
        while self._groups_to_build:
            self._build_group()

    def _build_next_group(self) -> None:
        if self._closed:
            return
        if not self._notes_built:
            self._build_hub_notes()
        if not self._all_tools.isChecked():
            return  # the groups wait until the catalog is opened
        if self._groups_to_build:
            self._build_group()
        if self._groups_to_build:
            self._group_timer.start()

    def _build_hub_notes(self) -> None:
        plex_text = QLabel(m.TOOLS_HUB_PLEX_NOTE())
        plex_text.setWordWrap(True)
        self._plex_note_layout.insertWidget(0, plex_text, 1)
        if self._callbacks.open_duplicates is not None:
            duplicates_text = QLabel(m.TOOLS_HUB_DUPLICATES_NOTE())
            duplicates_text.setObjectName("toolsDuplicatesText")
            duplicates_text.setWordWrap(True)
            self._duplicates_note_layout.insertWidget(0, duplicates_text, 1)
        self._notes_built = True

    def _build_group(self) -> None:
        group = self._groups_to_build.pop(0)
        frame = QFrame()
        frame.setObjectName(f"toolsGroup_{group.key}")
        frame.setProperty("toolsGroup", True)
        name = tool_name(group.key, group.name)
        frame.setAccessibleName(m.TOOLS_HUB_GROUP(group=name))
        group_layout = QVBoxLayout(frame)
        group_layout.setContentsMargins(0, 0, 0, 0)
        group_layout.setSpacing(0)
        heading = QLabel(name)
        heading.setObjectName("toolsGroupHeading")
        heading_row = QHBoxLayout()
        heading_row.setContentsMargins(16, 12, 16, 8)
        heading_row.setSpacing(12)
        heading_row.addWidget(heading)
        note = QLabel(self._group_note_text(group.key))
        note.setObjectName("toolsGroupNote")
        note.setProperty("typeStyle", "caption")
        heading_row.addWidget(note, 1)
        self._group_notes[group.key] = note
        group_layout.addLayout(heading_row)
        plex_enabled = bool(self._plex_enabled()) if group.key == "plex" else False
        for entry in group.tools:
            row = ToolListRow(entry, self._open_catalog_tool)
            state = self._states.get(entry.key)
            if state is not None:
                row.set_state(state)
            group_layout.addWidget(row)
            if entry.requires_plex:
                row.setVisible(plex_enabled)
            self._rows[entry.key] = row
        self._groups[group.key] = frame
        # Keep the catalog order, ahead of the closing stretch.
        self._groups_layout.insertWidget(len(self._groups) - 1, frame)
        if self._constructed:
            self.widgets_built.emit(frame)

    def _group_note_text(self, key: str) -> str:
        group = next(group for group in TOOL_GROUPS if group.key == key)
        sync = self._states.get("plex_sync") if key == "plex" else None
        note = tool_description(group.key, group.note)
        return note if sync is None else m.TOOLS_HUB_SYNC(note=note, status=badge_words(sync)[0])

    # The list --------------------------------------------------------------------------------

    def show_list(self) -> None:
        self._set_pending(None)
        self._set_origin(None)
        self.pages.setCurrentIndex(0)
        self.refresh_states()

    def show_job(self, job: WindowJob[QObject]) -> bool:
        """Show the existing page that owns a job without reopening its scope."""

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
        self._job_origins[page] = origin
        self._origin = origin
        if isinstance(page, (ToolRunPage, ToolFormPage)):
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
        the list)."""

        page = self.pages.currentWidget()
        if page is None or self.pages.currentIndex() <= 0:
            return "list", ""
        if page is self._run_page:
            adapter = self._run_page.adapter
            if adapter is None:
                return "list", ""
            return f"tool:{adapter.key}", adapter.name
        return f"page:{self.pages.indexOf(page)}", _page_title(page)

    def restore_place(self, key: str) -> None:
        """Show the page ``key`` names (``place``) again, as it is now: Back and Forward never
        start an audit, write, reopen a page's files or open a tool's window. The five-step
        page shows its tool again (step 1 when another tool is on it and nothing runs); a page
        that cannot be shown leaves the list shown."""

        if self._closed:
            return
        if key.startswith("tool:"):
            tool = key.removeprefix("tool:")
            page = self._run_page
            if page is not None and page.adapter is not None and page.adapter.key == tool:
                self._set_pending(None)
                self._activate_job_page(page, self._job_origins.get(page))
                return
            if (page is None or not page.busy) and (tool in ADAPTERS or tool == "folder_art"):
                self.open_tool(tool)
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
        self._update_tool_visibility()
        if self._states:
            self._checkup.show_results(
                self._states,
                plex_enabled=bool(self._plex_enabled()),
                overview=self._checkup_overview,
            )

    def _open_catalog_tool(self, key: str) -> None:
        if action := self._search_actions.get(key):
            self._callbacks.open_dialog(action)
        else:
            self.open_tool(key)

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
        A scoped tool can supply its own adapter and start the audit once the page opens."""

        if key == "genres":
            self.show_genres()
            return
        # 0.9.8: a tool opened on a selection or with filters is about other tracks than the
        # last audit was: that audit's note is not shown.
        scoped = adapter is not None or bool(filters)
        if adapter is None:
            adapter = self._folder_art_tool() if key == "folder_art" else ADAPTERS.get(key)
        if adapter is None:
            self._callbacks.open_dialog(key)
            return
        if self.run_page.busy and (
            self.run_page.adapter is not adapter or filters is not None or audit_on_open
        ):
            # 0.8.34 (part SB): one tool runs at a time. The busy tool stays on the page with a
            # line saying the requested tool opens when it ends (and Stop ends an audit
            # sooner); it then opens by itself. Before, Tools showed the busy tool silently.
            self._set_pending(
                _PendingTool(
                    key, adapter, dict(filters) if filters else None, origin, audit_on_open
                )
            )
            self._activate_job_page(self.run_page, self._job_origins.get(self.run_page))
            return
        self._set_pending(None)
        last = None if audit_on_open or scoped else self._last_audit(key)
        if self.run_page.adapter is not adapter:
            self.run_page.open_tool(adapter, last_audit=last)
        if filters and not self.run_page.busy:
            self.run_page.set_filter_values(filters)
        self._activate_job_page(self.run_page, origin)
        if audit_on_open:
            self.run_page.audit()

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

    def _on_run_busy_changed(self, busy: bool) -> None:
        if not busy and self._pending is not None:
            # The runner reports idle before it delivers the step's result: open the tool
            # after that (an Apply's result starts its audit again, which keeps it waiting).
            QTimer.singleShot(0, self, self._open_pending)

    def _open_pending(self) -> None:
        pending = self._pending
        if pending is None or self._closed or self._run_page is None or self._run_page.busy:
            return
        if self.pages.currentWidget() is not self._run_page:
            self._set_pending(None)
            return
        self.open_tool(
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
        self.update_plex_visibility()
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
        self._start_states_read()

    def _apply_states(
        self,
        states: Mapping[str, ToolState],
        overview: CheckupRunOverview,
        deep_due: datetime | None = None,
        refit: Mapping[str, Any] | None = None,
    ) -> None:
        self._checkup_overview = overview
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
        # The rows still to be built take their state when they are (0.8.34).
        for key, row in self._rows.items():
            state = self._states.get(key)
            if state is not None:
                row.set_state(state)
        # The Plex group's note carries the sync state (the wireframe's "in sync, 2 h ago").
        note = self._group_notes.get("plex")
        if note is not None:
            note.setText(self._group_note_text("plex"))

    def state(self, key: str) -> ToolState | None:
        return self._states.get(key)

    def _last_audit(self, key: str) -> tuple[datetime, str] | None:
        try:
            with self._session_factory() as session:
                record = ToolAuditRepository(session).load_all().get(key)
        except Exception:
            return None
        return None if record is None else (record.at, record.summary)

    def _remember_audit(self, key: str, found: int, summary: str) -> None:
        # The server check-up saves its own results. Standalone reads in a read-only
        # window keep their findings on the page without a local database write.
        if not self._audit_writes_allowed():
            return
        try:
            with self._session_factory.begin() as session:
                # Tools and deep check-ups share a document. Lock before reading its other keys.
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")
                ToolAuditRepository(session).save(
                    key, ToolAuditRecord(datetime.now(UTC), max(0, found), summary)
                )
        except Exception:
            return
        self.refresh_states()

    def _wrote(self, key: str) -> None:
        self._callbacks.wrote(key)
        self.refresh_states()

    def shutdown(self) -> None:
        self._closed = True
        self._pending = None
        self._group_timer.stop()
        self._states_wanted = False
        self._states_runner.discard()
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


def _page_title(page: QWidget) -> str:
    """A tool page's title (its heading, else its accessible name)."""

    heading = page.findChild(QLabel, "toolRunTitle")
    text = heading.text().strip() if heading is not None else ""
    return text or page.accessibleName().strip()


def _read_hub_state(
    factory: SessionFactory, deep_settings: UserSettings | None = None
) -> tuple[dict[str, ToolState], CheckupRunOverview, datetime | None, dict[str, Any] | None]:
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
    return states, overview, due, _read_refit(factory)


def _read_refit(factory: SessionFactory) -> dict[str, Any] | None:
    """The accuracy report's standing refit suggestion (0.8.58), or None (also on a failure:
    the check-up shows its other findings)."""

    from beatneat.application.accuracy_report import read_pending_refit

    try:
        return read_pending_refit(factory)
    except Exception:
        return None


__all__ = ["ToolListRow", "ToolsCallbacks", "ToolsWorkspace", "tool_badge"]
