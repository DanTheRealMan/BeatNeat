"""0.8.64: a thumbnail worker never waits for Qt's image locks with the interpreter lock held.

Picking an image's handler takes Qt's process-wide image locks and, for a PNG or an unknown
picture, the SVG plugin's check takes a signal-slot lock. ``QImageReader.size()``,
``QImageReader.text()`` and ``QImage.fromData()`` keep the interpreter lock while they do it. A
GUI thread destroying widgets holds a signal-slot lock while it waits for the interpreter lock (a
Python object's ``disconnectNotify``), so the Albums thumbnail worker and the GUI thread waited
for each other forever: Windows qt-2 and Linux CI qt-3 in the 0.8.64 matrix, the worker in
``scaled_cover``.

Here another thread holds Qt's image lock (its device answers ``pos()`` only once released) while
``scaled_cover`` and the disk cache's ``_load_cached`` run. They must wait without the
interpreter lock, so the holder can finish. Before the fix the child process hung; it runs with
a hard timeout so this test never hangs.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from beatneat.ui import albums_controller

_WHILE_QT_PICKS_A_HANDLER = r"""
import json, sys, threading, time
from pathlib import Path
from PySide6.QtCore import QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QColor, QGuiApplication, QImage, QImageReader
from beatneat.ui import albums_controller

app = QGuiApplication([])


def encoded(fmt, width=320, height=200):
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor(20, 90, 160))
    array = QByteArray()
    buffer = QBuffer(array)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, fmt)
    return bytes(array.data())


class Holding(QBuffer):
    # Qt asks the device for its position while it picks the image's handler (its locks held).
    def __init__(self, inside, release):
        super().__init__()
        self.setData(QByteArray(encoded("PNG", 16, 16)))
        self.open(QIODevice.OpenModeFlag.ReadOnly)
        self.inside, self.release = inside, release

    def pos(self):
        if not self.inside.is_set():
            self.inside.set()
            self.release.wait(30)
        return super().pos()


def while_qt_picks_a_handler(work):
    inside, release = threading.Event(), threading.Event()
    holder = Holding(inside, release)
    held = threading.Thread(target=lambda: QImageReader(holder).read())
    held.start()
    assert inside.wait(30)
    result = []
    worker = threading.Thread(target=lambda: result.append(work()))
    worker.start()
    time.sleep(0.5)  # the worker now waits for Qt's image lock
    release.set()
    held.join(30)
    worker.join(30)
    return result[0] if result else None


cover = encoded("PNG")
scaled = while_qt_picks_a_handler(lambda: albums_controller.scaled_cover(cover, 64))

base = Path(sys.argv[1]) / "cached"
meta = albums_controller.CoverMeta(320, 200, len(cover), "image/png")
albums_controller._store(base, albums_controller.scaled_cover(cover, 64)[0], meta)
cached = while_qt_picks_a_handler(lambda: albums_controller._load_cached(base))

print(json.dumps({
    "scaled": None if scaled is None else [
        scaled[0].width(), scaled[0].height(), scaled[1], scaled[2]
    ],
    "cached": None if cached is None or cached[1] is None else [
        cached[0].width(), cached[0].height(), cached[1].width, cached[1].height, cached[1].mime
    ],
}))
"""


def test_thumbnail_decodes_wait_for_qts_image_lock_without_the_interpreter_lock(
    tmp_path: Path,
) -> None:
    try:
        completed = subprocess.run(
            [sys.executable, "-c", _WHILE_QT_PICKS_A_HANDLER, str(tmp_path)],
            capture_output=True,
            text=True,
            timeout=120,
            env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
            check=False,
        )
    except subprocess.TimeoutExpired:
        pytest.fail(
            "a thumbnail decode waited for Qt's image lock with the interpreter lock held: "
            "the thread holding the image lock could never finish"
        )
    assert completed.returncode == 0, completed.stderr[-2_000:]
    outcome = json.loads(completed.stdout.strip().splitlines()[-1])
    assert outcome == {"scaled": [64, 40, 320, 200], "cached": [64, 40, 320, 200, "image/png"]}


def _encoded(fmt: str, width: int, height: int) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (width, height), "firebrick").save(buffer, format=fmt)
    return buffer.getvalue()


@pytest.mark.parametrize("fmt", ["PNG", "JPEG", "BMP"])
def test_a_cover_decodes_scaled_with_its_original_size(qapp: Any, fmt: str) -> None:
    decoded = albums_controller.scaled_cover(_encoded(fmt, 900, 600), 300)
    assert decoded is not None
    image, width, height = decoded
    assert (width, height) == (900, 600)
    assert (image.width(), image.height()) == (300, 200)


def test_a_small_cover_keeps_its_size_and_an_undecodable_one_has_none(qapp: Any) -> None:
    decoded = albums_controller.scaled_cover(_encoded("PNG", 120, 80), 300)
    assert decoded is not None
    image, width, height = decoded
    assert (image.width(), image.height(), width, height) == (120, 80, 120, 80)
    assert albums_controller.scaled_cover(b"\x89PNG\r\n\x1a\nsynthetic-png", 300) is None
    assert albums_controller.scaled_cover(b"not a picture at all", 300) is None
