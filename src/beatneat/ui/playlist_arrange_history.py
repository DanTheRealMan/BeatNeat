"""The History view of the Playlists page: every change made under Arrange, what is
not finished first (0.9.11).

What a change did and what is left to do comes from the record the writer keeps: the page adds no
state of its own.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from typing import Any, Final

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.playlist_contract import Document
from beatneat.db.engine import SessionFactory
from beatneat.messages import display_date, display_time
from beatneat.ui import review_messages as words
from beatneat.ui.playlist_arrange_model import playlist_words
from beatneat.ui.playlist_builder_parts import note
from beatneat.ui.playlist_picker import words_over
from beatneat.ui.table_fit import TableFit, fit_table
from beatneat.ui.table_widgets import remember_table_layout
from beatneat.ui.tool_action_bar import set_kind
from beatneat.ui.wrapping_row import WrappingRowLayout

_COLUMNS: Final = (
    words.LISTS_HISTORY_WHEN,
    words.LISTS_PLAYLIST,
    words.LISTS_HISTORY_WHAT,
    words.LISTS_HISTORY_STATE,
)
_FIT: Final = TableFit(elastic={1: 14.0, 2: 12.0}, weights={1: 3.0, 2: 2.0})
_STATES: Final = {
    "open": words.LISTS_HISTORY_OPEN_STATE,
    "done": words.LISTS_HISTORY_DONE,
    "undone": words.LISTS_HISTORY_UNDONE,
    "closed": words.LISTS_HISTORY_CLOSED,
}
# The words of each way on, and whether it changes the playlist.
CHOICES: Final = {
    "undo": (words.LISTS_UNDO, True),
    "continue": (words.LISTS_CONTINUE, True),
    "put_back": (words.LISTS_PUT_BACK, True),
    "keep": (words.LISTS_KEEP, False),
}


def shown_name(change: Mapping[str, Any]) -> str:
    """The playlist a change is about: the copy, when it made one."""

    return str(change.get("copy_name") or change["name"])


def _when(change: Mapping[str, Any]) -> str:
    try:
        moment = datetime.fromisoformat(str(change["changed_at"])).astimezone()
    except ValueError:
        return ""
    return f"{display_date(moment)} {display_time(moment)}"


class ArrangeHistory(QWidget):
    """``chosen`` asks for one way on: the change, and undo, continue, put_back or keep."""

    chosen = Signal(object, str)

    def __init__(self, factory: SessionFactory | None = None) -> None:
        super().__init__()
        self.setObjectName("playlistArrangeHistory")
        self.changes: list[Document] = []
        self._ready = True
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        self.table = QTableWidget(0, len(_COLUMNS))
        self.table.setObjectName("playlistChanges")
        self.table.setAccessibleName(words.LISTS_HISTORY_LIST())
        self.table.setHorizontalHeaderLabels([name() for name in _COLUMNS])
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().hide()
        self.table.setColumnWidth(0, 160)
        width = self.table.fontMetrics().horizontalAdvance
        self.table.setColumnWidth(
            3, max(width(label()) for label in (*_STATES.values(), _COLUMNS[3])) + 24
        )
        self.table.setMinimumHeight(200)
        fit_table(self.table, _FIT)
        remember_table_layout(self.table, factory, "playlist-arranged")
        self.empty = words_over(self.table)
        column.addWidget(self.table, 1)
        self.detail = note()
        column.addWidget(self.detail)
        actions = QWidget()
        row = WrappingRowLayout(actions)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.buttons: dict[str, QPushButton] = {}
        for choice, (text, writes) in CHOICES.items():
            button = QPushButton(text())
            button.setObjectName(f"playlistChange_{choice}")
            button.setProperty("actionIcon", "none")
            if writes:
                set_kind(button, "write")
            button.clicked.connect(lambda _checked=False, way=choice: self._choose(way))
            self.buttons[choice] = button
            row.addWidget(button)
        self.hint = QLabel()
        self.hint.setObjectName("toolPageScopeNote")
        row.addWidget(self.hint)
        column.addWidget(actions)
        self.table.itemSelectionChanged.connect(self._follow)
        self._follow()

    @property
    def open_count(self) -> int:
        return sum(change["state"] == "open" for change in self.changes)

    @property
    def current(self) -> Document | None:
        row = self.table.currentRow()
        selected = bool(self.table.selectedItems())
        return self.changes[row] if selected and 0 <= row < len(self.changes) else None

    def show_changes(self, changes: Sequence[Document] | None, problem: str = "") -> None:
        """``None``: they could not be read, which is not the same as none."""

        chosen = self.current
        self.changes = list(changes or ())
        self.table.setRowCount(0)
        self.table.setRowCount(len(self.changes))
        for row, change in enumerate(self.changes):
            copied = change.get("copy_name")
            what = words.LISTS_HISTORY_NEW_ORDER()
            if copied:
                in_jriver = change.get("copy_program") == "jriver"
                label = words.LISTS_HISTORY_JRIVER if in_jriver else words.LISTS_HISTORY_COPY
                what = label(name=str(copied))
            state = _STATES.get(str(change["state"]))
            texts = (
                _when(change),
                str(change["name"]),
                what,
                str(change["state"]) if state is None else state(),
            )
            for column, text in enumerate(texts):
                item = QTableWidgetItem(text)
                item.setToolTip(playlist_words(str(change["message"])) if column == 3 else text)
                self.table.setItem(row, column, item)
            if chosen is not None and chosen["change_id"] == change["change_id"]:
                self.table.selectRow(row)
        self.empty.setVisible(not self.changes)
        if changes is None:
            self.empty.setText(f"{words.LISTS_HISTORY_NOT_READ()} {problem}".strip())
        else:
            self.empty.setText(words.LISTS_HISTORY_EMPTY())
        if self.current is None:
            for row, change in enumerate(self.changes):
                if change["state"] == "open":
                    self.table.selectRow(row)
                    break
        self._follow()

    def set_ready(self, ready: bool) -> None:
        self._ready = ready
        self._follow()

    def _follow(self) -> None:
        change = self.current
        choices = () if change is None else change["choices"]
        for choice, button in self.buttons.items():
            button.setVisible(choice in choices)
            button.setEnabled(self._ready)
        self.detail.setText("" if change is None else playlist_words(str(change["message"])))
        self.detail.setVisible(change is not None and bool(change["message"]))
        self.hint.setVisible(not choices and bool(self.changes))
        self.hint.setText(
            words.LISTS_HISTORY_PICK() if change is None else words.LISTS_HISTORY_NOTHING()
        )

    def _choose(self, choice: str) -> None:
        change = self.current
        if change is not None and choice in change["choices"]:
            self.chosen.emit(change, choice)


def choice_actions(
    change: Mapping[str, Any], choose: Callable[[Mapping[str, Any], str], object]
) -> list[tuple[str, Callable[[], object]]]:
    """The ways on after a change that stopped, as buttons of the result card."""

    def way_on(choice: str) -> Callable[[], object]:
        return lambda: choose(change, choice)

    return [
        (text(), way_on(choice))
        for choice, (text, _writes) in CHOICES.items()
        if choice in change["choices"]
    ]


__all__ = ["CHOICES", "ArrangeHistory", "choice_actions", "shown_name"]
