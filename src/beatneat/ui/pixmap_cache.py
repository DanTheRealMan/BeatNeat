"""Keep recently painted pictures within a pixel storage budget on the GUI thread."""

from collections import OrderedDict
from collections.abc import Iterator

from PySide6.QtGui import QPixmap


def _cost(picture: QPixmap) -> int:
    # QPixmap reports physical pixels, including the display's scale factor.
    return picture.width() * picture.height() * ((picture.depth() + 7) // 8)


class PixmapCache[K]:
    def __init__(self, count: int, budget: int) -> None:
        self._pictures: OrderedDict[K, QPixmap] = OrderedDict()
        self._count = count
        self._budget = budget
        self._used = 0

    def __len__(self) -> int:
        return len(self._pictures)

    def __iter__(self) -> Iterator[K]:
        return iter(self._pictures)

    def __contains__(self, key: K) -> bool:
        return key in self._pictures

    def get(self, key: K) -> QPixmap | None:
        picture = self._pictures.get(key)
        if picture is not None:
            self._pictures.move_to_end(key)
        return picture

    def forget(self, key: K) -> None:
        picture = self._pictures.pop(key, None)
        if picture is not None:
            self._used -= _cost(picture)

    def keep(self, key: K, picture: QPixmap) -> list[K]:
        self.forget(key)
        self._pictures[key] = picture
        self._used += _cost(picture)
        evicted = []
        while len(self) > self._count or self._used > self._budget:
            old, dropped = self._pictures.popitem(last=False)
            self._used -= _cost(dropped)
            evicted.append(old)
        return evicted

    def clear(self) -> None:
        self._pictures.clear()
        self._used = 0
