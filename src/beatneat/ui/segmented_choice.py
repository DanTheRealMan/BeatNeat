"""A switch between a few choices of which exactly one holds: "Rules | Selected tracks | M3U file".

0.9.9: the tool pages with their own body share it. It looks like the switches of the Albums view
(their style rules ask for ``segment="true"``). A choice can be off; its tooltip and its spoken
description then say why.
"""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QResizeEvent, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QHBoxLayout,
    QLayout,
    QPushButton,
    QSizePolicy,
    QWidget,
)

from beatneat.ui.segment_width import keep_room_for_checked_words


class _Option(QStandardItem):
    """A menu command also usable by existing keyboard and shortcut routes."""

    def __init__(self, menu: QComboBox, label: str, key: str) -> None:
        super().__init__(label)
        self.menu = menu
        self.setData(key, Qt.ItemDataRole.UserRole)

    def click(self) -> None:
        if self.isEnabled() and self.menu.isEnabled():
            self.menu.setCurrentIndex(self.row())

    def setFocus(self) -> None:
        self.menu.setFocus()


class SourceChoice(QComboBox):
    """A fixed list. Refreshing the count or restoring a draft never edits it."""

    chosen = Signal(str)

    def __init__(self, name: str, choices: Sequence[tuple[str, str]]) -> None:
        super().__init__()
        self.setAccessibleName(name)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        model = QStandardItemModel(self)
        self.setModel(model)
        self.buttons = {key: _Option(self, label, key) for key, label in choices}
        for item in self.buttons.values():
            model.appendRow(item)
        self.currentIndexChanged.connect(lambda _: self.chosen.emit(self.value()))

    def value(self) -> str:
        return str(self.currentData())

    def set_value(self, value: str) -> None:
        with QSignalBlocker(self):
            self.setCurrentIndex(self.findData(value))

    def set_words(self, value: str, words: str) -> None:
        self.buttons[value].setText(words)

    def set_choice_off(self, value: str, reason: str) -> None:
        item = self.buttons[value]
        item.setEnabled(not reason)
        item.setToolTip(reason)
        self.setAccessibleDescription(reason)
        self.setToolTip(reason)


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
        row = QHBoxLayout(self)
        row.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self.menu = QComboBox()
        self.menu.setAccessibleName(name)
        self.menu.setMinimumContentsLength(1)
        self.menu.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        row.addWidget(self.menu)
        self.menu.hide()
        self.menu.activated.connect(self._activated)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        for index, (value, words) in enumerate(choices):
            self.menu.addItem(words, value)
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
            button.clicked.connect(lambda _checked=False, chosen=value: self._choose(chosen))
            self._group.addButton(button)
            self.buttons[value] = button
            self.set_words(value, words)
            row.addWidget(button)
        if choices:
            self.set_value(choices[0][0])

    def _activated(self, index: int) -> None:
        key = str(self.menu.itemData(index))
        if key != self.value():
            self._choose(key)

    def _choose(self, key: str) -> None:
        self.set_value(key)
        self.chosen.emit(key)

    def sizeHint(self) -> QSize:
        sizes = [b.sizeHint().expandedTo(b.minimumSize()) for b in self.buttons.values()]
        margins = self.contentsMargins()
        return QSize(
            sum(s.width() for s in sizes) + margins.left() + margins.right(),
            max([self.menu.sizeHint().height(), *(s.height() for s in sizes)])
            + margins.top()
            + margins.bottom(),
        )

    def minimumSizeHint(self) -> QSize:
        return self.menu.minimumSizeHint()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._fit()

    def _fit(self) -> None:
        narrow = self.width() < self.sizeHint().width()
        if narrow == self.menu.isHidden():
            focused = any(b.hasFocus() for b in self.buttons.values()) or self.menu.hasFocus()
            self.menu.setVisible(narrow)
            for button in self.buttons.values():
                button.setVisible(not narrow)
            if focused:
                (self.menu if narrow else self.buttons[self.value()]).setFocus()

    def value(self) -> str:
        return next((value for value, button in self.buttons.items() if button.isChecked()), "")

    def set_value(self, value: str) -> None:
        self.buttons[value].setChecked(True)
        self.menu.setCurrentIndex(self.menu.findData(value))

    def set_words(self, value: str, words: str) -> None:
        button = self.buttons[value]
        plain = words.replace("&", "&&")
        if button.text() != plain:
            button.setText(plain)
            button.setAccessibleName(words)
            # Its words turn bold while it holds: room for them (14 px of padding each side).
            keep_room_for_checked_words(button, 28)
            self.menu.setItemText(self.menu.findData(value), words)
            self.updateGeometry()
            if self.isVisible():
                self._fit()

    def set_choice_off(self, value: str, reason: str) -> None:
        """Turn a choice off and say why; no reason turns it on again."""

        button = self.buttons[value]
        model = self.menu.model()
        if isinstance(model, QStandardItemModel):
            item = model.item(self.menu.findData(value))
            item.setEnabled(not reason)
            item.setToolTip(reason)
        button.setEnabled(not reason)
        button.setToolTip(reason)
        button.setAccessibleDescription(reason)


__all__ = ["SegmentedChoice", "SourceChoice"]
