"""A single grouped view of the catalog, including when searching or filtering."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import replace
from datetime import UTC, datetime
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
from beatneat.ui.tools_list_page import ToolsListPage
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


def _tile(shape: str) -> HomeGlyph | IconTile:
    if shape in HOME_GLYPHS:
        return HomeGlyph(shape, name="toolsTile", side=36, share=0.50)
    tile = IconTile(shape, side=36)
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


def _label(text: str, name: str = "") -> QLabel:
    label = QLabel(text)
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

    def __init__(self, key: str) -> None:
        super().__init__()
        title, note, symbol = _BLOCKS[key]
        self.setObjectName("toolsBlock")
        line = QHBoxLayout(self)
        line.setContentsMargins(12, 5, 10, 0)
        line.setSpacing(10)
        self.tile = _tile(symbol)
        line.addWidget(self.tile)
        name = QLabel(title())
        name.setObjectName("toolsBlockTitle")
        line.addWidget(name)
        self.description = _label(note(), "toolRowWhat")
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
    """Use the list button's key handling with one wrapping label per column."""

    def __init__(
        self, entry: ToolEntry, open_tool: Callable[[str], None], *, plex: bool = True
    ) -> None:
        RowButton.__init__(self)
        self.entry = entry
        self.setObjectName(f"toolOpen_{entry.key}")
        self.setProperty("toolRow", True)
        self.setProperty("toolsResult", True)
        self._name = tool_name(entry.key, entry.name)
        self._match: ToolMatch | None = None
        self._what = tool_description(entry.key, entry.what)
        self.block = TOOL_PLACES[entry.key].block in _BLOCKS
        self.setProperty("inBlock", self.block)
        self.grid = QGridLayout(self)
        self.grid.setHorizontalSpacing(10)
        self.grid.setVerticalSpacing(0)
        self.grid.setColumnMinimumWidth(0, 36)
        self.grid.setColumnStretch(1, 1)
        self.tile = None if self.block else _tile(_ICONS.get(entry.key, "history"))
        pad = 2 if self.block else 6
        self.grid.setContentsMargins(12, pad, 10, pad)
        self.setMinimumHeight(28 if self.block else 50)
        self.words = QWidget()
        self.words.setObjectName("toolRowWords")
        column = QVBoxLayout(self.words)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(2)
        self.title = _label(self._name, "toolRowName")
        self.title.setProperty("typeStyle", "bodyStrong")
        self.purpose = _label(self._what, "toolRowWhat")
        self.purpose.setProperty("typeStyle", "caption")
        column.addWidget(self.title)
        column.addWidget(self.purpose)
        self.parts = QWidget()
        self.parts.setObjectName("toolsParts")
        parts = WrappingRowLayout(self.parts)
        parts.setContentsMargins(0, 0, 0, 0)
        parts.setSpacing(4)
        self.shortcuts: list[QPushButton] = []
        for key in _PARTS.get(entry.key, ()):
            button = _PartButton(_part_name(key))
            button.setObjectName(f"toolPart_{key}")
            button.setProperty("toolPart", True)
            button.setProperty("actionIcon", "none")
            button.setMinimumHeight(24)
            button.clicked.connect(lambda _checked=False, task=key: open_tool(task))
            self.shortcuts.append(button)
            parts.addWidget(button)
        column.addWidget(self.parts)
        self.impact = _label("", "toolRowImpact")
        self.chips = [self.impact]
        self.status = _label("", "toolRowStatus")
        self.impact_caption = QLabel(m.DIR_IMPACT())
        self.status_caption = QLabel(m.DIR_STATUS())
        self.fields = [self.words]
        for caption, value in (
            (self.impact_caption, self.impact),
            (self.status_caption, self.status),
        ):
            cell = QWidget()
            cell.setObjectName("toolRowFacts")
            line = QHBoxLayout(cell)
            line.setContentsMargins(0, 0, 0, 0)
            caption.setObjectName("toolRowCaption")
            caption.setProperty("typeStyle", "caption")
            caption.setBuddy(value)
            line.addWidget(caption)
            if value is self.status:
                line.setSpacing(4)
                self.mark = HomeGlyph("ring", name="toolsStateMark", side=14, share=0.94)
                self.mark.hide()
                line.addWidget(self.mark)
                line.addWidget(value, 1, Qt.AlignmentFlag.AlignVCenter)
                line.addStretch(0)
            else:
                line.addWidget(value, 1)
            self.fields.append(cell)
        self._arrow = HomeGlyph("chevron_right", name="toolRowArrow", side=12, share=1.0)
        # Only a paired row has this layout. One kept without a parent would outlive its window.
        self._pair: QVBoxLayout | None = None
        self.narrow: bool | None = None
        self.facts = RowFacts()
        self.badge = None
        self.setToolTip(m.TOOLS_HUB_OPEN_TOOL(name=self._name))
        self.setAccessibleDescription(self._what)
        self.clicked.connect(lambda: open_tool(entry.key))
        self.set_plex(plex)
        self._layout_mode: tuple[str, bool] | None = None
        self.reflow(False)

    def reflow(self, narrow: bool, *, paired: bool = False) -> None:
        mode = "stack" if narrow else "pair" if paired and not self.block else "line"
        paired = paired and not narrow
        signature = (mode, paired)
        if signature == self._layout_mode:
            return
        self._layout_mode = signature
        self.narrow = narrow
        self.impact_caption.setVisible(narrow)
        self.status_caption.setVisible(narrow)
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
        searching = self._match is not None
        self.parts.setVisible(bool(self.shortcuts) and not searching)
        self.purpose.setVisible(enabled and (searching or not (self.block or self.shortcuts)))
        self._describe()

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
        self.purpose.setText(self._what)
        self.setAccessibleDescription(self._what)
        self._describe()

    def set_facts(self, facts: RowFacts) -> None:
        if facts == self.facts:
            return
        self.facts = facts
        self.badge = self.status if facts.badge else None
        self.status.setToolTip(facts.badge.tip if facts.badge else "")
        mark = "clear" if facts.clear else "never" if facts.never else ""
        self.mark.set_shape("check_circle" if facts.clear else "ring")
        self.mark.set_tone(mark)
        self.mark.setVisible(bool(mark))
        self.status.setProperty("mark", mark)
        tone = "danger" if self.entry.key == "integrity" and facts.attention else _tone(facts)
        if isinstance(self.tile, HomeGlyph):
            self.tile.set_tone(tone)
        elif self.tile:
            self.tile.set_icon(self.tile.key, tone)
        if self.status.property("tone") != tone:
            self.status.setProperty("tone", tone)
            self.status.setIndent(8 if tone in {"danger", "need"} else 0)
            self.status.style().unpolish(self.status)
            self.status.style().polish(self.status)
            self.status.updateGeometry()
        self._describe()

    def show_match(self, match: ToolMatch | None, plex: bool) -> None:
        """The row button opens exactly what its title and impact describe."""
        if match == self._match:
            return
        self._match = match
        title = match.name if match else tool_name(self.entry.key, self.entry.name)
        self._name = title
        self.title.setText(title)
        self.setToolTip(m.TOOLS_HUB_OPEN_TOOL(name=title))
        self.set_plex(plex)

    def _describe(self) -> None:
        status = self.facts.badge.text if self.facts.badge else m.DIR_UNKNOWN()
        self.impact.setText(self._impact)
        self.status.setText(status)
        self.status.setMaximumWidth(self.status.fontMetrics().horizontalAdvance(status) + 18)
        self.setAccessibleName(", ".join((self._name, self._impact, status)))


