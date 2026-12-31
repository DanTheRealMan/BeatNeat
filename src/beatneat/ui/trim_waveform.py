"""The sound of one end of a song with the line where it is cut (0.9.1).

:class:`TrimWaveform` draws the level of a stretch of a file and marks what a cut removes. The line
can be dragged, or moved with the arrow keys once the picture has the focus: one step is a
hundredth of a second, with Shift a tenth, and Page Up and Page Down move it a second. It is a
slider to a screen reader, so its place is read out as it moves. The mouse wheel scrolls the page
and never moves the line.

It shows what it is given; reading the file is the page's work (``ui/audio_trim_page.py``).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Literal

from PySide6.QtCore import QPointF, QRectF, QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFocusEvent,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QPolygonF,
    QWheelEvent,
)
from PySide6.QtWidgets import QAbstractSlider, QSizePolicy, QWidget

from beatneat.domain.edge_silence import FRAME_SECONDS
from beatneat.messages import display_locale, viewing_draft
from beatneat.ui import review_messages as words
from beatneat.ui.documentation_rendering import theme_tokens
from beatneat.ui.widget_paint import widget_painter

type Side = Literal["start", "end"]

_HEIGHT: Final = 104
# An end where nothing is cut needs a look only.
_LOW: Final = 56
_MARGIN: Final = 2.0
_LABEL_HEIGHT: Final = 18.0
_QUIETEST_DB: Final = -66.0
_STEPS_A_SECOND: Final = round(1 / FRAME_SECONDS)
_COARSE: Final = 10
_HANDLE: Final = 6.0


def clock(seconds: float, *, tenths: bool = False) -> str:
    """``0:12.35``, or ``0:12.3`` with ``tenths``."""

    parts = 10 if tenths else 100
    minutes, rest = divmod(max(0, round(seconds * parts)), 60 * parts)
    whole, part = divmod(rest, parts)
    separator = display_locale().decimalPoint() if viewing_draft() else "."
    return f"{minutes}:{whole:02d}{separator}{part if tenths else f'{part:02d}'}"


@dataclass(frozen=True, slots=True)
class WaveformPart:
    """A stretch of a file: where it begins in the file, and the level of each 10 ms in dBFS."""

    starts_at: float
    levels: Sequence[float]

    @property
    def seconds(self) -> float:
        return len(self.levels) * FRAME_SECONDS


class TrimWaveform(QAbstractSlider):
    """One end of a song. ``cut_moved`` gives the new place in seconds of the file, and only
    when a person moves the line."""

    cut_moved = Signal(float)

    def __init__(self, side: Side, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._side: Side = side
        self._part: WaveformPart | None = None
        self._cut: float | None = None
        self._overlap = 0.0
        self._message = ""
        self._dragging = False
        self._height = _HEIGHT
        self.setObjectName(f"trimWaveform{side.capitalize()}")
        self.setAccessibleName(
            words.AUDIO_WAVE_START() if side == "start" else words.AUDIO_WAVE_END()
        )
        self.setOrientation(Qt.Orientation.Horizontal)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setSingleStep(1)
        self.setPageStep(_STEPS_A_SECOND)
        self.setMouseTracking(True)
        self.valueChanged.connect(self._moved)

    # -- what it shows -----------------------------------------------------------------------

    def set_low(self, low: bool) -> None:
        """Draw it lower, for an end where nothing is cut (0.9.10)."""

        height = _LOW if low else _HEIGHT
        if height != self._height:
            self._height = height
            self.updateGeometry()

    def show_message(self, text: str) -> None:
        """Words in place of the sound: while it is read, or why it cannot be shown."""

        self._part, self._cut, self._message = None, None, text
        self._describe()
        self.update()

    def show_part(self, part: WaveformPart, cut: float | None, *, overlap: float = 0.0) -> None:
        """Draw ``part`` with its cut at ``cut`` seconds of the file (None: nothing is cut
        here). ``overlap``: how much of the song's own sound the cut takes with the other's."""

        self._part, self._cut, self._overlap, self._message = part, cut, overlap, ""
        with QSignalBlocker(self):
            first = round(part.starts_at * _STEPS_A_SECOND)
            self.setRange(first, first + len(part.levels))
            if cut is not None:
                self.setValue(round(cut * _STEPS_A_SECOND))
        self.setEnabled(cut is not None)
        self._describe()
        self.update()

    def move_cut(self, seconds: float) -> None:
        """Show another place without telling anyone (the page has changed it)."""

        self._cut = seconds
        with QSignalBlocker(self):
            self.setValue(round(seconds * _STEPS_A_SECOND))
        self._describe()
        self.update()

    @property
    def cut(self) -> float | None:
        return self._cut

    @property
    def message(self) -> str:
        return self._message

    def _describe(self) -> None:
        if self._cut is None or self._part is None:
            self.setAccessibleDescription(self._message or words.AUDIO_WAVE_NONE())
            self.setToolTip(self._message)
            self.unsetCursor()
            return
        self.setAccessibleDescription(words.AUDIO_WAVE_KEYS(position=clock(self._cut)))
        self.setToolTip(words.AUDIO_WAVE_DRAG())

    def _moved(self, value: int) -> None:
        if self._cut is None:
            return
        self._cut = value / _STEPS_A_SECOND
        # A cut that a person has moved no longer tells where the songs overlap.
        self._describe()
        self.update()
        self.cut_moved.emit(self._cut)

    # -- keys and the mouse ------------------------------------------------------------------

    def keyPressEvent(self, event: QKeyEvent) -> None:
        steps = {
            Qt.Key.Key_Left: -1,
            Qt.Key.Key_Right: 1,
        }.get(Qt.Key(event.key()))
        if steps is None or self._cut is None:
            super().keyPressEvent(event)
            return
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            steps *= _COARSE
        self.setValue(self.value() + steps)
        event.accept()

    def wheelEvent(self, event: QWheelEvent) -> None:
        """Left to the page around it: a slider would move the cut."""

        event.ignore()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._cut is not None:
            self._dragging = True
            self._drag_to(event.position().x())

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._dragging:
            self._drag_to(event.position().x())
        elif self._cut is not None:
            near = abs(event.position().x() - self._x(self._cut)) <= 2 * _HANDLE
            self.setCursor(
                Qt.CursorShape.SplitHCursor if near else Qt.CursorShape.PointingHandCursor
            )

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False

    def _drag_to(self, x: float) -> None:
        part = self._part
        if part is None:
            return
        share = (x - _MARGIN) / max(1.0, self.width() - 2 * _MARGIN)
        self.setValue(
            round((part.starts_at + min(1.0, max(0.0, share)) * part.seconds) * _STEPS_A_SECOND)
        )

    def focusInEvent(self, event: QFocusEvent) -> None:
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event: QFocusEvent) -> None:
        super().focusOutEvent(event)
        self.update()

    # -- painting ----------------------------------------------------------------------------

    def sizeHint(self) -> QSize:
        return QSize(420, self._height)

    def minimumSizeHint(self) -> QSize:
        return QSize(160, self._height)

    def _x(self, seconds: float) -> float:
        part = self._part
        if part is None or not part.seconds:
            return _MARGIN
        share = (seconds - part.starts_at) / part.seconds
        return _MARGIN + min(1.0, max(0.0, share)) * (self.width() - 2 * _MARGIN)

    def paintEvent(self, event: QPaintEvent) -> None:
        del event
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            tokens = theme_tokens(self)
            wave = QRectF(
                _MARGIN,
                _MARGIN,
                self.width() - 2 * _MARGIN,
                self.height() - _LABEL_HEIGHT - _MARGIN,
            )
            frame = QPainterPath()
            frame.addRoundedRect(wave, 6, 6)
            painter.fillPath(frame, QColor(tokens["sunk"]))
            part = self._part
            if part is None or not part.levels:
                painter.setPen(QColor(tokens["text2"]))
                painter.drawText(
                    wave.adjusted(12, 0, -12, 0),
                    int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap),
                    self._message,
                )
            else:
                painter.save()
                painter.setClipPath(frame)
                self._paint_sound(painter, wave, part, tokens)
                painter.restore()
                self._paint_labels(painter, part, tokens)
            border = tokens["focus"] if self.hasFocus() else tokens["line"]
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(border), 2 if self.hasFocus() else 1))
            painter.drawPath(frame)
            if part is not None and self._cut is not None:
                self._paint_cut(painter, wave, tokens)

    def _removed(self, wave: QRectF) -> QRectF | None:
        if self._cut is None:
            return None
        x = self._x(self._cut)
        if self._side == "start":
            return QRectF(wave.left(), wave.top(), x - wave.left(), wave.height())
        return QRectF(x, wave.top(), wave.right() - x, wave.height())

    def _paint_sound(
        self, painter: QPainter, wave: QRectF, part: WaveformPart, tokens: dict[str, str]
    ) -> None:
        removed = self._removed(wave)
        if removed is not None:
            painter.fillRect(removed, QColor(tokens["danger_bg"]))
        middle = wave.center().y()
        painter.setPen(QPen(QColor(tokens["line"]), 1))
        painter.drawLine(QPointF(wave.left(), middle), QPointF(wave.right(), middle))
        kept, gone = QPen(QColor(tokens["accent"]), 1), QPen(QColor(tokens["muted"]), 1)
        columns = max(1, int(wave.width()))
        frames = len(part.levels)
        for column in range(columns):
            first = column * frames // columns
            last = max(first + 1, (column + 1) * frames // columns)
            loudest = max(part.levels[first:last])
            share = max(0.0, 1.0 - loudest / _QUIETEST_DB)
            reach = share**1.3 * (wave.height() / 2 - 4)
            if reach < 0.5:
                continue
            x = wave.left() + column + 0.5
            painter.setPen(gone if removed is not None and removed.contains(x, middle) else kept)
            painter.drawLine(QPointF(x, middle - reach), QPointF(x, middle + reach))
        if self._overlap > 0 and self._cut is not None:
            # The song's own sound that goes with the other song's.
            own = self._cut - self._overlap if self._side == "start" else self._cut
            end = self._cut if self._side == "start" else self._cut + self._overlap
            painter.fillRect(
                QRectF(self._x(own), wave.bottom() - 4, self._x(end) - self._x(own), 4),
                QColor(tokens["write_text"]),
            )

    def _paint_labels(self, painter: QPainter, part: WaveformPart, tokens: dict[str, str]) -> None:
        painter.setPen(QColor(tokens["text2"]))
        font = painter.font()
        font.setPointSizeF(max(7.5, font.pointSizeF() * 0.85))
        painter.setFont(font)
        row = QRectF(
            _MARGIN, self.height() - _LABEL_HEIGHT, self.width() - 2 * _MARGIN, _LABEL_HEIGHT
        )
        left, right = (
            clock(part.starts_at, tenths=True),
            clock(part.starts_at + part.seconds, tenths=True),
        )
        bottom = Qt.AlignmentFlag.AlignBottom
        painter.drawText(row, int(bottom | Qt.AlignmentFlag.AlignLeft), left)
        painter.drawText(row, int(bottom | Qt.AlignmentFlag.AlignRight), right)
        if self._cut is None:
            return
        words = clock(self._cut)
        width = painter.fontMetrics().horizontalAdvance(words) + 4
        ends = painter.fontMetrics().horizontalAdvance(max(left, right, key=len)) + 8
        x = self._x(self._cut) - width / 2
        x = min(max(x, row.left() + ends), row.right() - ends - width)
        painter.setPen(QColor(tokens["text"]))
        painter.drawText(
            QRectF(x, row.top(), width, row.height()),
            int(bottom | Qt.AlignmentFlag.AlignHCenter),
            words,
        )

    def _paint_cut(self, painter: QPainter, wave: QRectF, tokens: dict[str, str]) -> None:
        x = self._x(self._cut or 0.0)
        colour = QColor(tokens["text"])
        painter.setPen(QPen(colour, 2))
        painter.drawLine(QPointF(x, wave.top()), QPointF(x, wave.bottom()))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(colour)
        for top, tip in ((wave.top(), _HANDLE), (wave.bottom(), -_HANDLE)):
            painter.drawPolygon(
                QPolygonF(
                    [
                        QPointF(x - _HANDLE, top),
                        QPointF(x + _HANDLE, top),
                        QPointF(x, top + tip),
                    ]
                )
            )


__all__ = ["Side", "TrimWaveform", "WaveformPart", "clock"]
