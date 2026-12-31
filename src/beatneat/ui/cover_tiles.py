"""Covers as the picture tools draw them (0.9.9): one picture, or up to four different ones
together, and the tile that shows them and opens the full size. The contact sheet and the drawer
of Folder artwork and the album cards of Write a cover share them, so both look the same. Both
also tell the page here whether their covers can be undone.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Protocol

from PySide6.QtCore import QEvent, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QEnterEvent,
    QFont,
    QFontMetricsF,
    QPainter,
    QPaintEvent,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import QAbstractButton, QWidget

from beatneat.ui.action_availability import set_action_blocker
from beatneat.ui.albums_view import paint_cover
from beatneat.ui.cover_pictures import CoverPictures
from beatneat.ui.documentation_rendering import theme_tokens
from beatneat.ui.tool_page_view import tool_touches
from beatneat.ui.tool_run import ToolRunPage


def show_touches(page: ToolRunPage) -> None:
    """The header says what the next write changes. It promises Undo only while Settings keep the
    backups it needs (each check reads that), and it names Plex while its box is ticked."""

    page.set_touches(tool_touches(page.adapter))


class Cover(Protocol):
    """A picture and the digest that names it."""

    @property
    def digest(self) -> str: ...

    @property
    def thumbnail(self) -> bytes: ...


def paint_covers(
    painter: QPainter,
    rect: QRectF,
    covers: Sequence[Cover],
    pictures: CoverPictures,
    tokens: Mapping[str, str],
    font: QFont,
    widget: QWidget,
    *,
    caption: str = "",
) -> None:
    """One picture, or up to four different ones together; ``caption`` when there is none."""

    ratio = widget.devicePixelRatioF()

    def pixmap(picture: Cover, box: QRectF) -> QPixmap | None:
        side = max(1, round(box.width() * ratio))
        return pictures.pixmap(picture.digest, picture.thumbnail, side)

    if len(covers) < 2:
        picture = covers[0] if covers else None
        found = None if picture is None else pixmap(picture, rect)
        if QFontMetricsF(font).horizontalAdvance(caption) > rect.width() - 8:
            caption = caption.replace(" ", "\n")
        paint_cover(painter, rect, found, tokens, font, empty=picture is None, caption=caption)
        return
    half = (rect.width() - 4) / 2
    for place, picture in enumerate(covers[:4]):
        across, down = place % 2 * (half + 4), place // 2 * (half + 4)
        box = QRectF(rect.left() + across, rect.top() + down, half, half)
        paint_cover(painter, box, pixmap(picture, box), tokens, font, empty=False)


class CoverTile(QAbstractButton):
    """A cover in the drawer; a click, Enter or Space shows it in full size."""

    def __init__(
        self, name: str, tip: str, pictures: CoverPictures, *, marked: bool, side: int
    ) -> None:
        super().__init__()
        self.setObjectName(name)
        self._tip = tip
        self.setAccessibleName(tip)
        self.setToolTip(tip)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._pictures = pictures
        self._marked = marked
        self.covers: tuple[Cover, ...] = ()
        self.caption = ""
        # Without a cover: the tile itself is the button that asks for one.
        self.asks = False
        self.set_side(side)
        pictures.ready.connect(self.update)

    def set_side(self, side: int) -> None:
        if self.width() != side or self.minimumWidth() != side:
            self.setFixedSize(side, side)

    def show_covers(self, covers: Sequence[Cover], caption: str, *, asks: bool = False) -> None:
        self.covers, self.caption, self.asks = tuple(covers), caption, asks and not covers
        # Without a picture there is nothing to show: the tile says so ("No cover").
        shows = bool(covers) or asks
        set_action_blocker(self, "" if shows else caption, enabled=shows)
        self.update()

    def enterEvent(self, event: QEnterEvent) -> None:
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event: QEvent) -> None:
        super().leaveEvent(event)
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:
        tokens = theme_tokens(self)
        painter = QPainter(self)
        rect = QRectF(self.rect()).adjusted(3, 3, -3, -3)
        if self.asks:
            self._paint_question(painter, rect, tokens)
        else:
            paint_covers(
                painter,
                rect,
                self.covers,
                self._pictures,
                tokens,
                self.font(),
                self,
                caption=self.caption,
            )
        border = ""
        if self.hasFocus():
            border = "focus"
        elif self.covers and (self._marked or self.underMouse()):
            border = "accent"
        if border:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setPen(QPen(QColor(tokens[border]), 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(rect.adjusted(-2, -2, 2, 2), 8, 8)
        painter.end()

    def _paint_question(self, painter: QPainter, rect: QRectF, tokens: Mapping[str, str]) -> None:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(QColor(tokens["accent"]), 1.5, Qt.PenStyle.DashLine))
        painter.setBrush(QColor(tokens["accent_bg" if self.underMouse() else "surface"]))
        painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 7, 7)
        bold = QFont(self.font())
        bold.setWeight(QFont.Weight.DemiBold)
        painter.setFont(bold)
        painter.setPen(QColor(tokens["accent"]))
        flags = Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap
        painter.drawText(rect.adjusted(6, 6, -6, -6), int(flags), self.caption)
        painter.restore()


__all__ = ["Cover", "CoverTile", "paint_covers"]
