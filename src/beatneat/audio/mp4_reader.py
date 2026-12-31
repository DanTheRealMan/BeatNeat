"""Read-only MP4/M4A metadata inspection."""

from __future__ import annotations

import re
from os import PathLike
from pathlib import Path
from typing import Any, cast

from mutagen import MutagenError
from mutagen.mp4 import MP4, MP4Cover

from beatneat.audio.id3_reader import (
    EMPTY_ID3_METADATA,
    EMPTY_TECHNICAL_METADATA,
    EmbeddedArtworkPreview,
    EmbeddedPictureRefused,
    ID3Metadata,
    InspectionResult,
    TechnicalMetadata,
)
from beatneat.audio.mp4_samples import read_mp4_audio_samples, read_mp4_decoder_config
from beatneat.domain.genre_values import split_genre_values
from beatneat.domain.metadata import normalize_position

_TITLE = "\N{COPYRIGHT SIGN}nam"
_ARTIST = "\N{COPYRIGHT SIGN}ART"
_ALBUM_ARTIST = "aART"
_ALBUM = "\N{COPYRIGHT SIGN}alb"
_DATE = "\N{COPYRIGHT SIGN}day"
_GENRE = "\N{COPYRIGHT SIGN}gen"
_COMPOSER = "\N{COPYRIGHT SIGN}wrt"
_COVER = "covr"
_COMPILATION = "cpil"
_PRODUCER = "----:com.apple.iTunes:PRODUCER"
_PUBLISHER = "----:com.apple.iTunes:PUBLISHER"
# After the two bytes of an AAC-LC configuration: the SBR extension, and that it is not used.
_NO_SBR = b"\x56\xe5\x00"


def inspect_mp4(path: str | PathLike[str]) -> InspectionResult:
    """Inspect an AAC/ALAC MP4 audio container without modifying it."""

    from beatneat.audio.tag_editor import read_native_custom_text

    try:
        audio = _load_mp4(path)
        metadata = _metadata(audio.tags or {})
        technical = _technical(audio, path)
        status = "ok" if audio.tags else "no_tags"
        return InspectionResult(
            status=status,
            metadata=metadata,
            technical=technical,
            custom_tag_values=read_native_custom_text("mp4", audio.tags),
        )
    except (MutagenError, OSError, TypeError, ValueError) as exc:
        message = (
            "The file is zero-filled and contains no recoverable MP4/M4A audio data."
            if _is_zero_filled(Path(path))
            else str(exc) or exc.__class__.__name__
        )
        return InspectionResult(
            status="error",
            metadata=EMPTY_ID3_METADATA,
            technical=EMPTY_TECHNICAL_METADATA,
            error_message=message,
        )


def _is_zero_filled(path: Path, *, sample_bytes: int = 64 * 1024) -> bool:
    """Detect a bounded all-zero file without reading a multi-megabyte media object."""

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


def read_mp4_embedded_front_cover(
    path: str | PathLike[str], *, maximum_bytes: int = 25_000_000
) -> EmbeddedArtworkPreview | None:
    """Return the first bounded, signature-verified MP4 cover image."""

    if maximum_bytes < 1 or maximum_bytes > 25_000_000:
        raise ValueError("Embedded artwork limit must be between 1 byte and 25 MB.")
    audio = _load_mp4(path)
    covers = tuple((audio.tags or {}).get(_COVER, ()))
    if not covers:
        return None
    data = bytes(covers[0])
    if not data or len(data) > maximum_bytes:
        raise EmbeddedPictureRefused(
            "Embedded artwork is empty or exceeds the 25 MB preview limit."
        )
    mime_type = _image_type_from_signature(data)
    if mime_type is None:
        raise EmbeddedPictureRefused(
            "Embedded artwork has an unsupported or invalid image signature."
        )
    return EmbeddedArtworkPreview(data=data, mime_type=mime_type, description="Embedded cover")


def read_mp4_compilation_flag(path: str | PathLike[str]) -> bool:
    """Return the MP4 compilation flag (``cpil``) without writing."""

    tags = _load_mp4(path).tags or {}
    value = tags.get(_COMPILATION)
    if isinstance(value, list):
        value = value[0] if value else None
    return bool(value)


def _load_mp4(path: str | PathLike[str]) -> Any:
    audio = cast(Any, MP4)(path)
    info = audio.info
    codec = str(getattr(info, "codec", "")).casefold()
    if not (codec.startswith("mp4a") or codec.startswith("alac")):
        raise ValueError("The MP4 container does not contain supported AAC or ALAC audio.")
    return audio


def metadata_from_mp4_tags(tags: Any) -> ID3Metadata:
    """The metadata the reader reports for loaded MP4 tags (the writer compares credits, 0.7.51)."""

    return _metadata(tags)


