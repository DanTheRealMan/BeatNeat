"""A search box that finds artists, albums and songs, grouped under those headings.

The answers stand below the box. Down goes into them, Up and Down move between them, Enter chooses
one and Esc goes back to the box. The section reads the library off the window thread
(``search_wanted``) and answers with ``set_matches``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Final

from PySide6.QtCore import QEvent, QObject, QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QHideEvent, QKeyEvent
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QLabel,
    QLineEdit,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from beatneat.domain.genre_fingerprints import FingerprintPin
from beatneat.ui import review_messages as msg
from beatneat.ui.genres_rows import RowButton, RowFacts, RowList
from beatneat.ui.search_clear import enable_search_clear

# The pause in the typing after which the library is searched.
SEARCH_PAUSE_MS: Final = 250
# How many artists, albums and songs the answers list, each.
MATCHES_SHOWN: Final = 5
_HEADINGS: Final = (("artists", "Artists"), ("albums", "Albums"), ("songs", "Songs"))


@dataclass(frozen=True, slots=True)
class MusicChoice:
    """One answer: what choosing it pins, its name, the muted words after it and its figure."""

    pin: FingerprintPin
    name: str
    detail: str = ""
    value: str = ""

    def spoken(self) -> str:
        return ", ".join(part for part in (self.name, self.detail, self.value) if part)


@dataclass(frozen=True, slots=True)
class MusicChoices:
    artists: tuple[MusicChoice, ...] = field(default=())
    albums: tuple[MusicChoice, ...] = field(default=())
    songs: tuple[MusicChoice, ...] = field(default=())

    @property
    def count(self) -> int:
        return len(self.artists) + len(self.albums) + len(self.songs)


class MusicSearch(QLineEdit):
    """The box. Its answers are a panel of the window, so they stand over the chart below."""

    search_wanted = Signal(str)
    chosen = Signal(object)

    def __init__(self, placeholder: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("genresMusicSearch")
        self.setPlaceholderText(placeholder)
        self.setToolTip(placeholder)
        self.setAccessibleName(placeholder)
        self.setAccessibleDescription(msg.GCARDS_DOWN())
        self.setMinimumWidth(240)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(SEARCH_PAUSE_MS)
        self._timer.timeout.connect(self._search)
        self.panel = QFrame(self)
        enable_search_clear(self, busy=lambda: self.panel.isVisible() or self._timer.isActive())
        self.panel.setObjectName("genresMusicAnswers")
        self.panel.setAccessibleName(msg.GCARDS_RESULTS())
        self.panel.hide()
        outer = QVBoxLayout(self.panel)
        outer.setContentsMargins(1, 1, 1, 1)
        self._scroll = QScrollArea()
        self._scroll.setObjectName("genresMusicAnswersScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        outer.addWidget(self._scroll)
        body = QWidget()
        body.setObjectName("genresMusicAnswersBody")
        self._body = QVBoxLayout(body)
        self._body.setContentsMargins(8, 6, 8, 8)
        self._body.setSpacing(2)
        self.note = QLabel()
        self.note.setObjectName("genresMusicNote")
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        self.note.setWordWrap(True)
        self._body.addWidget(self.note)
        self.headings: dict[str, QLabel] = {}
        self.lists: dict[str, RowList] = {}
        labels = {
            "artists": msg.GCARDS_ARTISTS,
            "albums": msg.GCARDS_ALBUMS,
            "songs": msg.GCARDS_SONGS,
        }
        for kind, words in _HEADINGS:
            heading = QLabel(labels[kind]())
            heading.setObjectName("genresMusicHeading")
            found = RowList(self._choose, f"genresMusic{words}")
            self.headings[kind], self.lists[kind] = heading, found
            self._body.addWidget(heading)
            self._body.addWidget(found)
        self._body.addStretch(1)
        self._scroll.setWidget(body)
        self._answered = ""
        self._asked = False  # whether an answer is still wanted: not after leaving the box
        self._enter_waits = False
        self.textEdited.connect(self._typed)
        self.textChanged.connect(self._changed)
        self.returnPressed.connect(self._choose_first)

    # -- asking -----------------------------------------------------------------------------------
    def wanted(self) -> str:
        return " ".join(self.text().split())

    def _typed(self, _text: str) -> None:
        self._enter_waits = False
        if self.wanted():
            self._timer.start()

    def _changed(self, _text: str) -> None:
        if not self.wanted():
            self._timer.stop()
            self.close_answers()

    def _search(self) -> None:
        text = self.wanted()
        if text:
            self._asked = True
            self._say(msg.GCARDS_SEARCHING(query=text))
            self.search_wanted.emit(text)

    def ask_again(self, text: str) -> None:
        """Search for ``text`` once more, in the box (after a search that failed)."""

        self.setText(text)
        self.setFocus()
        self._search()

    def _drop(self) -> None:
        """No answer is wanted any more: none opens the panel later."""

        self._timer.stop()
        self._asked = self._enter_waits = False
        self.panel.hide()

    def _say(self, words: str) -> None:
        """Only a line of words in the panel."""

        self._answered = ""
        self._show(MusicChoices(), words)

    # -- the answers ------------------------------------------------------------------------------
    def set_matches(self, text: str, found: MusicChoices) -> None:
        """The answers to ``text`` (dropped when the box asks for something else by now, or
        was left)."""

        if text != self.wanted() or not self._asked or not self.isVisible():
            return
        self._answered = text
        note = "" if found.count else msg.GCARDS_NOTHING(query=text)
        self._show(found, note)
        if self._enter_waits:
            self._choose_first()

    def fail(self) -> None:
        """The search failed; the section's own line says why."""

        self.close_answers()

    def _show(self, found: MusicChoices, note: str) -> None:
        self.note.setText(note)
        self.note.setAccessibleName(note)
        self.note.setVisible(bool(note))
        for kind, _words in _HEADINGS:
            choices: Sequence[MusicChoice] = getattr(found, kind)
            self.headings[kind].setVisible(bool(choices))
            self.lists[kind].setVisible(bool(choices))
            self.lists[kind].set_rows(
                [
                    RowFacts(
                        choice.name,
                        choice.detail,
                        choice.value,
                        choice.spoken(),
                        chosen=choice.pin,
                    )
                    for choice in choices
                ]
            )
        for row in self.rows():
            row.removeEventFilter(self)
            row.installEventFilter(self)
        self._open()

    def rows(self) -> list[RowButton]:
        """The answers in sight, from the first artist to the last song."""

        return [
            row
            for kind, _words in _HEADINGS
            if not self.lists[kind].isHidden()
            for row in self.lists[kind].findChildren(RowButton)
            if not row.isHidden()
        ]

    def _open(self) -> None:
        window = self.window()
        if self.panel.parentWidget() is not window:
            self.panel.setParent(window)
        corner = self.mapTo(window, QPoint(0, self.height() + 2))
        width = max(self.width(), 380)
        width = min(width, window.width() - 16)
        left = max(8, min(corner.x(), window.width() - width - 8))
        self.panel.setFixedWidth(width)
        self.panel.ensurePolished()
        body = self._scroll.widget()
        layout = body.layout() if body is not None else None
        if layout is None:
            return
        layout.activate()
        tall = layout.heightForWidth(width - 2) if layout.hasHeightForWidth() else 0
        tall = max(tall, layout.sizeHint().height()) + 4
        self.panel.setFixedHeight(max(40, min(tall, window.height() - corner.y() - 8)))
        self.panel.move(left, corner.y())
        self.panel.show()
        self.panel.raise_()

    def close_answers(self) -> None:
        self._answered = ""
        if self.panel.isAncestorOf(QApplication.focusWidget() or self):
            self.setFocus()
        self._drop()

    def _choose_first(self) -> None:
        text = self.wanted()
        if not text:
            return
        if self._answered != text:
            # Enter came before the answers: the first of them is chosen when they arrive.
            self._timer.stop()
            self._search()
            self._enter_waits = True
            return
        rows = self.rows()
        if rows:
            self._choose(rows[0].chosen())

    def _choose(self, pin: object) -> None:
        self.close_answers()
        self._timer.stop()
        self.clear()
        self.chosen.emit(pin)

    # -- the keyboard -----------------------------------------------------------------------------
    def keyPressEvent(self, event: QKeyEvent) -> None:
        if self.panel.isVisible():
            rows = self.rows()
            if event.key() == Qt.Key.Key_Down and rows:
                self._go(rows[0])
                event.accept()
                return
            if event.key() == Qt.Key.Key_Escape:
                self.close_answers()
                event.accept()
                return
        if event.key() == Qt.Key.Key_Escape and self._timer.isActive():
            self.close_answers()  # typed, and not searched for yet
            event.accept()
            return
        super().keyPressEvent(event)

    def _go(self, row: RowButton) -> None:
        row.setFocus(Qt.FocusReason.OtherFocusReason)
        self._scroll.ensureWidgetVisible(row, 0, 4)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if isinstance(watched, RowButton) and event.type() == QEvent.Type.FocusOut:
            QTimer.singleShot(0, self, self._left)
        if not isinstance(watched, RowButton) or not isinstance(event, QKeyEvent):
            return super().eventFilter(watched, event)
        if event.type() != QEvent.Type.KeyPress:
            return super().eventFilter(watched, event)
        rows = self.rows()
        place = rows.index(watched) if watched in rows else 0
        if event.key() == Qt.Key.Key_Down:
            self._go(rows[min(place + 1, len(rows) - 1)])
            return True
        if event.key() == Qt.Key.Key_Up:
            if place == 0:
                self.setFocus()
            else:
                self._go(rows[place - 1])
            return True
        if event.key() == Qt.Key.Key_Escape:
            self.close_answers()
            return True
        return super().eventFilter(watched, event)

    def focusOutEvent(self, event: object) -> None:
        super().focusOutEvent(event)  # type: ignore[arg-type]
        QTimer.singleShot(0, self, self._left)

    def _left(self) -> None:
        """The focus went elsewhere in the window: the answers close."""

        focus = QApplication.focusWidget()
        if focus is None or focus is self or self.panel.isAncestorOf(focus):
            return
        self._drop()

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)
        self._drop()


__all__ = ["MATCHES_SHOWN", "MusicChoice", "MusicChoices", "MusicSearch"]
