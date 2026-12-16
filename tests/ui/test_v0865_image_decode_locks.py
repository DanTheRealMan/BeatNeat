"""0.8.65: every worker decode waits for Qt's image locks without the interpreter lock.

0.8.64 found an Albums thumbnail worker and the GUI thread waiting for each other forever: the
worker kept the interpreter lock while Qt chose the picture's handler (``QImageReader.size()``),
and the GUI thread held a lock Qt takes there while it waited for the interpreter lock.
``ui/image_decode`` is now the one way a worker turns bytes into a ``QImage`` and back, and the
folder art audit and the Mixed covers confirmation use it.

The window's own pixmap decodes use it too (the GUI thread waited for Qt's image lock with the
interpreter lock held, a third party away from the same deadlock).

As in test_v0864_thumbnail_decode_locks: another thread holds Qt's image lock (its device answers
``pos()`` only once released) while the decode runs. It must wait without the interpreter lock,
so the holder can finish. ``QImage.loadFromData()`` and ``QPixmap.loadFromData()``, which these
call sites used, hung there; the child process has a hard timeout so this test never hangs.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from typing import Any

import pytest
import shiboken6
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QSize
from PySide6.QtGui import QColor, QImage, QImageReader, QImageWriter, QPixmap

from beatneat.ui import image_decode

_WHILE_QT_CHOOSES_A_HANDLER = r"""
import json, sys, threading, time
from PySide6.QtCore import QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QColor, QGuiApplication, QImage, QImageReader
from beatneat.ui import cover_only_dialog, folder_art_review, image_decode, mixed_covers_flow

app = QGuiApplication([])


def encoded(width, height):
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor(20, 90, 160))
    array = QByteArray()
    buffer = QBuffer(array)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(array.data())


class Holding(QBuffer):
    # Qt asks the device for its position while it chooses the handler (its locks held).
    def __init__(self, inside, release):
        super().__init__()
        self.setData(QByteArray(encoded(16, 16)))
        self.open(QIODevice.OpenModeFlag.ReadOnly)
        self.inside, self.release = inside, release

    def pos(self):
        if not self.inside.is_set():
            self.inside.set()
            self.release.wait(30)
        return super().pos()


def size_of(data):
    image = QImage()
    return None if not data or not image.loadFromData(data) else [image.width(), image.height()]


cover = encoded(320, 200)
work = {
    "decode_image": lambda: [image_decode.decode_image(cover).width()],
    "decode_to_fit": lambda: list(image_decode.decode_to_fit(cover, 64)[1:]),
    "encode_thumbnail": lambda: folder_art_review.encode_thumbnail(cover, 64),
    "scaled_picture": lambda: mixed_covers_flow.scaled_picture(cover, 64),
    # On the GUI thread (this one), as the window decodes its pixmaps.
    "scaled_pixmap": lambda: cover_only_dialog.scaled_pixmap(cover, 64, 1.0).size().toTuple(),
}[sys.argv[1]]
on_gui_thread = sys.argv[1] == "scaled_pixmap"

inside, release = threading.Event(), threading.Event()
holder = Holding(inside, release)
held = threading.Thread(target=lambda: QImageReader(holder).read())
held.start()
assert inside.wait(30)
result = []
if on_gui_thread:
    # The release needs the interpreter lock while this thread waits for Qt's image lock.
    threading.Timer(0.5, release.set).start()
    result.append(work())
    held.join(30)
else:
    worker = threading.Thread(target=lambda: result.append(work()))
    worker.start()
    time.sleep(0.5)  # the worker now waits for Qt's image lock
    release.set()
    held.join(30)
    worker.join(30)
value = result[0] if result else None
if isinstance(value, tuple):
    value = list(value)
