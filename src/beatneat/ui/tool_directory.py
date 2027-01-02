"""A single grouped view of the catalog, including when searching or filtering."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from time import perf_counter
from typing import cast

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtGui import QKeyEvent, QResizeEvent, QShowEvent
from PySide6.QtWidgets import (
    QBoxLayout,
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from beatneat.ui import messages_tools_directory as words
from beatneat.ui import review_messages as m
from beatneat.ui.action_icons import set_action_icon
from beatneat.ui.home_glyphs import HOME_GLYPHS, HomeGlyph
from beatneat.ui.home_health_icons import IconTile
from beatneat.ui.page_parts import keep_out, show_with_page
from beatneat.ui.tool_catalog import TOOL_GROUPS, TOOLS_BY_KEY, ToolEntry, ToolGroup
from beatneat.ui.tool_chips import CountChip
from beatneat.ui.tool_places import PAGE_NAMES, TOOL_PLACES, row_key
from beatneat.ui.tool_words import tool_age, tool_description, tool_name
from beatneat.ui.tools_list import (
    ALL,
    ATTENTION,
    DUPLICATES,
    DUPLICATES_ENTRY,
    NO_RECORD,
    READS,
    RECENT,
    RowBadge,
    RowButton,
    RowFacts,
    ToolListRow,
    ToolSearchResults,
    moment_words,
    newer_than_check,
    row_touches,
)
from beatneat.ui.tools_list_page import BUILD_SECONDS, ToolsListPage
from beatneat.ui.tools_search import ToolMatch, closest_tools, find_tools
from beatneat.ui.wrapping_row import WrappingRowLayout

_BLOCKS = {
    "covers": (words.DIRECTORY_COVERS, words.DIRECTORY_COVER_NOTE, "picture"),
    "file_health": (words.DIRECTORY_HEALTH, words.DIRECTORY_HEALTH_NOTE, "shield_check"),
    "tempo_key_mood": (words.DIRECTORY_TEMPO, words.DIRECTORY_TEMPO_NOTE, "gauge"),
    "plex_artists_albums": (words.DIRECTORY_PLEX, words.DIRECTORY_PLEX_NOTE, "layers"),
}
_ICONS = {
    "artist_names": "artists",
    "genres": "tag",
    "backup_compare": "archive",
    "sound_workshop": "sliders",
    "research": "search",
    "missing_albums": "record",
    "duplicates": "copies",
    "plex_sync": "sync_arrows",
    "playlists": "playlist",
    "media_servers": "servers",
}
_DESCRIPTIONS = {
    "artist_names": words.DIRECTORY_ARTISTS,
    "genres": words.DIRECTORY_GENRES,
    "backup_compare": words.DIRECTORY_BACKUPS,
    "missing_albums": words.DIRECTORY_MISSING,
    "plex_sync": words.DIRECTORY_SYNC,
    "playlists": words.DIRECTORY_PLAYLISTS,
    "media_servers": words.DIRECTORY_SERVERS,
}
_PARTS = {
    "sound_workshop": ("audio_leveling", "audio_trim", "lossless"),
    "research": ("research", "musicbrainz_recheck"),
    "duplicates": ("duplicates", "look_alikes"),
}


def _tile(shape: str, parent: QWidget) -> HomeGlyph | IconTile:
    if shape in HOME_GLYPHS:
        return HomeGlyph(shape, name="toolsTile", side=36, share=0.50, parent=parent)
    tile = IconTile(shape, side=36, parent=parent)
    tile.setObjectName("toolsTile")
    return tile


_JOINED = {
    place.row: tuple(
        key for key, other in TOOL_PLACES.items() if other.enabled and other.row == place.row
    )
    for name, place in TOOL_PLACES.items()
    if place.enabled and name != place.row
}

_TARGETS = {
    ALL: m.TOOLS_LIST_ALL,
    READS: m.DIR_READ,
    "records": m.DIR_RECORDS,
    "tags": m.DIR_TAGS,
    "audio": m.DIR_AUDIO_DATA,
    "files": m.DIR_FILE,
    "sidecars": m.DIR_SIDECARS,
    "export": m.DIR_EXPORT,
    "plex": m.TOOLS_CATALOG_PLEX_NAME,
    "server": m.DIR_OTHER,
}
_EFFECTS = {
    "artist_names": ("tags", "plex"),
    "folder_art": ("files", "plex"),
    "cover_only": ("tags", "plex"),
    "plex_sidecars": ("sidecars", "files"),
    "playlists": ("export", "files", "plex"),
    "media_servers": ("server", "files"),
    "decode_verify": ("files",),
    "backup_compare": ("files",),
    "audio_leveling": ("tags", "audio"),
    "sound_workshop": ("audio", "files"),
    "lossless": ("audio", "files"),
    "audio_trim": ("audio", "files"),
    "split_album": ("files",),
    "repair_files": ("audio", "files"),
    **dict.fromkeys(
        ("genres", "credits", "release_ids", "comment_frames", "tempo_key", "mood"), ("tags",)
    ),
}


def _tool_count(entries: Iterable[ToolEntry]) -> int:
    """Count a tool once if any choice matches. Duplicates opens another workspace."""
    return len({TOOL_PLACES[e.key].block for e in entries if row_key(e.key) != DUPLICATES})


def effects(entry: ToolEntry, plex: bool) -> tuple[str, ...]:
    targets = _EFFECTS.get(entry.key) or row_touches(entry, plex=plex)
    return tuple(item for item in targets if plex or item != "plex")


def impact_words(entry: ToolEntry, plex: bool) -> str:
    if entry.key in {"decode_verify", "backup_compare"}:
        return words.DIRECTORY_RESTORE()
    if entry.key in {"folder_art", "artist_names", "cover_only"}:
        return words.DIRECTORY_FILES_PLEX() if plex else words.DIRECTORY_FILES()
    if entry.key == "playlists" and plex:
        return words.DIRECTORY_LISTS()
    if entry.key in {"plex_sync", "plex_artists", "album_duplicates"}:
        return words.DIRECTORY_CHANGES_PLEX()
    if entry.key in {"genres", "tempo_key", "mood", "sound_workshop", "repair_files"}:
        return words.DIRECTORY_FILES()
    if entry.key == "content_mismatch":
        return words.DIRECTORY_RENAME()
    if entry.key == "research":
        return words.DIRECTORY_REVIEW()
    if entry.key == DUPLICATES:
        return words.DIRECTORY_MOVES()
    if entry.key == "media_servers":
        return words.DIRECTORY_SERVER()
    if effects(entry, plex) == (READS,):
        return m.TOOLS_LIST_READS()
    if entry.key == "audio_leveling":
        return m.DIR_LEVEL()
    targets = effects(entry, plex)
    labels = []
    for item in targets:
        if item == "files" and ("export" in targets or "sidecars" in targets):
            continue
        optional = item == "plex" and len(targets) > 1
        labels.append(m.DIR_OPTION() if optional else _TARGETS[item]())
    return " · ".join(labels)


def _label(text: str, name: str, parent: QWidget) -> QLabel:
    label = QLabel(text, parent)
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    return label


def _tone(facts: RowFacts) -> str:
    if facts.trouble:
        return "danger"
    return "need" if facts.attention else "neutral"


class _Block(QFrame):
    """One icon and description shared by consecutive, independently openable rows."""

    def __init__(self, key: str, parent: QWidget) -> None:
        super().__init__(parent)
        keep_out(self)  # it comes into view with its first row
        title, note, symbol = _BLOCKS[key]
        self.setObjectName("toolsBlock")
        line = QHBoxLayout(self)
        line.setContentsMargins(12, 5, 10, 0)
        line.setSpacing(10)
        self.tile = _tile(symbol, self)
        line.addWidget(self.tile)
        name = QLabel(title(), self)
        name.setObjectName("toolsBlockTitle")
        line.addWidget(name)
        self.description = _label(note(), "toolRowWhat", self)
        line.addWidget(self.description, 1)


class _PartButton(QPushButton):
    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if not event.isAutoRepeat():
                self.click()
            event.accept()
            return
        super().keyPressEvent(event)


def _part_name(key: str) -> str:
    label = TOOL_PLACES[key].part
    if label:
        return label()
    return words.DIRECTORY_LOOK_UP() if key == "research" else words.DIRECTORY_SAME()


class DirectoryRow(ToolListRow):
    """Use the list button's key handling with one wrapping label per column.

    0.9.13: with ``later`` it is only a button at first. It has its name, opens its tool and is
    found by the search. ``fill`` builds what it shows, in its place and each part once. The page
    does that for a few rows in each turn of the window."""

    def __init__(
        self,
        entry: ToolEntry,
        open_tool: Callable[[str], None],
        *,
        plex: bool = True,
        parent: QWidget | None = None,
        later: bool = False,
    ) -> None:
        RowButton.__init__(self, parent)
        self.entry = entry
        self._open_tool = open_tool
        self.setObjectName(f"toolOpen_{entry.key}")
        self.setProperty("toolRow", True)
        self.setProperty("toolsResult", True)
        self._name = tool_name(entry.key, entry.name)
        self._match: ToolMatch | None = None
        self.block = TOOL_PLACES[entry.key].block in _BLOCKS
        self.setProperty("inBlock", self.block)
        self._described = True
        self.shortcuts: list[QPushButton] = []
        self.narrow: bool | None = None
        self.facts = RowFacts()
        self.badge = None
        self.filled = False
        # 0.9.13: what most rows never show is made when a row shows it first.
        self.parts: QWidget | None = None
        self._purpose: QLabel | None = None
        self._mark: HomeGlyph | None = None
        self._captions: dict[QLabel, QLabel] = {}
        # Only a paired row has this layout. One kept without a parent would outlive its window.
        self._pair: QVBoxLayout | None = None
        self._layout_mode: tuple[str, bool] | None = None
        self.setToolTip(m.TOOLS_HUB_OPEN_TOOL(name=self._name))
        self.clicked.connect(lambda: open_tool(entry.key))
        self.set_plex(plex)
        if not later:
            self.fill()

    def fill(self, *, narrow: bool = False, paired: bool = False) -> None:
        """Build what the row shows, as it is known now."""

        if self.filled:
            return
        self.filled = True
        key = self.entry.key
        self.grid = QGridLayout(self)
        self.grid.setHorizontalSpacing(10)
        self.grid.setVerticalSpacing(0)
        self.grid.setColumnMinimumWidth(0, 36)
        self.grid.setColumnStretch(1, 1)
        pad = 2 if self.block else 6
        self.grid.setContentsMargins(12, pad, 10, pad)
        self.setMinimumHeight(28 if self.block else 50)
        self.tile = None if self.block else _tile(_ICONS.get(key, "history"), self)
        self.words = QWidget(self)
        self.words.setObjectName("toolRowWords")
        column = QVBoxLayout(self.words)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(2)
        self.title = _label(self._name, "toolRowName", self.words)
        self.title.setProperty("typeStyle", "bodyStrong")
        column.addWidget(self.title)
        if key in _PARTS:
            column.addWidget(self._part_buttons(_PARTS[key]))
        cells: list[tuple[QWidget, QLabel, QHBoxLayout]] = []
        for name in ("toolRowImpact", "toolRowStatus"):
            cell = QWidget(self)
            cell.setObjectName("toolRowFacts")
            line = QHBoxLayout(cell)
            line.setContentsMargins(0, 0, 0, 0)
            cells.append((cell, _label("", name, cell), line))
        (impact, self.impact, line) = cells[0]
        line.addWidget(self.impact, 1)
        self.chips = [self.impact]
        (status, self.status, line) = cells[1]
        line.setSpacing(4)
        line.addWidget(self.status, 1, Qt.AlignmentFlag.AlignVCenter)
        line.addStretch(0)
        self.fields = [self.words, impact, status]
        self._arrow = HomeGlyph(
            "chevron_right", name="toolRowArrow", side=12, share=1.0, parent=self
        )
        self._show_facts()
        self.reflow(narrow, paired=paired)
        self._show_description()
        # The state's words are measured in the font that the style sheet gives them.
        self.ensurePolished()
        self.status.ensurePolished()
        self._describe()

    def _part_buttons(self, keys: Iterable[str]) -> QWidget:
        """A button for each part of a joined tool."""

        self.parts = QWidget(self.words)
        self.parts.setObjectName("toolsParts")
        line = WrappingRowLayout(self.parts)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(4)
        before: QWidget = self
        for part in keys:
            button = _PartButton(_part_name(part), self.parts)
            button.setObjectName(f"toolPart_{part}")
            button.setProperty("toolPart", True)
            button.setProperty("actionIcon", "none")
            button.setMinimumHeight(24)
            button.clicked.connect(lambda _checked=False, task=part: self._open_tool(task))
            self.shortcuts.append(button)
            line.addWidget(button)
            QWidget.setTabOrder(before, button)
            before = button
        return self.parts

    @property
    def purpose(self) -> QLabel:
        """What the tool is for. In a block, and beside buttons, only the search shows it."""

        if self._purpose is None:
            self._purpose = _label(self._what, "toolRowWhat", self.words)
            keep_out(self._purpose)
            self._purpose.setProperty("typeStyle", "caption")
            cast(QVBoxLayout, self.words.layout()).insertWidget(1, self._purpose)
        return self._purpose

    @property
    def impact_caption(self) -> QLabel:
        return self._caption(self.impact, m.DIR_IMPACT)

    @property
    def status_caption(self) -> QLabel:
        return self._caption(self.status, m.DIR_STATUS)

    def _caption(self, value: QLabel, words_of: Callable[[], str]) -> QLabel:
        """The word before a value. Only a narrow row shows it, which has no columns."""

        caption = self._captions.get(value)
        if caption is None:
            cell = cast(QWidget, value.parentWidget())
            caption = self._captions[value] = QLabel(words_of(), cell)
            keep_out(caption)
            caption.setObjectName("toolRowCaption")
            caption.setProperty("typeStyle", "caption")
            caption.setBuddy(value)
            cast(QHBoxLayout, cell.layout()).insertWidget(0, caption)
        return caption

    def _show_mark(self, mark: str) -> None:
        """The small sign before the status: checked, or never run."""

        if self._mark is None:
            if not mark:
                return
            cell = cast(QWidget, self.status.parentWidget())
            self._mark = HomeGlyph("ring", name="toolsStateMark", side=14, share=0.94, parent=cell)
            keep_out(self._mark)
            line = cast(QHBoxLayout, cell.layout())
            line.insertWidget(line.indexOf(self.status), self._mark)
        self._mark.set_shape("check_circle" if mark == "clear" else "ring")
        self._mark.set_tone(mark)
        show_with_page(self._mark, bool(mark))

    def reflow(self, narrow: bool, *, paired: bool = False) -> None:
        mode = "stack" if narrow else "pair" if paired and not self.block else "line"
        paired = paired and not narrow
        signature = (mode, paired)
        if signature == self._layout_mode or not self.filled:
            return
        self._layout_mode = signature
        self.narrow = narrow
        if narrow or self._captions:
            show_with_page(self.impact_caption, narrow)
            show_with_page(self.status_caption, narrow)
        if self.tile:
            self.grid.removeWidget(self.tile)
            self.grid.addWidget(
                self.tile, 0, 0, 3 if narrow else 1, 1, Qt.AlignmentFlag.AlignCenter
            )
        self.grid.removeWidget(self._arrow)
        self.grid.addWidget(self._arrow, 0, 4, 3 if narrow else 1, 1, Qt.AlignmentFlag.AlignCenter)
        for widget in self.fields:
            self.grid.removeWidget(widget)
            if self._pair is not None:
                self._pair.removeWidget(widget)
        if self._pair is not None:
            self.grid.removeItem(self._pair)
            self._pair = None
        # Line rows share both right edges. In a pair the impact follows the status.
        self.grid.setColumnMinimumWidth(2, 0 if mode != "line" else (131 if paired else 172))
        self.grid.setColumnMinimumWidth(3, 0 if narrow else (146 if paired else 164))
        if narrow:
            for index, widget in enumerate(self.fields):
                self.grid.addWidget(widget, index, 1, 1, 3)
        elif mode == "pair":
            self.grid.addWidget(self.words, 0, 1)
            self._pair = QVBoxLayout()
            self._pair.setContentsMargins(0, 0, 0, 0)
            self._pair.setSpacing(2)
            self.grid.addLayout(self._pair, 0, 3)
            self._pair.addWidget(self.fields[2])
            self._pair.addWidget(self.fields[1])
        else:
            for index, widget in enumerate(self.fields):
                self.grid.addWidget(widget, 0, index + 1)

    def show_description(self, enabled: bool) -> None:
        self._described = enabled
        if self.filled:
            self._show_description()
            self._describe()

    def _show_description(self) -> None:
        searching = self._match is not None
        lone = not (self.block or self.shortcuts)
        if self.parts is not None:
            show_with_page(self.parts, not searching)
        described = self._described and (searching or lone)
        if described or self._purpose is not None:
            show_with_page(self.purpose, described)

    def set_plex(self, plex: bool) -> None:
        match = self._match
        entry = TOOLS_BY_KEY.get(match.opens, self.entry) if match else self.entry
        self.touches = row_touches(entry, plex=plex)
        self._impact = impact_words(entry, plex)
        key = entry.key
        if match and match.opens in TOOLS_BY_KEY:
            self._what = match.what
        elif key == "playlists" and not plex:
            self._what = m.DIR_BUILD()
        elif key == "cover_only":
            self._what = m.DIR_COVER()
        elif not plex and key == "folder_art":
            self._what = m.DIR_FOLDER()
        elif not plex and key == "artist_names":
            self._what = m.DIR_NAMES()
        elif key in _DESCRIPTIONS:
            self._what = _DESCRIPTIONS[key]()
        else:
            self._what = tool_description(key, self.entry.what)
        if self._purpose is not None:
            self._purpose.setText(self._what)
        self.setAccessibleDescription(self._what)
        self._describe()

    def set_facts(self, facts: RowFacts) -> None:
        if facts == self.facts:
            return
        self.facts = facts
        if self.filled:
            self._show_facts()
        self._describe()

    def _show_facts(self) -> None:
        facts = self.facts
        self.badge = self.status if facts.badge else None
        self.status.setToolTip(facts.badge.tip if facts.badge else "")
        mark = "clear" if facts.clear else "never" if facts.never else ""
        self._show_mark(mark)
        self.status.setProperty("mark", mark)
        tone = "danger" if self.entry.key == "integrity" and facts.attention else _tone(facts)
        if isinstance(self.tile, HomeGlyph):
            self.tile.set_tone(tone)
        elif self.tile:
            self.tile.set_icon(self.tile.key, tone)
        if self.status.property("tone") != tone:
            self.status.setProperty("tone", tone)
            self.status.setIndent(8 if tone in {"danger", "need"} else 0)
            if self.status.testAttribute(Qt.WidgetAttribute.WA_WState_Polished):
                self.status.style().unpolish(self.status)
                self.status.style().polish(self.status)
                self.status.updateGeometry()

    def show_match(self, match: ToolMatch | None, plex: bool) -> None:
        """The row button opens exactly what its title and impact describe."""
        if match == self._match:
            return
        self._match = match
        title = match.name if match else tool_name(self.entry.key, self.entry.name)
        self._name = title
        if self.filled:
            self.title.setText(title)
        self.setToolTip(m.TOOLS_HUB_OPEN_TOOL(name=title))
        self.set_plex(plex)

    def _describe(self) -> None:
        status = self.facts.badge.text if self.facts.badge else m.DIR_UNKNOWN()
        if self.filled:
            self.impact.setText(self._impact)
            self.status.setText(status)
            self.status.setMaximumWidth(self.status.fontMetrics().horizontalAdvance(status) + 18)
        self.setAccessibleName(", ".join((self._name, self._impact, status)))

    @property
    def last_stop(self) -> QWidget:
        """Where Tab stands before it leaves the row."""

        return self.shortcuts[-1] if self.shortcuts else self


class _Matches(ToolSearchResults):
    """Finder's keyboard cursor points at the actual directory rows."""

    def __init__(self, page: ToolDirectory) -> None:
        super().__init__(can_search_help=page._actions.search_help is not None)
        self.page = page

    def mark(self, row: DirectoryRow) -> None:
        self._choose(self.rows.index(row))

    def _choose(self, index: int) -> None:
        if 0 <= index < len(self.rows):
            self.page.fill_row(cast(DirectoryRow, self.rows[index]))
        super()._choose(index)

    def _show_rows(self, matches: Sequence[ToolMatch]) -> None:
        self._choose(-1)
        self.matches = tuple(matches)
        self.rows = [self.page._rows[match.key] for match in matches]
        if self.rows:
            self._choose(0)


