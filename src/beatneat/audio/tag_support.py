"""Helpers shared by the FLAC, Ogg Vorbis, APE and WMA backends (0.7.41).

They normalize what each container stores into the ``ID3Metadata`` the rest of the application
reads, and verify a staged write the same way the MP4 writer does: every managed value reads
back exactly, and the unmanaged composer/producer/publisher values are only compared when the
write set them.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from io import BytesIO
from pathlib import Path
from typing import Any

from beatneat.audio.id3_reader import EmbeddedPictureRefused, ID3Metadata
from beatneat.audio.id3_writer import (
    ID3WriteError,
    ManagedID3Values,
    several_genres_read_back,
)
from beatneat.audio.release_identity import musicbrainz_values_written
from beatneat.domain.metadata import normalize_position

# Taggers' spellings of image/jpeg (0.7.27, same aliases as the ID3 reader).
_IMAGE_MIME_ALIASES = {"image/jpg": "image/jpeg", "image/pjpeg": "image/jpeg"}
_POSITION = re.compile(r"\s*(\d{1,6})\s*(?:/\s*(\d{1,6})\s*)?")
_YEAR = re.compile(r"\d{4}")
FRONT_COVER = 3


def clean_texts(values: Iterable[object]) -> tuple[str, ...]:
    """Stripped, non-blank text values in order."""

    return tuple(clean for value in values if (clean := str(value).strip()))


def first_text(values: Iterable[object]) -> str | None:
    texts = clean_texts(values)
    return texts[0] if texts else None


def joined_text(values: Iterable[object]) -> str | None:
    """Every distinct non-blank value joined with "; " (ID3 producer credits are read so)."""

    texts = tuple(dict.fromkeys(clean_texts(values)))
    return "; ".join(texts) or None


def parse_position(value: str | None) -> tuple[int | None, int | None]:
    """``"3"`` or ``"3/12"`` (spaces and leading zeros allowed) as number and total."""

    if value is None:
        return None, None
    match = _POSITION.fullmatch(value)
    if match is None:
        return None, None
    number = int(match.group(1))
    total = int(match.group(2)) if match.group(2) is not None else None
    return number, total


def position(value: str | None, total_text: str | None) -> tuple[int | None, int | None]:
    """A safe track/disc position from a number field and an optional separate total field."""

    number, total = parse_position(value)
    if total is None and total_text is not None:
        total, _unused = parse_position(total_text)
    return normalize_position(number, total)


def leading_year(date: str | None) -> int | None:
    match = _YEAR.match(date or "")
    return int(match.group(0)) if match else None


def format_position(number: int | None, total: int | None) -> str | None:
    if number is None:
        return None
    return str(number) if total is None else f"{number}/{total}"


def image_type_from_signature(data: bytes) -> str | None:
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(data) >= 12 and data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def verified_image_type(data: bytes, declared: str | None, *, maximum_bytes: int) -> str:
    """The MIME type of bounded cover bytes whose declared type (if any) matches the bytes."""

    if not data or len(data) > maximum_bytes:
        raise EmbeddedPictureRefused(
            "Embedded artwork is empty or exceeds the 25 MB preview limit."
        )
    actual = image_type_from_signature(data)
    if actual is None:
        raise EmbeddedPictureRefused(
            "Embedded artwork has an unsupported or invalid image signature."
        )
    if declared:
        mime = declared.strip().casefold()
        mime = _IMAGE_MIME_ALIASES.get(mime, mime)
        if mime != actual:
            raise EmbeddedPictureRefused(
                "Embedded artwork type does not match its image signature."
            )
    return actual


def validate_preview_limit(maximum_bytes: int) -> None:
    if maximum_bytes < 1 or maximum_bytes > 25_000_000:
        raise ValueError("Embedded artwork limit must be between 1 byte and 25 MB.")


def image_geometry(data: bytes) -> tuple[int, int, int]:
    """Width, height and bits per pixel of a cover for a FLAC picture block (0 when unknown)."""

    try:
        from PIL import Image

        with Image.open(BytesIO(data)) as image:
            depth = {"1": 1, "L": 8, "P": 8, "RGB": 24, "RGBA": 32, "CMYK": 32}.get(image.mode, 24)
            return int(image.width), int(image.height), depth
    except Exception:
        return 0, 0, 0


def is_zero_filled(path: Path, *, sample_bytes: int = 64 * 1024) -> bool:
    """A bounded check for an all-zero file (start, middle and end samples)."""

    try:
        size = path.stat().st_size
        if size < 1:
            return True
        offsets = tuple(
            dict.fromkeys((0, max(0, size // 2 - sample_bytes // 2), max(0, size - sample_bytes)))
        )
        with path.open("rb") as stream:
            for offset in offsets:
                stream.seek(offset)
                chunk = stream.read(min(sample_bytes, size - offset))
                if not chunk or any(chunk):
                    return False
    except OSError:
        return False
    return True


def require_managed_values(actual: ID3Metadata, expected: ManagedID3Values, label: str) -> None:
    """Raise unless every managed value reads back exactly as written."""

    expected_artist = () if expected.artist is None else (expected.artist,)
    comparisons: list[tuple[object, object]] = [
        (actual.title, expected.title),
        (actual.artists, expected_artist),
        (actual.album_artist, expected.album_artist),
        (actual.album, expected.album),
        (actual.track_number, expected.track_number),
        (actual.track_total, expected.track_total),
        (actual.disc_number, expected.disc_number),
        (actual.disc_total, expected.disc_total),
        (actual.date, expected.date),
    ]
    if expected.genres is None:
        comparisons.append((actual.genre, expected.genre))
    elif not several_genres_read_back(actual.genres, expected):
        raise ID3WriteError(f"The staged {label} copy failed genre verification.")
    if expected.composer is not None:
        comparisons.append((actual.composer, expected.composer))
    if expected.producer is not None:
        comparisons.append((actual.producer, expected.producer))
    if expected.publisher is not None:
        comparisons.append((actual.publisher, expected.publisher))
    if any(actual_value != expected_value for actual_value, expected_value in comparisons):
        raise ID3WriteError(f"The staged {label} copy failed managed-tag verification.")


def require_musicbrainz_values(tags: Any, expected: ManagedID3Values, label: str) -> None:
    """Raise unless the reloaded tags carry exactly the managed MusicBrainz values (0.7.50)."""

    if expected.musicbrainz is not None and not musicbrainz_values_written(
        tags, expected.musicbrainz
    ):
        raise ID3WriteError(f"The staged {label} copy failed MusicBrainz identifier verification.")
    if expected.album_frames is not None and tags is not None:
        # 0.7.95 (ruling cl): Vorbis comments (FLAC, Ogg) carry the album frames beside the
        # identifiers; APEv2 and ASF writers leave those frames as they are.
        from mutagen._vorbis import VComment
        from mutagen.asf import ASFTags

        from beatneat.audio.album_frames import (
            asf_album_frames_written,
            vorbis_album_frames_written,
        )

        if isinstance(tags, VComment) and not vorbis_album_frames_written(
            tags, expected.album_frames
        ):
            raise ID3WriteError(f"The staged {label} copy failed album-frame verification.")
        # 0.7.96 part B: ASF (WMA) too.
        if isinstance(tags, ASFTags) and not asf_album_frames_written(tags, expected.album_frames):
            raise ID3WriteError(f"The staged {label} copy failed album-frame verification.")
    if expected.user_frames is not None:
        # 0.7.98 part A: Vorbis comments (FLAC, Ogg) and ASF (WMA) carry the rating
        # frames a duplicate removal plans; the APEv2 writer refuses such a plan.
        from beatneat.audio.user_frames import user_frames_written

        if tags is None or not user_frames_written(tags, expected.user_frames):
            raise ID3WriteError(f"The staged {label} copy failed rating-frame verification.")


def require_staging_paths(source: Path, destination: Path) -> None:
    """The checks every copy-on-stage writer makes before copying anything."""

    if source.resolve(strict=False) == destination.resolve(strict=False):
        raise ID3WriteError("The staged destination must be different from the source path.")
    if not source.is_file():
        raise ID3WriteError("The source media file is unavailable or is not a regular file.")
    if destination.exists():
        raise ID3WriteError("The staged destination already exists.")
    if not destination.parent.is_dir():
        raise ID3WriteError("The staged destination directory does not exist.")


def portable_cover_required(mime_type: str, label: str) -> None:
    if mime_type not in {"image/jpeg", "image/png"}:
        raise ID3WriteError(f"{label} cover art must be JPEG or PNG; WebP is not safely portable.")