class _Matches(ToolSearchResults):
    """Finder's keyboard cursor points at the actual directory rows."""

    def __init__(self, page: ToolDirectory) -> None:
        super().__init__(can_search_help=page._actions.search_help is not None)
        self.page = page

    def mark(self, row: DirectoryRow) -> None:
        self._choose(self.rows.index(row))

    def _show_rows(self, matches: Sequence[ToolMatch]) -> None:
        self._choose(-1)
        self.matches = tuple(matches)
        self.rows = [self.page._rows[match.key] for match in matches]
        if self.rows:
            self._choose(0)


class ToolDirectory(ToolsListPage):
    _inbox_waits = 0

    def set_inbox_waits(self, count: int) -> None:
        if count != self._inbox_waits:
            self._inbox_waits = count
            if self._groups:
                self._refresh()

    def _build(self) -> None:
        super()._build()
        self._blocks: dict[str, _Block] = {}
        self._return_to: tuple[QWidget, int] | None = None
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

    def _build_rows(self, group: ToolGroup) -> None:
        entries = self._panel_entries(group)
        if entries[0].key in self._rows:
            return
        panel = self._groups[group.key]
        for entry in entries:
            block = TOOL_PLACES[entry.key].block
            if block in _BLOCKS and block not in self._blocks:
                heading = _Block(block)
                heading.description.setVisible(self.descriptions.isChecked())
                self._blocks[block] = heading
                panel.add(heading)
            row = DirectoryRow(entry, self._open_row, plex=bool(self._plex))
            row.stepped.connect(self._step)
            row.entered.connect(lambda button=row: self._mark_match(button))
            self._rows[entry.key] = row
            row.set_facts(self._row_facts(entry.key))
            row.show_description(self.descriptions.isChecked())
            panel.add(row)
        # Qt inserts focus stops in construction order. Progressive building can paint
        # Songs before Files, while Tab should still go down the first column.
        previous: QWidget = self.checkup_panel.more
        for section in TOOL_GROUPS:
            if group_panel := self._groups.get(section.key):
                QWidget.setTabOrder(previous, group_panel.header)
                previous = group_panel.header
                for item in self._panel_entries(section):
                    if item.key in self._rows:
                        listed = cast(DirectoryRow, self._rows[item.key])
                        for stop in (listed, *listed.shortcuts):
                            QWidget.setTabOrder(previous, stop)
                            previous = stop
        QWidget.setTabOrder(previous, self.where)
        self.built.emit(panel.body)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._reflow()

    def _reflow(self) -> None:
        # Use the available page width after navigation, margins and the permanent gutter.
        width = self.scroll_area.viewport().width()
        paired = width >= 1100
        note = self._where_note
        note.setMaximumWidth(note.fontMetrics().horizontalAdvance(note.text()) + 16)
        self._columns.setDirection(
            QBoxLayout.Direction.LeftToRight if paired else QBoxLayout.Direction.TopToBottom
        )
        for row in self._rows.values():
            cast(DirectoryRow, row).reflow(width < 690, paired=paired)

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
        self.finish()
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
        self.clear_filters.setEnabled(self._filtered())
        filtering = target != ALL or chosen not in {ALL, ATTENTION}
        if self.show_menu.property("filtered") != filtering:
            self.show_menu.setProperty("filtered", filtering)
            self.show_menu.style().polish(self.show_menu)
        if chosen not in {ALL, ATTENTION}:
            self.chips.buttons[ALL].setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._where.setVisible(not self._filtered() and not self._to_build)
        for action in self.where.menu().actions():
            entry = TOOLS_BY_KEY[action.data()]
            action.setEnabled(
                (not entry.requires_plex or bool(self._plex))
                and (row_key(entry.key) != DUPLICATES or self._actions.open_duplicates is not None)
            )
        for group in TOOL_GROUPS:
            panel = self._groups.get(group.key)
            if panel is None:
                continue
            entries = self._panel_entries(group)
            here = [entry for entry in entries if entry.key in shown]
            panel.setVisible(bool(here))
            opened = (
                group.key not in self._folded_here if self._filtered() else group.key in self._open
            )
            if here and (opened or self._query):
                self._build_rows(group)
            for entry in entries:
                if row := self._rows.get(entry.key):
                    match = ranked.get(entry.key)
                    cast(DirectoryRow, row).show_match(match, bool(self._plex))
                    cast(DirectoryRow, row).show_description(self.descriptions.isChecked())
                    source = match.opens if match and match.opens in TOOLS_BY_KEY else entry.key
                    row.set_facts(self._row_facts(source))
                    row.setVisible(entry.key in shown)
            for key in {TOOL_PLACES[e.key].block for e in entries}:
                if block := self._blocks.get(key):
                    members = [e for e in here if TOOL_PLACES[e.key].block == key]
                    block.setVisible(bool(members))
                    active = [self._row_facts(e.key) for e in members]
                    tone = "neutral"
                    if any(f.attention for f in active):
                        tone = "danger" if key == "file_health" else "need"
                    if isinstance(block.tile, HomeGlyph):
                        block.tile.set_tone(tone)
                    else:
                        block.tile.set_icon(block.tile.key, tone)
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
        if "plex" in self._groups and (self._plex_note is not None or not self._plex):
            self.plex_note.setVisible(not self._plex and not self._filtered())
        self.none_here.setVisible(not shown and not self._query and not self._to_build)
        self._show_fold_button()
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
        self._reflow()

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
            super()._step(step)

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
