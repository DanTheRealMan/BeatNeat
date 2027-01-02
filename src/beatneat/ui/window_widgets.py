"""Small widgets the main window builds its pages from.

The job progress bar that announces its readout (``AccessibleProgressBar``), the artwork labels
Review shows covers in (``ArtworkStatusLabel``, ``FitPixmapLabel``, ``InteractiveArtworkLabel``),
the candidate match score bar (``MatchScoreBar``), the watcher that tells a page builder
when a widget is first shown (``ShowWatcher``) and Review's form helpers
(``review_section_label``, ``two_column_grid``).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from PySide6.QtCore import QEvent, QObject, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPixmap,
    QResizeEvent,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QGridLayout,
    QLabel,
    QProgressBar,
    QStackedWidget,
    QWidget,
)

from beatneat.ui import review_messages as msg
from beatneat.ui.review_confidence import review_confidence_tone as review_confidence_tone
from beatneat.ui.widget_paint import widget_painter


class ArtworkStatusLabel(QLabel):
    """Maintain programmatic status compatibility while mirroring visible search detail."""

    status_changed = Signal(str)

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        # Artwork decoding runs on a worker thread. QLabel's AutoText path can
        # construct a QTextDocument and contend with Qt image handlers while a
        # preview is being decoded. Status messages never contain rich text.
        self.setTextFormat(Qt.TextFormat.PlainText)

    def setText(self, text: str) -> None:
        super().setText(text)
        self.status_changed.emit(text)


class FitPixmapLabel(QLabel):
    """Render an image inside the available preview area without distorting it."""

    _MAX_RENDER_DIMENSION = 8192
    _MAX_RENDER_PIXELS = 32_000_000

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._source_pixmap = QPixmap()
        self._fit_to_window = True
        self._zoom_scale = 1.0
        self._last_fit_size = QSize(320, 240)
        self._updating_pixmap = False
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(320, 240)

    def set_source_pixmap(self, pixmap: QPixmap) -> None:
        self._source_pixmap = QPixmap(pixmap)
        self._fit_to_window = True
        self._zoom_scale = 1.0
        self._fit_pixmap()

    @property
    def zoom_percent(self) -> int:
        return round(self._zoom_scale * 100)

    def fit_to_window(self) -> None:
        self._fit_to_window = True
        self.setMinimumSize(320, 240)
        self.resize(self._last_fit_size)
        self._fit_pixmap()

    def show_actual_size(self) -> None:
        self._fit_to_window = False
        self._zoom_scale = 1.0
        self._fit_pixmap()

    def zoom_by(self, factor: float) -> None:
        if self._source_pixmap.isNull():
            return
        if self._fit_to_window:
            rendered = self.pixmap()
            self._zoom_scale = (
                rendered.width() / self._source_pixmap.width()
                if rendered is not None and self._source_pixmap.width() > 0
                else 1.0
            )
        self._fit_to_window = False
        self._zoom_scale = min(
            self._maximum_safe_zoom_scale(),
            max(0.1, self._zoom_scale * factor),
        )
        self._fit_pixmap()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if self._updating_pixmap:
            return
        if self._fit_to_window:
            self._last_fit_size = event.size()
        self._fit_pixmap()

    def wheelEvent(self, event: QWheelEvent) -> None:
        """Zoom the full artwork preview with the mouse wheel."""

        delta = event.angleDelta().y()
        if self._source_pixmap.isNull() or delta == 0:
            super().wheelEvent(event)
            return
        self.zoom_by(1.15 if delta > 0 else 1 / 1.15)
        event.accept()

    def _fit_pixmap(self) -> None:
        if (
            self._updating_pixmap
            or self._source_pixmap.isNull()
            or self.width() < 1
            or self.height() < 1
        ):
            return
        self._updating_pixmap = True
        try:
            if not self._fit_to_window:
                width = max(1, round(self._source_pixmap.width() * self._zoom_scale))
                height = max(1, round(self._source_pixmap.height() * self._zoom_scale))
                if self.size() != QSize(width, height):
                    self.resize(width, height)
                QLabel.setPixmap(
                    self,
                    self._source_pixmap.scaled(
                        width,
                        height,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    ),
                )
                return
            target = QSize(
                min(self.width(), self._source_pixmap.width()),
                min(self.height(), self._source_pixmap.height()),
            )
            scaled = self._source_pixmap.scaled(
                target,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            self._zoom_scale = (
                scaled.width() / self._source_pixmap.width()
                if self._source_pixmap.width() > 0
                else 1.0
            )
            QLabel.setPixmap(
                self,
                scaled,
            )
        finally:
            self._updating_pixmap = False

    def _maximum_safe_zoom_scale(self) -> float:
        """Bound preview raster allocation independently of the source image dimensions."""

        width = max(1, self._source_pixmap.width())
        height = max(1, self._source_pixmap.height())
        return float(
            max(
                0.1,
                min(
                    8.0,
                    self._MAX_RENDER_DIMENSION / width,
                    self._MAX_RENDER_DIMENSION / height,
                    (self._MAX_RENDER_PIXELS / (width * height)) ** 0.5,
                ),
            )
        )


class MatchScoreBar(QWidget):
    """A candidate's match score in Review's evidence: the slim Song match bar
    uses the same 6 px bar as Why this proposal's meter. It has a ``sunk`` track and an
    ``accent`` fill from the theme shown. The percentage is the label beside it. Before 0.8.36 a
    pie in fixed Midnight state colours (green, grey, red) in both themes."""

    BAR_HEIGHT = 6
    BAR_WIDTH = 64  # the pie's width: the evidence pane is narrow at 1366 px

    def __init__(self, accessible_name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._score: float | None = None
        self._accessible_name = accessible_name
        self.setAccessibleName(accessible_name)
        self.setFixedSize(self.BAR_WIDTH, self.BAR_HEIGHT + 4)
        self.setToolTip(f"{accessible_name} is not available for this candidate.")

    def set_score(self, score: float | None) -> None:
        self._score = None if score is None else max(0.0, min(1.0, score))
        value = "not available" if self._score is None else f"{self._score:.0%}"
        self.setAccessibleDescription(f"{self._accessible_name}: {value}")
        self.setToolTip(f"{self._accessible_name}: {value}")
        self.update()

    def score(self) -> float | None:
        return self._score

    def paintEvent(self, event: QPaintEvent) -> None:
        del event
        from beatneat.ui.documentation_rendering import theme_tokens

        tokens = theme_tokens(self)
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            bar = QRectF(0, (self.height() - self.BAR_HEIGHT) / 2, self.width(), self.BAR_HEIGHT)
            radius = self.BAR_HEIGHT / 2
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(tokens["sunk"]))
            painter.drawRoundedRect(bar, radius, radius)
            if self._score is None or self._score <= 0:
                return
            painter.setBrush(QColor(tokens["accent"]))
            filled = QRectF(
                bar.left(),
                bar.top(),
                max(float(self.BAR_HEIGHT), bar.width() * self._score),
                bar.height(),
            )
            painter.drawRoundedRect(filled, radius, radius)


# The name earlier releases used (tests and embedders).
ConfidencePieChart = MatchScoreBar


class InteractiveArtworkLabel(QLabel):
    """Accessible embedded-art preview activated by double-click or Enter."""

    activated = Signal()

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        # This label alternates between a pixmap and fixed application text only.
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def paintEvent(self, event: QPaintEvent) -> None:
        # QLabel requests a greyscale icon when an ancestor disables the controls.
        # The picture is evidence even when it cannot be opened.
        if not self.isEnabled() and not (picture := self.pixmap()).isNull():
            with widget_painter(self) as painter:
                self.drawFrame(painter)
                self.style().drawItemPixmap(
                    painter, self.contentsRect(), int(self.alignment()), picture
                )
            return
        super().paintEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.isEnabled():
            self.activated.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in {Qt.Key.Key_Return, Qt.Key.Key_Enter} and self.isEnabled():
            self.activated.emit()
            event.accept()
            return
        super().keyPressEvent(event)


def set_counted_progress(bar: QProgressBar, done: int, total: int | None, *, live: bool) -> None:
    """Keep both Qt's percentage and the separate rounded readout below 100 until done."""
    if not total:
        bar.setRange(0, 0)
    elif live and done * 100 >= total * 99:
        bar.setRange(0, 100)
        bar.setValue(99)
    else:
        bar.setRange(0, total)
        bar.setValue(min(done, total))


