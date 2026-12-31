"""The earlier changes of the Plex playlists page, with the Undo of the selected one (0.9.9).

The list shows the changes of the recipe on the page, of M3U files or of all playlists. Undo and
Keep act on the selected row and on nothing else; a row can always be chosen by hand.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from typing import Any, Final

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.db.engine import SessionFactory
from beatneat.messages import display_date, display_time
from beatneat.ui import review_messages as words
from beatneat.ui.table_fit import TableFit, fit_table
from beatneat.ui.table_widgets import remember_table_layout
from beatneat.ui.tool_chips import CountChip, CountChips
from beatneat.ui.tool_status_line import ago
from beatneat.ui.wrapping_row import WrappingRowLayout

type Document = dict[str, Any]

THIS_RECIPE: Final = "recipe"
FROM_FILES: Final = "files"
ALL_CHANGES: Final = "all"
# A change that is over. Every other state but EDITED (applied) waits for Undo or Keep.
CLOSED: Final = frozenset({"UNDONE", "ABANDONED"})
_COLUMNS: Final = (
    words.PLEX_PLAYLISTS_WHEN,
    words.RECIPE_EDITOR_PLAYLIST,
    words.RECIPE_EDITOR_CHANGE,
    words.PLEX_PLAYLISTS_STATE,
)
_FIT: Final = TableFit(elastic={1: 10, 2: 10}, weights={1: 1.0, 2: 1.0})


def unfinished(item: Mapping[str, Any]) -> bool:
    """Whether a change stopped before its end, so that it waits for Undo or Keep."""

    return item.get("state", "EDITED") not in {"EDITED", *CLOSED}


def can_keep(item: Mapping[str, Any]) -> bool:
    return "keep" in (item.get("recovery") or ())


def _moment(item: Mapping[str, Any]) -> datetime | None:
    try:
        return datetime.fromisoformat(str(item.get("updated_at")))
    except ValueError:
        return None


def playlist_title(item: Mapping[str, Any]) -> str:
    return str((item.get("started") or {}).get("title") or "")


def change_words(started: Mapping[str, Any]) -> str:
    """What a change did, from what was recorded when it began."""

    if started.get("file_path"):
        return words.PLEX_PLAYLISTS_DID_FILE()
    after = started.get("after_order")
    count = started.get(
        "after_count", len(after) if isinstance(after, list | tuple) else started.get("tracks")
    )
    if not isinstance(count, int):
        return ""
    if started.get("created") or started.get("source") == "m3u":
        return words.PLEX_PLAYLISTS_DID_CREATE(n=count)
    return words.PLEX_PLAYLISTS_DID_UPDATE(
        before=started.get("before_count", len(started.get("before_order") or ())), n=count
    )


def state_words(item: Mapping[str, Any]) -> str:
    state = item.get("state", "EDITED")
    if item.get("unconfirmed_add"):
        return words.PLAYLIST_ADD_UNCONFIRMED()
    if state == "EDITED":
        return words.RECIPE_EDITOR_APPLIED()
    if (item.get("outcome") or {}).get("kept"):
        return words.PLEX_PLAYLISTS_STATE_KEPT()
    if (item.get("outcome") or {}).get("kept_other_entries"):
        return words.PLAYLIST_KEPT_OTHER_ENTRIES()
    if state == "UNDONE":
        return words.PLEX_PLAYLISTS_STATE_UNDONE()
    if state == "ABANDONED":
        return words.PLEX_PLAYLISTS_STATE_KEPT()
    return words.PLEX_PLAYLISTS_STATE_OPEN()


class PlaylistHistory(QWidget):
    """``selected`` follows the selected row (the page then sets its buttons). ``named`` says
    what a change's playlist is called (two playlists can share a title)."""

    selected = Signal()

    def __init__(
        self,
        factory: SessionFactory | None,
        parent: QWidget | None = None,
        *,
        named: Callable[[Mapping[str, Any]], str] = playlist_title,
    ) -> None:
        super().__init__(parent)
        self._named = named
        self.setObjectName("playlistHistory")
        self.changes: list[Document] = []
        self._shown: list[Document] = []
        self._recipe_id: str | None = None
        self._from_file = False
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        self.chips = CountChips(
            (
                CountChip(ALL_CHANGES, words.PLEX_PLAYLISTS_ALL_CHANGES()),
                CountChip(THIS_RECIPE, words.PLEX_PLAYLISTS_THIS_RECIPE()),
                CountChip(FROM_FILES, words.PLEX_PLAYLISTS_FROM_FILES()),
            )
        )
        self.chips.chosen.connect(lambda _value: self._fill(None))
        column.addWidget(self.chips)
        self.table = QTableWidget(0, len(_COLUMNS))
        self.table.setObjectName("plexPlaylistOrder")
        self.table.setAccessibleName(words.RECIPE_EDITOR_PLAYLIST_HISTORY())
        self.table.setHorizontalHeaderLabels([name() for name in _COLUMNS])
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().hide()
        self.table.setColumnWidth(0, 130)
        self.table.setColumnWidth(3, 130)
        self.table.setMinimumHeight(180)
        fit_table(self.table, _FIT)
        remember_table_layout(self.table, factory, "plex-playlist-changes")
        self.table.itemSelectionChanged.connect(self.selected)
        self.empty_label = QLabel(words.PLEX_PLAYLISTS_HISTORY_EMPTY())
        self.empty_label.setParent(self.table.viewport())
        self.empty_label.setProperty("typeStyle", "caption")
        self.empty_label.setWordWrap(True)
        self.empty_label.setProperty("settingsTransparent", True)
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        overlay = QVBoxLayout(self.table.viewport())
        overlay.addWidget(self.empty_label)
        column.addWidget(self.table, 1)
        actions = QWidget()
        row = WrappingRowLayout(actions)
        row.setContentsMargins(0, 0, 0, 0)
        self.undo_button = QPushButton(words.PLEX_PLAYLISTS_UNDO())
        self.undo_button.setProperty("kind", "write")
        self.keep_button = QPushButton(words.PLEX_PLAYLISTS_KEEP())
        for button in (self.undo_button, self.keep_button):
            button.setAutoDefault(False)
            button.setProperty("actionIcon", "none")
            row.addWidget(button)
        self.why_label = QLabel()
        self.why_label.setProperty("typeStyle", "caption")
        row.addWidget(self.why_label)
        column.addWidget(actions)

    @property
    def open_count(self) -> int:
        """How many changes are listed for all playlists."""

        return len(self.changes)

    def set_changes(self, changes: Sequence[Document]) -> None:
        self.changes = list(changes)

    def add_changes(self, changes: Sequence[Document]) -> None:
        """More of the earlier changes: the list of all holds the newest ones only."""

        known = {str(item["id"]) for item in self.changes}
        self.changes += [item for item in changes if str(item["id"]) not in known]
        self.changes.sort(key=lambda item: str(item.get("updated_at")), reverse=True)

    def show_for(self, recipe_id: str | None, *, from_file: bool) -> None:
        """Follow the page: list and select the change that belongs to what it shows. That is the
        newest change of the recipe (of an M3U import: the newest import), never another
        playlist's finished one; without one, a change that did not finish, else nothing."""

        self._recipe_id, self._from_file = recipe_id, from_file
        counts = {
            kind: sum(self._belongs(item, kind) for item in self.changes)
            for kind in (ALL_CHANGES, THIS_RECIPE, FROM_FILES)
        }
        self.chips.set_counts(counts)
        for kind in (THIS_RECIPE, FROM_FILES):
            self.chips.buttons[kind].setVisible(bool(counts[kind]))
        mine = FROM_FILES if from_file else THIS_RECIPE
        kind = mine if counts[mine] else ALL_CHANGES
        self.chips.buttons[kind].setChecked(True)
        own = [item for item in self.changes if self._belongs(item, mine)]
        chosen = next(
            (item for item in own if item.get("state") not in CLOSED),
            next((item for item in self.changes if unfinished(item)), None),
        )
        if chosen is not None and not self._belongs(chosen, kind):
            self.chips.buttons[ALL_CHANGES].setChecked(True)
        self._fill(None if chosen is None else str(chosen["id"]))

    def _belongs(self, item: Mapping[str, Any], kind: str) -> bool:
        started = item.get("started") or {}
        if kind == FROM_FILES:
            return started.get("source") == "m3u"
        if kind == THIS_RECIPE:
            return bool(self._recipe_id) and started.get("recipe_id") == self._recipe_id
        return True

    def _fill(self, select: str | None) -> None:
        kind = self.chips.value()
        self._shown = [item for item in self.changes if self._belongs(item, kind)]
        self.table.blockSignals(True)
        self.table.clearSelection()
        self.table.setRowCount(len(self._shown))
        chosen = -1
        for index, item in enumerate(self._shown):
            started = item.get("started") or {}
            moment = _moment(item)
            cells = (
                (ago(moment), "" if moment is None else _exact(moment)),
                (self._named(item), str(started.get("file_path") or "")),
                (change_words(started), ""),
                (state_words(item), ""),
            )
            for column, (text, tip) in enumerate(cells):
                cell = QTableWidgetItem(text)
                cell.setToolTip(tip or text)
                self.table.setItem(index, column, cell)
            if select is not None and str(item["id"]) == select:
                chosen = index
        self.table.setCurrentCell(chosen, 0 if chosen >= 0 else -1)
        if chosen >= 0:
            self.table.selectRow(chosen)
        self.table.blockSignals(False)
        self.empty_label.setVisible(not self._shown)
        self.selected.emit()

    def select(self, change_id: str) -> None:
        """Select one change, listing all playlists when its own list hides it."""

        if not any(str(item["id"]) == change_id for item in self._shown):
            self.chips.buttons[ALL_CHANGES].setChecked(True)
        self._fill(change_id)

    def current(self) -> Document | None:
        """The selected change."""

        ranges = self.table.selectedItems()
        row = ranges[0].row() if ranges else -1
        return self._shown[row] if 0 <= row < len(self._shown) else None

    def change(self, change_id: str) -> Document | None:
        return next((item for item in self.changes if str(item["id"]) == change_id), None)

    def refresh_actions(self, busy: str) -> None:
        """Undo and Keep for the selected change, with the reason while they are off."""

        item = self.current()
        over = item is not None and item.get("state") in CLOSED
        self.undo_button.setEnabled(item is not None and not over and not busy)
        self.keep_button.setVisible(item is not None and can_keep(item))
        self.keep_button.setEnabled(not busy)
        why = (
            words.PLEX_PLAYLISTS_HISTORY_SELECT()
            if item is None
            else words.PLEX_PLAYLISTS_HISTORY_UNDONE()
            if over
            else busy or words.PLEX_PLAYLISTS_HISTORY_HINT()
        )
        self.why_label.setText(why)
        self.undo_button.setAccessibleDescription(why)
        self.undo_button.setToolTip(why)


def _exact(moment: datetime) -> str:
    return f"{display_date(moment.astimezone().date())} {display_time(moment)}"


__all__ = [
    "ALL_CHANGES",
    "CLOSED",
    "FROM_FILES",
    "THIS_RECIPE",
    "PlaylistHistory",
    "can_keep",
    "change_words",
    "playlist_title",
    "state_words",
    "unfinished",
]
