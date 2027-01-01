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
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from enum import IntEnum
from typing import Final

from PySide6.QtCore import QEvent, QObject, QRect, Qt, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QWidget,
)

from beatneat.messages import Message, viewing_draft
from beatneat.ui import review_messages as words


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
        "See where your library stands, the next step and recent changes.",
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
# The expanded rail is never narrower than this; it widens so every label and its count chip
# show whole at the Text size in use (0.8.10: "Duplicates" and its count at Large text).
RAIL_MIN_WIDTH: Final = 184
# The room between a label's end and its count chip, and the count every chip has room for.
CHIP_GAP: Final = 8
CHIP_RESERVE_TEXT: Final = "999"


class NavItemOverlay(QWidget):
    """The widget over one rail row: its object name for tours, and its count chip.

    It never takes the mouse (the row below is clicked) and paints nothing but the chip.
    """

    def __init__(self, entry: NavEntry, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName(entry.object_name)
        self.setProperty("navItemOverlay", True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAccessibleName(entry.label)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 16, 0)
        layout.addStretch(1)
        self.chip = QLabel()
        self.chip.setObjectName("navCountChip")
        self.chip.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.chip.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.chip.hide()
        layout.addWidget(self.chip, 0, Qt.AlignmentFlag.AlignVCenter)
        self._count = 0
        self._collapsed = False

    @property
    def count(self) -> int:
        return self._count

    def set_count(self, count: int) -> None:
        self._count = max(0, count)
        self._render()

    def set_collapsed(self, collapsed: bool) -> None:
        self._collapsed = collapsed
        self._render()

    def chip_room(self) -> int:
        """The width the count chip takes at the row's right end, with its margin: room for the
        current count and never less than for ``CHIP_RESERVE_TEXT``."""

        chip = self.chip
        chip.ensurePolished()
        metrics = chip.fontMetrics()
        shown = chip.text()
        frame = chip.sizeHint().width() - metrics.horizontalAdvance(shown) if shown else 16
        text = max(
            metrics.horizontalAdvance(shown),
            metrics.horizontalAdvance(CHIP_RESERVE_TEXT),
        )
        layout = self.layout()
        margin = 0 if layout is None else layout.contentsMargins().right()
        return max(16, frame) + text + margin

    def _render(self) -> None:
        # Never "0": a chip says there is something to do. The collapsed rail has no room.
        self.chip.setText(words.NAV_COUNT(count=self._count))
        self.chip.setVisible(self._count > 0 and not self._collapsed)


class NavigationRail:
    """Builds the rail's rows from ``NAV_ENTRIES`` and keeps their chips and names."""

    def __init__(self, navigation: QListWidget, icon_loader: Callable[[str], QIcon]) -> None:
        self._navigation = navigation
        self._collapsed = False
        self._fitter: _RailFitter | None = None
        self.overlays: dict[Workspace, NavItemOverlay] = {}
        # Duplicates' chip adds the past removals to these; Home has a row for each.
        self.duplicate_groups = 0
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

    def set_count(self, workspace: Workspace, count: int) -> None:
        """Show ``count`` beside a row (none for 0) and name it to assistive technology."""

        overlay = self.overlays.get(workspace)
        item = self._navigation.item(int(workspace))
        if overlay is None or item is None:
            return
        count = max(0, int(count))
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
            spoken = f"{entry.label}, {detail}"
            item.setData(Qt.ItemDataRole.AccessibleTextRole, spoken)
            self._set_tooltip(entry, f"{entry.tooltip}\n{detail}.")
            overlay.setAccessibleName(spoken)
        else:
            item.setData(Qt.ItemDataRole.AccessibleTextRole, entry.label)
            self._set_tooltip(entry, entry.tooltip)
            overlay.setAccessibleName(entry.label)

    def count(self, workspace: Workspace) -> int:
        overlay = self.overlays.get(workspace)
        return 0 if overlay is None else overlay.count

    def set_collapsed(self, collapsed: bool) -> None:
        # The view keeps each overlay over its row (an item widget follows its row's rectangle;
        # a hidden row hides it).
        self._collapsed = collapsed
        for entry in self._entries:
            item = self._navigation.item(entry.workspace)
            item.setText("" if collapsed else entry.label)
            self._set_tooltip(entry, self._tooltips[entry.workspace])
            self.overlays[entry.workspace].set_collapsed(collapsed)
        if self._fitter is not None and not collapsed:
            self._fitter.request()

    @property
    def collapsed(self) -> bool:
        return self._collapsed

    def needed_width(self) -> int:
        """The expanded rail's width that shows every visible row's label whole, and beside the
        rows that can count, the count chip after a ``CHIP_GAP``: measured with the rail's own
        font, item padding and icon (so it follows the Text size), at least ``RAIL_MIN_WIDTH``."""

        navigation = self._navigation
        navigation.ensurePolished()
        style = navigation.style()
        delegate = navigation.itemDelegate()
        widest = 0
        for entry in self._entries:
            if entry.hidden:
                continue
            option = QStyleOptionViewItem()
            navigation.initViewItemOption(option)
            index = navigation.model().index(int(entry.workspace), 0)
            if isinstance(delegate, QStyledItemDelegate):
                delegate.initStyleOption(option, index)
            option.rect = QRect(0, 0, 1_000, max(32, option.fontMetrics.height() * 3))
            text = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, option, navigation)
            label = option.fontMetrics.horizontalAdvance(entry.label)
            # The label starts where the text rectangle starts; the chip sits inside its right
            # end (the overlay covers the text rectangle).
            width = text.left() + label + (option.rect.right() - text.right())
            if entry.workspace in COUNT_NOUNS:
                width += CHIP_GAP + self.overlays[entry.workspace].chip_room()
            widest = max(widest, width)
        margins = navigation.contentsMargins()
        chrome = margins.left() + margins.right()
        scroll_bar = navigation.verticalScrollBar()
        if scroll_bar.isVisible():
            chrome += scroll_bar.sizeHint().width()
        return max(RAIL_MIN_WIDTH, widest + chrome + 2)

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
        # The collapsed rail is icons only at its own width; it is measured when expanded.
        if not self._rail.collapsed:
            self._apply(self._rail.needed_width())


__all__ = [
    "CHIP_GAP",
    "COUNT_NOUNS",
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