class AccessibleProgressBar(QProgressBar):
    """Progress bar with a separate high-contrast textual readout."""

    readout_changed = Signal(str)

    def setRange(self, minimum: int, maximum: int) -> None:
        super().setRange(minimum, maximum)
        self._emit_readout()

    def setMaximum(self, maximum: int) -> None:
        super().setMaximum(maximum)
        self._emit_readout()

    def setValue(self, value: int) -> None:
        super().setValue(value)
        self._emit_readout()

    def show(self) -> None:
        super().show()
        self._emit_readout()

    def hide(self) -> None:
        super().hide()
        self.readout_changed.emit("")

    def _emit_readout(self) -> None:
        if not self.isVisible():
            self.readout_changed.emit("")
        elif self.maximum() <= self.minimum():
            self.readout_changed.emit(msg.ACTIVITY_STRIP_WORKING())
        else:
            span = self.maximum() - self.minimum()
            percent = round((self.value() - self.minimum()) * 100 / span)
            self.readout_changed.emit(msg.ACTIVITY_STRIP_PERCENT(percent=max(0, min(100, percent))))


class ShowWatcher(QObject):
    """Call ``callback`` (after the event) each time ``widget`` is shown (0.7.74)."""

    def __init__(self, widget: QWidget, callback: Callable[[], None]) -> None:
        super().__init__(widget)
        self._callback = callback
        widget.installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Show:
            QTimer.singleShot(0, self, self._callback)
        return False


def review_section_label(text: str) -> QLabel:
    """A small section label of the evidence drawer ("The match", "Covers")."""

    label = QLabel(text.upper())
    label.setProperty("reviewSectionLabel", True)
    label.setAccessibleName(text)
    return label


def two_column_grid(buttons: Sequence[QWidget]) -> QGridLayout:
    """The buttons laid out two to a line (the drawer is narrow)."""

    grid = QGridLayout()
    grid.setContentsMargins(0, 0, 0, 0)
    grid.setHorizontalSpacing(8)
    grid.setVerticalSpacing(6)
    for index, button in enumerate(buttons):
        grid.addWidget(button, index // 2, index % 2)
    return grid


class WorkspaceStack(QStackedWidget):
    """A stack of whole pages, such as the window's own, which never asks its pages for a height
    that follows the width (0.8.37, part UX).

    A ``QStackedWidget`` says it has one when any page has, and its height for a width is the
    tallest of every page's, shown or not: each page switch and each step of a window drag
    laid out the hidden pages too (Help's guide, measured piece by piece, and Settings), the
    Duplicates first open's 151 ms on production among them. The pages fill the stack, so the
    window never needed that height.

    0.9.13: also the stacks inside Tools and Activity. Each tool page that was opened stays there,
    so every opening got slower with each one before it.
    """

    def hasHeightForWidth(self) -> bool:
        return False

    def heightForWidth(self, width: int) -> int:
        return -1
