"""The workspace map of the navigation rail (0.8.4 part B).

The rail lists the workspaces in a fixed order and ``Ctrl+1`` onwards open the visible ones in
that order. A rail row and its workspace page share one index (``Workspace``), so code names a
workspace instead of a row number. The hidden Research index forwards to its tool page. Analytics
(0.8.6) has its row before Settings, as the workspace map places it.
0.8.9 (Activity and Tools): Tools and Activity take History's place, Tools first, as the
workspace map places them; ``Workspace.HISTORY`` stays an alias of Activity, which replaced it.
0.8.61: Documentation (the full guide) has its row again, last, directly below Settings (0.8.4
had taken it out of the rail); Help's "Open the full guide", the book icons and the documentation
links still open it on a section (``MainWindow.show_documentation``), and the row opens it where
it was left (on its overview the first time).

Each row carries an overlay widget named after its workspace (``homeNavItem``,
``reviewNavItem``...), so a tour step or Help topic can point at the row, and a count chip that
shows only while there is something to do (Review's queue, Duplicates' groups).
0.9.13: the rows stand in one box for each group (``NAV_BOXES``); ``ui/menu_list.py`` paints
them and ``ui/main_menu.py`` holds the menu's two forms.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from enum import IntEnum
from typing import Final

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtGui import QFontMetrics, QIcon, QResizeEvent
from PySide6.QtWidgets import QListWidget, QListWidgetItem, QWidget

from beatneat.messages import Message, viewing_draft
from beatneat.ui import review_messages as words
from beatneat.ui.menu_layout import MenuSizes
from beatneat.ui.menu_list import (
    MENU_ICON_ROLE,
    MENU_NAME_ROLE,
    NARROW_NAME,
    MenuList,
    font_points,
    menu_font,
)
from beatneat.ui.menu_marks import BADGE_LIMIT, CountMark, MenuState, StateMark, number_font


class Workspace(IntEnum):
    """A workspace page: its row in the navigation rail and its page in the workspace stack."""

    HOME = 0
    LIBRARY = 1
    REVIEW = 2
    DUPLICATES = 3
    # 0.8.9: the maintenance tools, and Activity, which replaced History and the drawer.
    TOOLS = 4
    ACTIVITY = 5
    # Activity replaced the History workspace (0.8.9); older code naming History opens it.
    HISTORY = 5
    RESEARCH = 6
    # 0.8.6: before Settings, as the workspace map places it.
    ANALYTICS = 7
    SETTINGS = 8
    # 0.8.61: the last row, directly below Settings (also opened by Help and documentation links).
    DOCUMENTATION = 9


@dataclass(frozen=True, slots=True)
class NavEntry:
    """One rail row."""

    workspace: Workspace
    label: str
    # The label of the collapsed (icons only) rail.
    compact_label: str
    # The packaged icon under assets/icons (documentation_rendering.navigation_icon).
    icon: str
    tooltip: str
    # The object name of the row's overlay widget (tours and Help point at it).
    object_name: str
    hidden: bool = False


NAV_ENTRIES: Final[tuple[NavEntry, ...]] = (
    NavEntry(
        Workspace.HOME,
        "Home",
        "Home",
        "home",
        "See how your library is doing and what changed recently.",
        "homeNavItem",
    ),
    NavEntry(
        Workspace.LIBRARY,
        "Library",
        "Library",
        "library",
        ("Open Library: your folders, your tracks and what BeatNeat can do with them."),
        "libraryNavItem",
    ),
    NavEntry(
        Workspace.REVIEW,
        "Review",
        "Review",
        "review",
        "Compare proposals, evidence, artwork, and decisions.",
        "reviewNavItem",
    ),
    NavEntry(
        Workspace.DUPLICATES,
        "Duplicates",
        "Dupes",
        "duplicates",
        "Inspect acoustic and exact-byte duplicate evidence.",
        "duplicatesNavItem",
    ),
    NavEntry(
        Workspace.TOOLS,
        "Tools",
        "Tools",
        "tools",
        ("Maintenance tools for your files and Plex: check, review, apply, undo."),
        "toolsNavItem",
    ),
    NavEntry(
        Workspace.ACTIVITY,
        "Activity",
        "Activity",
        "history",
        "See and undo what happened: one row per thing you did, newest first.",
        "activityNavItem",
    ),
    # The historical Research route opens the tool without adding a rail item.
    NavEntry(
        Workspace.RESEARCH,
        "Research",
        "Research",
        "research",
        "Research original artist albums from fingerprint and release chronology evidence.",
        "researchNavItem",
        hidden=True,
    ),
    NavEntry(
        Workspace.ANALYTICS,
        "Analytics",
        "Analytics",
        "analytics",
        "See your library in charts: formats, lengths, years, genres, health and changes.",
        "analyticsNavItem",
    ),
    NavEntry(
        Workspace.SETTINGS,
        "Settings",
        "Settings",
        "settings",
        "Configure library, providers, naming, artwork, and safety.",
        "settingsNavItem",
    ),
    # 0.8.61: directly below Settings.
    NavEntry(
        Workspace.DOCUMENTATION,
        "Documentation",
        "Docs",
        "documentation",
        "Open the full guide: how BeatNeat works, every setting, and what to do next.",
        "documentationNavItem",
    ),
)

# 0.9.13: the groups of the menu, each in its own box; the last one stands at the bottom.
NAV_BOXES: Final[tuple[tuple[Workspace, ...], ...]] = (
    (Workspace.HOME,),
    (Workspace.LIBRARY, Workspace.REVIEW, Workspace.DUPLICATES, Workspace.TOOLS),
    (Workspace.ACTIVITY, Workspace.RESEARCH, Workspace.ANALYTICS),
    (Workspace.SETTINGS, Workspace.DOCUMENTATION),
)

# Leave NAV_ENTRIES in English for non-visual callers. A trial rail owns its display entries.
_WORKSPACE_TEXT: Final[dict[Workspace, tuple[Message, Message]]] = {
    Workspace.HOME: (words.NAV_HOME, words.NAV_HOME_TIP),
    Workspace.LIBRARY: (words.NAV_LIBRARY, words.NAV_LIBRARY_TIP),
    Workspace.REVIEW: (words.REVIEW_NAME, words.NAV_REVIEW_TIP),
    Workspace.DUPLICATES: (words.NAV_DUPLICATES, words.NAV_DUPLICATES_TIP),
    Workspace.TOOLS: (words.NAV_TOOLS, words.NAV_TOOLS_TIP),
    Workspace.ACTIVITY: (words.NAV_ACTIVITY, words.NAV_ACTIVITY_TIP),
    Workspace.RESEARCH: (words.NAV_RESEARCH, words.NAV_RESEARCH_TIP),
    Workspace.ANALYTICS: (words.NAV_ANALYTICS, words.NAV_ANALYTICS_TIP),
    Workspace.SETTINGS: (words.SETTINGS, words.NAV_SETTINGS_TIP),
    Workspace.DOCUMENTATION: (words.NAV_DOCUMENTATION, words.NAV_DOCUMENTATION_TIP),
}
_COMPACT: Final = {Workspace.DUPLICATES: words.NAV_DUPES, Workspace.DOCUMENTATION: words.NAV_DOCS}


def workspace_label(workspace: Workspace) -> str:
    """Name a workspace in the rail and the navigation history from its ID."""

    return _WORKSPACE_TEXT[workspace][0]()


def _display_entry(entry: NavEntry) -> NavEntry:
    label, tooltip = _WORKSPACE_TEXT[entry.workspace]
    return replace(
        entry,
        label=label(),
        compact_label=_COMPACT.get(entry.workspace, label)(),
        tooltip=tooltip(),
    )


# The workspaces Ctrl+1, Ctrl+2... open: the visible rail rows, in rail order.
SHORTCUT_WORKSPACES: Final[tuple[Workspace, ...]] = tuple(
    entry.workspace for entry in NAV_ENTRIES if not entry.hidden
)


def workspace_shortcuts() -> tuple[tuple[str, Workspace], ...]:
    """``("Ctrl+1", Workspace.HOME)``... for every visible rail row."""

    return tuple(
        (f"Ctrl+{number}", workspace)
        for number, workspace in enumerate(SHORTCUT_WORKSPACES, start=1)
    )


def shortcut_hint() -> str:
    """The rail's tooltip: which keys open the workspaces."""

    return words.NAV_KEYS(last=len(SHORTCUT_WORKSPACES))


