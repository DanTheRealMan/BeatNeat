"""One right-click menu for every list of tracks (0.8.21).

Right-clicking a track (or pressing Shift+F10 or the Menu key) in Library, Review, the Albums
view, Duplicates, a tool's results or Activity opens one menu built here, with every file and
track operation that list offers for the selection, in fixed groups separated by lines:

1. **Play and show:** Play or Stop, Open the containing folder, Show in Library, Review or
   Albums, Copy the path;
2. **Identify and research;**
3. **Review and tags;**
4. **Covers;**
5. **Files:** rename, Move to the Recycle Bin, compare copies, conversions;
6. **Plex;**
7. **Audio checks;**
8. **Undo.**

The menu adds no operation of its own. Each item *mirrors* an existing button or menu action
(``mirror``): its trigger is that control's ``click()`` or ``trigger()`` (the same handler,
confirmation and job), its enabled state and tooltip are the control's own, and a control the
application hides is left out. The few items with no button (Play a row of another list, Open
the containing folder, Copy the path, Show in Library) call the existing handlers by path.

Three rules come on top, so the menu says why an item is off:

* **read-only:** while the window may not change anything (another process holds the database
  writer lease, startup recovery runs or failed) every item that changes records or files is
  disabled, its tooltip saying why ("Read-only: Take over writing…"); Safe Mode disables the
  items that change files;
* **one track:** an item that needs exactly one track is disabled for several;
* **counts:** an item acting on several tracks says how many ("Rename 3 files…"); the lists
  pass the words.

``install_track_menu`` gives a list (any widget; item views get the selection behaviour Qt gives
right-clicks) the menu, from a provider that is asked each time the menu opens. Building never
reads the database or writes; a provider reads only the widgets' state.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import IntEnum
from pathlib import Path
from typing import Final, Literal

import shiboken6
from PySide6.QtCore import QEvent, QItemSelectionModel, QObject, QPoint, Qt
from PySide6.QtGui import QAction, QContextMenuEvent, QIcon, QKeyEvent
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QAbstractScrollArea,
    QMenu,
    QWidget,
)

from beatneat.ui import review_messages as words
from beatneat.ui.action_icons import (
    ICON_KEY_PROPERTY,
    action_icon,
    icon_key,
    install_menu_painting,
    mark_write_action,
)
from beatneat.ui.write_access_question import ReadOnlyReason


class TrackGroup(IntEnum):
    """The menu's groups, in the order they show."""

    PLAY_SHOW = 0
    IDENTIFY = 1
    REVIEW_TAGS = 2
    COVERS = 3
    FILES = 4
    PLEX = 5
    AUDIO = 6
    UNDO = 7


GROUP_TITLES: Final[Mapping[TrackGroup, str]] = {
    TrackGroup.PLAY_SHOW: "Play and show",
    TrackGroup.IDENTIFY: "Identify and research",
    TrackGroup.REVIEW_TAGS: "Review and tags",
    TrackGroup.COVERS: "Covers",
    TrackGroup.FILES: "Files",
    TrackGroup.PLEX: "Plex",
    TrackGroup.AUDIO: "Audio checks",
    TrackGroup.UNDO: words.RECOVERY_UNDO.text,
}

# What an item changes: nothing (play, show, copy, open a tool's window), records (decisions,
# research results, checks, Plex) or files (tags, covers, names, the Recycle Bin, Undo).
Changes = Literal["nothing", "records", "files"]

# The icon of an item that mirrors no button (``ui/action_icons.py``'s drawn keys); a mirror
# shows its control's own icon.
DEFAULT_ICONS: Final[Mapping[str, str]] = {
    "play": "play",
    "stop": "stop",
    "open_folder": "folder",
    "show_in_library": "filter",
    "show_in_review": "approve",
    "show_in_albums": "artwork",
    "copy_path": "export",
    "rename": "rename",
    "sync_plex": "plex",
    "undo_decision": "undo",
    "show_in_activity": "history",
    "record_decision": "keep",
}

MENU_OBJECT_NAME: Final = "trackContextMenu"
ACTION_PREFIX: Final = "trackMenu_"
ONE_TRACK_REASON: Final = words.LIBRARY_MENU_ONE.text
NO_TRACK_REASON: Final = words.LIBRARY_MENU_SOME.text


