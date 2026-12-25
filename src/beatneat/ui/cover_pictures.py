"""Small cover pictures for the tools that show many of them, decoded off the window's thread.

0.9.9: the contact sheet of Folder artwork and the source thumbnails of Write a cover ask for a
picture while they paint. ``pixmap`` answers with what is ready; a missing one is decoded and
scaled on a worker, and ``ready`` says when to paint again. The last pictures are kept, so
scrolling back costs nothing and a check of a few thousand folders does not fill the memory.
"""

from __future__ import annotations

from collections import OrderedDict
from typing import Final, cast

from PySide6.QtCore import QObject, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QImage, QPixmap

from beatneat.ui.image_decode import decode_image
from beatneat.ui.service_task import Progress, TaskRunner

type PictureKey = tuple[str, int]

KEPT_PICTURES: Final = 600
_BATCH: Final = 48
# More than this many asked for at once means that the list flew past: the last ones count.
_WAITING: Final = 96


def _decode(batch: tuple[tuple[PictureKey, bytes], ...]) -> tuple[tuple[PictureKey, QImage], ...]:
    pictures = []
    for key, data in batch:
        image = decode_image(data)
        side = key[1]
        if not image.isNull() and max(image.width(), image.height()) > side:
            image = image.scaled(
                QSize(side, side),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        pictures.append((key, image))
    return tuple(pictures)


class CoverPictures(QObject):
    """The pictures of one widget, by their digest and size. ``owner`` releases the worker's
    thread before Qt deletes it (``thread_lifetime``)."""

    ready = Signal()

    def __init__(self, owner: QObject) -> None:
        super().__init__(owner)
        self._kept: OrderedDict[PictureKey, QPixmap] = OrderedDict()
        self._wanted: OrderedDict[PictureKey, bytes] = OrderedDict()
        self._runner = TaskRunner(owner, asked=False)
        self._runner.succeeded.connect(self._decoded)
        # Asked for during a paint: the worker starts when the paint has ended.
        self._soon = QTimer(self)
        self._soon.setSingleShot(True)
        self._soon.setInterval(0)
        self._soon.timeout.connect(self._start)

    @property
    def worker(self) -> QObject | None:
        return self._runner.worker

    @property
    def busy(self) -> bool:
        return self._runner.busy or bool(self._wanted)

    def pixmap(self, digest: str, data: bytes, side: int) -> QPixmap | None:
        """The picture no larger than ``side`` pixels: None while it is decoded, and an empty
        one when it cannot be read."""

        key = (digest, side)
        found = self._kept.get(key)
        if found is not None:
            self._kept.move_to_end(key)
            return found
        if key not in self._wanted:
            self._wanted[key] = data
            while len(self._wanted) > _WAITING:
                self._wanted.popitem(last=False)
            if not self._runner.busy:
                self._soon.start()
        return None

    def discard(self) -> None:
        """The owner goes: nothing is delivered any more."""

        self._soon.stop()
        self._wanted.clear()
        self._runner.discard()

    def _start(self) -> None:
        if self._runner.busy or not self._wanted:
            return
        batch = tuple(self._wanted.items())[-_BATCH:]

        def work(_progress: Progress) -> object:
            return _decode(batch)

        self._runner.start("pictures", work)

    def _decoded(self, _phase: str, result: object) -> None:
        for key, image in cast("tuple[tuple[PictureKey, QImage], ...]", result):
            self._wanted.pop(key, None)
            self._kept[key] = QPixmap.fromImage(image)
        while len(self._kept) > KEPT_PICTURES:
            self._kept.popitem(last=False)
        self.ready.emit()
        self._start()


__all__ = ["KEPT_PICTURES", "CoverPictures"]