class ToolDirectory(ToolsListPage):
    _inbox_waits = 0
    # The rows that the list shows and that are still to be filled, in the order of their turns.
    _waiting: tuple[DirectoryRow, ...] = ()
    _shown: frozenset[str] = frozenset()
    # Every group came with its rows once.
    _whole = False
    # What each tool's row says, while ``_show_rows`` asks for it again and again.
    _facts_now: dict[str, RowFacts] | None = None

    def set_inbox_waits(self, count: int) -> None:
        if count != self._inbox_waits:
            self._inbox_waits = count
            if self._groups:
                self._refresh()

    def _build(self) -> None:
        super()._build()
        self._blocks: dict[str, _Block] = {}
        self._return_to: tuple[QWidget, int] | None = None
        # The groups whose rows the window has had since they were filled (``built``).
        self._handed: set[str] = set()
        self.impact = QComboBox(self)
        self.impact.hide()
        self.impact.setAccessibleName(m.DIR_IMPACT())
        self.impact.setObjectName("toolsImpact")
        self._plex: bool | None = None
        self._targets()
        self.impact.currentIndexChanged.connect(self._changed)
        self.descriptions = QCheckBox(m.DIR_DESCRIBE(), self)
        self.descriptions.hide()
        self.descriptions.setChecked(True)
        self.descriptions.toggled.connect(self._descriptions)
        self.clear_filters = QPushButton(m.DIR_CLEAR(), self)
        self.clear_filters.hide()
        self.clear_filters.clicked.connect(self._clear_filters)
        self.chips.setAccessibleName(m.DIR_STATUS())
        self.chips.caption.setText(m.DIR_STATUS())
        self.chips.menu.setAccessibleName(m.DIR_STATUS())
        self.chips.set_chips(
            (
                *(chip for chip in self.chips.chips if chip.value != READS),
                CountChip("failed", m.DIR_FAILED()),
                CountChip("blocked", m.DIR_BLOCKED()),
                CountChip("stale", m.DIR_STALE()),
                CountChip("done", m.DIR_DONE()),
                CountChip("unknown", m.DIR_UNKNOWN()),
            )
        )
        for key, button in self.chips.buttons.items():
            button.setVisible(key in {ALL, ATTENTION})
            button.installEventFilter(self)
        self.chips.row_layout.setSpacing(2)
        self.chips.row_layout.setContentsMargins(0, 0, 0, 0)
        self.chips.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        menu = QMenu(self.show_menu)
        self.show_menu.setMenu(menu)
        self.show_menu.installEventFilter(self)
        set_action_icon(self.show_menu, "filter", size=15)
        menu.aboutToShow.connect(self._fill_menu)
        self._where = self._where_link()
        self._where.hide()
        self._sides[1].addWidget(self._where)
        column = cast(QVBoxLayout, self.everything.layout())
        self._results = _Matches(self)
        self._results.opened.connect(self._open_match)
        self._results.help_asked.connect(self._search_help)
        self._results.hide()
        column.insertWidget(column.count() - 1, self._results)
        # Each group takes its place before it in the Tab order.
        QWidget.setTabOrder(self.checkup_panel.more, self.where)

    def _fill_menu(self) -> None:
        """Offer the other status choices and the independent impact filter in one menu."""
        menu = self.show_menu.menu()
        menu.clear()
        for key, button in self.chips.buttons.items():
            if key not in {ALL, ATTENTION}:
                action = menu.addAction(button.text())
                action.setCheckable(True)
                action.setChecked(button.isChecked())
                action.triggered.connect(button.click)
        targets = menu.addMenu(m.DIR_IMPACT())
        for index in range(self.impact.count()):
            action = targets.addAction(self.impact.itemText(index))
            action.setCheckable(True)
            action.setChecked(index == self.impact.currentIndex())
            action.triggered.connect(lambda _on=False, i=index: self.impact.setCurrentIndex(i))
        menu.addSeparator()
        for control in (self.descriptions, self.fold_button, self.clear_filters):
            action = menu.addAction(control.text())
            action.setCheckable(control.isCheckable())
            action.setChecked(control.isChecked())
            action.setEnabled(control.isEnabled())
            action.triggered.connect(control.click)

    def _where_link(self) -> QWidget:
        box = QWidget()
        box.setObjectName("toolsWhereLine")
        line = QHBoxLayout(box)
        line.setContentsMargins(6, 0, 4, 0)
        self.where = QPushButton(words.DIRECTORY_WHERE())
        self.where.setObjectName("toolsWhere")
        self.where.setProperty("actionIcon", "none")
        self.where.installEventFilter(self)
        menu = QMenu(self.where)
        self.where.setMenu(menu)
        for key, place in TOOL_PLACES.items():
            if not place.enabled or (place.page == "tools" and key == place.row):
                continue
            old = tool_name(key, TOOLS_BY_KEY[key].name)
            if place.page != "tools":
                destination = PAGE_NAMES[place.page]()
            elif place.row == DUPLICATES:
                destination = m.TOOLS_LIST_DUPLICATES()
            else:
                destination = tool_name(place.row, TOOLS_BY_KEY[place.row].name)
            if place.part:
                destination += f" · {place.part()}"
            action = menu.addAction(f"{old}  →  {destination}".replace("&", "&&"))
            action.setData(key)
            action.triggered.connect(lambda _on=False, task=key: self._open_part(task))
        note = QLabel(words.DIRECTORY_MOVED(n=len(menu.actions())))
        note.setObjectName("toolRowWhat")
        note.setWordWrap(True)
        sign = HomeGlyph("info_ring", name="toolsInfo", side=16, share=0.95)
        line.addWidget(sign)
        self._where_note = note
        line.addWidget(note, 1)
        line.addWidget(self.where)
        return box

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if (
            isinstance(event, QKeyEvent)
            and event.type() == QEvent.Type.KeyPress
            and event.key() == Qt.Key.Key_Escape
            and self._escape()
        ):
            return True
        if (
            isinstance(watched, QPushButton)
            and isinstance(event, QKeyEvent)
            and event.type() == QEvent.Type.KeyPress
            and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
        ):
            if not event.isAutoRepeat():
                if menu := watched.menu():
                    menu.popup(watched.mapToGlobal(watched.rect().bottomLeft()))
                else:
                    watched.click()
            return True
        return super().eventFilter(watched, event)

    def _targets(self) -> None:
        plex = bool(self._plex_enabled())
        if self._plex == plex:
            return
        self._plex = plex
        for row in self._rows.values():
            row.set_plex(plex)
        current = self.impact.currentData()
        self.impact.blockSignals(True)
        self.impact.clear()
        for key, label in _TARGETS.items():
            if plex or key != "plex":
                self.impact.addItem(label(), key)
        self.impact.setCurrentIndex(max(0, self.impact.findData(current)))
        self.impact.blockSignals(False)

    def _descriptions(self) -> None:
        for row in self._rows.values():
            cast(DirectoryRow, row).show_description(self.descriptions.isChecked())
        for block in self._blocks.values():
            block.description.setVisible(self.descriptions.isChecked())

    def _panel_entries(self, group: ToolGroup) -> tuple[ToolEntry, ...]:
        # Moved tools still have searchable history, recent visits and findings.
        return (
            *self._entries(group),
            *(
                TOOLS_BY_KEY[key]
                for key, place in TOOL_PLACES.items()
                if place.enabled and place.group == group.key and place.page != "tools"
            ),
        )

    @property
    def waiting_groups(self) -> int:
        groups = {TOOL_PLACES[row.entry.key].group for row in self._waiting}
        return len(self._to_build) + len(groups)

    def _build_group(self) -> None:
        before = set(self._groups)
        super()._build_group()
        (key,) = set(self._groups) - before
        stop: QWidget = self.checkup_panel.more
        for group in TOOL_GROUPS:
            if group.key == key:
                break
            if group.key in self._groups:
                stop = self._last_stop(group)
        QWidget.setTabOrder(stop, self._groups[key].header)

    def _last_stop(self, group: ToolGroup, *, above: str = "") -> QWidget:
        """Where Tab stands before it leaves the group, or before it comes to the row ``above``."""

        panel = self._groups[group.key]
        stop: QWidget = panel.header
        if group.key == "plex" and self._plex_note is not None:
            stop = self._plex_note.findChild(QPushButton) or stop
        for entry in self._panel_entries(group):
            if entry.key == above:
                break
            if row := self._rows.get(entry.key):
                stop = cast(DirectoryRow, row).last_stop
        return stop

    def _add_rows(self, group: ToolGroup, entries: Iterable[ToolEntry]) -> None:
        """Rows for the entries that have none yet, in their places. They show once filled."""

        panel = self._groups[group.key]
        wanted = {entry.key for entry in entries}
        above: QWidget | None = None
        passed: set[str] = set()
        for entry in self._panel_entries(group):
            row = self._rows.get(entry.key)
            block = TOOL_PLACES[entry.key].block
            if block in _BLOCKS and block not in passed:
                heading = self._blocks.get(block)
                if heading is None and entry.key in wanted:
                    heading = self._blocks[block] = _Block(block, panel.body)
                    show_with_page(heading.description, self.descriptions.isChecked())
                    panel.add_below(heading, above)
                if heading is not None:
                    passed.add(block)
                    above = heading
            if row is None and entry.key in wanted:
                row = DirectoryRow(
                    entry, self._open_row, plex=bool(self._plex), parent=panel.body, later=True
                )
                keep_out(row)
                row.stepped.connect(self._step)
                row.entered.connect(lambda button=row: self._mark_match(button))
                row.set_facts(self._row_facts(entry.key))
                QWidget.setTabOrder(self._last_stop(group, above=entry.key), row)
                panel.add_below(row, above)
                self._rows[entry.key] = row
            above = row or above

    def _build_rows(self, group: ToolGroup) -> None:
        """Every row of the group that the whole list can show."""

        self._add_rows(group, self._entries(group))
        for entry in self._entries(group):
            self.fill_row(cast(DirectoryRow, self._rows[entry.key]))
        self._hand_over()

    def fill_row(self, row: DirectoryRow) -> None:
        """Build what the row shows, if that did not have its turn yet."""

        if row.filled:
            return
        narrow, paired = self._arrangement()
        row.show_description(self.descriptions.isChecked())
        row.fill(narrow=narrow, paired=paired)
        if (block := self._blocks.get(TOOL_PLACES[row.entry.key].block)) and block.isHidden():
            show_with_page(block, row.entry.key in self._shown)
        show_with_page(row, row.entry.key in self._shown)
        self._waiting = tuple(each for each in self._waiting if each is not row)
        if TOOL_PLACES[row.entry.key].group in self._handed:
            self.built.emit(row)

    def _hand_over(self) -> None:
        """Tell the window of the groups that have all their rows now. A row that comes later is
        told of by itself."""

        filled = {
            TOOL_PLACES[key].group
            for key, row in self._rows.items()
            if cast(DirectoryRow, row).filled
        }
        waiting = {TOOL_PLACES[row.entry.key].group for row in self._waiting}
        for group in TOOL_GROUPS:
            if group.key in filled - waiting - self._handed:
                self._handed.add(group.key)
                self.built.emit(self._groups[group.key].body)
        if not self._whole and not self.waiting_groups:
            # This line stands below the groups, so it comes after them.
            self._whole = True
            self._where.setVisible(not self._filtered())

    def _fill(self, until: float | None = None) -> bool:
        waited = bool(self._waiting)
        if waited:
            with self._one_layout():
                while self._waiting:
                    self.fill_row(self._waiting[0])
                    if until is not None and perf_counter() >= until:
                        break
        self._hand_over()
        return waited

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._reflow()

    def _arrangement(self) -> tuple[bool, bool]:
        """Whether a row puts its parts below each other, and whether two groups stand side by
        side."""

        # Use the available page width after navigation, margins and the permanent gutter.
        width = self.scroll_area.viewport().width()
        return width < 690, width >= 1100

    def _reflow(self) -> None:
        narrow, paired = self._arrangement()
        note = self._where_note
        note.setMaximumWidth(note.fontMetrics().horizontalAdvance(note.text()) + 16)
        self._columns.setDirection(
            QBoxLayout.Direction.LeftToRight if paired else QBoxLayout.Direction.TopToBottom
        )
        # Qt leaves the gap beside an empty column out. The first group keeps its width when the
        # other column gets its own.
        alone = paired and len(self._groups) == 1 and bool(self._to_build)
        self._columns.setContentsMargins(0, 0, self._columns.spacing() if alone else 0, 0)
        for row in self._rows.values():
            cast(DirectoryRow, row).reflow(narrow, paired=paired)

    def _changed(self) -> None:
        self._folded_here.clear()
        self._refresh()

    def _clear_filters(self) -> None:
        self.impact.setCurrentIndex(0)
        self.finder.clear()
        self.chips.set_value(ALL)
        self.finder.setFocus()

    def _search(self, text: str) -> None:
        self._query = text.strip()
        self.scroll_area.verticalScrollBar().setValue(0)
        # Every match gets its row now. What the rows show still comes a few at a time.
        while self._to_build:
            self._build_group()
        self._changed()

    def _filtered(self) -> bool:
        return bool(self._query or self.impact.currentData() != ALL or self.chips.value() != ALL)

    def _fold_asked(self, key: str) -> None:
        chosen = self._folded_here if self._filtered() else self._open
        chosen.symmetric_difference_update({key})
        if not self._filtered():
            self._save_folds()
        self._refresh()

    def _fold_or_unfold_all(self) -> None:
        if not self._filtered():
            super()._fold_or_unfold_all()
            self._save_folds()
            return
        self._folded_here = set(self._groups) if self._any_open() else set()
        self._refresh()

    def _eligible(self) -> list[ToolEntry]:
        return [entry for entry in self._all_entries() if not entry.requires_plex or self._plex]

    def destination_count(self) -> int:
        return _tool_count(self._eligible())

    def impact_count(self, target: str) -> int:
        return _tool_count(e for e in self._eligible() if target in effects(e, bool(self._plex)))

    def _row_facts(self, key: str) -> RowFacts:
        known = self._facts_now
        if known is None:
            return self._read_facts(key)
        if key not in known:
            known[key] = self._read_facts(key)
        return known[key]

    def _read_facts(self, key: str) -> RowFacts:
        if badge := self.checkup_panel.badges.get(row_key(key)):
            return badge
        if key not in _JOINED:
            return self._part_facts(key)
        # Keep the original state keys for searches and opening, but count a shared row
        # once. Never report the whole row clear on the evidence of one part.
        parts = _JOINED[key]
        results = [self._part_facts(part) for part in parts]
        for result in sorted(results, key=lambda facts: not facts.trouble):
            if result.attention:
                return result
        latest: datetime | None = None
        for part in parts:
            if state := self._states.get(part):
                ran = state.run_finished_at
                if not ran and state.badge and state.badge.kind in {"activity", "conversion"}:
                    ran = state.badge.moment
                if ran and (latest is None or ran > latest):
                    latest = ran
        if latest:
            last = words.DIRECTORY_LAST_USED(when=moment_words(latest, datetime.now(UTC)))
            return RowFacts(RowBadge("fact", last), checked=True)
        if results[0].clear and not all(result.clear for result in results):
            return RowFacts(RowBadge("hint", m.TOOLS_LIST_FOUND_SO_FAR()), checked=True)
        return results[0]

    def _part_facts(self, key: str) -> RowFacts:
        facts = super()._row_facts(key)
        state = self._states.get(key)
        if (
            facts.badge
            and state
            and state.badge
            and state.badge.kind == "activity"
            and not facts.attention
            and (moment := state.badge.moment)
        ):
            return replace(
                facts,
                badge=replace(
                    facts.badge, text=words.DIRECTORY_LAST_USED(when=moment_words(moment))
                ),
            )
        if facts.clear and facts.badge and state and state.audit and not newer_than_check(state):
            at, now = state.audit.at, datetime.now(UTC)
            when = (
                m.HOME_TODAY()
                if at.astimezone().date() == now.astimezone().date()
                else tool_age(at, now)
            )
            text = words.DIRECTORY_FINE(when=when)
            return replace(facts, badge=replace(facts.badge, text=text))
        # The absence of a repair, merge or folder write says nothing about earlier checks.
        if facts.never and state and state.text not in {"Never run", NO_RECORD}:
            return replace(facts, never=False)
        return facts

    def _stale(self, key: str) -> bool:
        state = self._states.get(key)
        if state is None:
            return False
        if state.audit is not None and not newer_than_check(state):
            return state.audit_stale
        live = state.badge
        if live is None:
            return False
        return (
            live.kind == "outdated"
            or live.stale > 0
            or (
                live.moment is not None
                and live.changed_at is not None
                and live.changed_at > live.moment
            )
        )

    def _matches(self, chip: str, entry: ToolEntry) -> bool:
        if chip == ATTENTION:
            return row_key(entry.key) in self.checkup_panel.badges
        if not super()._matches(chip, entry):
            return False
        facts = self._row_facts(entry.key)
        if chip == "unknown":
            return facts.badge is None
        if chip in {"blocked", "failed"}:
            return facts.badge is not None and facts.badge.style == chip
        state = self._states.get(entry.key)
        if chip == "stale":
            return self._stale(entry.key)
        if chip == "done":
            return not self._stale(entry.key) and (
                facts.clear
                or bool(
                    state
                    and state.state == "applied"
                    and not facts.attention
                    and state.audit is None
                )
            )
        return True

    def _search_entry(self, entry: ToolEntry) -> ToolEntry:
        if entry.key != "playlists":
            return entry
        aliases = {
            **entry.alias_keys,
            m.DIR_BUILD(): "plex_playlists",
            m.DIR_REPEATS(): "plex_playlist_repeats",
        }
        if not self._plex:
            aliases = {
                key: value for key, value in aliases.items() if value != "plex_playlist_repeats"
            }
        return replace(
            entry,
            alias_keys=aliases,
            search_aliases=(
                *[a for a in entry.search_aliases if a not in entry.alias_keys],
                *aliases,
            ),
            what=m.DIR_BUILD() if not self._plex else entry.what,
        )

    def _show_rows(self) -> None:
        self._list(self._list_rows)

    def _show_new_group(self) -> None:
        """List only the group that came. Nothing changed for the others since the whole list was
        gone through for the first one: what changes a row asks for the whole list again."""

        if len(self._groups) == 1 or self._query:
            self._refresh()
            return
        group = next(group for group in TOOL_GROUPS if group.key == next(reversed(self._groups)))
        with self._one_layout():
            self._list(lambda: self._list_new_group(group))

    def _list_new_group(self, group: ToolGroup) -> None:
        self._waiting = (*self._waiting, *self._list_group(group, {}))
        self._list_ends()

    def _list(self, rows: Callable[[], None]) -> None:
        self._facts_now = {}
        try:
            rows()
        finally:
            self._facts_now = None
        if not self._progressive:
            self._fill()
        elif self.isVisible():
            # No group comes into view without a row.
            self._fill(perf_counter() + BUILD_SECONDS)
            if self._waiting:
                self._timer.start()

    def _list_rows(self) -> None:
        """Which rows the filters leave, and what each says."""

        self._targets()
        eligible = self._eligible()
        target = self.impact.currentData()
        outside = [e for e in TOOLS_BY_KEY.values() if TOOL_PLACES[e.key].page != "tools"]
        within = [
            e
            for e in (*eligible, *outside)
            if target == ALL or target in effects(e, bool(self._plex))
        ]
        ranked: dict[str, ToolMatch] = {}
        candidates: list[ToolEntry] = []
        if self._query:
            candidates = [
                self._search_entry(e)
                for e in (*TOOLS_BY_KEY.values(), DUPLICATES_ENTRY)
                if (not e.requires_plex or self._plex)
                and (row_key(e.key) != DUPLICATES or self._actions.open_duplicates is not None)
                and (target == ALL or target in effects(e, bool(self._plex)))
            ]
            for result in find_tools(self._query, candidates):
                ranked.setdefault(result.key, result)
            within = [e for e in (*eligible, *outside) if e.key in ranked]

        def matches_filter(chip: str, entry: ToolEntry) -> bool:
            if (
                not self._query
                and chip not in {RECENT, ATTENTION, "done", "stale", "failed", "blocked"}
                and entry in outside
            ):
                return False
            match = ranked.get(entry.key)
            if match and match.opens in TOOLS_BY_KEY and chip != RECENT:
                entry = TOOLS_BY_KEY[match.opens]
            return self._matches(chip, entry)

        self.chips.set_counts(
            {
                chip.value: _tool_count(e for e in within if matches_filter(chip.value, e))
                for chip in self.chips.chips
                if not self._reading or chip.value in {ALL, ATTENTION}
            }
        )
        chosen = self.chips.value()
        shown = {e.key for e in within if matches_filter(chosen, e)}
        self._shown = frozenset(shown)
        self.clear_filters.setEnabled(self._filtered())
        filtering = target != ALL or chosen not in {ALL, ATTENTION}
        if self.show_menu.property("filtered") != filtering:
            self.show_menu.setProperty("filtered", filtering)
            self.show_menu.style().polish(self.show_menu)
        if chosen not in {ALL, ATTENTION}:
            self.chips.buttons[ALL].setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._where.setVisible(not self._filtered() and self._whole)
        for action in self.where.menu().actions():
            entry = TOOLS_BY_KEY[action.data()]
            action.setEnabled(
                (not entry.requires_plex or bool(self._plex))
                and (row_key(entry.key) != DUPLICATES or self._actions.open_duplicates is not None)
            )
        self._waiting = tuple(
            row
            for group in TOOL_GROUPS
            if group.key in self._groups
            for row in self._list_group(group, ranked)
        )
        if self._query or self.results.matches:
            near = (
                closest_tools(self._query, [e for e in candidates if self._matches(chosen, e)])
                if self._query and not shown
                else ()
            )
            self.results.show_matches(
                self._query, tuple(m for k, m in ranked.items() if k in shown), near
            )
        self.results.setVisible(bool(self._query and not shown))
        self._list_ends()

    def _list_ends(self) -> None:
        if "plex" in self._groups and (self._plex_note is not None or not self._plex):
            self.plex_note.setVisible(not self._plex and not self._filtered())
        self.none_here.setVisible(not self._shown and not self._query and not self._to_build)
        self._show_fold_button()
        self._reflow()

    def _list_group(self, group: ToolGroup, ranked: dict[str, ToolMatch]) -> list[DirectoryRow]:
        """Show what the filters leave of a group, and give back the rows still to be filled."""

        waiting: list[DirectoryRow] = []
        panel = self._groups[group.key]
        entries = self._panel_entries(group)
        here = [entry for entry in entries if entry.key in self._shown]
        panel.setVisible(bool(here))
        opened = group.key not in self._folded_here if self._filtered() else group.key in self._open
        if here and (opened or self._query):
            self._add_rows(group, here)
        for entry in entries:
            if row := cast("DirectoryRow | None", self._rows.get(entry.key)):
                match = ranked.get(entry.key)
                row.show_match(match, bool(self._plex))
                row.show_description(self.descriptions.isChecked())
                source = match.opens if match and match.opens in TOOLS_BY_KEY else entry.key
                row.set_facts(self._row_facts(source))
                if row.filled:
                    row.setVisible(entry.key in self._shown)
                elif entry.key in self._shown and opened:
                    waiting.append(row)
        self._show_blocks(entries, here)
        panel.set_open(opened)
        facts = {
            e.key: self._rows[e.key].facts if e.key in self._rows else self._row_facts(e.key)
            for e in here
        }
        attention = _tool_count(e for e in here if facts[e.key].attention)
        never = _tool_count(e for e in here if facts[e.key].never)
        note = m.TOOLS_LIST_COUNT(n=_tool_count(here))
        if group.key == "review" and self._inbox_waits and not self._filtered():
            from beatneat.ui.messages_inbox import INBOX_COUNT_WAITS, INBOX_HEADING

            note += f" · {INBOX_HEADING()} · {INBOX_COUNT_WAITS(n=self._inbox_waits)}"
        panel.set_note(note)
        badge = None
        if attention:
            badge = RowBadge("ready", m.DIR_ATTEND(n=attention))
        elif never:
            badge = RowBadge("hint", m.DIR_NEVER(n=never))
        panel.set_badge(None if opened else badge)
        return waiting

    def _show_blocks(self, entries: Sequence[ToolEntry], here: Sequence[ToolEntry]) -> None:
        """The heading of rows that belong together shows with the first of them."""

        for key in {TOOL_PLACES[entry.key].block for entry in entries}:
            if block := self._blocks.get(key):
                members = [entry for entry in here if TOOL_PLACES[entry.key].block == key]
                rows = [
                    cast(DirectoryRow, self._rows[e.key]) for e in members if e.key in self._rows
                ]
                show_with_page(block, any(row.filled for row in rows))
                tone = "neutral"
                if any(self._row_facts(entry.key).attention for entry in members):
                    tone = "danger" if key == "file_health" else "need"
                if isinstance(block.tile, HomeGlyph):
                    block.tile.set_tone(tone)
                else:
                    block.tile.set_icon(block.tile.key, tone)

    def _remember(self) -> None:
        self._return_to = (
            self.focusWidget() or self.finder,
            self.scroll_area.verticalScrollBar().value(),
        )

    def _mark_match(self, row: DirectoryRow) -> None:
        if self._query and isinstance(self.results, _Matches) and row in self.results.rows:
            self.results.mark(row)

    def _step(self, step: int) -> None:
        if self._query and self.focusWidget() in self.results.rows:
            self.results.move_by(step)
        else:
            if step > 0:
                self._reach_below()
            super()._step(step)

    def focusNextPrevChild(self, next_: bool) -> bool:
        if next_:
            self._reach_below()
        return super().focusNextPrevChild(next_)

    def _reach_below(self) -> None:
        """Down and Tab go to what comes next in the list, also when it did not have its turn."""

        if not self.waiting_groups:
            return
        current = self.focusWidget()
        below = current is self.checkup_panel.more
        for group in TOOL_GROUPS:
            if below and group.key not in self._groups:
                while group.key not in self._groups:
                    self._build_group()
                self._refresh()
                return
            panel = self._groups.get(group.key)
            if panel is None or panel.isHidden():
                continue
            if below:
                return  # its heading
            below = panel.header is current
            for entry in self._panel_entries(group) if panel.open else ():
                row = cast("DirectoryRow | None", self._rows.get(entry.key))
                if row is None or entry.key not in self._shown:
                    continue
                if below:
                    self.fill_row(row)
                    self._hand_over()
                    return
                below = current is row or current in row.shortcuts

    def _open_match(self, match: ToolMatch) -> None:
        self._remember()
        if match.action:
            self._actions.open_action(match.action)
        else:
            super()._open_row(match.opens or match.key)

    def _open_part(self, key: str) -> None:
        self._remember()
        super()._open_row(key)

    def _open_row(self, key: str) -> None:
        self._remember()
        match = next((item for item in self.results.matches if item.key == key), None)
        if match:
            self._open_match(match)
        else:
            super()._open_row(key)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if self._return_to:
            widget, position = self._return_to
            self._return_to = None

            def restore() -> None:
                # QStackedWidget moves focus after our show event.
                if self.isVisible() and self._return_to is None:
                    if widget.isVisibleTo(self):
                        widget.setFocus()
                    self.scroll_area.verticalScrollBar().setValue(position)

            QTimer.singleShot(0, self, restore)