@dataclass(frozen=True, slots=True)
class TrackMenuItem:
    """One entry of the menu: its words, its group, what it triggers and whether it may run."""

    key: str
    group: TrackGroup
    text: str
    trigger: Callable[[], object]
    enabled: bool = True
    tooltip: str = ""
    changes: Changes = "nothing"
    # Needs exactly one track: disabled while several are selected.
    single: bool = False
    # A key that does the same where the list has one (shown, never bound here).
    shortcut: str = ""
    icon: QIcon | None = field(default=None, compare=False)
    # A submenu of these items instead of a trigger (Review's Record a decision).
    children: tuple[TrackMenuItem, ...] = ()
    # The button or menu action it mirrors (``mirror``; the parity tests compare them).
    source: QObject | None = field(default=None, compare=False)
    writer_blocker: Blocker | None = field(default=None, compare=False)
    # Some tools can use the current list's filter without a selection.
    requires_selection: bool = True
    section: str = ""
    tool_key: str = ""


@dataclass(frozen=True, slots=True)
class TrackMenuSpec:
    """What the menu shows for one selection of one list."""

    list_name: str
    count: int
    items: Sequence[TrackMenuItem | None]

    def shown_items(self) -> list[TrackMenuItem]:
        """The items in group order (a list's own order inside each group)."""

        present = [item for item in self.items if item is not None]
        return sorted(present, key=lambda item: int(item.group))


def plain_text(text: str) -> str:
    """A control's words without its keyboard mnemonic marks ("Approve && Apply")."""

    return text.replace("&&", "\x00").replace("&", "").replace("\x00", "&")


def tracks_word(count: int, singular: str = "track", plural: str | None = None) -> str:
    """'1 track', '3 tracks' (with thousands separators)."""

    word = singular if count == 1 else (plural or f"{singular}s")
    return f"{count:,} {word}"


def counted(count: int, one: str, many: str) -> str:
    """``one`` for a single track, else ``many`` with ``{n}`` replaced by the count words."""

    return one if count == 1 else many.replace("{n}", f"{count:,}")


def mirror(
    source: QAbstractButton | QAction | None,
    *,
    key: str,
    group: TrackGroup,
    text: str | None = None,
    changes: Changes = "nothing",
    single: bool = False,
    shortcut: str = "",
    include_hidden: bool = False,
    requires_selection: bool = True,
) -> TrackMenuItem | None:
    """An item that does exactly what ``source`` does, with its enabled state and tooltip.

    ``None`` when there is no such control, or the application hides it (a button shown only
    in some states, such as Plex setup while Plex is not set up, or Stop while nothing plays);
    ``include_hidden`` keeps a control that is always hidden because its face is elsewhere.
    """

    if source is None or not shiboken6.isValid(source):
        return None
    if isinstance(source, QAction):
        if not source.isVisible() and not include_hidden:
            return None
        trigger: Callable[[], object] = source.trigger
        tooltip = source.toolTip() if source.toolTip() != source.text() else ""
    else:
        if source.isHidden() and not include_hidden:
            return None
        trigger = source.click
        tooltip = source.toolTip()
    words = text if text is not None else plain_text(source.text())
    return TrackMenuItem(
        key=key,
        group=group,
        text=words,
        trigger=trigger,
        enabled=source.isEnabled(),
        tooltip=tooltip,
        changes=changes,
        single=single,
        shortcut=shortcut,
        icon=source.icon(),
        source=source,
        requires_selection=requires_selection,
    )


# A provider of the reason changes are refused now (``None``: they may run), per kind.
Blocker = Callable[[Changes], str | None]
# 0.9.7 (owner ruling): asks whether to switch this window to writing for ``action`` (True when
# it asked; False when this window may write by now).
Ask = Callable[[str], bool]


def _no_blocker(_changes: Changes) -> str | None:
    return None


