"""A cover, the shape of a song's sound, and how far something is: small drawn parts."""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPaintEvent
from PySide6.QtWidgets import QSizePolicy, QWidget

from beatneat.ui.genres_time_style import tokens_of
from beatneat.ui.inbox_table import draw_cover
from beatneat.ui.widget_paint import widget_painter


def read_covers(
    paths: Iterable[str], side: int = 128, *, sizes: dict[str, tuple[int, int]] | None = None
) -> dict[str, QImage]:
    """The covers in these files (on a worker). A file without one, or one that cannot be read,
    is left out: its place shows the note."""

    from beatneat.application.gui_yield import pause_for_gui
    from beatneat.audio.media import read_media_embedded_front_cover
    from beatneat.ui.image_decode import decode_to_fit

    found: dict[str, QImage] = {}
    for path in paths:
        pause_for_gui()
        try:
            cover = read_media_embedded_front_cover(path)
        except Exception:  # the cover is an ornament here, never a reason to fail
            cover = None
        picture = decode_to_fit(cover.data, side) if cover is not None and cover.data else None
        if picture is not None:
            found[path] = picture[0]
            if sizes is not None:
                sizes[path] = picture[1], picture[2]
    return found


class Cover(QWidget):
    """The cover of a song or an album; a note in a dashed frame where there is none."""

    def __init__(self, image: object = None, side: int = 64) -> None:
        super().__init__()
        self.image: QImage | None = None
        self.show_cover(image)
        self.setFixedSize(side, side)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def show_cover(self, image: object) -> None:
        self.image = image if isinstance(image, QImage) and not image.isNull() else None
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:
        with widget_painter(self) as painter:
            draw_cover(painter, self.rect(), self.image, tokens_of(self), self.devicePixelRatioF())


class Wave(QWidget):
    """How loud a song is from its start to its end, as bars."""

    def __init__(self, peaks: Sequence[float], name: str) -> None:
        super().__init__()
        self.peaks = tuple(peaks)
        self.setAccessibleName(name)
        self.setMinimumWidth(80)
        self.setFixedHeight(36)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def show_peaks(self, peaks: Sequence[float]) -> None:
        self.peaks = tuple(peaks)
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(300, 36)

    def paintEvent(self, _event: QPaintEvent) -> None:
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(tokens_of(self)["muted"]))
            peaks = self.peaks or (0.0,) * 60
            step = self.width() / len(peaks)
            wide = max(1.5, step * 0.6)
            for index, peak in enumerate(peaks):
                tall = max(3.0, peak * self.height())
                place = QRectF(index * step, (self.height() - tall) / 2, wide, tall)
                painter.drawRoundedRect(place, 1, 1)


class Meter(QWidget):
    """How much of something is done."""

    def __init__(self, done: int, total: int, name: str) -> None:
        super().__init__()
        self._part = min(1.0, done / total) if total else 0.0
        self.setAccessibleName(name)
        self.setFixedSize(160, 8)

    def paintEvent(self, _event: QPaintEvent) -> None:
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            tokens = tokens_of(self)
            painter.setPen(Qt.PenStyle.NoPen)
            for part, token in ((1.0, "surface"), (self._part, "accent")):
                painter.setBrush(QColor(tokens[token]))
                if part:
                    room = QRectF(0, 0, max(8.0, self.width() * part), self.height())
                    painter.drawRoundedRect(room, 4, 4)


__all__ = ["Cover", "Meter", "Wave", "read_covers"]
