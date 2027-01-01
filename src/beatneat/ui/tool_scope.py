"""What a tool checks: the scope cards and the line that says how much that is (0.9.9)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QButtonGroup, QFrame, QLabel, QRadioButton, QVBoxLayout, QWidget

from beatneat.messages import display_number
from beatneat.ui import review_messages as labels
from beatneat.ui.focus_order import one_tab_stop
from beatneat.ui.page_parts import show_part
from beatneat.ui.theme_restyle import restyle
from beatneat.ui.wrapping_row import EqualColumnsLayout


@dataclass(frozen=True, slots=True)
class ScopeChoice:
    """One card: what is checked, in a few words, and what that means."""

    value: str
    title: str
    note: str = ""


class _Card(QFrame):
    """A radio button with its note; a click anywhere on the card chooses it."""

    def __init__(self, choice: ScopeChoice) -> None:
        super().__init__()
        self.setObjectName("toolPageScopeCard")
        self.choice = choice
        column = QVBoxLayout(self)
        column.setContentsMargins(12, 10, 12, 10)
        column.setSpacing(2)
        self.button = QRadioButton(choice.title.replace("&", "&&"))
        self.button.setObjectName("toolPageScopeButton")
        column.addWidget(self.button)
        self.note = QLabel(choice.note)
        self.note.setObjectName("toolPageScopeNote")
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        self.note.setWordWrap(True)
        column.addWidget(self.note)
        show_part(self.note, bool(choice.note))
        column.addStretch(1)
        self.button.toggled.connect(self._show_chosen)
        self.set_count(None)

    def set_count(self, count: int | None) -> None:
        note = self.choice.note
        if count is not None:
            note = " · ".join(part for part in (display_number(count), note) if part)
        self.note.setText(note)
        self.note.setVisible(bool(note))
        self.button.setAccessibleDescription(note)

    def _show_chosen(self, chosen: bool) -> None:
        self.setProperty("chosen", chosen)
        restyle(self)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(
            event.position().toPoint()
        ):
            self.button.setFocus(Qt.FocusReason.MouseFocusReason)
            self.button.click()
        super().mouseReleaseEvent(event)


class ScopeCards(QWidget):
    """The things a tool can check, as cards; one can be chosen.

    Nothing is chosen until the person chooses (or the page sets a value it can explain, such as
    the folder the tool was opened for): ``value()`` is "" and the page keeps Check off."""

    changed = Signal(str)

    def __init__(self, choices: Sequence[ScopeChoice] = ()) -> None:
        super().__init__()
        self.setObjectName("toolPageScopeCards")
        self.setAccessibleName(labels.TOOL_PAGE_SCOPES())
        self.cards: dict[str, _Card] = {}
        self._group = QButtonGroup(self)
        self._group.buttonToggled.connect(lambda _button, _chosen: self._one_stop())
        self._layout = EqualColumnsLayout(self, minimum=180)
        self._layout.setSpacing(8)
        self.set_choices(choices)

    def set_choices(self, choices: Sequence[ScopeChoice]) -> None:
        for card in self.cards.values():
            self._group.removeButton(card.button)
            self._layout.removeWidget(card)
            card.hide()
            card.setParent(None)
            card.deleteLater()
        self.cards = {}
        for choice in choices:
            card = _Card(choice)
            card.button.clicked.connect(
                lambda _checked=False, value=choice.value: self.changed.emit(value)
            )
            self._group.addButton(card.button)
            self._layout.addWidget(card)
            self.cards[choice.value] = card
        self._one_stop()
        show_part(self, bool(self.cards))

    def _one_stop(self) -> None:
        one_tab_stop(card.button for card in self.cards.values())

    def set_counts(self, counts: Mapping[str, int]) -> None:
        """How many items each card covers (a value left out shows no number)."""

        for value, card in self.cards.items():
            card.set_count(counts.get(value))

    def value(self) -> str:
        return next((value for value, card in self.cards.items() if card.button.isChecked()), "")

    def set_value(self, value: str) -> None:
        card = self.cards.get(value)
        if card is not None and not card.button.isChecked():
            card.button.setChecked(True)
            self.changed.emit(value)


class SongScope(ScopeCards):
    """An immutable choice beside the usual Library scope, only when songs were named."""

    def __init__(self) -> None:
        super().__init__()
        self.setAccessibleName(labels.INTEGRITY_CHECK_SELECTED())
        self._paths: tuple[Path, ...] = ()

    def offer(self, paths: tuple[Path, ...]) -> None:
        self._paths = paths
        self.set_choices(
            [
                ScopeChoice("selected", labels.LIBRARY_SCOPE_NAMED(count=len(paths))),
                ScopeChoice("all", labels.AUDIO_LEVEL_LIBRARY()),
            ]
            if paths
            else []
        )
        if paths:
            self.set_value("selected")
        else:
            self.changed.emit("")

    @property
    def paths(self) -> tuple[Path, ...]:
        return self._paths if self.value() == "selected" else ()

    def describe(self, library: str, selected: str | None = None) -> str:
        """Use the selected card's own title unless the page has a more specific sentence."""
        if not self.paths:
            return library
        return self.cards["selected"].choice.title if selected is None else selected


class CoverageLine(QLabel):
    """What the chosen scope covers, before anything is read: "2,410 files · about 3 min"."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("toolPageCoverage")
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setWordWrap(True)
        self.hide()

    def show_text(self, text: str) -> None:
        self.setText(text)
        self.setAccessibleName(text)
        show_part(self, bool(text))


__all__ = ["CoverageLine", "ScopeCards", "ScopeChoice"]
