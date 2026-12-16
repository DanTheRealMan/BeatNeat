"""Lossless conversion of WAV and Shorten (SHN) sources to FLAC (0.7.42).

WAV and SHN files are left as they are unless the conversion option is on: an option converts
them losslessly to FLAC (on by default), and another replaces the files, the originals going to
the recovery folder (on by default).

BeatNeat never tags a WAV or SHN file and never inventories one as a track. With the setting
*Convert WAV and SHN to FLAC (lossless)* on, a confirmed conversion writes a FLAC next to the
source (same folder, same stem, ``.flac``) and promotes it only after the decoded audio of the
FLAC is proven identical to the decoded audio of the source. With *Replace converted originals*
on, the original then moves to verified managed recovery (never deleted) and Undo brings it back.

This module holds the pure rules shared by the application service, the automation interfaces and
the desktop: which files are conversion sources, where the FLAC goes, which sidecar files are
reported (and left untouched), how WAV ``LIST/INFO`` tags map to Vorbis comments and which PCM
sample formats convert losslessly.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePath
from typing import Final, Literal

from beatneat.domain.path_limits import bounded_operation_name

# Containers the lossless conversion turns into FLAC (compared case-insensitively: ".WAV" is
# common).
# 0.8.61: .wave is a WAV name too (the format registry reads both).
WAV_SOURCE_SUFFIXES: Final[frozenset[str]] = frozenset({".wav", ".wave"})
LOSSLESS_CONVERSION_SOURCE_SUFFIXES: Final[frozenset[str]] = WAV_SOURCE_SUFFIXES | {".shn"}
FLAC_SUFFIX: Final = ".flac"

# Files beside a source that describe it (etree checksum and info files, cue sheets). They are
# reported and never renamed, moved or rewritten: an ".md5" names the ".shn" bytes, an ".ffp" the
# FLAC audio of a set, a ".txt" the show; the user decides what to do with them.
SIDECAR_SUFFIXES: Final[frozenset[str]] = frozenset(
    {".txt", ".tag", ".md5", ".ffp", ".st5", ".sfv", ".log", ".cue", ".nfo", ".m3u", ".m3u8"}
)

# WAV LIST/INFO chunk ids carried into the FLAC's Vorbis comments through the FLAC tag
# writer's managed fields (``audio.flac_media.stage_flac_metadata_copy``); every other INFO
# tag (ICMT comments, IENG, ISFT, ratings ...) is kept in the journal only.
INFO_TO_VORBIS: Final[Mapping[str, str]] = {
    "INAM": "TITLE",
    "IART": "ARTIST",
    "IPRD": "ALBUM",
    "ICRD": "DATE",
    "IGNR": "GENRE",
    "ITRK": "TRACKNUMBER",
    "IPRT": "TRACKNUMBER",
}
# One Vorbis comment value at most this long (the command line that carries it is bounded too).
MAXIMUM_VORBIS_VALUE_CHARS: Final = 1024
_TRACK = re.compile(r"^\s*(\d{1,4})\s*(?:/\s*(\d{1,4}))?\s*$")

# Decoded sample formats that convert to FLAC without loss, by the codec name ffprobe reports.
# Integer PCM of 8, 16 or 24 bits (WAV) and Shorten's 8- or 16-bit samples; anything else
# (floating-point or 32-bit PCM, ADPCM or MP3 inside a RIFF container) is reported as
# unsupported. 8-bit audio is stored as 16-bit FLAC (ffmpeg's FLAC encoder has no 8-bit mode):
# every sample is widened exactly, and the conversion is verified both ways (the FLAC decodes to
# the widened samples, and narrowed back to 8 bits it decodes to the original bytes).
LOSSLESS_PCM_CODECS: Final[Mapping[str, int]] = {
    "pcm_u8": 8,
    "pcm_s16le": 16,
    "pcm_s16be": 16,
    "pcm_s24le": 24,
    "pcm_s24be": 24,
}
SHORTEN_CODEC: Final = "shorten"
_SHORTEN_SAMPLE_BITS: Final[Mapping[str, int]] = {"s16": 16, "s16p": 16, "u8": 8, "u8p": 8}

type ConversionSourceFormat = Literal["wav", "shn"]
type ConversionItemStatus = Literal[
    "ready",
    "collision",
    "unsupported",
    "unreadable",
    "changed",
    "conversion_disabled",
    "ffmpeg_unavailable",
]
type ConversionOutcome = Literal[
    "converted",
    "damaged_source",
    "verification_failed",
    "collision",
    "changed",
    "unsupported",
    "failed",
    "skipped",
]

CONVERSION_DISABLED_REASON: Final = (
    "Converting WAV and SHN files to FLAC is turned off (Settings > Audio and formats > Formats "
    "and conversion > Lossless conversion); the files are left as they are."
)
FFMPEG_UNAVAILABLE_REASON: Final = (
    "ffmpeg was not found, so WAV and SHN files cannot be converted; set its path in Settings > "
    "Audio and formats > Formats and conversion > ffmpeg executable. Nothing else is affected."
)


def is_lossless_conversion_source(path: str | PurePath) -> bool:
    """Whether a path names a WAV or SHN file (hidden names and staging copies excluded)."""

    name = PurePath(path).name
    return (
        not name.startswith(".")
        and PurePath(name).suffix.casefold() in LOSSLESS_CONVERSION_SOURCE_SUFFIXES
    )


def conversion_source_format(path: str | PurePath) -> ConversionSourceFormat:
    """``wav`` or ``shn`` for a conversion source; ValueError for anything else."""

    suffix = PurePath(path).suffix.casefold()
    if suffix in WAV_SOURCE_SUFFIXES:
        return "wav"
    if suffix == ".shn":
        return "shn"
    raise ValueError("Only WAV and SHN files are converted to FLAC.")


def flac_target_path(source: Path) -> Path:
    """The FLAC a conversion writes: same folder, same stem, ``.flac`` (lower case)."""

    return source.with_name(f"{source.stem}{FLAC_SUFFIX}")


def staging_path(target: Path, operation_id: str) -> Path:
    """The hidden, operation-unique copy encoded and verified before promotion.

    A leading "." keeps it hidden on the NAS and from Plex, and every library scan skips it
    (``audio.media.is_hidden_or_staging_name``). Since 0.7.60 the stem is shortened when the name
    would exceed a file-system limit (``domain/path_limits.bounded_operation_name``); the
    conversion journal records the exact path.
    """

    return target.with_name(
        bounded_operation_name(
            stem=target.stem,
            token=operation_id,
            marker="convert-stage",
            suffix=FLAC_SUFFIX,
            parent=target.parent,
        )
    )


def encode_path(target: Path, operation_id: str) -> Path:
    """The hidden, untagged FLAC ffmpeg writes before the tag writer stages the tags."""

    return target.with_name(
        bounded_operation_name(
            stem=target.stem,
            token=operation_id,
            marker="convert-encode",
            suffix=FLAC_SUFFIX,
            parent=target.parent,
        )
    )


def is_sidecar_name(name: str) -> bool:
    """A checksum, info or cue file a conversion reports and leaves untouched."""

    return not name.startswith(".") and PurePath(name).suffix.casefold() in SIDECAR_SUFFIXES


def lossless_sample_bits(codec_name: str, *, sample_format: str | None = None) -> int | None:
    """Bits per sample of a source BeatNeat converts losslessly, or None (unsupported)."""

    if codec_name in LOSSLESS_PCM_CODECS:
        return LOSSLESS_PCM_CODECS[codec_name]
    if codec_name == SHORTEN_CODEC and sample_format is not None:
        return _SHORTEN_SAMPLE_BITS.get(sample_format)
    return None


def flac_sample_bits(source_bits: int) -> int:
    """The FLAC's bit depth: the source's, except 8-bit audio, stored as exact 16-bit."""

    return 16 if source_bits == 8 else source_bits


def unsupported_codec_reason(codec_name: str, *, sample_format: str | None = None) -> str:
    """Plain-language reason a source is not converted."""

    if codec_name.startswith("pcm_f"):
        return (
            f"Floating-point PCM ({codec_name}) cannot be stored in FLAC without loss; "
            "the file is left as it is."
        )
    if codec_name == SHORTEN_CODEC:
        return (
            f"Shorten audio with {sample_format or 'unknown'} samples is not converted; the file "
            "is left as it is."
        )
    if codec_name.startswith("pcm_s32"):
        return "32-bit integer PCM is not converted; the file is left as it is."
    return (
        f"The audio is {codec_name or 'of an unknown codec'}, not plain integer PCM; converting "
        "it to FLAC would not keep the original encoding, so the file is left as it is."
    )


@dataclass(frozen=True, slots=True)
class VorbisMapping:
    """WAV INFO tags carried into the FLAC, and the ones only kept in the journal."""

    comments: tuple[tuple[str, str], ...]
    unmapped: tuple[tuple[str, str], ...]


def vorbis_comments_from_info(info: Mapping[str, str]) -> VorbisMapping:
    """Map WAV LIST/INFO values to Vorbis comments (first value of a field wins).

    ``ITRK``/``IPRT`` "3/12" become TRACKNUMBER 3 and TRACKTOTAL 12; a track value that is not a
    number is kept in the journal only. Values are stripped, control characters removed and
    bounded to :data:`MAXIMUM_VORBIS_VALUE_CHARS`; an empty value is dropped.
    """

    comments: dict[str, str] = {}
    unmapped: list[tuple[str, str]] = []
    for chunk_id, raw_value in info.items():
        value = clean_tag_value(raw_value)
        if not value:
            continue
        field = INFO_TO_VORBIS.get(chunk_id)
        if field is None:
            unmapped.append((chunk_id, value))
            continue
        if field == "TRACKNUMBER":
            match = _TRACK.match(value)
            if match is None:
                unmapped.append((chunk_id, value))
                continue
            comments.setdefault("TRACKNUMBER", str(int(match.group(1))))
            if match.group(2) is not None:
                comments.setdefault("TRACKTOTAL", str(int(match.group(2))))
            continue
        comments.setdefault(field, value)
    return VorbisMapping(comments=tuple(comments.items()), unmapped=tuple(unmapped))


def clean_tag_value(value: str) -> str:
    """Remove NULs and other control characters, collapse edges, bound the length."""

    cleaned = "".join(
        character if character.isprintable() or character == " " else " "
        for character in value.replace("\x00", "")
    ).strip()
    return cleaned[:MAXIMUM_VORBIS_VALUE_CHARS]
