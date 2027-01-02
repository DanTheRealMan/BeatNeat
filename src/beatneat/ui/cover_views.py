"""Cover captions and views shared by Review, Albums and the cover tools."""

from collections.abc import Sequence

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QDialog, QLabel, QScrollArea, QVBoxLayout, QWidget

from beatneat.domain.cover_facts import pixel_size
from beatneat.messages import Message, display_number, viewing_draft
from beatneat.ui import review_messages as words
from beatneat.ui.image_decode import decode_to_fit, encode_image
from beatneat.ui.storage_sizes import storage_size

# The longer picker labels and tips and the shorter tab captions have different space.
SOURCES: dict[str, tuple[Message, Message, Message]] = {
    "file": (words.COVER_CARDS_FILE, words.COVERS_PICKER_FILE, words.COVERS_PICKER_FILE_TIP),
    "url": (words.COVER_CARDS_ADDRESS, words.COVERS_PICKER_URL, words.COVERS_PICKER_URL_TIP),
    "store": (words.COVER_CARDS_SAVED, words.COVERS_PICKER_SAVED, words.COVERS_PICKER_SAVED_TIP),
    "discovered": (
        words.COVER_CARDS_ONLINE,
        words.COVERS_PICKER_FOUND,
        words.COVERS_PICKER_FOUND_TIP,
    ),
}
TABS = tuple((key, SOURCES[key][0]) for key in ("discovered", "store", "file", "url"))
PICKER = (
    ("keep_current", words.COVERS_PICKER_KEEP, words.COVERS_PICKER_KEEP_TIP),
    *((key, label, tip) for key, (_, label, tip) in SOURCES.items()),
)


def dimensions(width: int, height: int, *, unit: bool = True) -> str:
    return pixel_size(display_number(width), display_number(height), unit=unit)


def cover_size(
    count: int, *, review: bool = False, storage: bool = False, localized: bool = True
) -> str:
    """Keep the historical units on each page, including Review's 1024-byte KB."""
    if storage:
        return storage_size(count)
    if review:
        return f"{display_number(max(1, round(count / 1024)))} KB"
    if count >= 1_000_000:
        value = count / 1_000_000
        mb = display_number(value, decimals=1) if localized and viewing_draft() else f"{value:.1f}"
        return f"{mb} MB"
    kb = max(1, round(count / 1000))
    return (display_number(kb) if localized else f"{kb:,}") + " KB"


def scaled_cover(data: bytes, side: int) -> QImage | None:
    decoded = decode_to_fit(data, side)
    return decoded[0] if decoded else None


def thumbnail(data: bytes, side: int, *, png: bool = False) -> bytes | None:
    image = scaled_cover(data, side)
    if image is None:
        return None
    return (encode_image(image, b"png") if png else encode_image(image, b"jpeg", 85)) or None


def large_view(parent: QWidget, title: str, name: str = "") -> QDialog:
    dialog = QDialog(parent)
    dialog.setObjectName(name)
    dialog.setWindowTitle(title)
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    return dialog


def picture_scroll(parent: QWidget, child: QWidget, name: str, *, fit: bool = False) -> QScrollArea:
    scroll = QScrollArea(parent)
    scroll.setWidgetResizable(fit)
    scroll.setAccessibleName(name)
    scroll.setWidget(child)
    return scroll


def picture_column(images: Sequence[QImage], caption: str) -> QWidget:
    holder = QWidget()
    column = QVBoxLayout(holder)
    column.setContentsMargins(0, 0, 0, 0)
    for image in images or [QImage()]:
        picture = QLabel(words.LIBRARY_NO_COVER())
        picture.setAccessibleName(caption)
        picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if not image.isNull():
            picture.setPixmap(QPixmap.fromImage(image))
        column.addWidget(picture)
    holder.adjustSize()
    return holder
