"""The result card of a tool whose results are decided in Review (0.9.9).

Research and Check matched tracks against MusicBrainz end the same way: what they found waits in
Review. The card says how many proposals wait there, sums up what they change in a small table,
and has the one button that opens them. It holds words only; its page decides what they are.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Final

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QGridLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from beatneat.application.job_progress import duration_left_text
from beatneat.messages import Message, display_number, viewing_draft
from beatneat.ui import review_messages as words
from beatneat.ui.home_decisions import duration_text
from beatneat.ui.theme_restyle import restyle
from beatneat.ui.tool_shell import bind_enter
from beatneat.ui.wrapping_row import WrappingRowLayout

FIELD_NAMES: Final[Mapping[str, Message]] = {
    "title": words.HANDOFF_TITLES,
    "artist": words.HANDOFF_ARTISTS,
    "album": words.HANDOFF_ALBUMS,
    "date": words.HANDOFF_DATES,
}


def change_rows(changes: Iterable[tuple[str, int, str, str]]) -> list[tuple[str, ...]]:
    """The card's small table from (field, tracks, a current value, its proposed value)."""

    known = [change for change in changes if change[0] in FIELD_NAMES]
    if not known:
        return []
    return [
        (words.HANDOFF_WHAT(), words.HANDOFF_TRACKS(), words.HANDOFF_EXAMPLE()),
        *(
            (
                FIELD_NAMES[field](),
                display_number(tracks),
                words.TOOL_PAGE_CHANGE(now=current, after=proposed) if current else proposed,
            )
            for field, tracks, current, proposed in known
        ),
    ]


def time_text(seconds: float) -> str:
    """'about 12 min', 'under a minute'."""

    if viewing_draft():
        return words.HOME_UNDER_MINUTE() if seconds < 60 else duration_text(seconds)
    return duration_left_text(seconds).removesuffix(" left")


def _label(style: str = "", *, wrap: bool = True) -> QLabel:
    label = QLabel()
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(wrap)
    if style:
        label.setProperty("typeStyle", style)
    return label


def set_kind(button: QPushButton, kind: str) -> None:
    """Make ``button`` the page's main button ("primary") or an ordinary one ("")."""

    if (button.property("kind") or "") != kind:
        button.setProperty("kind", kind)
        restyle(button)


class ReviewHandoffCard(QFrame):
    """ "23 proposals wait in Review", what they change, and Open 23 in Review."""

    open_requested = Signal()

    def __init__(self) -> None:
        super().__init__()
        # The tool pages' plain card (the pane beside a table has the same look).
        self.setObjectName("toolPageWhy")
        column = QVBoxLayout(self)
        column.setContentsMargins(16, 12, 16, 12)
        column.setSpacing(8)
        self.title_label = _label("title")
        self.title_label.setObjectName("reviewHandoffTitle")
        column.addWidget(self.title_label)
        self.note_label = _label()
        self.note_label.setObjectName("toolPageNote")
        column.addWidget(self.note_label)
        self._table = QGridLayout()
        self._table.setContentsMargins(0, 4, 0, 4)
        self._table.setHorizontalSpacing(24)
        self._table.setVerticalSpacing(4)
        column.addLayout(self._table)
        self._cells: list[QLabel] = []
        self._columns = 1
        self.left_label = _label("caption")
        self.left_label.setObjectName("reviewHandoffLeft")
        column.addWidget(self.left_label)
        self._extra = QVBoxLayout()
        self._extra.setContentsMargins(0, 0, 0, 0)
        column.addLayout(self._extra)
        self._foot = WrappingRowLayout()
        self._foot.setSpacing(12)
        self.open_button = QPushButton()
        self.open_button.setObjectName("reviewHandoffButton")
        self.open_button.setProperty("actionIcon", "none")
        self.open_button.setProperty("kind", "primary")
        self.open_button.setToolTip(words.HANDOFF_OPEN_TIP())
        self.open_button.clicked.connect(self.open_requested)
        bind_enter(self.open_button)
        self._foot.addWidget(self.open_button)
        self.hint_label = _label("caption")
        self.hint_label.setObjectName("reviewHandoffHint")
        self._foot.addWidget(self.hint_label)
        column.addLayout(self._foot)
        self.waiting = 0
        self.show_result("", "")
        self.hide()

    def add_action(self, button: QPushButton) -> None:
        """A second button beside Open in Review."""

        bind_enter(button)
        self._foot.addWidget(button)

    def add_part(self, part: QWidget) -> None:
        """Something of the tool's own above the buttons."""

        self._extra.addWidget(part)

    def show_result(
        self,
        title: str,
        note: str,
        *,
        waiting: int = 0,
        rows: Sequence[Sequence[str]] = (),
        left: str = "",
        hint: str = "",
    ) -> None:
        """Say what was found. ``waiting`` proposals can be opened in Review (none: no button);
        ``rows`` is the small table, its headings first."""

        self.waiting = waiting
        self.title_label.setText(title)
        self.note_label.setText(note)
        self.note_label.setVisible(bool(note))
        self._show_rows(rows)
        self.left_label.setText(left)
        self.left_label.setVisible(bool(left))
        self.hint_label.setText(hint)
        self.hint_label.setVisible(bool(hint and waiting))
        self.set_opening(False)

    def set_opening(self, opening: bool) -> None:
        """The button while the page looks up which tracks to open."""

        text = words.HANDOFF_OPENING() if opening else words.HANDOFF_OPEN(n=self.waiting)
        self.open_button.setText(text)
        self.open_button.setAccessibleName(text)
        self.open_button.setEnabled(not opening)
        self.open_button.setVisible(self.waiting > 0)

    def set_primary(self, primary: bool) -> None:
        set_kind(self.open_button, "primary" if primary else "")

    def table_text(self) -> list[list[str]]:
        """The small table's words, row by row."""

        texts = [cell.text() for cell in self._cells]
        return [
            texts[start : start + self._columns] for start in range(0, len(texts), self._columns)
        ]

    def _show_rows(self, rows: Sequence[Sequence[str]]) -> None:
        if rows and [list(row) for row in rows] == self.table_text():
            return
        for cell in self._cells:
            self._table.removeWidget(cell)
            cell.hide()
            cell.setParent(None)
            cell.deleteLater()
        self._cells = []
        for line, row in enumerate(rows):
            for column, text in enumerate(row):
                last = column == len(row) - 1
                cell = _label("label" if line == 0 else "", wrap=last)
                cell.setText(text)
                cell.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
                self._table.addWidget(cell, line, column)
                self._cells.append(cell)
        if rows:
            self._columns = len(rows[0])
            self._table.setColumnStretch(self._columns - 1, 1)


__all__ = ["ReviewHandoffCard", "change_rows", "set_kind", "time_text"]
