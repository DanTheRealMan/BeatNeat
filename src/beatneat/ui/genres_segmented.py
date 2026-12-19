"""A row of exclusive choices drawn as one control, for the Genre explorer's switches."""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QButtonGroup, QHBoxLayout, QPushButton, QWidget

from beatneat.ui.segment_width import keep_room_for_checked_words


class Segmented(QWidget):
    """A row of exclusive choices drawn as one control (Counts | Share, Families | Styles)."""

    changed = Signal(str)

    def __init__(
        self,
        name: str,
        label: str,
        choices: Sequence[tuple[str, str]] = (),
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("genresSegmented")
        self.setProperty("segmentName", name)
        self.setAccessibleName(label)
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(0)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._group.idClicked.connect(self._clicked)
        self._values: list[str] = []
        self.set_choices(choices)

    def set_choices(self, choices: Sequence[tuple[str, str]]) -> None:
        if [value for value, _text in choices] == self._values:
            return
        current = self.value() if self._values else ""
        for button in self._group.buttons():
            self._group.removeButton(button)
            self._layout.removeWidget(button)
            button.hide()
            button.setParent(None)
            button.deleteLater()
        self._values = [value for value, _text in choices]
        for index, (value, text) in enumerate(choices):
            button = QPushButton(text)
            button.setObjectName(f"{self.property('segmentName')}_{value}")
            button.setCheckable(True)
            button.setProperty(
                "position",
                "only"
                if len(choices) == 1
                else "first"
                if index == 0
                else "last"
                if index == len(choices) - 1
                else "middle",
            )
            button.setAccessibleName(f"{self.accessibleName()}: {text}")
            # Its words turn bold when checked: room for them (padding 10 px each side).
            keep_room_for_checked_words(button, 20)
            self._group.addButton(button, index)
            self._layout.addWidget(button)
        if self._values:
            self.set_value(current if current in self._values else self._values[0], quiet=True)
        self.setVisible(len(self._values) > 1)

    def _clicked(self, index: int) -> None:
        if 0 <= index < len(self._values):
            self.changed.emit(self._values[index])

    def value(self) -> str:
        index = self._group.checkedId()
        return self._values[index] if 0 <= index < len(self._values) else ""

    def values(self) -> list[str]:
        return list(self._values)

    def set_value(self, value: str, *, quiet: bool = False) -> None:
        if value not in self._values:
            return
        button = self._group.button(self._values.index(value))
        if button is None or (button.isChecked() and quiet):
            return
        changed = not button.isChecked()
        button.setChecked(True)
        if changed and not quiet:
            self.changed.emit(value)

    # The combo box's words, so the reads ask the same way for either control.
    def currentData(self) -> str:
        return self.value()

    def findData(self, value: str) -> int:
        return self._values.index(value) if value in self._values else -1

    def setCurrentIndex(self, index: int) -> None:
        if 0 <= index < len(self._values):
            self.set_value(self._values[index])

    def button(self, value: str) -> QPushButton | None:
        if value not in self._values:
            return None
        found = self._group.button(self._values.index(value))
        return found if isinstance(found, QPushButton) else None


__all__ = ["Segmented"]
