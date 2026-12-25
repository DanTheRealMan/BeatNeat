"""Words with something beside them: badges, buttons.

The words take the width that is left; where that is too little to read them, what stands beside
them goes under them. Nothing is cut and no resize handler is needed: the layout answers for each
width (0.9.9, the Tools list and the Library check-up).
"""

from __future__ import annotations

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtWidgets import QLayout, QLayoutItem, QWidget


class WordsFirstLayout(QLayout):
    """The first widget is the words, the second what belongs beside them (it may be hidden).

    ``letters``: how many average letters of the parent's font the words keep on their line."""

    def __init__(self, parent: QWidget | None = None, *, letters: int = 34) -> None:
        super().__init__(parent)
        self._items: list[QLayoutItem] = []
        self._letters = letters
        self._spacing = 12
        self._line_spacing = 6
        # Heights already worked out, per width, until the layout changes: one layout pass asks
        # for the same width several times.
        self._heights: dict[int, int] = {}

    def invalidate(self) -> None:
        self._heights = {}
        super().invalidate()

    def addItem(self, item: QLayoutItem) -> None:
        self._items.append(item)
        self.invalidate()

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> QLayoutItem | None:
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int) -> QLayoutItem | None:
        if not 0 <= index < len(self._items):
            return None
        item = self._items.pop(index)
        self.invalidate()
        return item

    def spacing(self) -> int:
        return self._spacing

    def setSpacing(self, spacing: int) -> None:
        self._spacing = max(0, spacing)
        self.invalidate()

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation.Horizontal

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        height = self._heights.get(width)
        if height is None:
            height = self._heights[width] = self._arrange(QRect(0, 0, width, 0), apply=False)
        return height

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._arrange(rect, apply=True)

    def sizeHint(self) -> QSize:
        return self._size([item.sizeHint() for item in self._shown()])

    def minimumSize(self) -> QSize:
        sizes = [item.minimumSize() for item in self._shown()]
        margins = self.contentsMargins()
        width = max((size.width() for size in sizes), default=0)
        height = max((size.height() for size in sizes), default=0)
        return QSize(
            width + margins.left() + margins.right(), height + margins.top() + margins.bottom()
        )

    def _shown(self) -> list[QLayoutItem]:
        return [item for item in self._items if not item.isEmpty()]

    def _size(self, sizes: list[QSize]) -> QSize:
        margins = self.contentsMargins()
        width = sum(size.width() for size in sizes) + self._spacing * max(0, len(sizes) - 1)
        height = max((size.height() for size in sizes), default=0)
        return QSize(
            width + margins.left() + margins.right(), height + margins.top() + margins.bottom()
        )

    def _arrange(self, rect: QRect, *, apply: bool) -> int:
        margins = self.contentsMargins()
        area = rect.adjusted(margins.left(), margins.top(), -margins.right(), -margins.bottom())
        around = margins.top() + margins.bottom()
        width = max(1, area.width())
        shown = self._shown()
        if not shown:
            return around
        words = shown[0]
        side = shown[1] if len(shown) > 1 else None
        if side is None:
            if apply:
                words.setGeometry(QRect(area.topLeft(), QSize(width, area.height())))
            return _height(words, width) + around
        beside = side.sizeHint().width()
        left = width - beside - self._spacing
        # Never less than the words need: a title that doesn't wrap would lose its end.
        wanted = min(self._words_width(), words.sizeHint().width())
        if left >= max(wanted, words.minimumSize().width()):
            words_height, side_height = _height(words, left), _height(side, beside)
            height = max(words_height, side_height)
            if apply:
                height = max(height, area.height())
                top = area.top()
                words.setGeometry(
                    QRect(area.left(), top + (height - words_height) // 2, left, words_height)
                )
                side.setGeometry(
                    QRect(
                        area.right() + 1 - beside,
                        top + (height - side_height) // 2,
                        beside,
                        side_height,
                    )
                )
            return height + around
        words_height = _height(words, width)
        under = min(width, beside)
        side_height = _height(side, under)
        if apply:
            words.setGeometry(QRect(area.left(), area.top(), width, words_height))
            top = area.top() + words_height + self._line_spacing
            side.setGeometry(QRect(area.left(), top, under, side_height))
        return words_height + self._line_spacing + side_height + around

    def _words_width(self) -> int:
        parent = self.parentWidget()
        return 0 if parent is None else self._letters * parent.fontMetrics().averageCharWidth()


def _height(item: QLayoutItem, width: int) -> int:
    if item.hasHeightForWidth():
        return max(item.heightForWidth(width), item.minimumSize().height())
    return item.sizeHint().height()


__all__ = ["WordsFirstLayout"]
