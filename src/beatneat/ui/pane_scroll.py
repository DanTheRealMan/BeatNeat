"""A pane that scrolls its content instead of pushing the panes beside it (Duplicates, Library)."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QFrame, QScrollArea, QSizePolicy, QWidget


class PaneScroll(QScrollArea):
    """A pane's own scroll area (0.8.64): it takes the height its pane is given, and its content
    scrolls inside it when longer. Its size hint is its content's, so a pane with room shows all
    of it; its minimum is ``minimum_height``, so a long content never pushes the panes taller
    than the space below the drag bar."""

    def __init__(self, object_name: str, parent: QWidget, *, minimum_height: int) -> None:
        super().__init__(parent)
        self.setObjectName(object_name)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._minimum_height = minimum_height

    def sizeHint(self) -> QSize:
        content = self.widget()
        if content is None:
            return super().sizeHint()
        hint = content.sizeHint()
        frame = 2 * self.frameWidth()
        return QSize(hint.width() + frame, hint.height() + frame)

    def minimumSizeHint(self) -> QSize:
        content = self.widget()
        # The content is as wide as the viewport (no horizontal scrolling): never narrower than
        # its own minimum, with room for the vertical scroll bar.
        width = 0 if content is None else content.minimumSizeHint().width()
        bar = self.verticalScrollBar().sizeHint().width()
        return QSize(width + bar + 2 * self.frameWidth(), self._minimum_height)


__all__ = ["PaneScroll"]
