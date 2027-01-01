"""One song in the Sound workshop as a picture (0.9.11): each value now, and after the steps.

A hollow dot is the value now, a filled one the value after. Only values that somebody measured
or worked out are drawn; one that nobody knows yet is left away, never guessed.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from beatneat.messages import Message, display_number
from beatneat.ui import review_messages as labels
from beatneat.ui.genres_time_style import tokens_of
from beatneat.ui.sound_calls import SoundFacts
from beatneat.ui.widget_paint import widget_painter


@dataclass(frozen=True, slots=True)
class _Value:
    """One line of the picture: its scale from ``least`` to ``most``, and how it reads."""

    name: Message
    field: str
    least: float
    most: float
    unit: str


_VALUES: Final = (
    _Value(labels.SOUND_PICTURE_LOUDNESS, "loudness_lufs", -36, -4, "LUFS"),
    _Value(labels.SOUND_PICTURE_PEAK, "true_peak_dbtp", -12, 3, "dBTP"),
    _Value(labels.SOUND_PICTURE_RANGE, "range_lu", 0, 24, "LU"),
)
_LENGTH: Final = _Value(labels.SOUND_PICTURE_LENGTH, "seconds", 0, 1, "")


@dataclass(frozen=True, slots=True)
class _Line:
    name: str
    now: str
    after: str
    # Where the dots stand between the ends of the scale, 0 to 1. None: not known.
    at_now: float | None
    at_after: float | None

    @property
    def spoken(self) -> str:
        if self.at_after is None:
            return labels.SOUND_PICTURE_ONLY(name=self.name, now=self.now)
        return labels.SOUND_PICTURE_SPOKEN(name=self.name, now=self.now, after=self.after)


def picture_lines(before: SoundFacts, after: SoundFacts) -> tuple[_Line, ...]:
    """What is known of the song, as lines."""

    lines = [_line(value, before, after) for value in _VALUES]
    if before.seconds or after.seconds:
        # The longer of the two fills the line, so a cut shows as the part that is gone.
        longest = max(before.seconds or 0, after.seconds or 0)
        lines.append(
            _Line(
                _LENGTH.name(),
                labels.WORKSHOP_UNKNOWN() if before.seconds is None else _clock(before.seconds),
                labels.WORKSHOP_UNKNOWN() if after.seconds is None else _clock(after.seconds),
                None if before.seconds is None else before.seconds / longest,
                None if after.seconds is None else after.seconds / longest,
            )
        )
    return tuple(line for line in lines if line is not None)


def _line(value: _Value, before: SoundFacts, after: SoundFacts) -> _Line | None:
    now, then = getattr(before, value.field), getattr(after, value.field)
    if now is None and then is None:
        return None

    def place(number: float) -> float:
        return min(1.0, max(0.0, (number - value.least) / (value.most - value.least)))

    def words(number: float) -> str:
        return f"{display_number(number, decimals=1)} {value.unit}"

    return _Line(
        value.name(),
        labels.WORKSHOP_UNKNOWN() if now is None else words(now),
        labels.WORKSHOP_UNKNOWN()
        if then is None
        else ("≈ " if after.estimated else "") + words(then),
        None if now is None else place(now),
        None if then is None else place(then),
    )


def _clock(seconds: float) -> str:
    """3:07.4"""

    tenths = round(seconds * 10)
    return f"{tenths // 600}:{tenths % 600 // 10:02d}.{tenths % 10}"


class SongPicture(QWidget):
    """The lines of one song, under each other."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("soundPicture")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.lines: tuple[_Line, ...] = ()

    def show_song(self, before: SoundFacts, after: SoundFacts) -> None:
        self.lines = picture_lines(before, after)
        words = ". ".join(line.spoken for line in self.lines)
        self.setAccessibleName(words)
        self.setToolTip(words)
        self.updateGeometry()
        self.update()

    def _line_height(self) -> int:
        return 2 * self.fontMetrics().height() + 5

    def sizeHint(self) -> QSize:
        return QSize(200, len(self.lines) * self._line_height() + 4)

    def minimumSizeHint(self) -> QSize:
        return QSize(120, self.sizeHint().height())

    def paintEvent(self, _event: QPaintEvent) -> None:
        tokens = tokens_of(self)
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            for at, line in enumerate(self.lines):
                self._paint_line(painter, line, at * self._line_height() + 2, tokens)

    def _paint_line(self, painter: QPainter, line: _Line, top: int, tokens: dict[str, str]) -> None:
        metrics = painter.fontMetrics()
        words = QRectF(0, top, self.width(), metrics.height())
        values = f"{line.now} → {line.after}" if line.after else line.now
        painter.setPen(QColor(tokens["text"]))
        painter.drawText(words, Qt.AlignmentFlag.AlignRight, values)
        room = self.width() - metrics.horizontalAdvance(values) - 8
        painter.setPen(QColor(tokens["text2"]))
        name = metrics.elidedText(line.name, Qt.TextElideMode.ElideRight, room)
        painter.drawText(words, Qt.AlignmentFlag.AlignLeft, name)
        left, right = 5.0, self.width() - 5.0
        y = top + metrics.height() * 1.5

        def x(place: float) -> float:
            return left + (right - left) * place

        painter.setPen(QPen(QColor(tokens["line"]), 2, Qt.PenStyle.SolidLine, _ROUND))
        painter.drawLine(QPointF(left, y), QPointF(right, y))
        accent = QColor(tokens["accent"])
        if line.at_now is not None and line.at_after is not None:
            painter.setPen(QPen(accent, 2, Qt.PenStyle.SolidLine, _ROUND))
            painter.drawLine(QPointF(x(line.at_now), y), QPointF(x(line.at_after), y))
        painter.setPen(QPen(QColor(tokens["text2"]), 1.5))
        painter.setBrush(QColor(tokens["surface"]))
        if line.at_now is not None:
            painter.drawEllipse(QPointF(x(line.at_now), y), 3.6, 3.6)
        if line.at_after is not None:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(accent)
            painter.drawEllipse(QPointF(x(line.at_after), y), 4.2, 4.2)


_ROUND: Final = Qt.PenCapStyle.RoundCap

__all__ = ["SongPicture", "picture_lines"]
