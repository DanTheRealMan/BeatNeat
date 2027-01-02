"""The second row of Analytics. Keep native tab lists even when labels need another line."""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import QEvent, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QKeyEvent, QResizeEvent
from PySide6.QtWidgets import QSizePolicy, QTabBar, QVBoxLayout, QWidget

from beatneat.ui.page_parts import show_part

type Page = tuple[str, str, str]  # id, label, description


class _Row(QTabBar):
    step = Signal(int)

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("analyticsPageBar")
        self.setDrawBase(False)
        self.setExpanding(False)
        self.setUsesScrollButtons(False)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setElideMode(Qt.TextElideMode.ElideNone)

    def widths(self) -> list[int]:
        return [self.tabSizeHint(i).width() for i in range(self.count())]

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            right = event.key() == Qt.Key.Key_Right
            self.step.emit(1 if right != self.isRightToLeft() else -1)
            event.accept()
            return
        super().keyPressEvent(event)


class PageTabs(QWidget):
    """All rows share indices. Only the row containing the selected page takes Tab focus."""

    picked = Signal(str)

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(6)
        self._rows: list[_Row] = []
        self._pages: Sequence[Page] = ()
        self._index = 0
        self._add_row()
        self.hide()

    def _add_row(self) -> None:
        row = _Row(self)
        self._rows.append(row)
        self._layout.addWidget(row)
        row.currentChanged.connect(self._pick)
        row.step.connect(self._step)
        self._populate(row)

    def _populate(self, row: _Row) -> None:
        with QSignalBlocker(row):
            while row.count():
                row.removeTab(row.count() - 1)
            for key, label, tip in self._pages:
                index = row.addTab(label.replace("&", "&&"))
                row.setTabData(index, key)
                row.setTabToolTip(index, tip)
            row.setAccessibleName(self.accessibleName())

    @property
    def first(self) -> QTabBar:
        return self._rows[0]

    def select(self, name: str, pages: Sequence[Page], index: int) -> None:
        self._index = index
        if pages != self._pages:
            self._pages = pages
            self.setAccessibleName(name)
            for row in self._rows:
                self._populate(row)
        if pages:
            self._wrap()
        show_part(self, bool(pages))

    def _pick(self, index: int) -> None:
        if 0 <= index < len(self._pages):
            self.picked.emit(self._pages[index][0])

    def _step(self, step: int) -> None:
        self._pick((self._index + step) % len(self._pages))

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._wrap()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._wrap()

    def _wrap(self) -> None:
        if not self._pages:
            return
        widths = self._rows[0].widths()
        line = used = 0
        lines = []
        for width in widths:
            if used and used + width > self.width():
                line += 1
                used = 0
            lines.append(line)
            used += width
        while len(self._rows) <= line:
            self._add_row()
        focused = any(row.hasFocus() for row in self._rows)
        for number, row in enumerate(self._rows):
            with QSignalBlocker(row):
                for i, owner in enumerate(lines):
                    row.setTabVisible(i, number == owner)
                # A hidden current index leaves the other lines without a selected tab.
                row.setCurrentIndex(self._index)
                active = number == lines[self._index]
                row.setFocusPolicy(
                    Qt.FocusPolicy.StrongFocus if active else Qt.FocusPolicy.ClickFocus
                )
                show_part(row, number <= line)
        if focused:
            self._rows[lines[self._index]].setFocus()