print(json.dumps(size_of(value) if isinstance(value, bytes) else value))
"""


@pytest.mark.parametrize(
    ("entry", "expected"),
    [
        ("decode_image", [320]),
        ("decode_to_fit", [320, 200]),
        ("encode_thumbnail", [64, 40]),
        ("scaled_picture", [64, 40]),
        ("scaled_pixmap", [64, 40]),
    ],
)
def test_a_decode_waits_for_qts_image_lock_without_the_interpreter_lock(
    entry: str, expected: list[int]
) -> None:
    try:
        completed = subprocess.run(
            [sys.executable, "-c", _WHILE_QT_CHOOSES_A_HANDLER, entry],
            capture_output=True,
            text=True,
            timeout=90,
            env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
            check=False,
        )
    except subprocess.TimeoutExpired:
        pytest.fail(
            f"{entry} waited for Qt's image lock with the interpreter lock held: "
            "the thread holding the image lock could never finish"
        )
    assert completed.returncode == 0, completed.stderr[-2_000:]
    assert json.loads(completed.stdout.strip().splitlines()[-1]) == expected


def _picture(width: int, height: int) -> QImage:
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor(160, 40, 40))
    return image


def _saved(image: QImage, image_format: str, quality: int) -> bytes:
    """What ``QImage.save`` to a ``QBuffer`` (the call sites' former encoding) makes."""

    array = QByteArray()
    buffer = QBuffer(array)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    # PySide6 takes the format as text at run time (its stub says bytes, which it refuses).
    assert image.save(buffer, image_format, quality)  # type: ignore[call-overload]
    return bytes(array.data())


def test_the_helpers_give_qt_a_device_qt_made(qapp: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """A ``QBuffer`` made in Python takes the interpreter lock on its first calls from Qt,
    inside Qt's image locks; the helpers' devices are Qt's own."""

    made_by_python: list[bool] = []

    class Reader(QImageReader):
        def __init__(self, device: QIODevice) -> None:
            made_by_python.append(shiboken6.createdByPython(device))
            super().__init__(device)

    class Writer(QImageWriter):
        def __init__(self, device: QIODevice, image_format: bytes) -> None:
            made_by_python.append(shiboken6.createdByPython(device))
            super().__init__(device, image_format)

    monkeypatch.setattr(image_decode, "QImageReader", Reader)
    monkeypatch.setattr(image_decode, "QImageWriter", Writer)
    data = image_decode.encode_image(_picture(90, 60), b"png")
    assert image_decode.decode_image(data).size() == QSize(90, 60)
    assert made_by_python == [False, False]


def test_encoding_matches_qimage_save_and_decoding_round_trips(qapp: Any) -> None:
    picture = _picture(300, 200)
    jpeg = image_decode.encode_image(picture, b"jpeg", 85)
    assert jpeg == _saved(picture, "JPEG", 85)
    assert image_decode.encode_image(picture, b"png") == _saved(picture, "PNG", -1)
    assert len(image_decode.encode_image(picture, b"jpeg", 10)) < len(jpeg)
    assert image_decode.encode_image(picture, b"no-such-format") == b""
    # Artwork apply's scaled pixmap: as QPixmap.save made it.
    pixmap = QPixmap.fromImage(picture)
    array = QByteArray()
    buffer = QBuffer(array)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert pixmap.save(buffer, "JPEG", 92)
    assert image_decode.encode_image(pixmap.toImage(), b"jpeg", 92) == bytes(array.data())

    assert image_decode.decode_image(jpeg).size() == QSize(300, 200)
    assert image_decode.decode_image(jpeg, QSize(150, 100)).size() == QSize(150, 100)
    assert image_decode.decode_image(b"not a picture").isNull()
    assert image_decode.decode_image(b"\x89PNG\r\n\x1a\nsynthetic-png").isNull()


def test_decode_to_fit_keeps_the_original_size_and_never_enlarges(qapp: Any) -> None:
    large = image_decode.decode_to_fit(_saved(_picture(900, 600), "PNG", -1), 300)
    assert large is not None
    assert (large[0].width(), large[0].height(), large[1], large[2]) == (300, 200, 900, 600)
    small = image_decode.decode_to_fit(_saved(_picture(120, 80), "JPEG", 90), 300)
    assert small is not None
    assert (small[0].width(), small[0].height(), small[1], small[2]) == (120, 80, 120, 80)
    assert image_decode.decode_to_fit(b"not a picture", 300) is None
