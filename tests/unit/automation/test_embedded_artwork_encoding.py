"""Embedded covers: large opaque lossless scans are stored as high-quality JPEG."""

import os
from io import BytesIO

from PIL import Image

from beatneat.automation.service import _embedded_artwork


def _png(size: int, *, mode: str = "RGB", noisy: bool = True) -> bytes:
    if noisy:  # incompressible pixels make a realistically large PNG scan
        image = Image.frombytes(mode, (size, size), os.urandom(size * size * len(mode)))
    else:
        image = Image.new(mode, (size, size), "white")
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def test_large_opaque_png_is_embedded_as_jpeg_at_full_size() -> None:
    data = _png(900)
    assert len(data) > 1_500_000

    artwork = _embedded_artwork(data, "image/png", 3000)

    assert artwork.mime_type == "image/jpeg"
    assert len(artwork.data) < len(data)
    with Image.open(BytesIO(artwork.data)) as decoded:
        assert decoded.size == (900, 900)


def test_small_png_and_transparent_png_are_kept_lossless() -> None:
    small = _png(300, noisy=False)
    assert _embedded_artwork(small, "image/png", 3000).data == small

    transparent = _png(900, mode="RGBA")
    artwork = _embedded_artwork(transparent, "image/png", 3000)
    assert artwork.mime_type == "image/png"
    assert artwork.data == transparent
