"""The order of a playlist as a picture (0.9.11): one bar per song, now and after.

The three artists (or kinds) with the most songs have a colour of their own and a mark, so nobody
has to tell the colours apart: the first is plain, the second has one gap, the third has two, and
all others are lower. A line under a bar says that the same artist played just before, an
outline that the repeat leaves, and a triangle that the song keeps its number. A long playlist
gets one bar for several songs, cut into the shares of its artists.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (
    QColor,
    QHelpEvent,
    QIcon,
    QPainter,
    QPaintEvent,
    QPen,
    QPixmap,
    QPolygonF,
)
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QToolTip, QWidget

from beatneat.domain.playlist_arrange import PictureMark, PlaylistPicture
from beatneat.ui import review_messages as words
from beatneat.ui.genres_time_style import tokens_of
from beatneat.ui.wrapping_row import WrappingRowLayout

_CHARTS = ("chart_1", "chart_2", "chart_3")
_PIN = 9.0  # the room for the triangles above a row
_LINE = 11.0  # the room for the lines below a row
_NARROWEST = 4.0  # a bar with its gap; narrower, a bar stands for several songs


@dataclass(frozen=True, slots=True)
class Bar:
    """One bar: how many of its songs belong to each of the largest (the last: all others)."""

    shares: tuple[int, ...]
    leaves: int
    beside: bool
    pinned: bool


def songs_per_bar(songs: int, width: float) -> int:
    return max(1, math.ceil(songs * _NARROWEST / max(width, _NARROWEST)))


def bars(marks: Sequence[PictureMark], per_bar: int) -> list[Bar]:
    others = len(_CHARTS)
    result: list[Bar] = []
    for start in range(0, len(marks), per_bar):
        part = marks[start : start + per_bar]
        shares = [0] * (others + 1)
        for mark in part:
            if not mark.leaves:
                shares[mark.group if 0 <= mark.group < others else others] += 1
        result.append(
            Bar(
                tuple(shares),
                sum(mark.leaves for mark in part),
                any(mark.follows_own for mark in part),
                any(mark.pinned for mark in part),
            )
        )
    return result


# ---- painting ------------------------------------------------------------------------------------
def _block(painter: QPainter, area: QRectF, group: int, tokens: dict[str, str]) -> None:
    """The mark of one artist: a colour and a shape."""

    painter.setPen(Qt.PenStyle.NoPen)
    if group >= len(_CHARTS):
        painter.setBrush(QColor(tokens["chart_other"]))
        lower = area.adjusted(0, area.height() * 0.3, 0, 0)
        painter.drawRoundedRect(lower, 1.5, 1.5)
        return
    painter.setBrush(QColor(tokens[_CHARTS[group]]))
    painter.drawRoundedRect(area, 1.5, 1.5)
    painter.setBrush(QColor(tokens["surface"]))
    gap = max(1.5, area.height() * 0.08)
    for number in range(group):
        painter.drawRect(
            QRectF(
                area.left(), area.top() + area.height() * (0.24 + 0.2 * number), area.width(), gap
            )
        )


def _paint_bar(painter: QPainter, area: QRectF, bar: Bar, tokens: dict[str, str]) -> None:
    total = sum(bar.shares) + bar.leaves
    if total == 1 or max(bar.shares) == total:
        if bar.leaves:
            pen = QPen(QColor(tokens["text2"]), 1.2)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(area.adjusted(0.6, 0.6, -0.6, -0.6), 1.5, 1.5)
        else:
            _block(painter, area, bar.shares.index(max(bar.shares)), tokens)
        return
    # Several songs: the bar is cut into the shares of its artists. What leaves stays empty.
    painter.setPen(Qt.PenStyle.NoPen)
    bottom = area.bottom()
    for token, count in zip((*_CHARTS, "chart_other"), bar.shares, strict=True):
        height = area.height() * count / total
        painter.setBrush(QColor(tokens[token]))
        painter.drawRect(QRectF(area.left(), bottom - height, area.width(), height))
        bottom -= height


class PlaylistPictureView(QWidget):
    """The picture. ``describe(after, place)`` gives the words for the song under the pointer."""

    def __init__(self, *, small: bool = False) -> None:
        super().__init__()
        self.setObjectName("playlistPicture")
        self.setAccessibleName(words.LISTS_PICTURE())
        self._small = small
        self._picture = PlaylistPicture((), (), ())
        self._after = False
        self.describe: Callable[[bool, int], str] | None = None
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_picture(self, picture: PlaylistPicture, *, after: bool) -> None:
        """``after=False``: there is no other order to show, only the playlist as it is."""

        self._picture, self._after = picture, after
        self.setAccessibleDescription(picture_words(picture, after=after))
        self.updateGeometry()
        self.update()

    @property
    def per_bar(self) -> int:
        """How many songs a bar stands for at this width."""

        return songs_per_bar(self._longest, self._room.width())

    @property
    def _longest(self) -> int:
        return max(len(self._picture.now), len(self._picture.after))

    @property
    def _bar_height(self) -> float:
        return self.fontMetrics().height() * (0.95 if self._small else 1.5)

    @property
    def _row_height(self) -> float:
        return _PIN + self._bar_height + _LINE

    @property
    def _named(self) -> bool:
        """Two rows always say which is which; the only row of a small picture needs no word."""

        return self._after or not self._small

    @property
    def _room(self) -> QRectF:
        """Where the bars of the first row stand."""

        label = 0.0
        if self._named:
            names = (words.LISTS_NOW(), words.LISTS_AFTER())
            label = max(self.fontMetrics().horizontalAdvance(name) for name in names) + 14.0
        return QRectF(label, _PIN, max(1.0, self.width() - label), self._bar_height)

    def sizeHint(self) -> QSize:
        rows = 2 if self._after else 1
        return QSize(360, math.ceil(self._row_height * rows))

    def minimumSizeHint(self) -> QSize:
        return QSize(120, self.sizeHint().height())

    def _rows(self) -> list[tuple[str, Sequence[PictureMark], QRectF]]:
        room = self._room
        rows: list[tuple[str, Sequence[PictureMark], QRectF]] = [
            (words.LISTS_NOW(), self._picture.now, room)
        ]
        if self._after:
            rows.append(
                (words.LISTS_AFTER(), self._picture.after, room.translated(0, self._row_height))
            )
        return rows

    def paintEvent(self, _event: QPaintEvent) -> None:
        tokens = tokens_of(self)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        per_bar = self.per_bar
        for name, marks, room in self._rows():
            if self._named:
                painter.setPen(QColor(tokens["text2"]))
                painter.drawText(
                    QRectF(0, room.top(), room.left(), room.height()),
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                    name,
                )
            step = self._step(per_bar)
            gap = min(2.0, step * 0.25)
            for index, bar in enumerate(bars(marks, per_bar)):
                area = QRectF(room.left() + index * step, room.top(), step - gap, room.height())
                _paint_bar(painter, area, bar, tokens)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(tokens["text"]))
                if bar.beside:
                    # It reaches over the gap before it: this song and the one before.
                    painter.drawRect(
                        QRectF(area.left() - gap, area.bottom() + 3, area.width() + gap, 2)
                    )
                if bar.pinned:
                    _triangle(painter, area.center().x(), area.top() - 2.5)

    def _step(self, per_bar: int) -> float:
        room = self._room.width()
        # A short playlist does not become a row of wide blocks.
        return min(room / max(1, math.ceil(self._longest / per_bar)), 18.0)

    def place_at(self, x: float, y: float) -> tuple[bool, int, int] | None:
        """The songs under a point: whether they are of the new order, the first and the last."""

        per_bar = self.per_bar
        for number, (_name, marks, room) in enumerate(self._rows()):
            if room.top() - _PIN <= y < room.bottom() + _LINE and x >= room.left():
                first = int((x - room.left()) / self._step(per_bar)) * per_bar
                if first < len(marks):
                    return number == 1, first, min(first + per_bar, len(marks)) - 1
        return None

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in {QEvent.Type.FontChange, QEvent.Type.StyleChange}:
            self.updateGeometry()  # its height follows the Text size

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.ToolTip and isinstance(event, QHelpEvent):
            found = self.place_at(event.pos().x(), event.pos().y())
            if found is None or self.describe is None:
                QToolTip.hideText()
            else:
                after, first, last = found
                # A bar of many songs names the first few.
                lines = [self.describe(after, place) for place in range(first, last + 1)][:8]
                QToolTip.showText(event.globalPos(), "\n".join(lines), self)
            return True
        return super().event(event)


def _triangle(painter: QPainter, x: float, tip: float) -> None:
    painter.drawPolygon(
        QPolygonF([QPointF(x - 3.5, tip - 5), QPointF(x + 3.5, tip - 5), QPointF(x, tip)])
    )


def picture_words(picture: PlaylistPicture, *, after: bool) -> str:
    """What a screen reader says instead of the picture."""

    def line(message: Callable[..., str], marks: Sequence[PictureMark]) -> str:
        return message(
            songs=words.PLEX_PLAYLISTS_SONGS(n=len(marks)),
            beside=sum(mark.follows_own for mark in marks),
        )

    lines = [line(words.LISTS_PICTURE_NOW, picture.now)]
    if after:
        lines.append(line(words.LISTS_PICTURE_AFTER, picture.after))
    return " ".join(lines)


# ---- the legend ----------------------------------------------------------------------------------
class _Mark(QWidget):
    """One sign of the picture, as the legend shows it."""

    def __init__(self, sign: int | str) -> None:
        super().__init__()
        self._sign = sign
        self.setFixedSize(12, 16)

    def paintEvent(self, _event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        paint_sign(painter, self._sign, tokens_of(self))


def paint_sign(painter: QPainter, sign: int | str, tokens: dict[str, str]) -> None:
    area = QRectF(2, 1, 8, 14)
    if isinstance(sign, int):
        _block(painter, area, sign, tokens)
    elif sign == "leaves":
        _paint_bar(painter, area, Bar((0,) * (len(_CHARTS) + 1), 1, False, False), tokens)
    else:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(tokens["text"]))
        if sign == "beside":
            painter.drawRect(QRectF(0, 7, 12, 2))
        else:
            _triangle(painter, 6, 11)


class PictureLegend(QWidget):
    """What the colours and signs of the picture mean: only those that it shows."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("playlistPictureLegend")
        self._row = WrappingRowLayout(self)
        self._row.setContentsMargins(0, 0, 0, 0)
        self._row.setSpacing(14)
        self.entries: tuple[tuple[int | str, str], ...] = ()

    def set_picture(self, picture: PlaylistPicture, *, after: bool, beside: str) -> None:
        """``beside`` names the line under a bar: "Same artist as the song before"."""

        marks = [*picture.now, *(picture.after if after else ())]
        entries: list[tuple[int | str, str]] = list(enumerate(picture.largest))
        if any(mark.group < 0 for mark in marks):
            entries.append((len(_CHARTS), words.LISTS_LEGEND_OTHERS()))
        if any(mark.follows_own for mark in marks):
            entries.append(("beside", beside))
        if any(mark.leaves for mark in marks):
            entries.append(("leaves", words.LISTS_LEGEND_LEAVES()))
        if any(mark.pinned for mark in marks):
            entries.append(("kept", words.LISTS_LEGEND_KEPT()))
        if tuple(entries) == self.entries:
            return
        self.entries = tuple(entries)
        while (item := self._row.takeAt(0)) is not None:
            if (widget := item.widget()) is not None:
                widget.hide()
                widget.deleteLater()
        for sign, text in entries:
            self._row.addWidget(_entry(sign, text))


def _entry(sign: int | str, text: str) -> QWidget:
    entry = QWidget()
    entry.setObjectName("toolPageWhyBody")  # it has no background of its own
    row = QHBoxLayout(entry)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(6)
    row.addWidget(_Mark(sign))
    label = QLabel(text)
    label.setObjectName("toolPageScopeNote")
    label.setTextFormat(Qt.TextFormat.PlainText)
    row.addWidget(label)
    return entry


def group_icons(widget: QWidget) -> tuple[QIcon, ...]:
    """The marks of the three largest and of the others, for a list beside the picture."""

    tokens, ratio = tokens_of(widget), widget.devicePixelRatioF()
    icons = []
    for group in range(len(_CHARTS) + 1):
        pixmap = QPixmap(QSize(round(12 * ratio), round(16 * ratio)))
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        paint_sign(painter, group, tokens)
        painter.end()
        icons.append(QIcon(pixmap))
    return tuple(icons)


__all__ = [
    "Bar",
    "PictureLegend",
    "PlaylistPictureView",
    "bars",
    "group_icons",
    "picture_words",
    "songs_per_bar",
]