def item_state(
    item: TrackMenuItem, count: int, blocker: Blocker, *, asks: bool = False
) -> tuple[bool, str]:
    """Whether the item may run for ``count`` tracks, and its tooltip (why, when it may not).

    0.9.7 (owner ruling): with ``asks``, an item whose only reason is that this window is
    read-only (a ``ReadOnlyReason``) stays enabled; its click asks to switch to writing."""

    if count == 0 and item.requires_selection:
        return False, words.LIBRARY_MENU_SOME()
    if item.single and count != 1:
        return False, words.LIBRARY_MENU_ONE()
    if item.changes != "nothing":
        refused = (item.writer_blocker or blocker)(item.changes)
        if refused:
            if asks and isinstance(refused, ReadOnlyReason):
                return item.enabled, refused
            return False, refused
    tooltip = item.tooltip
    if not item.enabled and not tooltip:
        tooltip = words.LIBRARY_MENU_UNAVAILABLE()
    return item.enabled, tooltip


def build_track_menu(
    spec: TrackMenuSpec,
    parent: QWidget,
    *,
    blocker: Blocker | None = None,
    status: Callable[[str], None] | None = None,
    ask: Ask | None = None,
) -> QMenu:
    """The menu for one selection: its groups in order, a line between groups (``ask``: an item
    blocked only because this window is read-only asks at its click, 0.9.7)."""

    refuse = blocker or _no_blocker
    menu = QMenu(parent)
    menu.setObjectName(MENU_OBJECT_NAME)
    menu.setProperty("trackList", spec.list_name)
    menu.setToolTipsVisible(True)
    menu.setAccessibleName(words.LIBRARY_MENU_ACTIONS(n=spec.count))
    install_menu_painting(menu)
    previous: TrackGroup | None = None
    for item in spec.shown_items():
        if previous is not None and item.group != previous:
            separator = menu.addSeparator()
            separator.setObjectName(f"{ACTION_PREFIX}separator_{item.group.name.lower()}")
        previous = item.group
        if item.children:
            submenu = menu.addMenu(item_icon(item), item.text.replace("&", "&&"))
            submenu.setObjectName(f"{ACTION_PREFIX}{item.key}Menu")
            submenu.setToolTipsVisible(True)
            install_menu_painting(submenu)
            submenu.menuAction().setObjectName(f"{ACTION_PREFIX}{item.key}")
            submenu.menuAction().setProperty("trackGroup", item.group.name.lower())
            submenu.menuAction().setProperty("changes", item.changes)
            enabled, tooltip = item_state(item, spec.count, refuse, asks=ask is not None)
            submenu.setEnabled(enabled)
            if tooltip:
                submenu.menuAction().setToolTip(tooltip)
                submenu.menuAction().setStatusTip(tooltip)
            submenu.setAccessibleName(item.text)
            for child in item.children:
                if child.section:
                    submenu.addSection(child.section)
                action = _add_action(submenu, child, spec.count, refuse, ask)
                if child.tool_key:
                    action.setData(child.tool_key)
            continue
        _add_action(menu, item, spec.count, refuse, ask)
    if status is not None:

        def hovered(action: QAction) -> None:
            # A disabled item says why in the window's status line too.
            if not action.isEnabled() and action.statusTip():
                status(action.statusTip())

        menu.hovered.connect(hovered)
    return menu


# 0.8.36 (part RD, V-01): the items that move files to the Recycle Bin (drawn in danger);
# every other item that changes files is a write (drawn in write-text).
REMOVE_KEYS: Final = frozenset({"recycle", "remove_copies"})


def _mark(action: QAction, item: TrackMenuItem) -> None:
    """The item's icon key (its colours follow the theme) and, for an item that changes
    files, its write mark."""

    key = item_icon_key(item)
    if key is not None:
        action.setProperty(ICON_KEY_PROPERTY, key)
    if item.changes == "files":
        mark_write_action(action, remove=item.key in REMOVE_KEYS)


def item_icon_key(item: TrackMenuItem) -> str | None:
    """The icon key of an item: the control it mirrors', else its default (or none)."""

    source = item.source
    chosen = source.property(ICON_KEY_PROPERTY) if source is not None else None
    if isinstance(chosen, str) and chosen:
        return chosen
    key = DEFAULT_ICONS.get(item.key)
    return icon_key(key) if key is not None else None


def item_icon(item: TrackMenuItem) -> QIcon:
    """The control's own icon for a mirror, else the item's default icon (or none)."""

    if item.icon is not None and not item.icon.isNull():
        return item.icon
    key = DEFAULT_ICONS.get(item.key)
    return action_icon(key) if key is not None else QIcon()


