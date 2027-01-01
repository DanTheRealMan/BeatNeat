"""Audio files BeatNeat does not read, and what their first bytes hold (0.7.98, part B).

0.7.98 part B. Example: after an old copy failure, a library held hundreds of 0-byte audio files;
some were Shorten (``.shn``) and ``.wav`` stubs that were never in the inventory (the scan skipped
every format it does not read), and empty ``.dff`` and ``.iso`` files sat in a 5.1 surround
album's folders. A library scan now
lists such files (``scan_unsupported_audio``) with their size and what their bytes are, so lost
audio of any extension is seen; ``library.unsupported_audio.list`` reads the list.

:data:`UNSUPPORTED_AUDIO` names each extension (its label, whether it is lossless, and the
operation that can make it readable, if any); :func:`sniff_unsupported` tells the container from
at most 4 KiB at the start (``empty`` for a 0-byte file).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from os import PathLike
from pathlib import Path, PurePath
from typing import Final

from beatneat.audio.formats import SUPPORTED_MEDIA_SUFFIXES


@dataclass(frozen=True, slots=True)
class UnsupportedAudioFormat:
    """One extension of audio BeatNeat does not read."""

    suffix: str
    label: str
    lossless: bool
    # The operation that can turn it into a format BeatNeat reads (None: none).
    convert_operation: str | None = None


def _format(
    suffix: str, label: str, *, lossless: bool, convert: str | None = None
) -> tuple[str, UnsupportedAudioFormat]:
    return suffix, UnsupportedAudioFormat(suffix, label, lossless, convert)


_LOSSLESS_CONVERSION: Final = "library.convert_lossless.candidates"
UNSUPPORTED_AUDIO: Final[Mapping[str, UnsupportedAudioFormat]] = dict(
    (
        _format(".shn", "Shorten (lossless)", lossless=True, convert=_LOSSLESS_CONVERSION),
        _format(".iso", "disc image (SACD/DVD-Audio/CD)", lossless=True),
        _format(".tta", "True Audio", lossless=True),
        _format(".tak", "TAK", lossless=True),
        _format(".ofr", "OptimFROG", lossless=True),
        _format(".ofs", "OptimFROG", lossless=True),
        _format(".aac", "raw AAC (ADTS)", lossless=False),
        _format(".m4b", "MP4 audiobook", lossless=False),
        _format(".m4p", "protected MP4 (iTunes DRM)", lossless=False),
        _format(".ac3", "Dolby Digital (AC-3)", lossless=False),
        _format(".dts", "DTS", lossless=False),
        _format(".ra", "RealAudio", lossless=False),
        _format(".rm", "RealMedia", lossless=False),
        _format(".au", "Sun/NeXT audio", lossless=True),
        _format(".snd", "Sun/NeXT audio", lossless=True),
        _format(".caf", "Core Audio Format", lossless=True),
        _format(".amr", "AMR speech", lossless=False),
    )
)
# Never both: a registry format is read, not listed.
if not set(UNSUPPORTED_AUDIO).isdisjoint(SUPPORTED_MEDIA_SUFFIXES):
    raise RuntimeError("An audio format cannot be both supported and unsupported.")

CONTENT_LABELS: Final[Mapping[str, str]] = {
    "empty": "no bytes (lost audio)",
    "shn": "a Shorten stream",
    "wav": "a RIFF WAVE file",
    "rf64": "an RF64 (large WAVE) file",
    "aiff": "an AIFF file",
    "dsd_dff": "a DSDIFF (DSD) file",
    "dsd_dsf": "a DSF (DSD) file",
    "wavpack": "a WavPack stream",
    "tta": "a True Audio stream",
    "musepack": "a Musepack stream",
    "ogg": "an Ogg stream",
    "matroska": "a Matroska/WebM file",
    "mp4": "MP4 audio",
    "mpeg": "MPEG audio",
    "flac": "a FLAC stream",
    "ape": "Monkey's Audio",
    "zeros": "only zero bytes (lost audio)",
    "unknown": "bytes of no known audio format",
}
_SNIFF: Final = 4_096


def unsupported_audio_format(path: str | PathLike[str]) -> UnsupportedAudioFormat | None:
    """The unsupported audio format a name's extension names, else None."""

    return UNSUPPORTED_AUDIO.get(PurePath(path).suffix.casefold())


def sniff_bytes(head: bytes) -> str:
    """What the first bytes of a file are (see :data:`CONTENT_LABELS`)."""

    if not head:
        return "empty"
    if head.startswith(b"ajkg"):
        return "shn"
    if head.startswith(b"RIFF") and head[8:12] == b"WAVE":
        return "wav"
    if head.startswith(b"RF64") or head.startswith(b"BW64"):
        return "rf64"
    if head.startswith(b"FORM") and head[8:12] in {b"AIFF", b"AIFC"}:
        return "aiff"
    if head.startswith(b"FRM8") and head[12:16] == b"DSD ":
        return "dsd_dff"
    if head.startswith(b"DSD "):
        return "dsd_dsf"
    if head.startswith(b"wvpk"):
        return "wavpack"
    if head.startswith(b"TTA1"):
        return "tta"
    if head.startswith((b"MPCK", b"MP+")):
        return "musepack"
    if head.startswith(b"OggS"):
        return "ogg"
    if head.startswith(b"\x1aE\xdf\xa3"):
        return "matroska"
    if len(head) >= 12 and head[4:8] == b"ftyp":
        return "mp4"
    if head.startswith(b"fLaC"):
        return "flac"
    if head.startswith(b"MAC "):
        return "ape"
    if head.startswith(b"ID3") or (len(head) >= 2 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0):
        return "mpeg"
    if not head.strip(b"\x00"):
        return "zeros"
    return "unknown"


def sniff_unsupported(path: str | PathLike[str]) -> str | None:
    """:func:`sniff_bytes` of a file's first 4 KiB; None when it cannot be read."""

    try:
        with Path(path).open("rb") as stream:
            return sniff_bytes(stream.read(_SNIFF))
    except OSError:
        return None


def lost_audio(content: str | None) -> bool:
    """Whether the bytes hold no audio at all (an empty or all-zero file)."""

    return content in {"empty", "zeros"}


__all__ = [
    "CONTENT_LABELS",
    "UNSUPPORTED_AUDIO",
    "UnsupportedAudioFormat",
    "lost_audio",
    "sniff_bytes",
    "sniff_unsupported",
    "unsupported_audio_format",
]
