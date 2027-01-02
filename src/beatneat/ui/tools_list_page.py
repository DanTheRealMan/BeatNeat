"""The Tools page (0.9.9): one list of every tool, what needs the person first.

From the top: the search, a tool that runs (and one that waits for it), the check-up's result, the
filters, and the groups. A group folds, and its heading keeps one badge for all its tools. Opened,
the page unfolds the first group with something to do. Typing in the search replaces all that with
its results; Enter opens the chosen one.

``ui/tools_workspace.py`` owns the page: it opens the tools, reads their saved states and says what
runs. What a visit may never need is built when it is: in the desktop application the groups follow
the first frame, a group's rows come when it unfolds, and the search's results, the running tool's
line and the notes with their first use (``rows`` builds what is missing).

0.9.13: a group comes a few rows at a time, each in a turn of the window that ends after
``BUILD_SECONDS``. What stands on the page stays where it is: the next row comes below it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from time import perf_counter
from typing import Final, Literal

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QHideEvent, QKeyEvent, QPaintEvent, QShowEvent
from PySide6.QtWidgets import (
    QBoxLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.tool_states import ToolState
from beatneat.ui import messages_tools_directory as words
from beatneat.ui import review_messages as m
from beatneat.ui.action_availability import ask_at_click
from beatneat.ui.action_icons import add_line_edit_icon
from beatneat.ui.search_clear import enable_search_clear
from beatneat.ui.tool_catalog import TOOL_GROUPS, TOOLS_BY_KEY, ToolEntry, ToolGroup
from beatneat.ui.tool_chips import CountChip, CountChips
from beatneat.ui.tool_places import TOOL_PLACES, row_key
from beatneat.ui.tool_read_only import ReadOnlyNotice
from beatneat.ui.tool_texts import tool_text
from beatneat.ui.tool_words import tool_name
from beatneat.ui.tools_checkup import LibraryCheckup
from beatneat.ui.tools_findings_card import ToolsFindingsCard
from beatneat.ui.tools_list import (
    ALL,
    ATTENTION,
    DUPLICATES,
    DUPLICATES_ENTRY,
    NEVER,
    READS,
    RECENT,
    ListBanner,
    RowBadge,
    RowFacts,
    ToolFinder,
    ToolGroupPanel,
    ToolListRow,
    ToolSearchResults,
    action_button,
    group_badge,
    list_words,
    row_facts,
    row_touches,
)
from beatneat.ui.tools_search import ToolMatch, closest_tools, find_tools
from beatneat.ui.words_first_layout import WordsFirstLayout

_RUNNING_REFRESH_MS: Final = 1000
# How long one turn of the window builds parts of the page. Each turn builds at least one.
BUILD_SECONDS: Final = 0.02
# The count controls the attention badge. The tool stays available after Undo.
APPROVALS: Final = "rolled_back_approvals"


@dataclass(frozen=True, slots=True)
class RunningTool:
    """The tool that runs on the shared page, and the one that opens when it ends."""

    name: str
    kind: Literal["check", "write", "other"] = "other"
    # "41,210 of 148,204 tracks · about 6 min left", in the reader's words.
    progress: str = ""
    next_name: str = ""


@dataclass(frozen=True, slots=True)
class ListActions:
    """What the page asks for. An action left out has no button."""

    open_tool: Callable[[str], None]
    # A search phrase that opens a tool with a choice made (its command).
    open_action: Callable[[str], None]
    open_plex_setup: Callable[[], None]
    show_running: Callable[[], None]
    dont_wait: Callable[[], None]
    show_checkup: Callable[[], None]
    open_duplicates: Callable[[], None] | None = None
    search_help: Callable[[str], None] | None = None
    add_folder: Callable[[], None] | None = None
    write_blocker: Callable[[str, Callable[[], None]], str | None] | None = None
    save_view_allowed: Callable[[], bool] = lambda: False


class ToolsListPage(QWidget):
    """The page's widgets, and which rows they show."""

    # Widgets added after the page was built (a group, its rows).
    built = Signal(QObject)

    def __init__(
        self,
        checkup: LibraryCheckup,
        actions: ListActions,
        *,
        plex_enabled: Callable[[], bool],
        running: Callable[[], RunningTool | None],
        progressive: bool,
    ) -> None:
        super().__init__()
        self.setObjectName("toolsListPage")
        self.selection_count: Callable[[], int] = lambda: 0
        self._checkup = checkup
        self._actions = actions
        self._plex_enabled = plex_enabled
        self._running = running
        self._progressive = progressive
        self._closed = False
        self._reading = True
        self._states: Mapping[str, ToolState] = {}
        self._facts: dict[str, RowFacts] = {}
        self._duplicate_badge: RowBadge | None = None
        self._recent: tuple[str, ...] = ()
        self._rows: dict[str, ToolListRow] = {}
        self._groups: dict[str, ToolGroupPanel] = {}
        self._to_build = list(TOOL_GROUPS)
        self._open = {group.key for group in TOOL_GROUPS}
        self._folded_here: set[str] = set()
        self._query = ""
        # How many approvals wait to be given back; None: they could not be counted.
        self._approvals: int | None = None
        checkup.set_approvals(None)
        checkup.set_duplicates(None)
        self._banner: ListBanner | None = None
        self._notice: ReadOnlyNotice | None = None
        self._results: ToolSearchResults | None = None
        self._plex_note: QFrame | None = None
        self._build()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self._build_next)
        self._running_timer = QTimer(self)
        self._running_timer.setInterval(_RUNNING_REFRESH_MS)
        self._running_timer.timeout.connect(self.refresh_running)
        self._last_badges = self.checkup_panel.badges
        checkup.changed.connect(self._refresh_findings)
        if not progressive:
            self.finish()

    # Building --------------------------------------------------------------------------------

    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(12)
        head = QHBoxLayout()
        # CountChips shows itself while it is populated. Parent the row first so
        # the strip can never appear as a separate top-level window.
        outer.addLayout(head)
        head.setSpacing(10)
        title = QLabel(m.NAV_TOOLS())
        title.setObjectName("toolsTitle")
        title.setAccessibleName(m.TOOLS_HUB_WORKSPACE())
        head.addWidget(title)
        head.addStretch(1)
        self.chips = CountChips(lines=1)
        self.chips.setObjectName("toolsFilters")
        self.chips.chosen.connect(self._filter_chosen)
        frame = QFrame()
        frame.setObjectName("toolsFilterFrame")
        line = QHBoxLayout(frame)
        line.setContentsMargins(3, 3, 3, 3)
        line.addWidget(self.chips)
        head.addWidget(frame)
        self.chips.set_chips(
            (
                CountChip(ALL, m.TOOLS_LIST_ALL()),
                CountChip(ATTENTION, words.DIRECTORY_NEED(), m.TOOLS_LIST_ATTENTION_TIP()),
                CountChip(NEVER, m.TOOLS_LIST_NEVER(), m.TOOLS_LIST_NEVER_TIP()),
                CountChip(READS, m.TOOLS_LIST_READS(), m.TOOLS_LIST_READS_TIP()),
                CountChip(RECENT, m.TOOLS_LIST_RECENT(), m.TOOLS_LIST_RECENT_TIP()),
            )
        )
        self.show_menu = QPushButton(words.DIRECTORY_SHOW())
        self.show_menu.setObjectName("toolsShow")
        self.show_menu.setMinimumWidth(101)
        head.addWidget(self.show_menu)
        self.finder = ToolFinder()
        self.finder.setObjectName("toolsFinder")
        self.finder.setAccessibleName(m.TOOLS_HUB_FIND())
        self.finder.setPlaceholderText(m.TOOLS_LIST_PLACEHOLDER())
        enable_search_clear(self.finder)
        add_line_edit_icon(self.finder, "search")
        self.finder.setMinimumWidth(140)
        self.finder.setMaximumWidth(330)
        head.addWidget(self.finder, 1)

        self.scroll_area = QScrollArea()
        self.scroll_area.setObjectName("toolsScroll")
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        content.setObjectName("toolsHubContent")
        column = QVBoxLayout(content)
        column.setContentsMargins(0, 0, 0, 12)
        column.setSpacing(12)
        self.everything = QWidget()
        self.everything.setObjectName("toolsList")
        self.everything.setAccessibleName(m.TOOLS_HUB_LIST())
        rest = QVBoxLayout(self.everything)
        rest.setContentsMargins(0, 0, 0, 0)
        rest.setSpacing(12)
        self.checkup_panel = ToolsFindingsCard(
            self._checkup,
            show_checks=self._actions.show_checkup,
            open_duplicates=self._actions.open_duplicates,
            add_folder=self._actions.add_folder,
            search=self.finder,
            scope=self,
            writable=self._actions.save_view_allowed,
        )
        self.checkup_panel.folded_changed.connect(self._restore_folds)
        rest.addWidget(self.checkup_panel)
        self.fold_button = action_button("toolsFoldAll", m.TOOLS_LIST_EXPAND(), "quiet")
        self.fold_button.clicked.connect(self._fold_or_unfold_all)
        self.fold_button.setParent(self)
        self.fold_button.hide()
        self.none_here = QLabel(m.TOOLS_LIST_NONE_HERE())
        self.none_here.setObjectName("toolsNoneHere")
        self.none_here.setWordWrap(True)
        self.none_here.hide()
        rest.addWidget(self.none_here)
        self._columns = QBoxLayout(QBoxLayout.Direction.TopToBottom)
        self._columns.setSpacing(14)
        self._sides = (QVBoxLayout(), QVBoxLayout())
        for side in self._sides:
            side.setSpacing(14)
            side.setAlignment(Qt.AlignmentFlag.AlignTop)
            self._columns.addLayout(side, 1)
        rest.addLayout(self._columns)
        column.addWidget(self.everything)
        column.addStretch(1)
        self.scroll_area.setWidget(content)
        outer.addWidget(self.scroll_area, 1)

        self._column = column
        self.finder.textChanged.connect(self._search)
        self.finder.moved.connect(self._move_result)
        self.finder.chosen.connect(lambda: self.results.open_current())

    def _restore_folds(self, groups: tuple[str, ...]) -> None:
        self._open = {group.key for group in TOOL_GROUPS} - set(groups)
        self._refresh()

    def _save_folds(self) -> None:
        self.checkup_panel.set_folded(tuple(g.key for g in TOOL_GROUPS if g.key not in self._open))

    def _refresh_findings(self) -> None:
        # The card projects badges before this slot runs. Progress alone needs no row layout.
        if not self._closed and self.checkup_panel.badges != self._last_badges:
            self._last_badges = self.checkup_panel.badges
            self._refresh()

    def _escape(self) -> bool:
        if self._query:
            self.finder.clear()
            self.focus_finder()
            return True
        if self.checkup_panel.view.open:
            self.checkup_panel.escape()
            return True
        return False

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape and self._escape():
            event.accept()
            return
        super().keyPressEvent(event)

    @property
    def running_banner(self) -> ListBanner:
        """The line about the tool that runs, with its buttons (built by the first one)."""

        banner = self._banner
        if banner is None:
            banner = self._banner = ListBanner("toolsRunning", "accent")
            banner.hide()
            self.show_button = banner.add_button("toolsShowRunning", "", self._actions.show_running)
            self.dont_wait_button = banner.add_button(
                "toolsDontWait", m.TOOLS_LIST_DONT_WAIT(), self._stop_waiting
            )
            self._column.insertWidget(0, banner)
            self.built.emit(banner)
        return banner

    @property
    def notice(self) -> ReadOnlyNotice:
        """The note that this window only reads (built the first time it does)."""

        notice = self._notice
        if notice is None:
            notice = self._notice = ReadOnlyNotice()
            notice.hide()
            notice.switch_requested.connect(self._ask_for_writing)
            self._column.insertWidget(0 if self._banner is None else 1, notice)
            self.built.emit(notice)
        return notice

    @property
    def results(self) -> ToolSearchResults:
        """The search's results, in the list's place (built by the first search)."""

        results = self._results
        if results is None:
            results = self._results = ToolSearchResults(
                can_search_help=self._actions.search_help is not None
            )
            results.opened.connect(self._open_match)
            results.help_asked.connect(self._search_help)
            results.hide()
            self._column.insertWidget(self._column.indexOf(self.everything), results)
            self.built.emit(results)
        return results

    @property
    def plex_note(self) -> QFrame:
        """The note at the top of the Plex group (built when Plex is not set up)."""

        note = self._plex_note
        if note is None:
            while "plex" not in self._groups:
                self._build_group()
            note = self._plex_setup_note()
            note.hide()
            panel = self._groups["plex"]
            panel.add_first(note)
            if setup := note.findChild(QPushButton):
                QWidget.setTabOrder(panel.header, setup)
            self._plex_note = note
            self.built.emit(note)
        return note

    def _plex_setup_note(self) -> QFrame:
        """In the Plex group while Plex is not set up: what it is needed for, and its button."""

        note = QFrame()
        note.setObjectName("toolsPlexSetupNote")
        row = WordsFirstLayout(note)
        row.setContentsMargins(16, 10, 14, 10)
        group = next(group for group in TOOL_GROUPS if group.key == "plex")
        names = [tool_name(tool.key, tool.name) for tool in group.tools if tool.requires_plex]
        words = QLabel(f"{m.TOOLS_LIST_CONNECT(tools=list_words(names))} {m.TOOLS_LIST_WITHOUT()}")
        words.setObjectName("toolsPlexSetupText")
        words.setWordWrap(True)
        row.addWidget(words)
        setup = action_button("toolsPlexSetupButton", m.TOOLS_HUB_SET_UP(), "primary")
        setup.clicked.connect(lambda: self._actions.open_plex_setup())
        row.addWidget(setup)
        return note

    @property
    def rows(self) -> dict[str, ToolListRow]:
        """The listed catalog rows. The Duplicates workspace has its own accessor."""

        self.finish()
        for group in TOOL_GROUPS:
            self._build_rows(group)
        return {
            key: row
            for key, row in self._rows.items()
            if key != DUPLICATES and TOOL_PLACES[key].page == "tools"
        }

    @property
    def groups(self) -> dict[str, ToolGroupPanel]:
        self.finish()
        return {group.key: self._groups[group.key] for group in TOOL_GROUPS}

    @property
    def waiting_groups(self) -> int:
        """How many groups are still to be built, or wait for some of their rows."""

        return len(self._to_build)

    @property
    def duplicates_row(self) -> ToolListRow | None:
        self.finish()
        self._build_rows(
            next(group for group in TOOL_GROUPS if group.key == TOOL_PLACES[DUPLICATES].group)
        )
        return self._rows.get(DUPLICATES)

    def finish(self) -> None:
        """Build every group now (their rows when they unfold)."""

        if not self.waiting_groups:
            return
        while self._to_build:
            self._build_group()
        self._refresh()
        self._fill()

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        # Reserve the first frame for the title and check-up.
        if self.waiting_groups and not self._closed and not self._timer.isActive():
            self._timer.start()

    def _build_next(self) -> None:
        """One turn: some of the rows that wait, else the next group and its first rows."""

        if self._closed or not self.waiting_groups or not self.isVisible():
            return
        if not self._fill(perf_counter() + BUILD_SECONDS):
            self._build_group()
            self._show_new_group()
        if self.waiting_groups:
            self._timer.start()

    def _show_new_group(self) -> None:
        self._refresh()

    def _fill(self, until: float | None = None) -> bool:
        """Finish the rows that wait, up to the one during which ``until`` passes. Whether there
        was any."""

        return False

    def _build_group(self) -> None:
        # In a wide window paint the top panel of both columns first.
        next_group = TOOL_GROUPS[2]
        if (
            len(self._groups) == 1
            and self._columns.direction() == QBoxLayout.Direction.LeftToRight
            and next_group in self._to_build
        ):
            self._to_build.remove(next_group)
            group = next_group
        else:
            group = self._to_build.pop(0)
        panel = ToolGroupPanel(group.key, tool_name(group.key, group.name), self.everything)
        panel.fold_asked.connect(self._fold_asked)
        panel.header.stepped.connect(self._step)
        self._groups[group.key] = panel
        index = TOOL_GROUPS.index(group)
        self._sides[index // 2].insertWidget(index % 2, panel)
        self.built.emit(panel)

    def _entries(self, group: ToolGroup) -> tuple[ToolEntry, ...]:
        """Include the separate Duplicates workspace only when it can be opened."""

        if group.key == TOOL_PLACES[DUPLICATES].group and self._actions.open_duplicates is not None:
            return (*group.tools, DUPLICATES_ENTRY)
        return group.tools

    def _all_entries(self) -> tuple[ToolEntry, ...]:
        return tuple(entry for group in TOOL_GROUPS for entry in self._entries(group))

    def _panel_entries(self, group: ToolGroup) -> tuple[ToolEntry, ...]:
        return self._entries(group)

    def _build_rows(self, group: ToolGroup) -> None:
        entries = self._entries(group)
        if entries[0].key in self._rows:
            return
        panel = self._groups[group.key]
        plex = bool(self._plex_enabled())
        for entry in entries:
            row = ToolListRow(entry, self._open_row, plex=plex)
            row.stepped.connect(self._step)
            self._rows[entry.key] = row
            row.set_facts(self._row_facts(entry.key))
            panel.add(row)
        # Lazy rows belong immediately after their group heading in the Tab order.
        previous: QWidget = panel.header
        if group.key == "plex" and self._plex_note is not None:
            previous = self._plex_note.findChild(QPushButton) or previous
        for entry in entries:
            current = self._rows[entry.key]
            QWidget.setTabOrder(previous, current)
            previous = current
        self.built.emit(panel.body)

    # What is known ---------------------------------------------------------------------------

    def _row_facts(self, key: str) -> RowFacts:
        if key == DUPLICATES:
            badge = self._duplicate_badge
            return RowFacts(badge, checked=badge is not None)
        if key == APPROVALS and self._approvals:
            badge = RowBadge("ready", m.TOOLS_BADGE_TO_FIX(count=self._approvals))
            return RowFacts(badge, attention=True, checked=True)
        if self._reading:
            return RowFacts(RowBadge("hint", m.TOOLS_HUB_READING(), m.TOOLS_HUB_READING_TIP()))
        if key == "plex_sidecars" and self.selection_count() == 1:
            return row_facts(key, self._states.get(key), selected=1)
        return self._facts.get(key, RowFacts())

    def show_states(
        self, states: Mapping[str, ToolState], recent: tuple[str, ...], now: datetime | None = None
    ) -> None:
        """The tools' saved states and the tools opened last, read together."""

        self._states = states
        facts = {key: row_facts(key, states.get(key), now) for key in TOOLS_BY_KEY}
        if not self._reading and (facts, recent) == (self._facts, self._recent):
            return
        self._reading = False
        self._recent = recent
        self._facts = facts
        for key, row in self._rows.items():
            row.set_facts(self._row_facts(key))
        self._refresh()

    def show_approvals(self, waiting: int | None) -> None:
        """How many approvals wait to be given back (None: they could not be counted)."""

        if waiting == self._approvals:
            return
        self._approvals = waiting
        self._checkup.set_approvals(waiting)
        if (row := self._rows.get(APPROVALS)) is not None:
            row.set_facts(self._row_facts(APPROVALS))
        self._refresh()

    def states_failed(self) -> None:
        """The states could not be read: the list opens without them."""

        if self._reading:
            self.show_states({}, self._recent)

    def show_duplicates(self, groups: int, past_removals: int) -> None:
        if groups:
            words = m.TOOLS_LIST_GROUPS(n=groups)
        elif past_removals:
            words = m.TOOLS_LIST_REMOVALS(n=past_removals)
        else:
            words = ""
        self._duplicate_badge = RowBadge("fact", words) if words else None
        self._checkup.set_duplicates(groups)
        row = self._rows.get(DUPLICATES)
        if row is not None:
            row.set_facts(self._row_facts(DUPLICATES))
        self._refresh()

    def set_recent(self, recent: tuple[str, ...]) -> None:
        if recent != self._recent:
            self._recent = recent
            self._refresh()

    # Which rows show -------------------------------------------------------------------------

    def _matches(self, chip: str, entry: ToolEntry) -> bool:
        if entry.requires_plex and not self._plex_enabled():
            return False
        if chip == ATTENTION:
            return self._row_facts(entry.key).attention
        if chip == NEVER:
            return self._row_facts(entry.key).never
        if chip == READS:
            return row_touches(entry) == ("reads",)
        if chip == RECENT:
            return any(row_key(key) == entry.key for key in self._recent)
        return True

    def refresh(self) -> None:
        """Plex was set up or turned off, or a filter's tools changed."""

        plex = bool(self._plex_enabled())
        for row in self._rows.values():
            row.set_plex(plex)
        self._refresh()
        if self._query:
            self._search(self._query)

    def _refresh(self) -> None:
        """Show the rows of the chosen filter."""

        with self._one_layout():
            self._show_rows()

    @contextmanager
    def _one_layout(self) -> Iterator[None]:
        """One layout pass at the end answers for all that changes meanwhile; without this every
        group and row that shows would ask for its own."""

        layouts = [
            layout
            for layout in (self._column, self.everything.layout())
            if layout and layout.isEnabled()
        ]
        for layout in layouts:
            layout.setEnabled(False)
        try:
            yield
        finally:
            for layout in reversed(layouts):
                layout.setEnabled(True)
                layout.invalidate()

    def _show_rows(self) -> None:
        chip = self.chips.value()
        plex = bool(self._plex_enabled())
        entries = self._all_entries()
        counts = {ALL: sum(self._matches(ALL, entry) for entry in entries)}
        if not self._reading:
            for value in (ATTENTION, NEVER, READS, RECENT):
                counts[value] = sum(self._matches(value, entry) for entry in entries)
        self.chips.set_counts(counts)
        shown_any = False
        for group in TOOL_GROUPS:
            panel = self._groups.get(group.key)
            if panel is None:
                continue
            tools = self._entries(group)
            shown = {entry.key for entry in tools if self._matches(chip, entry)}
            setup = group.key == "plex" and not plex and chip == ALL
            panel.setVisible(bool(shown) or setup)
            shown_any = shown_any or bool(shown) or setup
            opened = group.key in self._open if chip == ALL else group.key not in self._folded_here
            if opened and (shown or setup):
                self._build_rows(group)
            for entry in tools:
                row = self._rows.get(entry.key)
                if row is not None and row.isHidden() is (entry.key in shown):
                    row.setVisible(entry.key in shown)
            panel.set_open(opened)
            self._head_group(group, panel, tools, plex)
        if "plex" in self._groups and (self._plex_note is not None or not plex):
            self.plex_note.setVisible(not plex and chip == ALL)
        self.none_here.setVisible(not shown_any and not self._to_build)
        self._show_fold_button()

    def _head_group(
        self, group: ToolGroup, panel: ToolGroupPanel, tools: tuple[ToolEntry, ...], plex: bool
    ) -> None:
        listed = len(tools)
        note = f"{tool_text(group.note)} · {m.TOOLS_LIST_COUNT(n=listed)}"
        missing = 0 if plex else sum(entry.requires_plex for entry in tools)
        if missing:
            note += f" · {m.TOOLS_LIST_NEED_PLEX(n=missing)}"
        panel.set_note(note)
        if self._reading:
            panel.set_badge(None)
            return
        facts = {
            entry.key: self._row_facts(entry.key)
            for entry in tools
            if plex or not entry.requires_plex
        }
        panel.set_badge(group_badge(facts, sync=facts.get("plex_sync")))

    def _filter_chosen(self, _value: str) -> None:
        self._folded_here.clear()
        self._refresh()

    def _fold_asked(self, key: str) -> None:
        chosen = self._open if self.chips.value() == ALL else self._folded_here
        chosen.symmetric_difference_update({key})
        self._refresh()

    def _any_open(self) -> bool:
        return any(panel.open for panel in self._groups.values() if not panel.isHidden())

    def _show_fold_button(self) -> None:
        self.fold_button.setText(
            m.TOOLS_LIST_COLLAPSE() if self._any_open() else m.TOOLS_LIST_EXPAND()
        )

    def _fold_or_unfold_all(self) -> None:
        keys = {group.key for group in TOOL_GROUPS}
        fold = self._any_open()
        if self.chips.value() == ALL:
            self._open = set() if fold else keys
        else:
            self._folded_here = keys if fold else set()
        self._refresh()

    # The search ------------------------------------------------------------------------------

    def _search(self, text: str) -> None:
        self._query = text.strip()
        asked = bool(self._query)
        self.scroll_area.verticalScrollBar().setValue(0)
        self.everything.setVisible(not asked)
        if not asked:
            if self._results is not None:
                self._results.hide()
                self._results.show_matches("", ())
            return
        self.results.show()
        plex = bool(self._plex_enabled())
        entries = [entry for entry in TOOLS_BY_KEY.values() if plex or not entry.requires_plex]
        if self._actions.open_duplicates is not None:
            entries.append(DUPLICATES_ENTRY)
        matches = find_tools(text, entries)
        self.results.show_matches(text, matches, () if matches else closest_tools(text, entries))

    def _move_result(self, step: int) -> None:
        self.results.move_by(step)
        if (row := self.results.current_row) is not None:
            self.scroll_area.ensureWidgetVisible(row, 0, 12)

    def _open_match(self, match: ToolMatch) -> None:
        # The list is back, whole, when the person returns from the tool.
        self.finder.clear()
        if match.action:
            self._actions.open_action(match.action)
        else:
            self._open_row(match.opens or match.key)

    def _search_help(self, query: str) -> None:
        if self._actions.search_help is not None:
            self._actions.search_help(query)

    def focus_finder(self) -> None:
        self.finder.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self.finder.selectAll()

    # Opening and moving ----------------------------------------------------------------------

    def _open_row(self, key: str) -> None:
        if key == DUPLICATES:
            if self._actions.open_duplicates is not None:
                self._actions.open_duplicates()
            return
        self._actions.open_tool(key)

    def _step(self, step: int) -> None:
        """Up and Down in the list: to the next row or group heading that shows."""

        stops: list[QPushButton] = []
        for group in TOOL_GROUPS:
            panel = self._groups.get(group.key)
            if panel is None or panel.isHidden():
                continue
            stops.append(panel.header)
            if panel.open:
                rows = (self._rows.get(entry.key) for entry in self._panel_entries(group))
                stops.extend(row for row in rows if row is not None and not row.isHidden())
        current = self.focusWidget()
        position = next((index for index, stop in enumerate(stops) if stop is current), None)
        if position is None or not 0 <= position + step < len(stops):
            return
        target = stops[position + step]
        target.setFocus(Qt.FocusReason.TabFocusReason)
        self.scroll_area.ensureWidgetVisible(target, 0, 12)

    # What runs, and who writes ---------------------------------------------------------------

    def refresh_running(self) -> None:
        """The line about the tool that runs, and the one that waits for it."""

        running = None if self._closed else self._running()
        if running is None:
            if self._banner is not None:
                self._banner.hide()
            self._running_timer.stop()
            return
        if running.next_name:
            title = m.TOOLS_LIST_WAITS(next=running.next_name, name=running.name)
            note = " · ".join(
                part for part in (running.progress, m.TOOLS_LIST_WAITS_NOTE()) if part
            )
        else:
            said = {
                "check": m.TOOLS_LIST_CHECKING,
                "write": m.TOOLS_LIST_WRITING,
                "other": m.TOOLS_LIST_RUNNING,
            }[running.kind]
            title = said(name=running.name)
            note = " · ".join(part for part in (running.progress, m.TOOLS_LIST_ONE()) if part)
        self.running_banner.set_words(title, f"· {note}")
        self.running_banner.show()
        self.show_button.setText(m.TOOLS_LIST_SHOW(name=running.name))
        self.dont_wait_button.setVisible(bool(running.next_name))
        if self.isVisible() and not self._running_timer.isActive():
            self._running_timer.start()

    def _stop_waiting(self) -> None:
        self._actions.dont_wait()
        self.refresh_running()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if row := self._rows.get("plex_sidecars"):
            row.set_facts(self._row_facts("plex_sidecars"))
        self.refresh_running()

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)
        self._running_timer.stop()

    def refresh_write_access(self) -> None:
        """Say above the list that this window only reads. It asks nothing."""

        reason = self._read_only_reason()
        if reason is None and self._notice is None:
            return
        can_switch = getattr(reason, "ask", None) is not None
        self.notice.set_reason(reason, can_switch=can_switch)

    def _read_only_reason(self) -> str | None:
        blocker = self._actions.write_blocker
        if blocker is None:
            return None
        return blocker(m.TOOLS_LIST_WRITE_ACTION(), self.refresh_write_access)

    def _ask_for_writing(self) -> None:
        ask_at_click(self._read_only_reason())
        self.refresh_write_access()

    def close_page(self) -> None:
        """The window closes: nothing more is built or refreshed."""

        self._closed = True
        self.checkup_panel.shutdown()
        self._timer.stop()
        self._running_timer.stop()


__all__ = ["ListActions", "RunningTool", "ToolsListPage"]