def _add_action(
    menu: QMenu, item: TrackMenuItem, count: int, refuse: Blocker, ask: Ask | None = None
) -> QAction:
    enabled, tooltip = item_state(item, count, refuse, asks=ask is not None)
    label = item.text
    if (
        not enabled
        and tooltip
        and (item.key == "plex_music_sidecars" or (item.key == "plex_playlists" and item.enabled))
    ):
        label = words.LIBRARY_PLAYLISTS_BLOCKED(action=label, reason=tooltip)
    label = label.replace("&", "&&")
    if item.shortcut:
        # After a tab, Qt shows the words as the item's key; nothing is bound here.
        label = f"{label}\t{item.shortcut}"
    action = menu.addAction(item_icon(item), label)
    action.setObjectName(f"{ACTION_PREFIX}{item.key}")
    action.setProperty("trackGroup", item.group.name.lower())
    action.setProperty("changes", item.changes)
    _mark(action, item)
    action.setEnabled(enabled)
    if tooltip:
        action.setToolTip(tooltip)
        action.setStatusTip(tooltip)
    if ask is not None and isinstance(tooltip, ReadOnlyReason):
        # 0.9.7: the click asks (only); once this window writes, the item is clicked again.
        def asked(_checked: bool = False, run: Callable[[], object] = item.trigger) -> None:
            if not ask(tooltip.action):
                run()

        action.triggered.connect(asked)
        return action
    action.triggered.connect(lambda _checked=False, run=item.trigger: run())
    return action


def menu_action(menu: QMenu, key: str) -> QAction | None:
    """The menu's item for ``key`` (tests, the tour)."""

    for action in menu.actions():
        if action.objectName() == ACTION_PREFIX + key:
            return action
        submenu = action.menu()
        if isinstance(submenu, QMenu) and (child := menu_action(submenu, key)) is not None:
            return child
    return None


def menu_groups(menu: QMenu) -> list[list[str]]:
    """The menu's item keys, group by group as the separators divide them."""

    groups: list[list[str]] = [[]]
    for action in menu.actions():
        if action.isSeparator():
            groups.append([])
        elif action.objectName().startswith(ACTION_PREFIX):
            groups[-1].append(action.objectName()[len(ACTION_PREFIX) :])
    return [group for group in groups if group]


def common_folder(paths: Iterable[Path | str]) -> Path | None:
    """The one folder every path is in, else ``None`` (no paths, or several folders)."""

    folders = {Path(path).parent for path in paths}
    return next(iter(folders)) if len(folders) == 1 else None


def is_context_menu_key(event: QKeyEvent) -> bool:
    """Shift+F10 or the Menu key: open the context menu from the keyboard."""

    modifiers = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
    if event.key() == Qt.Key.Key_Menu and modifiers == Qt.KeyboardModifier.NoModifier:
        return True
    return event.key() == Qt.Key.Key_F10 and modifiers == Qt.KeyboardModifier.ShiftModifier


