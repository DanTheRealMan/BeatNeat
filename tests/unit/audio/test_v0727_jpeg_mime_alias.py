"""v0.7.27: an APIC frame that declares "image/jpg" (or "image/pjpeg") over JPEG bytes is a JPEG.

Example: 23 files could not be selected for a group because reading their cover raised
"Embedded artwork type does not match its image signature": every one had an APIC frame with the
MIME type "image/jpg", a common non-standard alias taggers write, over JPEG data (FF D8), for
example "My Music\\_Christmas\\Elton John - Step into Christmas.mp3". The alias now reads as
image/jpeg, case-insensitively, and the cover is reported (and so re-embedded) as image/jpeg. A
type that names another format is still refused.
"""

from __future__ import annotations

import base64
from pathlib import Path

import pytest
from mutagen.id3 import APIC, ID3

from beatneat.audio.id3_reader import read_embedded_front_cover
from beatneat.audio.id3_writer import EmbeddedArtwork
from beatneat.audio.media import read_media_embedded_front_cover

_JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00synthetic-jpeg-payload\xff\xd9"
_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def _with_cover(tmp_path: Path, mime: str, data: bytes) -> Path:
    path = tmp_path / "Elton John - Step into Christmas.mp3"
    tags = ID3()
    tags.add(APIC(encoding=3, mime=mime, type=3, desc="Front", data=data))
    tags.save(path)
    return path


@pytest.mark.parametrize("mime", ["image/jpg", "IMAGE/JPG", " image/jpg ", "image/pjpeg"])
def test_a_jpeg_alias_over_jpeg_bytes_reads_as_image_jpeg(tmp_path: Path, mime: str) -> None:
    path = _with_cover(tmp_path, mime, _JPEG)

    preview = read_media_embedded_front_cover(path)

    assert preview is not None
    assert preview.data == _JPEG
    assert preview.mime_type == "image/jpeg"
    # A rewrite embeds the normalized type, which the writer's own check accepts.
    assert EmbeddedArtwork(data=preview.data, mime_type=preview.mime_type).mime_type == (
        "image/jpeg"
    )


@pytest.mark.parametrize(
    ("mime", "data"),
    [
        ("image/png", _JPEG),  # a declared PNG over JPEG bytes
        ("image/jpg", _PNG),  # the alias over PNG bytes
        ("image/pjpeg", b"not an image"),
        ("image/gif", _JPEG),
    ],
)
def test_a_real_mismatch_is_still_refused(tmp_path: Path, mime: str, data: bytes) -> None:
    path = _with_cover(tmp_path, mime, data)

    with pytest.raises(ValueError, match="does not match its image signature"):
        read_embedded_front_cover(path)


def test_the_writer_still_takes_only_the_standard_type() -> None:
    with pytest.raises(ValueError, match="must match its byte signature"):
        EmbeddedArtwork(data=_JPEG, mime_type="image/jpg")
