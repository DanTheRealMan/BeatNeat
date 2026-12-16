"""Decode and encode pictures on any thread without a deadlock on the interpreter lock (0.8.65).

0.8.64 found the Albums thumbnail worker and the GUI thread waiting for each other forever:

* Choosing a picture's handler takes Qt's process-wide image locks. For a PNG or an unknown
  picture, the SVG plugin's check also takes a signal-slot lock (``QObject::connect`` in a
  ``QTextStream``).
* A GUI thread destroying widgets holds a signal-slot lock while it takes the interpreter lock
  (a Python object's ``disconnectNotify``).
* ``QImage.fromData()``, ``QImage.loadFromData()``, ``QImageReader.size()`` and
  ``QImageReader.text()`` keep the interpreter lock while Qt chooses the handler.

The functions here never hold the interpreter lock in those locks:

* They decode with ``QImageReader.read()`` and encode with ``QImageWriter.write()``, which
  release it.
* They read and write through the ``QBuffer`` a ``QDataStream`` makes. A ``QBuffer`` made in
  Python takes the interpreter lock on its first calls from Qt, inside those same locks.
* :func:`decode_to_fit` takes the size from the picture's header (Pillow, nothing decoded), never
  from ``QImageReader.size()``.

``QImage.scaled()`` keeps the interpreter lock, but it takes none of those locks, so it may stay.
Use these functions in every worker that turns bytes into a ``QImage`` or back. The GUI thread
decodes its pixmaps with ``QPixmap.fromImage(decode_image(data))`` too: ``QPixmap.loadFromData()``
keeps the interpreter lock, so the GUI thread waited for Qt's image locks with it held, one thread
away from the same deadlock (a worker in the SVG check waiting for a signal-slot lock that a third
thread holds while it waits for the interpreter lock).
"""

from __future__ import annotations

from PySide6.QtCore import QByteArray, QDataStream, QIODevice, QSize, Qt
from PySide6.QtGui import QImage, QImageReader, QImageWriter

from beatneat.application.plex_poster_state import image_size


def decode_image(data: bytes | QByteArray, scaled_size: QSize | None = None) -> QImage:
    """``data`` decoded, at ``scaled_size`` when given (a JPEG decodes at that size directly).
    A null ``QImage`` when it is not a picture Qt can read."""

    array = data if isinstance(data, QByteArray) else QByteArray(data)
    # Read-only: QDataStream wraps the bytes in its own QBuffer, not a Python object.
    stream = QDataStream(array)
    reader = QImageReader(stream.device())
    if scaled_size is not None:
        reader.setScaledSize(scaled_size)
    image = reader.read()
    del reader  # before the stream deletes its buffer
    return image


def decode_to_fit(data: bytes, side: int) -> tuple[QImage, int, int] | None:
    """``data`` decoded and scaled to fit ``side``, with its original width and height.
    None when it is not a picture."""

    array = QByteArray(data)
    size = image_size(data)
    if size is not None:
        width, height = size
        scale = min(1.0, side / max(width, height))
        image = decode_image(
            array, QSize(max(1, round(width * scale)), max(1, round(height * scale)))
        )
        if not image.isNull():
            return image, width, height
    image = decode_image(array)
    if image.isNull():
        return None
    width, height = image.width(), image.height()
    image = image.scaled(
        side,
        side,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    return image, width, height


def encode_image(image: QImage, image_format: bytes, quality: int = -1) -> bytes:
    """``image`` encoded as ``image_format`` (``b"png"``, ``b"jpeg"``) at ``quality`` (-1: the
    format's default), as ``QImage.save`` would. Empty when it cannot be encoded."""

    array = QByteArray()
    # QDataStream writes into ``array`` through its own QBuffer.
    stream = QDataStream(array, QIODevice.OpenModeFlag.WriteOnly)
    writer = QImageWriter(stream.device(), image_format)
    writer.setQuality(quality)
    written = writer.write(image)
    del writer
    del stream  # the buffer is closed; ``array`` holds the bytes
    return bytes(array.data()) if written else b""


__all__ = ["decode_image", "decode_to_fit", "encode_image"]