class TrackMenuInstaller(QObject):
    """Opens one list's track menu on a right-click, Shift+F10 or the Menu key.

    A child of the list widget: it is deleted with it. The last menu stays (hidden) until the
    next one is built, so a test or the tour can look at it; it is the widget's child too.
    """

    def __init__(
        self,
        widget: QWidget,
        provider: Callable[[], TrackMenuSpec | None],
        *,
        blocker: Blocker | None = None,
        status: Callable[[str], None] | None = None,
        ask: Ask | None = None,
    ) -> None:
        super().__init__(widget)
        self.setObjectName(f"{widget.objectName() or 'list'}TrackMenu")
        self._widget = widget
        self._provider = provider
        self._blocker = blocker
        self._status = status
        self._ask = ask
        self.menu: QMenu | None = None
        # What the last menu was built from (tests and the tour read it).
        self.spec: TrackMenuSpec | None = None
        widget.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        widget.customContextMenuRequested.connect(self._requested)
        widget.installEventFilter(self)
        if isinstance(widget, QAbstractItemView):
            widget.viewport().installEventFilter(self)

    @property
    def widget(self) -> QWidget:
        return self._widget

    def _requested(self, position: QPoint) -> None:
        widget = self._widget
        if isinstance(widget, QAbstractItemView):
            # A right-click on a row outside the selection selects that row first, as Qt does,
            # also over a row's own widget (the queue's check box), which takes the press.
            index = widget.indexAt(position)
            selection = widget.selectionModel()
            if index.isValid() and selection is not None and not selection.isSelected(index):
                widget.setCurrentIndex(index)
        # Item views report the position in their viewport's coordinates.
        source = widget.viewport() if isinstance(widget, QAbstractScrollArea) else widget
        self.open_at(source.mapToGlobal(position))

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if (
            # A native keyboard request can land over a different row. Intercept it
            # before customContextMenuRequested drops the reason and only keeps the point.
            event.type() == QEvent.Type.ContextMenu
            and isinstance(event, QContextMenuEvent)
            and event.reason() == QContextMenuEvent.Reason.Keyboard
            and isinstance(self._widget, QAbstractItemView)
        ):
            event.accept()
            # Some platforms also delivered the key press that opened this menu.
            if self.menu is None or not shiboken6.isValid(self.menu) or not self.menu.isVisible():
                self.open_from_keyboard()
            return True
        if (
            watched is self._widget
            and event.type() == QEvent.Type.KeyPress
            and isinstance(event, QKeyEvent)
            and is_context_menu_key(event)
        ):
            self.open_from_keyboard()
            return True
        return False

    def keyboard_position(self) -> QPoint:
        """Below the current row (item views), else near the widget's top left corner."""

        widget = self._widget
        if isinstance(widget, QAbstractItemView):
            index = widget.currentIndex()
            selection = widget.selectionModel()
            if selection is not None and (not index.isValid() or not selection.isSelected(index)):
                selected = selection.selectedIndexes()
                index = selected[0] if selected else index
            if index.isValid():
                rect = widget.visualRect(index)
                if rect.isValid() and widget.viewport().rect().intersects(rect):
                    return widget.viewport().mapToGlobal(rect.bottomLeft() + QPoint(16, 0))
            return widget.viewport().mapToGlobal(QPoint(16, 16))
        return widget.mapToGlobal(QPoint(16, min(24, max(0, widget.height() - 1))))

    def open_from_keyboard(self) -> QMenu | None:
        widget = self._widget
        if isinstance(widget, QAbstractItemView):
            selection = widget.selectionModel()
            current = widget.currentIndex()
            if (
                selection is not None
                and not selection.hasSelection()
                and current.isValid()
                and widget.selectionMode() != QAbstractItemView.SelectionMode.NoSelection
            ):
                flags = QItemSelectionModel.SelectionFlag
                selection.select(current, flags.Select | flags.Rows)
        return self.open_at(self.keyboard_position())

    def build(self) -> QMenu | None:
        """The menu for the selection now (``None``: nothing to act on), not shown."""

        spec = self._provider()
        if spec is None or not spec.shown_items():
            return None
        self.spec = spec
        if self.menu is not None and shiboken6.isValid(self.menu):
            self.menu.deleteLater()
        self.menu = build_track_menu(
            spec, self._widget, blocker=self._blocker, status=self._status, ask=self._ask
        )
        return self.menu

    def open_at(self, global_position: QPoint) -> QMenu | None:
        menu = self.build()
        if menu is not None:
            menu.popup(global_position)
        return menu


def install_track_menu(
    widget: QWidget,
    provider: Callable[[], TrackMenuSpec | None],
    *,
    blocker: Blocker | None = None,
    status: Callable[[str], None] | None = None,
    ask: Ask | None = None,
) -> TrackMenuInstaller:
    """Give ``widget`` the track menu; ``provider`` says what it holds for the selection now."""

    return TrackMenuInstaller(widget, provider, blocker=blocker, status=status, ask=ask)


__all__ = [
    "ACTION_PREFIX",
    "DEFAULT_ICONS",
    "GROUP_TITLES",
    "MENU_OBJECT_NAME",
    "ONE_TRACK_REASON",
    "Blocker",
    "Changes",
    "TrackGroup",
    "TrackMenuInstaller",
    "TrackMenuItem",
    "TrackMenuSpec",
    "build_track_menu",
    "common_folder",
    "counted",
    "install_track_menu",
    "is_context_menu_key",
    "item_icon",
    "item_state",
    "menu_action",
    "menu_groups",
    "mirror",
    "plain_text",
    "tracks_word",
]