def _metadata(tags: Any) -> ID3Metadata:
    track_number, track_total = _position(tags, "trkn")
    disc_number, disc_total = _position(tags, "disk")
    date = _text(tags, _DATE)
    match = re.match(r"\d{4}", date or "")
    return ID3Metadata(
        title=_text(tags, _TITLE),
        artists=_texts(tags, _ARTIST),
        album_artist=_text(tags, _ALBUM_ARTIST),
        album=_text(tags, _ALBUM),
        track_number=track_number,
        track_total=track_total,
        disc_number=disc_number,
        disc_total=disc_total,
        year=int(match.group(0)) if match else None,
        date=date,
        genre=_text(tags, _GENRE),
        genres=split_genre_values(_texts(tags, _GENRE)),
        artwork_count=len(tags.get(_COVER, ())),
        composer=_text(tags, _COMPOSER),
        producer=_freeform_text(tags, _PRODUCER),
        publisher=_freeform_text(tags, _PUBLISHER),
        work=_text(tags, "\N{COPYRIGHT SIGN}wrk"),
        movement_name=_text(tags, "\N{COPYRIGHT SIGN}mvn"),
        movement_number=_text(tags, "\N{COPYRIGHT SIGN}mvi"),
    )


def _technical(audio: Any, path: str | PathLike[str]) -> TechnicalMetadata:
    info = audio.info
    duration = _positive_float(getattr(info, "length", None))
    bitrate = _positive_int(getattr(info, "bitrate", None))
    if bitrate is None or duration is None:
        # 0.7.58: Mutagen's bit rate is the esds ``avgBitrate`` field and its length the media
        # header's duration; a writer may leave either 0 (fragmented YouTube DASH audio has no
        # average and empty moov sample tables). Both are then taken from the audio track's own
        # samples (``audio/mp4_samples``): their bytes over their playing time. Without readable
        # samples they stay unknown, and the audit reports them missing as before.
        samples = read_mp4_audio_samples(path)
        if samples is not None:
            if duration is None:
                duration = samples.sample_seconds
            if bitrate is None:
                bitrate = samples.average_bitrate
    return TechnicalMetadata(
        duration_seconds=duration,
        bitrate=bitrate,
        sample_rate=_positive_int(getattr(info, "sample_rate", None)),
        channels=mp4_channels(info, path),
    )


def mp4_channels(info: Any, path: str | PathLike[str]) -> int | None:
    """The channels of a loaded file. 0.9.10: the sample entry of an AAC file says 2 for a mono
    song too (FFmpeg before 7 and iTunes write that), and Mutagen takes it where mono AAC could
    hide parametric stereo. That needs SBR: an AAC-LC track that says it has none, or whose rate
    is above 24 kHz, is mono."""

    channels = _positive_int(getattr(info, "channels", None))
    if channels != 2 or getattr(info, "codec_description", "") != "AAC LC":
        return channels
    from beatneat.audio.aac_global_gain import parse_audio_specific_config

    data = read_mp4_decoder_config(path)
    try:
        config = parse_audio_specific_config(data)
    except ValueError:
        return channels
    plain = config.sample_rate > 24_000 or data[2:5] == _NO_SBR
    return 1 if config.channel_configuration == 1 and plain else channels


def _texts(tags: Any, key: str) -> tuple[str, ...]:
    values = tags.get(key, ())
    return tuple(clean for value in values if (clean := str(value).strip()))


def _text(tags: Any, key: str) -> str | None:
    values = _texts(tags, key)
    return values[0] if values else None


def _freeform_text(tags: Any, key: str) -> str | None:
    values = tags.get(key, ())
    decoded: list[str] = []
    for value in values:
        if isinstance(value, bytes):
            text = value.decode("utf-8", errors="replace").strip()
        else:
            text = str(value).strip()
        if text:
            decoded.append(text)
    return "; ".join(decoded) or None


def _position(tags: Any, key: str) -> tuple[int | None, int | None]:
    values = tags.get(key, ())
    if not values:
        return None, None
    value = values[0]
    if not isinstance(value, tuple) or len(value) != 2:
        return None, None
    number = value[0] if isinstance(value[0], int) and value[0] > 0 else None
    total = value[1] if isinstance(value[1], int) and value[1] > 0 else None
    if number is None:
        return None, None
    return normalize_position(number, total)


def _positive_int(value: object) -> int | None:
    return int(value) if isinstance(value, int | float) and value > 0 else None


def _positive_float(value: object) -> float | None:
    return float(value) if isinstance(value, int | float) and value > 0 else None


def _image_type_from_signature(data: bytes) -> str | None:
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(data) >= 12 and data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def mp4_cover_format(mime_type: str) -> int:
    """Map a validated image MIME type to Mutagen's MP4 cover format."""

    if mime_type == "image/jpeg":
        return int(MP4Cover.FORMAT_JPEG)
    if mime_type == "image/png":
        return int(MP4Cover.FORMAT_PNG)
    raise ValueError("MP4 cover art supports JPEG or PNG images only.")
