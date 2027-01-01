"""Bounded, keyboard-operated suggestions over a prepared local snapshot."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QEvent, QModelIndex, QObject, QStringListModel, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QLineEdit

from beatneat.ui.local_choices import ChoiceCompleter, Listed, Names, best_rows
from beatneat.ui.local_choices import folded as folded


@dataclass(frozen=True, slots=True)
class Suggestion:
    key: str
    value: str
    label: str
    search: str


def narrow(items: tuple[Suggestion, ...], text: str) -> list[Suggestion]:
    typed = text.strip()
    term = folded(typed)
    found = best_rows(
        # An exact identifier counts like a name, although other words are searched as well.
        Names([(term if item.value == typed else item.search, item) for item in items]),
        typed,
        30,
        lambda row: row[1].value,
    )
    return [item for _place, (_name, item) in found]


class Suggestions(QObject):
    """For a field that names an existing thing, such as an artist in Plex or a receipt."""

    def __init__(self, edit: QLineEdit) -> None:
        super().__init__(edit)
        self.edit = edit
        self.enabled = True
        self.items: tuple[Suggestion, ...] = ()
        self.matches: list[Suggestion] = []
        self.model = QStringListModel(self)
        # What the open list answers, also when the cursor has moved on since.
        self.typed = ""
        self.completer = ChoiceCompleter(edit, self._listed, lambda: self.typed)
        self.completer.setModel(self.model)
        self.completer.setWidget(edit)
        self.completer.activated[QModelIndex].connect(self._picked)  # type: ignore[index]
        popup = self.completer.popup()
        if popup is None:
            raise RuntimeError("Missing completion popup")
        self.popup = popup
        edit.installEventFilter(self)
        edit.textEdited.connect(self.suggest)

    def term(self) -> str:
        return self.edit.text()

    def suggest(self) -> None:
        if not self.enabled:
            return
        self.typed = self.term()
        self.matches = narrow(self.items, self.typed)
        popup = self.popup
        if not self.matches:
            popup.hide()
            return
        self.model.setStringList([item.label for item in self.matches])
        self.completer.offer()
        self.completer.preselect()

    def _listed(self) -> list[Listed]:
        return [((item.value,), item.key) for item in self.matches]

    def _picked(self, index: QModelIndex) -> None:
        if self.enabled and index.isValid() and 0 <= index.row() < len(self.matches):
            self.accept(self.matches[index.row()])

    def accept(self, item: Suggestion) -> None:
        self.popup.hide()
        self.edit.setText(item.value)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if (
            isinstance(event, QKeyEvent)
            and event.type() == QEvent.Type.KeyPress
            and watched is self.edit
            and self.enabled
            and not self.popup.isVisible()
            and event.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up)
        ):
            self.suggest()
            return True
        return super().eventFilter(watched, event)
