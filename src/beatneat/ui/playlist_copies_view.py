"""The Copies view of the Playlists page: the copies in Kodi, Navidrome and JRiver, and which of
them BeatNeat renews every night (0.9.12).

What it shows comes from ``library.playlists.copies.list``: the view adds no state of its own.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any, Final

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.playlist_contract import Document
from beatneat.application.playlist_copy_state import SONGS_NAMED
from beatneat.db.engine import SessionFactory
from beatneat.messages import display_date, display_time
from beatneat.ui import review_messages as words
from beatneat.ui.playlist_arrange_history import CHOICES
from beatneat.ui.playlist_arrange_model import notice_text, notice_words, playlist_words
from beatneat.ui.playlist_builder_parts import note
from beatneat.ui.playlist_picker import words_over
from beatneat.ui.table_fit import TableFit, fit_table
from beatneat.ui.table_widgets import remember_table_layout
from beatneat.ui.tool_action_bar import set_kind
from beatneat.ui.wrapping_row import WrappingRowLayout

_COLUMNS: Final = (
    words.LISTS_PLAYLIST,
    words.LISTS_COPIES_COPY,
    words.LISTS_COPIES_NIGHT,
    words.LISTS_COPIES_LAST,
)
_FIT: Final = TableFit(elastic={0: 12.0, 1: 14.0, 3: 14.0}, weights={0: 2.0, 1: 3.0, 3: 3.0})
_ENDS: Final = {
    "renewed": words.LISTS_COPIES_RENEWED,
    "current": words.LISTS_COPIES_SAME,
    "left": words.LISTS_COPIES_LEFT,
    "kept": words.LISTS_COPIES_KEPT,
    "failed": words.LISTS_COPIES_FAILED,
}
_PROGRAMS: Final = {"kodi": "Kodi", "navidrome": "Navidrome", "jriver": "JRiver"}


def _when(moment: object) -> str:
    try:
        found = datetime.fromisoformat(str(moment)).astimezone()
    except ValueError:
        return ""
    return f"{display_date(found)} {display_time(found)}"


def copy_words(copy: Mapping[str, Any]) -> str:
    """The copy with its program, and the device when there is one."""

    program = _PROGRAMS.get(str(copy["program"]), str(copy["program"]))
    if copy.get("device"):
        program = f"{program} ({copy['device']})"
    return words.LISTS_COPIES_IN(name=str(copy["name"]), program=program)


def copy_ended(copy: Mapping[str, Any]) -> str:
    """How the last renewal ended, in a few words for the table."""

    if copy["open"] is not None:
        return words.LISTS_COPIES_FAILED()
    if copy["every_night"] and copy["blocked"] is not None:
        return words.LISTS_COPIES_KEPT()
    if (last := copy["last"]) is None:
        return ""
    end = _ENDS.get(str(last["status"]))
    ended = str(last["status"]) if end is None else end()
    return f"{ended} · {_when(last['at'])}"


def last_words(copy: Mapping[str, Any]) -> str:
    """What became of this copy: what stopped, why it waits, or what the last renewal did."""

    chosen = [words.LISTS_COPIES_BY_APP()] if copy["by_app"] else []
    if copy["open"] is not None:
        return " ".join([playlist_words(copy["open"]["message"]), *chosen])
    if copy["every_night"] and copy["blocked"] is not None:
        return " ".join([notice_text(copy["blocked"]), *chosen])
    last = copy["last"]
    if last is None:
        return " ".join([words.LISTS_COPIES_WRITTEN(when=_when(copy["written_at"])), *chosen])
    if last["code"]:
        notice = {"code": last["code"], "reason": last["message"], "help": last["help"]}
        reason, helps = notice_words(notice)
        parts = [reason, _songs(last), helps]
    elif last["status"] == "renewed":
        parts = [words.LISTS_COPIES_WITH(n=last["written"])]
        if last["left_out"]:
            parts += [words.LISTS_COPIES_WITHOUT(n=last["left_out"]), _songs(last)]
        parts.append(words.LISTS_COPIES_UNDO())
    elif last["status"] == "current":
        parts = [words.LISTS_COPIES_CURRENT()]
        if last["left_out"]:
            parts += [words.LISTS_COPIES_WITHOUT(n=last["left_out"]), _songs(last)]
    else:
        parts = [playlist_words(text) for text in (last["message"], last["help"]) if text]
    return " ".join(part for part in (*parts, *chosen) if part)


def _songs(last: Mapping[str, Any]) -> str:
    names = last["songs"]
    if not names:
        return ""
    more = len(names) >= SONGS_NAMED and last["left_out"] > len(names)
    text = words.LISTS_COPIES_SONGS_MORE if more else words.LISTS_COPIES_SONGS
    return text(names=", ".join(map(str, names)))


def schedule_words(listed: Mapping[str, Any]) -> str:
    """When BeatNeat last renewed copies, what it did, and when it does so next."""

    hours, ran = listed["schedule"], listed["last_run"]
    parts = [words.LISTS_COPIES_ABOUT(start=hours["start"], end=hours["end"])]
    if ran is not None:
        stayed = ran["left"] + ran["kept"] + ran["failed"]
        parts.append(words.LISTS_COPIES_RAN(when=_when(ran["at"])))
        parts += [
            text(n=count)
            for text, count in (
                (words.LISTS_COPIES_COUNT_RENEWED, ran["renewed"]),
                (words.LISTS_COPIES_COUNT_SAME, ran["current"]),
                (words.LISTS_COPIES_COUNT_STAYED, stayed),
            )
            if count
        ]
    if listed["next_at"] is None:
        parts.append(words.LISTS_COPIES_NONE_ON())
    else:
        if ran is None:
            parts.append(words.LISTS_COPIES_NO_TIME())
        parts.append(words.LISTS_COPIES_NEXT(when=_when(listed["next_at"])))
    return " ".join(parts)


class NightlyCopiesView(QWidget):
    """``chosen``: the ID of a copy, and whether the person wants it renewed every night.
    ``decided``: a change that stopped while it wrote a copy, and what to do about it."""

    chosen = Signal(str, bool)
    decided = Signal(object, str)

    def __init__(self, factory: SessionFactory | None = None) -> None:
        super().__init__()
        self.setObjectName("playlistCopies")
        self.copies: list[Document] = []
        self._ready = True
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        self.lost = note(words.LISTS_COPIES_LOST())
        self.lost.hide()
        column.addWidget(self.lost)
        self.schedule = note()
        column.addWidget(self.schedule)
        self.table = QTableWidget(0, len(_COLUMNS))
        self.table.setObjectName("playlistCopiesTable")
        self.table.setAccessibleName(words.LISTS_COPIES_LIST())
        self.table.setHorizontalHeaderLabels([name() for name in _COLUMNS])
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().hide()
        self.table.setMinimumHeight(200)
        width = self.table.fontMetrics().horizontalAdvance
        night = (words.LISTS_COPIES_NIGHT, words.LISTS_COPIES_ON, words.LISTS_COPIES_OFF)
        self.table.setColumnWidth(2, max(width(text()) for text in night) + 32)
        fit_table(self.table, _FIT)
        remember_table_layout(self.table, factory, "playlist-copies")
        self.empty = words_over(self.table)
        column.addWidget(self.table, 1)
        self.every_night = QCheckBox(words.LISTS_COPIES_TICK())
        self.every_night.setObjectName("playlistCopyEveryNight")
        self.every_night.clicked.connect(self._choose)
        column.addWidget(self.every_night)
        self.detail = note()
        column.addWidget(self.detail)
        self.decision = QWidget()
        row = WrappingRowLayout(self.decision)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.ways: dict[str, QPushButton] = {}
        for choice in ("continue", "put_back"):
            way = QPushButton(CHOICES[choice][0]())
            way.setObjectName(f"playlistCopy_{choice}")
            way.setProperty("actionIcon", "none")
            set_kind(way, "write")
            way.clicked.connect(lambda _on=False, choice=choice: self._decide(choice))
            row.addWidget(way)
            self.ways[choice] = way
        column.addWidget(self.decision)
        self.table.itemSelectionChanged.connect(self.follow)
        self.follow()

    @property
    def current(self) -> Document | None:
        row = self.table.currentRow()
        selected = bool(self.table.selectedItems())
        return self.copies[row] if selected and 0 <= row < len(self.copies) else None

    def show_copies(self, listed: Mapping[str, Any] | None, problem: str = "") -> None:
        """``None``: they could not be read, which is not the same as none."""

        before = self.current
        self.copies = [] if listed is None else list(listed["copies"])
        self.table.setRowCount(0)
        self.table.setRowCount(len(self.copies))
        for row, copy in enumerate(self.copies):
            on = words.LISTS_COPIES_ON if copy["every_night"] else words.LISTS_COPIES_OFF
            for column, text in enumerate(
                (str(copy["playlist_name"]), copy_words(copy), on(), copy_ended(copy))
            ):
                item = QTableWidgetItem(text)
                item.setToolTip(last_words(copy) if column == 3 else text)
                self.table.setItem(row, column, item)
            if before is not None and before["copy_id"] == copy["copy_id"]:
                self.table.selectRow(row)
        self.schedule.setText("" if listed is None else schedule_words(listed))
        self.schedule.setVisible(listed is not None)
        self.lost.setVisible(listed is not None and bool(listed.get("unreadable")))
        self.empty.setVisible(not self.copies)
        self.empty.setText(
            f"{words.LISTS_COPIES_NOT_READ()} {problem}".strip()
            if listed is None
            else words.LISTS_COPIES_EMPTY()
        )
        self.follow()

    def set_ready(self, ready: bool) -> None:
        self._ready = ready
        self.follow()

    def follow(self) -> None:
        """Show what is saved about the chosen copy."""

        copy = self.current
        self.every_night.setChecked(copy is not None and bool(copy["every_night"]))
        self.every_night.setEnabled(copy is not None and self._ready)
        self.every_night.setVisible(bool(self.copies))
        self.detail.setVisible(bool(self.copies))
        self.detail.setText(words.LISTS_COPIES_PICK() if copy is None else last_words(copy))
        stopped = None if copy is None else copy["open"]
        self.decision.setVisible(stopped is not None)
        for choice, way in self.ways.items():
            way.setVisible(stopped is not None and choice in stopped["choices"])
            way.setEnabled(self._ready)

    def _choose(self, on: bool) -> None:
        copy = self.current
        if copy is not None:
            self.chosen.emit(str(copy["copy_id"]), on)

    def _decide(self, choice: str) -> None:
        copy = self.current
        if copy is not None and copy["open"] is not None:
            self.decided.emit(copy["open"], choice)


__all__ = ["NightlyCopiesView", "copy_ended", "copy_words", "last_words", "schedule_words"]