# The rail row's role holding its count (an int; 0 shows no chip).
NAV_COUNT_ROLE: Final = int(Qt.ItemDataRole.UserRole) + 2
NAV_WORKSPACE_ROLE: Final = int(Qt.ItemDataRole.UserRole) + 3
# The workspaces whose rows show a count chip, and what the count is.
COUNT_NOUNS: Final[dict[Workspace, tuple[str, str]]] = {
    Workspace.REVIEW: ("proposal waiting", "proposals waiting"),
    Workspace.DUPLICATES: ("duplicate group", "duplicate groups"),
}
_COUNTS: Final = {
    Workspace.REVIEW: words.NAV_WAITING,
    Workspace.DUPLICATES: words.NAV_DUPLICATE_GROUPS,
}
# The expanded rail is never narrower than this; it widens so every name and its number show
# whole at the Text size in use (0.8.10: "Duplicates" and its count at Large text).
RAIL_MIN_WIDTH: Final = 184
# The room between a label's end and its count chip, and the count every chip has room for:
# 0.9.13: a number up to here never makes the menu wider, so the page beside it never moves.
CHIP_GAP: Final = 8
CHIP_RESERVE: Final = 312_480


class NavItemOverlay(QWidget):
    """The widget over one rail row: its object name for tours, its number and its mark.

    It never takes the mouse (the row below is clicked) and paints nothing of its own.
    """

    def __init__(self, entry: NavEntry, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName(entry.object_name)
        self.setProperty("navItemOverlay", True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAccessibleName(entry.label)
        self._sizes = MenuSizes.of(font_points(self.font()), narrow=False)
        self.chip = CountMark(self.font(), self._sizes, self)
        self.chip.setObjectName("navCountChip")
        self.chip.hide()
        self.mark = StateMark(self.font(), self._sizes, self)
        self.mark.hide()
        self._count = 0

    @property
    def count(self) -> int:
        return self._count

    def set_count(self, count: int) -> None:
        self._count = max(0, count)
        self._render()

    def set_state(self, state: MenuState, count: int, share: float | None) -> bool:
        """The row's ring or sign; whether it changed."""

        changed = self.mark.show_state(state, count, share)
        if changed:
            self._render()
        return changed

    def set_chosen(self, chosen: bool) -> None:
        self.chip.set_chosen(chosen)
        self.mark.set_chosen(chosen)

    def fit(self, navigation: QListWidget, sizes: MenuSizes) -> None:
        """Follow the list's font and the menu's form."""

        self._sizes = sizes
        self.chip.fit(navigation.font(), sizes)
        self.mark.fit(navigation.font(), sizes)
        self._render()

    def _render(self) -> None:
        # Never "0": a chip says there is something to do. A badge has room for three digits;
        # the tooltip and the spoken name keep the exact number.
        many = self._sizes.narrow and self._count > BADGE_LIMIT
        self.chip.setText(words.NAV_COUNT(count=BADGE_LIMIT if many else self._count) + "+" * many)
        self.chip.setVisible(self._count > 0)
        self.mark.setVisible(self.mark.wanted)
        self._place()

    def _place(self) -> None:
        for widget in (self.chip, self.mark):
            size = widget.sizeHint()
            if self._sizes.narrow:
                # Over the picture's corner, and never past the row's end.
                left = min(self._sizes.mark_left, self.width() - size.width())
                top = max(1, round(self._sizes.scale))
            else:
                left = self.width() - size.width()
                top = (self.height() - size.height()) // 2
            widget.setGeometry(left, top, size.width(), size.height())

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._place()


class NavigationRail:
    """Builds the rail's rows from ``NAV_ENTRIES`` and keeps their chips and names."""

    def __init__(self, navigation: QListWidget, icon_loader: Callable[[str], QIcon]) -> None:
        self._navigation = navigation
        self._collapsed = False
        self._fitter: _RailFitter | None = None
        self.overlays: dict[Workspace, NavItemOverlay] = {}
        # Duplicates' chip adds the past removals to these; Home has a row for each.
        self.duplicate_groups = 0
        self.inbox_waits = 0
        self._proposal_count = 0
        self._entries = (
            tuple(_display_entry(entry) for entry in NAV_ENTRIES)
            if viewing_draft()
            else NAV_ENTRIES
        )
        self._tooltips = {entry.workspace: entry.tooltip for entry in self._entries}
        for entry in self._entries:
            item = QListWidgetItem(icon_loader(entry.icon), entry.label)
            item.setData(Qt.ItemDataRole.UserRole, entry.label)
            item.setData(Qt.ItemDataRole.UserRole + 1, entry.compact_label)
            item.setData(NAV_WORKSPACE_ROLE, int(entry.workspace))
            item.setData(NAV_COUNT_ROLE, 0)
            item.setData(MENU_NAME_ROLE, entry.label)
            item.setData(MENU_ICON_ROLE, entry.icon)
            item.setData(Qt.ItemDataRole.AccessibleTextRole, entry.label)
            # 0.8.61: a screen reader also says what the row opens (its tooltip).
            item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, entry.tooltip)
            item.setToolTip(entry.tooltip)
            navigation.addItem(item)
            overlay = NavItemOverlay(entry)
            navigation.setItemWidget(item, overlay)
            self.overlays[entry.workspace] = overlay
            if entry.hidden:
                item.setHidden(True)
        self._states: dict[Workspace, str] = {}
        navigation.itemSelectionChanged.connect(self._mark_chosen)
        if isinstance(navigation, MenuList):
            navigation.set_icons(icon_loader)
            navigation.sizes_changed.connect(self._fit_rows)
        self._fit_rows()

    def _sizes(self, *, narrow: bool) -> MenuSizes:
        return MenuSizes.of(font_points(self._navigation.font()), narrow=narrow)

    def _fit_rows(self) -> None:
        """Give every row its name, number and mark at the form and Text size in use."""

        sizes = self._sizes(narrow=self._collapsed)
        short = self._short_names(sizes) if self._collapsed else {}
        for entry in self._entries:
            item = self._navigation.item(entry.workspace)
            shown = short.get(entry.workspace, entry.label)
            if item.data(MENU_NAME_ROLE) != shown:
                item.setData(MENU_NAME_ROLE, shown)
            self.overlays[entry.workspace].fit(self._navigation, sizes)

    def _short_names(self, sizes: MenuSizes) -> dict[Workspace, str]:
        """The names below the pictures: whole where the narrow menu has room for them."""

        metrics = QFontMetrics(menu_font(self._navigation.font(), NARROW_NAME, strong=True))
        room = sizes.width - 1 - 2 * (sizes.side + sizes.box)
        return {
            entry.workspace: entry.label
            if metrics.horizontalAdvance(entry.label) <= room
            else entry.compact_label
            for entry in self._entries
        }

    def _mark_chosen(self) -> None:
        chosen = {index.row() for index in self._navigation.selectedIndexes()}
        for workspace, overlay in self.overlays.items():
            overlay.set_chosen(workspace in chosen)

    def set_state(
        self,
        workspace: Workspace,
        state: MenuState,
        count: int,
        spoken: str,
        *,
        share: float | None = None,
        tip: str = "",
    ) -> None:
        """0.9.13: a row's state beside its name, spoken after it ("Activity, 1 job running").

        Only the rows without a number have one (Home and Activity)."""

        self.overlays[workspace].set_state(state, count, share)
        if self._states.get(workspace, "") == spoken:
            return
        self._states[workspace] = spoken
        entry = self.entry(workspace)
        name = f"{entry.label}, {spoken}" if spoken else entry.label
        self._navigation.item(workspace).setData(Qt.ItemDataRole.AccessibleTextRole, name)
        self.overlays[workspace].setAccessibleName(name)
        self._set_tooltip(entry, f"{entry.tooltip}\n{tip}" if tip else entry.tooltip)

    def entry(self, workspace: Workspace) -> NavEntry:
        return self._entries[workspace]

    def _set_tooltip(self, entry: NavEntry, tooltip: str) -> None:
        # Keep the full tip outside the Qt roles. UserRole + 2 holds the numeric count.
        self._tooltips[entry.workspace] = tooltip
        item = self._navigation.item(entry.workspace)
        item.setToolTip(f"{entry.label}\n{tooltip}" if self._collapsed else tooltip)

    def set_duplicate_counts(self, groups: int, past: int) -> None:
        """A change to either group can leave the chip total unchanged."""

        self.duplicate_groups = groups
        self.set_count(Workspace.DUPLICATES, groups + past)
        entry = self.entry(Workspace.DUPLICATES)
        detail = words.NAV_PENDING(groups=words.NAV_COPIES(n=groups), past=words.NAV_PAST(n=past))
        self._set_tooltip(entry, f"{entry.tooltip}\n{detail}")
        if viewing_draft() and groups + past:
            spoken = f"{entry.label}, {detail}"
            item = self._navigation.item(Workspace.DUPLICATES)
            item.setData(Qt.ItemDataRole.AccessibleTextRole, spoken)
            self.overlays[Workspace.DUPLICATES].setAccessibleName(spoken)

    def set_inbox_waits(self, waits: int) -> None:
        if self.inbox_waits != waits:
            self.inbox_waits = waits
            self.set_count(Workspace.REVIEW, self._proposal_count)

    def set_count(self, workspace: Workspace, count: int) -> None:
        """Show ``count`` beside a row (none for 0) and name it to assistive technology."""

        overlay = self.overlays.get(workspace)
        item = self._navigation.item(int(workspace))
        if overlay is None or item is None:
            return
        count = max(0, int(count))
        if workspace == Workspace.REVIEW:
            self._proposal_count = count
            count += self.inbox_waits
        if overlay.count == count and item.data(NAV_COUNT_ROLE) == count:
            return
        overlay.set_count(count)
        item.setData(NAV_COUNT_ROLE, count)
        if self._fitter is not None:
            self._fitter.request()
        entry = self.entry(workspace)
        message = _COUNTS.get(workspace)
        if count and message is not None:
            detail = message(n=count)
            if workspace == Workspace.REVIEW and self.inbox_waits:
                from beatneat.ui.messages_inbox import INBOX_COUNT_WAITS, INBOX_HEADING

                inbox = f"{INBOX_HEADING()} · {INBOX_COUNT_WAITS(n=self.inbox_waits)}"
                detail = (
                    f"{message(n=self._proposal_count)} · {inbox}"
                    if self._proposal_count
                    else inbox
                )
            spoken = f"{entry.label}, {detail}"
            item.setData(Qt.ItemDataRole.AccessibleTextRole, spoken)
            self._set_tooltip(entry, f"{entry.tooltip}\n{detail}.")
            overlay.setAccessibleName(spoken)
        else:
            item.setData(Qt.ItemDataRole.AccessibleTextRole, entry.label)
            self._set_tooltip(entry, entry.tooltip)
            overlay.setAccessibleName(entry.label)

    def fit_now(self) -> None:
        """Measure at once (the menu changed its form)."""

        if self._fitter is not None:
            self._fitter.fit_now()

    def count(self, workspace: Workspace) -> int:
        overlay = self.overlays.get(workspace)
        return 0 if overlay is None else overlay.count

    def set_collapsed(self, collapsed: bool) -> None:
        # The view keeps each overlay over its row (an item widget follows its row's rectangle;
        # a hidden row hides it).
        self._collapsed = collapsed
        for entry in self._entries:
            self._set_tooltip(entry, self._tooltips[entry.workspace])
        if isinstance(self._navigation, MenuList):
            self._navigation.set_narrow(collapsed)
        self._fit_rows()
        if self._fitter is not None:
            self._fitter.request()

    @property
    def collapsed(self) -> bool:
        return self._collapsed

    def needed_width(self, *, narrow: bool | None = None) -> int:
        """The width of the menu in one form (the one shown when ``narrow`` is not given): the
        drawn width at the Text size in use, wider where a name needs it. A row that can count
        keeps room for ``CHIP_RESERVE``, so its number never changes the width."""

        navigation = self._navigation
        navigation.ensurePolished()
        narrow = self._collapsed if narrow is None else narrow
        sizes = self._sizes(narrow=narrow)
        names = self._short_names(sizes) if narrow else {}
        metrics = QFontMetrics(
            menu_font(navigation.font(), NARROW_NAME if narrow else 1, strong=True)
        )
        numbers = QFontMetrics(number_font(navigation.font(), sizes))
        widest = 0
        for entry in self._entries:
            if entry.hidden:
                continue
            width = metrics.horizontalAdvance(names.get(entry.workspace, entry.label))
            if narrow:
                width += 4  # a long name leaves a little of its row at both ends
            else:
                width += 2 * sizes.cell + sizes.icon + sizes.icon_gap
                if entry.workspace in COUNT_NOUNS:
                    count = max(CHIP_RESERVE, self.count(entry.workspace))
                    width += CHIP_GAP + numbers.horizontalAdvance(words.NAV_COUNT(count=count))
            widest = max(widest, width)
        # The boxes' edges, and the line at the menu's right.
        needed = widest + 2 * (sizes.side + sizes.box) + 1
        return max(sizes.width, needed, 0 if narrow else RAIL_MIN_WIDTH)

    def keep_fitted(self, apply: Callable[[int], None]) -> None:
        """Call ``apply`` with ``needed_width()`` whenever it may change: the rail's font or style
        (the Text size), its visible height (a scroll bar), a count, or expanding it again. The
        call is deferred and coalesced, so the geometry it reads is settled."""

        self._fitter = _RailFitter(self, self._navigation, apply)
        # Once now (the style sheet in use already sets the rail's font), so the window opens
        # at its width; then again once the geometry has settled.
        self._fitter.fit_now()
        self._fitter.request()


# The rail's events after which its width is measured again.
_REFIT_EVENTS: Final = frozenset(
    {QEvent.Type.FontChange, QEvent.Type.StyleChange, QEvent.Type.Show, QEvent.Type.Resize}
)


class _RailFitter(QObject):
    """Measures the rail again (deferred, once per burst of events) and applies its width."""

    def __init__(
        self, rail: NavigationRail, navigation: QListWidget, apply: Callable[[int], None]
    ) -> None:
        super().__init__(navigation)
        self._rail = rail
        self._apply = apply
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self._fit)
        navigation.installEventFilter(self)
        navigation.viewport().installEventFilter(self)

    def request(self) -> None:
        self._timer.start()

    def fit_now(self) -> None:
        self._fit()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() in _REFIT_EVENTS:
            self._timer.start()
        return False

    def _fit(self) -> None:
        self._apply(self._rail.needed_width())


__all__ = [
    "CHIP_GAP",
    "COUNT_NOUNS",
    "NAV_BOXES",
    "NAV_COUNT_ROLE",
    "NAV_ENTRIES",
    "NAV_WORKSPACE_ROLE",
    "RAIL_MIN_WIDTH",
    "SHORTCUT_WORKSPACES",
    "NavEntry",
    "NavItemOverlay",
    "NavigationRail",
    "Workspace",
    "shortcut_hint",
    "workspace_label",
    "workspace_shortcuts",
]
