"""A title comparison with a keyboard-accessible, width-aware five-line preview."""

from __future__ import annotations

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QResizeEvent, QTextLayout, QTextOption
from PySide6.QtWidgets import QPushButton

from beatneat.messages import display_number, viewing_draft
from beatneat.ui import review_messages as words
from beatneat.ui.deferred_layout import deferred_layout_timer
from beatneat.ui.review_comparison_label import ReviewComparisonLabel


class ReviewTitleLabel(ReviewComparisonLabel):
    def __init__(self, toggle: QPushButton) -> None:
        super().__init__("—")
        self._toggle = toggle
        self._full_title = "—"
        self._expanded = False
        self._has_more = False
        self._width_timer = deferred_layout_timer(self, self._refresh_title)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self._toggle.clicked.connect(self._toggle_expanded)
        self._toggle.hide()

    def setText(self, title: str) -> None:
        if title != self._full_title:
            self._full_title = title
            self._expanded = False
        self.setToolTip(title)
        self._refresh_title()

    def show_fold_control(self, visible: bool) -> None:
        self._toggle.setVisible(visible and self._has_more)

    def _toggle_expanded(self) -> None:
        self._expanded = not self._expanded
        self._refresh_title()

    def _refresh_title(self) -> None:
        width = max(1, self.contentsRect().width() - 2 * self.margin())
        layout = QTextLayout(self._full_title, self.font(), self)
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        layout.setTextOption(option)
        layout.beginLayout()
        utf16 = self._full_title.encode("utf-16-le")
        lines = []
        for _ in range(5):
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(width)
            start = line.textStart() * 2
            end = start + line.textLength() * 2
            lines.append(utf16[start:end].decode("utf-16-le").rstrip())
        self._has_more = layout.createLine().isValid()
        layout.endLayout()
        if self._has_more and not self._expanded:
            lines[-1] = self.fontMetrics().elidedText(
                lines[-1] + "…", Qt.TextElideMode.ElideRight, width
            )
        shown = self._full_title if self._expanded or not self._has_more else "\n".join(lines)
        if shown != self.text():
            self._set_display_text(shown)
        size = len(self._full_title)
        self._toggle.setText(
            words.QUEUE_TITLE_LESS()
            if self._expanded
            else words.QUEUE_TITLE_LONG(
                characters=display_number(size) if viewing_draft() else str(size)
            )
        )
        self.show_fold_control(not self.isHidden())

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if event.oldSize().width() != event.size().width():
            self._width_timer.start()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange:
            self._width_timer.start()
