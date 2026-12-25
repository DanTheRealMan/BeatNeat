"""A switch between a few choices of which exactly one holds: "Rules | Selected tracks | M3U file".

0.9.9: the tool pages with their own body share it. It looks like the switches of the Albums view
(their style rules ask for ``segment="true"``). A choice can be off; its tooltip and its spoken
description then say why.
"""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QButtonGroup, QPushButton, QWidget

from beatneat.ui.segment_width import keep_room_for_checked_words
from beatneat.ui.wrapping_row import WrappingRowLayout


class SegmentedChoice(QWidget):
    """``chosen`` reports a choice the person made; ``set_value`` says nothing."""

    chosen = Signal(str)

    def __init__(self, name: str, choices: Sequence[tuple[str, str]]) -> None:
        """``choices`` are (value, words); the first one holds at the start."""

        super().__init__()
        self.setAccessibleName(name)
        self.buttons: dict[str, QPushButton] = {}
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        row = WrappingRowLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        for index, (value, words) in enumerate(choices):
            button = QPushButton()
            button.setProperty("segment", True)
            if index == 0:
                button.setProperty("segmentPosition", "first")
            elif index == len(choices) - 1:
                button.setProperty("segmentPosition", "last")
            button.setProperty("actionIcon", "none")
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setAutoDefault(False)
            button.clicked.connect(lambda _checked=False, chosen=value: self.chosen.emit(chosen))
            self._group.addButton(button)
            self.buttons[value] = button
            self.set_words(value, words)
            row.addWidget(button)
        if choices:
            self.buttons[choices[0][0]].setChecked(True)

    def value(self) -> str:
        return next((value for value, button in self.buttons.items() if button.isChecked()), "")

    def set_value(self, value: str) -> None:
        self.buttons[value].setChecked(True)

    def set_words(self, value: str, words: str) -> None:
        button = self.buttons[value]
        plain = words.replace("&", "&&")
        if button.text() != plain:
            button.setText(plain)
            button.setAccessibleName(words)
            # Its words turn bold while it holds: room for them (14 px of padding each side).
            keep_room_for_checked_words(button, 28)

    def set_choice_off(self, value: str, reason: str) -> None:
        """Turn a choice off and say why; no reason turns it on again."""

        button = self.buttons[value]
        button.setEnabled(not reason)
        button.setToolTip(reason)
        button.setAccessibleDescription(reason)


__all__ = ["SegmentedChoice"]
