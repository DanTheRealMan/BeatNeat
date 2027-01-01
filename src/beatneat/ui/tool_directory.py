"""A single grouped view of the catalog, including when searching or filtering."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace
from typing import cast

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QResizeEvent, QShowEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from beatneat.ui import review_messages as m
from beatneat.ui.tool_catalog import TOOL_GROUPS, ToolEntry, ToolGroup
from beatneat.ui.tool_chips import CountChip
from beatneat.ui.tool_words import tool_description, tool_name
from beatneat.ui.tools_list import (
    ALL,
    DUPLICATES,
    NO_RECORD,
    READS,
    RowBadge,
    RowButton,
    RowFacts,
    ToolListRow,
    ToolSearchResults,
    newer_than_check,
    row_touches,
)
from beatneat.ui.tools_list_page import ToolsListPage
from beatneat.ui.tools_search import ToolMatch, closest_tools, find_tools
from beatneat.ui.wrapping_row import WrappingRowLayout

_SECTIONS = {
    "artist_names": m.DIR_CONSISTENCY,
    "release_ids": m.DIR_PREVIOUS,
    "integrity": m.DIR_COMPARE,
    "repair_files": m.DIR_REPAIR,
    DUPLICATES: m.DIR_COPIES,
    "audio_leveling": m.DIR_MEASURE,
    "plex_sync": m.DIR_LIBRARY,
    "playlists": m.DIR_LISTS,
    "media_servers": m.DIR_OTHER,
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
    "repair_files": ("audio", "files"),
    **dict.fromkeys(
        ("genres", "credits", "release_ids", "comment_frames", "tempo_key", "mood"), ("tags",)
    ),
}


def effects(entry: ToolEntry, plex: bool) -> tuple[str, ...]:
    targets = _EFFECTS.get(entry.key) or row_touches(entry, plex=plex)
    return tuple(item for item in targets if plex or item != "plex")


def impact_words(entry: ToolEntry, plex: bool) -> str:
    if entry.key in {"decode_verify", "backup_compare"}:
        return m.DIR_RESTORE()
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


def _columns(box: QWidget) -> QGridLayout:
    grid = QGridLayout(box)
    grid.setContentsMargins(16, 8, 14, 8)
    grid.setHorizontalSpacing(12)
    grid.setVerticalSpacing(4)
    for column, weight in enumerate((46, 26, 28)):
        grid.setColumnStretch(column, weight)
    grid.setColumnMinimumWidth(3, 14)
    return grid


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
        self._what = tool_description(entry.key, entry.what)
        self.grid = _columns(self)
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
            line.addWidget(value, 1)
            self.fields.append(cell)
        self._arrow = QLabel("\u203a")
        self._arrow.setObjectName("toolRowArrow")
        self._arrow.setFixedWidth(14)
        self.grid.addWidget(self._arrow, 0, 3)
        self.narrow: bool | None = None
        self.facts = RowFacts()
        self.badge = None
        self.setToolTip(m.TOOLS_HUB_OPEN_TOOL(name=self._name))
        self.setAccessibleDescription(self._what)
        self.clicked.connect(lambda: open_tool(entry.key))
        self.set_plex(plex)
        self.reflow(False)

    def reflow(self, narrow: bool) -> None:
        if narrow == self.narrow:
            return
        self.narrow = narrow
        self.impact_caption.setVisible(narrow)
        self.status_caption.setVisible(narrow)
        for index, widget in enumerate(self.fields):
            self.grid.removeWidget(widget)
            if narrow:
                self.grid.addWidget(widget, index, 0, 1, 3)
            else:
                self.grid.addWidget(widget, 0, index)
        self._describe()

    def set_plex(self, plex: bool) -> None:
        self.touches = row_touches(self.entry, plex=plex)
        self._impact = impact_words(self.entry, plex)
        key = self.entry.key
        if key == "playlists":
            self._what = m.DIR_BUILD() + (" · " + m.DIR_REPEATS() if plex else "")
        elif key == "cover_only":
            self._what = m.DIR_COVER()
        elif not plex and key == "folder_art":
            self._what = m.DIR_FOLDER()
        elif not plex and key == "artist_names":
            self._what = m.DIR_NAMES()
        else:
            self._what = tool_description(key, self.entry.what)
        self.purpose.setText(self._what)
        self.setAccessibleDescription(self._what)
        self._describe()

    def set_facts(self, facts: RowFacts) -> None:
        self.facts = facts
        self.badge = self.status if facts.badge else None
        self.status.setToolTip(facts.badge.tip if facts.badge else "")
        font = self.status.font()
        font.setBold(facts.attention)
        self.status.setFont(font)
        self._describe()

    def _describe(self) -> None:
        status = self.facts.badge.text if self.facts.badge else m.DIR_UNKNOWN()
        self.impact.setText(self._impact)
        self.status.setText(status)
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
    def _build(self) -> None:
        super()._build()
        self._sections: dict[str, QWidget] = {}
        self._return_to: tuple[QWidget, int] | None = None
        self.finder.setPlaceholderText(m.DIR_FIND())
        self.finder.setAccessibleName(m.DIR_FIND())
        self.impact = QComboBox()
        self.impact.setAccessibleName(m.DIR_IMPACT())
        self.impact.setObjectName("toolsImpact")
        self._plex: bool | None = None
        self._targets()
        self.impact.currentIndexChanged.connect(self._changed)
        self.descriptions = QCheckBox(m.DIR_DESCRIBE())
        self.descriptions.setChecked(True)
        self.descriptions.toggled.connect(self._descriptions)
        self.clear_filters = QPushButton(m.DIR_CLEAR())
        self.clear_filters.clicked.connect(self._clear_filters)
        self.total = QLabel()
        controls = QWidget()
        line = WrappingRowLayout(controls)
        line.setContentsMargins(0, 0, 0, 0)
        for control in (
            QLabel(m.DIR_IMPACT()),
            self.impact,
            self.descriptions,
            self.clear_filters,
            self.total,
        ):
            line.addWidget(control)
        column = cast(QVBoxLayout, self.everything.layout())
        column.insertWidget(1, controls)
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
        self.restoration = QPushButton(m.DIR_SETTINGS(), self)
        self.restoration.setObjectName("restorationSettings")
        self.restoration.setProperty("kind", "quiet")
        self.restoration.setProperty("actionIcon", "none")
        self.restoration.hide()
        menu = QMenu(self.restoration)
        self.restoration.setMenu(menu)
        for key, title in (
            ("credits_restore_genres", m.SETTINGS_FIELD_CREDITS_RESTORE_GENRES),
            ("credits_restore_id3v1_comment", m.SETTINGS_FIELD_CREDITS_RESTORE_COMMENT),
            ("comment_frames_restore_trailer", m.SETTINGS_FIELD_COPIED_COMMENT),
        ):
            action = menu.addAction(title())
            action.setData(key)
            action.triggered.connect(lambda _on=False, field=key: self._open_setting(field))
        menu.aboutToShow.connect(self._restoration_values)
        self.header = QWidget()
        grid = _columns(self.header)
        for i, text in enumerate((m.DIR_TOOL(), m.DIR_IMPACT(), m.DIR_STATUS())):
            label = _label(text)
            label.setProperty("typeStyle", "bodyStrong")
            grid.addWidget(label, 0, i)
        # The rows end with an arrow and stand inside their group's border (2 px in the themes).
        arrow = QWidget()
        arrow.setFixedWidth(14)
        grid.addWidget(arrow, 0, 3)
        sides = grid.contentsMargins()
        grid.setContentsMargins(sides.left() + 2, sides.top(), sides.right() + 2, sides.bottom())
        column.insertWidget(column.count() - 1, self.header)
        self._results = _Matches(self)
        self._results.opened.connect(self._open_match)
        self._results.help_asked.connect(self._search_help)
        self._results.hide()
        column.insertWidget(column.count() - 1, self._results)

    def _open_setting(self, field: str) -> None:
        from beatneat.ui.main_window import MainWindow

        window = self.window()
        if isinstance(window, MainWindow):
            window.navigation_controller.setup_open_settings(field)

    def _restoration_values(self) -> None:
        from beatneat.ui.main_window import MainWindow

        window = self.window()
        if isinstance(window, MainWindow):
            for action in self.restoration.menu().actions():
                key = action.data()
                enabled = getattr(window._user_settings, key)
                value = m.DIR_ENABLED() if enabled else m.DIR_DISABLED()
                action.setText(action.text().split(" · ")[0] + " · " + value)

    def _targets(self) -> None:
        plex = bool(self._plex_enabled())
        if self._plex == plex:
            return
        self._plex = plex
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
            cast(DirectoryRow, row).purpose.setVisible(self.descriptions.isChecked())

    def _build_rows(self, group: ToolGroup) -> None:
        entries = self._entries(group)
        if entries[0].key in self._rows:
            return
        panel = self._groups[group.key]
        previous: QWidget = panel.header
        for entry in entries:
            if title := _SECTIONS.get(entry.key):
                heading = QLabel(title())
                heading.setWordWrap(True)
                heading.setContentsMargins(16, 8, 12, 4)
                heading.setProperty("typeStyle", "caption")
                self._sections[entry.key] = heading
                panel.add(heading)
                if entry.key == "release_ids":
                    # As wide as its words, and the words start where the tools' names do.
                    place = QWidget()
                    line = QHBoxLayout(place)
                    line.setContentsMargins(4, 0, 0, 0)
                    line.addWidget(self.restoration)
                    line.addStretch(1)
                    panel.add(place)
            row = DirectoryRow(entry, self._open_row, plex=bool(self._plex))
            row.stepped.connect(self._step)
            row.entered.connect(lambda button=row: self._mark_match(button))
            self._rows[entry.key] = row
            row.set_facts(self._row_facts(entry.key))
            row.purpose.setVisible(self.descriptions.isChecked())
            row.reflow(self._narrow())
            panel.add(row)
            QWidget.setTabOrder(previous, row)
            previous = row
        self.built.emit(panel.body)

    def _narrow(self) -> bool:
        return self.scroll_area.viewport().width() < self.fontMetrics().horizontalAdvance("M") * 54

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._reflow()

    def _reflow(self) -> None:
        narrow = self._narrow()
        self.header.setVisible(not narrow)
        for row in self._rows.values():
            cast(DirectoryRow, row).reflow(narrow)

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
        self._refresh()

    def _fold_or_unfold_all(self) -> None:
        if not self._filtered():
            super()._fold_or_unfold_all()
            return
        self._folded_here = set(self._groups) if self._any_open() else set()
        self._refresh()

    def _eligible(self) -> list[ToolEntry]:
        return [entry for entry in self._all_entries() if not entry.requires_plex or self._plex]

    def destination_count(self) -> int:
        """Count visible destinations once, including Sound and the shared Playlists page."""
        return len(self._eligible())

    def impact_count(self, target: str) -> int:
        return sum(target in effects(entry, bool(self._plex)) for entry in self._eligible())

    def _row_facts(self, key: str) -> RowFacts:
        facts = super()._row_facts(key)
        state = self._states.get(key)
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
        within = [
            self._search_entry(e)
            for e in eligible
            if target == ALL or target in effects(e, bool(self._plex))
        ]
        matches = find_tools(self._query, within) if self._query else ()
        keys = {match.key for match in matches} if self._query else {e.key for e in within}
        counted = [e for e in within if e.key in keys]
        self.chips.set_counts(
            {
                chip.value: sum(self._matches(chip.value, e) for e in counted)
                for chip in self.chips.chips
                if not self._reading or chip.value == ALL
            }
        )
        chosen = self.chips.value()
        shown = {e.key for e in counted if self._matches(chosen, e)}
        self.total.setText(m.DIR_OF(n=len(shown), total=len(eligible)))
        self.clear_filters.setEnabled(self._filtered())
        for group in TOOL_GROUPS:
            panel = self._groups.get(group.key)
            if panel is None:
                continue
            entries = self._entries(group)
            here = [entry for entry in entries if entry.key in shown]
            panel.setVisible(bool(here))
            opened = (
                group.key not in self._folded_here if self._filtered() else group.key in self._open
            )
            if here and (opened or self._query):
                self._build_rows(group)
            section = False
            for entry in reversed(entries):
                visible = entry.key in shown
                section = section or visible
                if row := self._rows.get(entry.key):
                    row.setVisible(visible)
                if heading := self._sections.get(entry.key):
                    heading.setVisible(section)
                    section = False
            panel.set_open(opened)
            facts = [self._row_facts(entry.key) for entry in here]
            attention = sum(f.attention for f in facts)
            never = sum(f.never for f in facts)
            panel.set_note(m.TOOLS_LIST_COUNT(n=len(here)))
            badge = None
            if attention:
                badge = RowBadge("ready", m.DIR_ATTEND(n=attention))
            elif never:
                badge = RowBadge("hint", m.DIR_NEVER(n=never))
            panel.set_badge(badge)
        if "plex" in self._groups and (self._plex_note is not None or not self._plex):
            self.plex_note.setVisible(not self._plex and not self._filtered())
        self.restoration.setVisible(
            bool({"credits", "comment_frames"} & shown) and "release_ids" in self._sections
        )
        self.none_here.setVisible(not shown and not self._query and not self._to_build)
        self._show_fold_button()
        if self._query or self.results.matches:
            ranked: dict[str, ToolMatch] = {}
            for match in matches:
                if match.key in shown:
                    ranked.setdefault(match.key, match)
            near = (
                closest_tools(self._query, [e for e in within if self._matches(chosen, e)])
                if self._query and not shown
                else ()
            )
            self.results.show_matches(self._query, tuple(ranked.values()), near)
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
