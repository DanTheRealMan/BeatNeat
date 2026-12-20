"""The sign that a cover search is running, on the proposed cover itself (0.8.65).

While covers were looked for, the proposal pane said so only in the small grey caption under an
empty cover ("Looking for other covers…"); the search's own progress is in the evidence drawer,
which is usually closed. It was easy to take a search in progress for "no cover".

``CoverSearchIndicator`` lies over the proposed cover's preview while a search runs:

* before any cover is found it fills the preview: a line in the text colour ("Looking for
  covers…", with the seconds once the search takes a while) over a moving bar;
* once covers are found, and the best one is shown, it is a strip along the bottom of the
  preview ("Looking for more… 3 found") over the same moving bar.

It follows the preview's size by itself, takes no clicks (the preview under it keeps its
double-click) and is hidden when the search ends, is cancelled or the selection changes. The
bar is the theme's ordinary progress bar: no amber, which marks file writes only.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QFrame, QLabel, QProgressBar, QVBoxLayout, QWidget

from beatneat.ui import review_messages as words

_STRIP_HEIGHT = 34
# From this many seconds on, the line says how long the search has been running.
_ELAPSED_FROM_SECONDS = 3


class CoverSearchIndicator(QFrame):
    """A busy sign over the proposed cover's preview while a cover search runs."""

    def __init__(self, preview: QWidget) -> None:
        super().__init__(preview)
        self._preview = preview
        self._found = 0
        self._elapsed = 0
        self.setObjectName("coverSearchIndicator")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAutoFillBackground(True)  # readable over a cover: the window's own background
        self.setAccessibleName(words.QUEUE_SEARCH_RUNNING())
        self._text = QLabel()
        self._text.setObjectName("coverSearchIndicatorText")
        self._text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._text.setWordWrap(True)
        font = self._text.font()
        font.setBold(True)
        self._text.setFont(font)
        self._bar = QProgressBar()
        self._bar.setObjectName("coverSearchIndicatorBar")
        self._bar.setTextVisible(False)
        self._bar.setFixedHeight(6)
        self._bar.setAccessibleName(words.QUEUE_SEARCH_PROGRESS())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 4, 6, 4)
        layout.setSpacing(4)
        layout.addStretch(1)
        layout.addWidget(self._text)
        layout.addWidget(self._bar)
        layout.addStretch(1)
        preview.installEventFilter(self)
        self.hide()

    @property
    def running(self) -> bool:
        return self.isVisibleTo(self._preview)

    def text(self) -> str:
        return self._text.text()

    def start(self) -> None:
        """A cover search began: show the sign over the whole preview."""

        self._found = 0
        self._elapsed = 0
        self._bar.setRange(0, 0)  # a moving bar: the search has no known length
        self._render()
        self.show()
        self.raise_()

    def set_elapsed(self, seconds: int) -> None:
        self._elapsed = max(0, seconds)
        if not self.isHidden():
            self._render()

    def set_found(self, count: int) -> None:
        """Covers were found while the search goes on: the sign becomes a strip under them."""

        self._found = max(0, count)
        if not self.isHidden():
            self._render()

    def stop(self) -> None:
        """The search ended, was cancelled or its selection changed."""

        self._bar.setRange(0, 1)  # a hidden busy bar would keep animating
        self.hide()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self._preview and event.type() == QEvent.Type.Resize and not self.isHidden():
            self._place()
        return super().eventFilter(watched, event)

    def _render(self) -> None:
        waited = f" {self._elapsed} s" if self._elapsed >= _ELAPSED_FROM_SECONDS else ""
        if self._found:
            self._text.setText(words.QUEUE_FOUND(waited=waited, n=self._found))
        else:
            self._text.setText(words.QUEUE_COVERS(waited=waited))
        self.setToolTip(
            "The cover search is running. Covers appear as they are found, and the search ends "
            "by itself within 90 seconds."
        )
        self.setAccessibleDescription(self._text.text())
        self._place()

    def _place(self) -> None:
        width, height = self._preview.width(), self._preview.height()
        if self._found:
            strip = min(_STRIP_HEIGHT, height)
            self.setGeometry(0, height - strip, width, strip)
        else:
            self.setGeometry(0, 0, width, height)


__all__ = ["CoverSearchIndicator"]
