"""A row of exclusive choices drawn as one control, for the Genre explorer's switches."""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFocusEvent
from PySide6.QtWidgets import QButtonGroup, QHBoxLayout, QPushButton, QWidget

from beatneat.ui.focus_order import leave_arrows_to_page, one_tab_stop
from beatneat.ui.page_parts import show_part
from beatneat.ui.segment_width import keep_room_for_checked_words


class _OwnStop(QPushButton):
    """A choice that Tab reaches whether it holds or not. Qt takes the Tab stop from the others of
    a group as soon as one of them has the focus."""

    def focusInEvent(self, event: QFocusEvent) -> None:
        super().focusInEvent(event)
        group = self.group()
        for button in () if group is None else group.buttons():
            button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)


class Segmented(QWidget):
    """A row of exclusive choices drawn as one control (Counts | Share, Families | Styles).

    ``arrows_choose=False`` is for a choice that is a decision (Keep | Remove): no arrow key makes
    it, Tab reaches each part, and Space or a click chooses."""

    changed = Signal(str)

    def __init__(
        self,
        name: str,
        label: str,
        choices: Sequence[tuple[str, str]] = (),
        parent: QWidget | None = None,
        *,
        arrows_choose: bool = True,
    ) -> None:
        super().__init__(parent)
        self._arrows_choose = arrows_choose
        self.setObjectName("genresSegmented")
        self.setProperty("segmentName", name)
        self.setAccessibleName(label)
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(0)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._group.idClicked.connect(self._clicked)
        if arrows_choose:  # Tab reaches the choice that holds, also after the page changed it
            self._group.buttonToggled.connect(lambda _b, _on: one_tab_stop(self._group.buttons()))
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
            button = QPushButton(text) if self._arrows_choose else _OwnStop(text)
            if not self._arrows_choose:
                leave_arrows_to_page(button)
            button.setObjectName(f"{self.property('segmentName')}_{value}")
            button.setCheckable(True)
            button.setAutoExclusive(True)  # to a screen reader: one of these, not a tick box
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
        show_part(self, len(self._values) > 1)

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
