"""Show the same single choice as buttons or as a menu, according to measured widths."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QSize
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from beatneat.ui.wrapping_row import WrappingRowLayout


class ResponsiveChoice(QWidget):
    def __init__(
        self, caption: str, *, lines: int = 2, gap: int = 6, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.lines = lines
        self.prefer_menu = False
        self.buttons: dict[str, QPushButton] = {}
        self.reset_label = ""
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        self.strip = QWidget()
        self.row_layout = WrappingRowLayout(self.strip)
        self.row_layout.setContentsMargins(0, 0, 0, 0)
        self.row_layout.setSpacing(gap)
        column.addWidget(self.strip)
        self.short = QWidget()
        bar = QHBoxLayout(self.short)
        bar.setContentsMargins(0, 0, 0, 0)
        self.caption = QLabel(caption)
        bar.addWidget(self.caption)
        self.menu = QComboBox()
        self.menu.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.menu.setAccessibleName(caption)
        self.caption.setBuddy(self.menu)
        bar.addWidget(self.menu, 1)
        self.menu.activated.connect(self._activate)
        column.addWidget(self.short)
        self.short.hide()
        self.strip.installEventFilter(self)

    def _activate(self, index: int) -> None:
        key = self.menu.itemData(index)
        if key in self.buttons:
            self.buttons[key].click()
        elif key == "all" and self.reset_label:
            for button in self.buttons.values():
                if button.isChecked():
                    button.click()
                    break
        self.adapt()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.LayoutRequest and watched is self.strip:
            self.adapt()
        return super().eventFilter(watched, event)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self.adapt()

    def sizeHint(self) -> QSize:
        # The parent's next layout pass must still know the full row's natural width.
        hint = self.strip.sizeHint()
        return QSize(hint.width(), max(hint.height(), self.short.sizeHint().height()))

    def minimumSizeHint(self) -> QSize:
        return QSize(0, max(24, self.sizeHint().height()))

    def adapt(self) -> None:
        offered = [(key, b) for key, b in self.buttons.items() if not b.isHidden()]
        lines = 1
        used = 0
        for _, button in offered:
            width = button.sizeHint().width()
            if used and used + self.row_layout.spacing() + width > self.width():
                lines += 1
                used = 0
            used += width + (self.row_layout.spacing() if used else 0)
        short = self.prefer_menu or bool(self.lines and (lines > self.lines or used > self.width()))
        focused = QApplication.focusWidget()
        selected = next((key for key, b in offered if b.isChecked()), "all")
        if short:
            items = [(key, b.text().replace("&&", "&")) for key, b in offered]
            if self.reset_label:
                items.insert(0, ("all", self.reset_label))
            if items != [
                (self.menu.itemData(i), self.menu.itemText(i)) for i in range(self.menu.count())
            ]:
                self.menu.clear()
                for key, text in items:
                    self.menu.addItem(text, key)
            self.menu.setCurrentIndex(self.menu.findData(selected))
        self.short.setVisible(short)
        self.strip.setVisible(not short)
        if short and focused is not None and self.strip.isAncestorOf(focused):
            self.menu.setFocus()
        elif not short and focused is self.menu and offered:
            self.buttons.get(selected, offered[0][1]).setFocus()
