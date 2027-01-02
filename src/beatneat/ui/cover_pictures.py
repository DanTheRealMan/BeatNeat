"""Small cover pictures for the tools that show many of them, decoded off the window's thread.

0.9.9: the contact sheet of Folder artwork and the source thumbnails of Write a cover ask for a
picture while they paint. ``pixmap`` answers with what is ready; a missing one is decoded and
scaled on a worker, and ``ready`` says when to paint again. The last pictures are kept, so
scrolling back costs nothing and a check of a few thousand folders does not fill the memory.
"""

from __future__ import annotations

from collections import OrderedDict
from typing import Final, cast

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QImage, QPixmap

from beatneat.ui.cover_views import scaled_cover
from beatneat.ui.pixmap_cache import PixmapCache
from beatneat.ui.service_task import Progress, TaskRunner

type PictureKey = tuple[str, int]

KEPT_PICTURES: Final = 600
PICTURE_BYTES: Final = 64 * 1024 * 1024
_BATCH: Final = 48
# More than this many asked for at once means that the list flew past: the last ones count.
_WAITING: Final = 96


def _decode(batch: tuple[tuple[PictureKey, bytes], ...]) -> tuple[tuple[PictureKey, QImage], ...]:
    pictures = []
    for key, data in batch:
        image = scaled_cover(data, key[1]) or QImage()
        pictures.append((key, image))
    return tuple(pictures)


class ThumbnailCache[K](PixmapCache[K]):
    """The byte and item bounded GUI cache. Return evictions for attached album metadata."""

    def remember(self, key: K, image: QImage) -> list[K]:
        return self.keep(key, QPixmap.fromImage(image))


class CoverPictures(QObject):
    """The pictures of one widget, by their digest and size. ``owner`` releases the worker's
    thread before Qt deletes it (``thread_lifetime``)."""

    ready = Signal()

    def __init__(self, owner: QObject) -> None:
        super().__init__(owner)
        self._kept = ThumbnailCache[PictureKey](KEPT_PICTURES, PICTURE_BYTES)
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
        self._kept.clear()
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
            self._kept.remember(key, image)
        self.ready.emit()
        self._start()


__all__ = ["KEPT_PICTURES", "CoverPictures"]
