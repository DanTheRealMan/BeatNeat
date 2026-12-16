"""Synthetic covers and tracks for the cover facts tests (0.8.14). Temporary files only."""

from __future__ import annotations

import io
from pathlib import Path

from mutagen.id3 import APIC, ID3, TALB, TIT2, TPE1, TPE2
from PIL import Image, ImageDraw

from beatneat.audio.synthetic_media import mpeg_frames


def picture(
    side: int, *, seed: int = 1, quality: int = 90, kind: str = "JPEG", height: int | None = None
) -> bytes:
    """A cover of ``side`` x ``height`` pixels whose content depends on ``seed`` (two seeds are
    two pictures; one seed at two qualities or sizes is one picture re-encoded)."""

    tall = height or side
    image = Image.new("RGB", (side, tall), (20 * seed % 255, 90, 160))
    draw = ImageDraw.Draw(image)
    for index in range(6):
        left = (seed * 37 + index * 53) % max(1, side - side // 4)
        top = (seed * 61 + index * 29) % max(1, tall - tall // 4)
        shade = (seed * 83 + index * 41) % 255
        draw.rectangle(
            (left, top, left + side // 4, top + tall // 4), fill=(shade, 255 - shade, shade // 2)
        )
    draw.ellipse((side // 8, tall // 3, side // 2, tall // 2 + tall // 3), fill=(250, 240, 10))
    out = io.BytesIO()
    if kind == "JPEG":
        image.save(out, "JPEG", quality=quality)
    else:
        image.save(out, kind)
    return out.getvalue()


def track(
    path: Path,
    *,
    title: str,
    album: str = "Glasshouse",
    artist: str = "Juniper Vale",
    album_artist: str | None = "Juniper Vale",
    cover: bytes | None = None,
    mime: str = "image/jpeg",
    frames: int = 120,
) -> Path:
    """An MP3 with an ID3 tag (and an APIC front cover when ``cover`` is given)."""

    path.parent.mkdir(parents=True, exist_ok=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=[title]))
    tags.add(TPE1(encoding=3, text=[artist]))
    tags.add(TALB(encoding=3, text=[album]))
    if album_artist:
        tags.add(TPE2(encoding=3, text=[album_artist]))
    if cover is not None:
        tags.add(APIC(encoding=3, mime=mime, type=3, desc="Front cover", data=cover))
    path.write_bytes(b"")
    tags.save(path, v2_version=3)
    with path.open("ab") as stream:
        stream.write(mpeg_frames(layer=3, frames=frames, kbps=128))
    return path


def set_cover(path: Path, cover: bytes | None, *, mime: str = "image/jpeg") -> None:
    """Replace a track's pictures (a later write by another tool)."""

    tags = ID3(path)
    tags.delall("APIC")
    if cover is not None:
        tags.add(APIC(encoding=3, mime=mime, type=3, desc="Front cover", data=cover))
    tags.save(path, v2_version=3)
