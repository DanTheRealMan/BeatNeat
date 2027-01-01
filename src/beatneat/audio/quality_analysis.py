"""Reading one file's audio-quality profile (0.7.88 part B).

* :func:`read_header` reads the header facts with Mutagen and a few bytes of the file: the codec,
  bit rate and its mode, sample rate, bit depth, channels and stereo mode, the encoder and its
  preset (an MP3's LAME/Xing/VBRI header, including the lowpass LAME records; an MP4's encoder
  tag; a FLAC or Ogg vendor string), DRM (an ``.m4p`` file, a protected MP4 sample entry, a WMA
  content-encryption object), the FLAC STREAMINFO MD5, ReplayGain tags and an MP3's CRC flag.
  Cheap: a few kilobytes of the file.
* :func:`decode_profile` decodes the audio with ffmpeg (``ffmpeg_executable``, as the lossless
  conversion of 0.7.42) into 16-bit PCM and measures it (``audio/quality_metrics``), with ffmpeg's
  own ``astats`` (the bits a lossless file really uses) and ``ebur128`` (EBU R128 integrated
  loudness and loudness range) in the same pass, counts the decoder's error messages (with CRC
  checks on: ``-err_detect crccheck``) and, for a FLAC file whose STREAMINFO carries an MD5,
  checks the decoded samples against it (ffmpeg's ``md5`` muxer, in the same pass). ``seconds``
  0 decodes the whole file; otherwise three windows (the start, the middle and the end) of
  ``seconds`` together, which also tells a file whose end is missing.

Every invocation is an argument list without a shell, reads nothing from stdin, is bounded in time
and output, and is killed when the caller cancels. The file is only read. When ffmpeg cannot be
found the profile keeps its header facts (``decoder_missing``).
"""

from __future__ import annotations

import itertools
import math
import os
import re
import subprocess  # nosec B404
import sys
import tempfile
import threading
import time
from collections import Counter
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from typing import Any, BinaryIO, Final, cast

from beatneat.audio import quality_metrics as metrics
from beatneat.audio.sound_note import note_text
from beatneat.domain.audio_quality import (
    DSD_CODECS,
    LOSSLESS_CODECS,
    DecodedFacts,
    HeaderFacts,
    QualityProfile,
)
from beatneat.filesystem.executables import find_executable
from beatneat.media_reads import read_slot

# A whole-file decode larger than this (16-bit PCM) falls back to the three windows.
MAX_PCM_BYTES: Final = 256 * 1024 * 1024
MIN_TIMEOUT_SECONDS: Final = 120.0
SECONDS_PER_MEBIBYTE: Final = 3.0
WINDOWS: Final = 3
# The tail window reads this much past the header's length, so a short decode is missing audio.
TAIL_SLACK_SECONDS: Final = 5.0
MAX_ERROR_MESSAGES: Final = 5
_STDERR_TAIL_LINES: Final = 400
_CHUNK: Final = 1024 * 1024
_HEADER_SCAN_BYTES: Final = 256 * 1024
# WMA content encryption (DRM) objects: ASF_Content_Encryption_Object and
# ASF_Extended_Content_Encryption_Object, as stored (little-endian GUIDs).
_ASF_ENCRYPTION_GUIDS: Final = (
    bytes.fromhex("FBB3112223BDD211B4B700A0C955FC6E"),
    bytes.fromhex("14E68A292226174CB935DAE07EE9289C"),
)
_MP4_PROTECTED_ENTRIES: Final = frozenset({"drms", "drmi", "enca", "p608"})
_DECODERS: Final = frozenset(
    {
        "mp3float",
        "mp2float",
        "mp1float",
        "mp3adufloat",
        "mp3on4float",
        "flac",
        "alac",
        "aac",
        "aac_fixed",
        "aac_latm",
        "vorbis",
        "libvorbis",
        "opus",
        "libopus",
        "wmav1",
        "wmav2",
        "wmapro",
        "wmalossless",
        "ape",
        "wavpack",
        "mpc7",
        "mpc8",
        "dsd_lsbf",
        "dsd_lsbf_planar",
        "dsd_msbf",
        "dsd_msbf_planar",
    }
)
_AMBIGUOUS: Final = frozenset({"mp3", "mp2", "mp1"})
_ERROR_WORDS: Final = re.compile(
    r"error|invalid|overread|missing|backstep|big_values|crc|corrupt|mismatch|damaged|failed",
    re.IGNORECASE,
)
_BENIGN: Final = re.compile(r"estimating duration|skipping \d+ bytes of junk", re.IGNORECASE)
# An MP3 frame that reads past its own end ("overread, skip ... enddists"): an old or careless
# encoder's bit reservoir, thousands per file; counted apart from damage (a missing header, a
# failed frame, a CRC mismatch). 0.8.64: measured on 118 Library files, the encoder wrote the last
# Huffman part (count1) 4-10 bits short; ffmpeg backs up and drops its last four high-frequency
# values. Files with one or more a second have them all through (no Xing, LAME or VBRI header);
# a few in a file that otherwise has none can also come from a garbled frame, so their number
# says nothing about damage.
_NONCONFORMANT: Final = re.compile(r"overread|enddists", re.IGNORECASE)
# 0.8.64: the kinds the full decode check counts its warnings and errors by (plain identifiers;
# the first pattern that matches names the kind). Every warning is an overread; measured on 118
# Library files, the errors were CRC mismatches, missing headers and one invalid backstep.
WARNING_OVERREAD: Final = "overread"
_ERROR_KINDS: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
    ("crc_mismatch", re.compile(r"crc", re.IGNORECASE)),
    ("header_missing", re.compile(r"header missing", re.IGNORECASE)),
    ("invalid_backstep", re.compile(r"backstep", re.IGNORECASE)),
    ("big_values", re.compile(r"big_values", re.IGNORECASE)),
    ("invalid_block_type", re.compile(r"block type", re.IGNORECASE)),
    ("decode_failed", re.compile(r"error while decoding stream", re.IGNORECASE)),
)


# 0.8.64: what ffmpeg says when it could not read its input to the end. It goes on with what it
# has and ends with exit code 0 (measured with a dropped connection), and no decoder message says
# it. Only ffmpeg's own lines about the input, at the start of a line: a title or a path that reads
# like one stands after spaces or a key.
_INPUT_LINE: Final = re.compile(
    r"^(?:\[in#\S+ @ [0-9A-Fa-fx]+\] )?Error (?:during demuxing|opening input(?: files?)?|"
    r"retrieving a packet from demuxer)\b[^:]*(?:: |\.)(?P<reason>.*)$"
)
_READ_FAILURE: Final = re.compile(
    r"I/O error|Input/output error|Permission denied|No such file or directory|timed out|"
    r"Connection |Network |Host is|Cannot allocate memory|Resource temporarily unavailable|"
    r"Stale file handle|Too many open files|Bad file descriptor|Broken pipe|Unknown error|"
    r"Error number",
    re.IGNORECASE,
)
# What it says when the input holds no audio it can decode: its own finding about the file, in a
# line about the input, its audio stream or that stream's decoder (recorded from ffmpeg 8.1 on
# damaged and foreign files; the second wording is ffmpeg 4's). What it says about an output, an
# encoder or a filter, and "Conversion failed!" on its own, is none: those fail the same way for a
# file that plays.
_REFUSED: Final = re.compile(r"Invalid data found when processing input|End of file")
_NO_AUDIO_STREAM: Final = re.compile(
    r"^(?:\[out#\S+ @ [0-9A-Fa-fx]+\] )?Stream map '[^']*' matches no streams|"
    r"^(?:\[out#\S+ @ [0-9A-Fa-fx]+\] )?Output file (?:#\d+ )?does not contain any stream"
)
_STREAM_FINDING: Final = re.compile(
    # There is an audio stream, but ffmpeg has no decoder for it or could not open it.
    r"^\[[a-z?]?ist#\S+ @ [0-9A-Fa-fx]+\] Decoding requested, but no decoder found for|"
    r"^Decoder \(codec \S+\) not found for input stream|"
    # The decoder refuses what the file says about the stream.
    r"^(?:\[[a-z?]?ist#\S+ @ [0-9A-Fa-fx]+\] )?(?:\[dec:\S+ @ [0-9A-Fa-fx]+\] )?"
    r"Error while opening decoder(?: for input stream \S+)? ?: "
    r"(?:Invalid data found when processing input|Invalid argument|Not yet implemented in FFmpeg)|"
    # The stream ended before one frame was decoded.
    r"^(?:\[af#\S+ @ [0-9A-Fa-fx]+\] )?Cannot determine format of input (?:stream )?\S+ after EOF"
)
_OPENED: Final = re.compile(r"^Input #0, ")
# ffmpeg 4's MP3 demuxer when it finds no frame before the file ends: "Failed to read frame size:
# Could not seek to N." with N past the end, then "SOURCE: Invalid argument" (recorded from ffmpeg
# 4.4.2, Ubuntu 22.04 and the Linux CI, with text, empty and zero-filled .mp3 files). A seek that
# fails inside the file is no finding: the file could not be read there.
_SEEK_PAST: Final = re.compile(
    r"^\[mp3 @ [0-9A-Fa-fx]+\] Failed to read frame size: Could not seek to (?P<offset>\d+)\."
)
_NO_FRAME_REASON: Final = "Invalid argument"


def _input_reason(line: str, source: str | None) -> str | None:
    """What ``line`` says went wrong with the input ``source`` (its opening or its reading), or
    None: ffmpeg's own lines only."""

    match = _INPUT_LINE.match(line)
    if match is not None:
        return match.group("reason")
    if source and line.startswith(f"{source}: "):  # ffmpeg before 5
        return line[len(source) + 2 :]
    return None


def input_finding(line: str, source: str | None, *, no_frame: bool = False) -> bool:
    """0.8.64: whether ``line`` (of ffmpeg's messages) says that the input ``source`` holds no
    audio ffmpeg can decode. ``no_frame``: ffmpeg 4's MP3 demuxer said before that it reached the
    end of the file without a frame (``seeks_past_end``), so its "Invalid argument" is that."""

    reason = _input_reason(line, source)
    if reason is not None:
        return _REFUSED.match(reason) is not None or (
            no_frame and reason.strip() == _NO_FRAME_REASON
        )
    return _NO_AUDIO_STREAM.match(line) is not None or _STREAM_FINDING.match(line) is not None


def decoder_found_no_audio(stderr: str) -> bool:
    """Whether the decoder explicitly reports no stream for its fixed audio map."""

    return any(_NO_AUDIO_STREAM.fullmatch(line.rstrip(".")) for line in stderr.splitlines())


def seeks_past_end(line: str, source: str | None) -> bool:
    """0.8.64: whether ``line`` is ffmpeg 4's MP3 demuxer saying it looked for a frame past the
    end of the file ``source``: it found none in the whole file."""

    match = _SEEK_PAST.match(line)
    if match is None or not source:
        return False
    try:
        size = os.stat(source).st_size
    except OSError:
        return False
    return int(match.group("offset")) > size


def read_failure(line: str, source: str | None) -> str | None:
    """0.8.64: the reason ``line`` (of ffmpeg's messages) gives that the input ``source`` could not
    be read to its end, or None."""

    reason = _input_reason(line, source)
    if reason is None or _READ_FAILURE.search(reason) is None:
        return None
    return reason.strip()[:120]


def message_kind(message: str, *, warning: bool) -> str:
    """0.8.64: the kind of one counted decoder message (``overread`` for every warning)."""

    if warning:
        return WARNING_OVERREAD
    for kind, pattern in _ERROR_KINDS:
        if pattern.search(message):
            return kind
    return "other"


_LOG_LINE: Final = re.compile(r"^\[(?P<who>[\w.-]+) @ [0-9A-Fa-fx]+\] (?P<message>.*)$")
_REPEATED: Final = re.compile(r"Last message repeated (\d+) times")
_BIT_DEPTH: Final = re.compile(r"Bit depth: (\d+)/(\d+)")
_LOUDNESS: Final = re.compile(r"^\s*I:\s+(-?[\d.]+|-inf) LUFS")
_RANGE: Final = re.compile(r"^\s*LRA:\s+(-?[\d.]+) LU")


class DecoderUnavailable(RuntimeError):
    """ffmpeg cannot be found: decoded analysis is off."""


MEASUREMENT_DECODER_UNAVAILABLE: Final = (
    "The audio decoder could not start. Check the FFmpeg executable, then Continue."
)


class AnalysisCancelled(RuntimeError):
    """The caller cancelled while a file was decoded."""


def resolve_ffmpeg(configured: str | None) -> str | None:
    """The ffmpeg executable ``ffmpeg_executable`` names (a name on PATH or a path), or None."""

    name = (configured or "").strip() or "ffmpeg"
    return find_executable(name)


# -- header facts ---------------------------------------------------------------------------------

_SUFFIX_CODECS: Final = {
    ".mp3": "mp3",
    ".mp2": "mp2",
    ".flac": "flac",
    ".ape": "ape",
    ".wav": "wav",
    ".aif": "aiff",
    ".aiff": "aiff",
    ".aifc": "aiff",
    ".wv": "wavpack",
    ".mpc": "musepack",
    ".mp+": "musepack",
    ".dsf": "dsf",
    ".dff": "dff",
    ".ogg": "vorbis",
    ".oga": "vorbis",
    ".opus": "opus",
    ".wma": "wma",
    ".m4a": "aac",
    ".mp4": "aac",
    ".m4p": "aac",
}
_CHANNEL_MODES: Final = {0: "stereo", 1: "joint_stereo", 2: "dual_channel", 3: "mono"}
# The encoder names a LAME tag starts with (LAME itself, FFmpeg's libmp3lame, GOGO).
_LAME_NAMES: Final = ("LAME", "LAV", "L3.", "GOGO")
_LAME_VBR_METHODS: Final = {3: "vbr", 4: "vbr", 5: "vbr", 6: "vbr", 2: "abr", 9: "abr", 1: "cbr"}


def _has_replaygain(tags: object) -> bool:
    keys = getattr(tags, "keys", None)
    if not callable(keys):
        return False
    try:
        return any("replaygain" in str(key).casefold() for key in keys())
    except Exception:
        return False


@dataclass(frozen=True, slots=True)
class LameTag:
    """The LAME/Xing header of an MP3's first frame (the encoder's own record)."""

    version: str
    vbr_method: int
    lowpass_hz: int
    vbr_scale: int | None


def read_lame_tag(path: Path, frame_offset: int, version: float, mode: int) -> LameTag | None:
    """The Xing/Info header's LAME extension after the first frame's side information."""

    side_info = {(True, True): 21, (True, False): 36, (False, True): 13, (False, False): 21}
    offset = side_info[(version == 1, mode == 3)]
    with path.open("rb") as stream:
        stream.seek(frame_offset + offset)
        data = stream.read(160)
    if len(data) < 8 or data[:4] not in {b"Xing", b"Info"}:
        return None
    flags = int.from_bytes(data[4:8], "big")
    position = 8
    position += 4 if flags & 0x1 else 0
    position += 4 if flags & 0x2 else 0
    position += 100 if flags & 0x4 else 0
    scale: int | None = None
    if flags & 0x8:
        scale = int.from_bytes(data[position : position + 4], "big")
        position += 4
    lame = data[position : position + 36]
    if len(lame) < 11:
        return None
    text = lame[:9].decode("latin-1").strip("\x00 ").strip()
    if not text.isascii() or not text.isprintable() or not text.upper().startswith(_LAME_NAMES):
        return None
    if text == "Lavf":
        # 0.9.1: the gapless header a trim added to a file without one (audio/mp3_trim). It says
        # nothing about the encoder.
        return None
    return LameTag(
        version=text,
        vbr_method=lame[9] & 0x0F,
        lowpass_hz=lame[10] * 100,
        vbr_scale=scale if scale is not None and 0 <= scale <= 100 else None,
    )


def _lame_encoder(tag: LameTag) -> str:
    text = tag.version
    if text.upper().startswith("LAME"):
        return "LAME " + text[4:].strip()
    if text.startswith("Lav") or text.startswith("L3"):
        return f"LAME (FFmpeg {text})"
    return text


def _mpeg_header(path: Path) -> HeaderFacts:
    from mutagen.mp3 import MP3, BitrateMode

    audio = cast(Any, MP3)(path)
    info = audio.info
    mode_name = {
        BitrateMode.CBR: "cbr",
        BitrateMode.VBR: "vbr",
        BitrateMode.ABR: "abr",
    }.get(info.bitrate_mode)
    encoder = str(getattr(info, "encoder_info", "") or "") or None
    settings = str(getattr(info, "encoder_settings", "") or "") or None
    lowpass: float | None = None
    try:
        tag = read_lame_tag(
            path, int(info.frame_offset), float(info.version), int(getattr(info, "mode", 0))
        )
    except (OSError, ValueError, AttributeError):
        tag = None
    if tag is not None:
        if tag.lowpass_hz:
            lowpass = float(tag.lowpass_hz)
        if encoder is None:
            encoder = _lame_encoder(tag)
        if mode_name is None:
            mode_name = _LAME_VBR_METHODS.get(tag.vbr_method)
        genuine = tag.version.upper().startswith("LAME")
        if settings is None and genuine and mode_name == "vbr" and tag.vbr_scale is not None:
            # LAME writes 100 - 10 * V - q as the Xing quality (FFmpeg's own tag writes 0).
            settings = f"-V {max(0, min(9, (100 - tag.vbr_scale) // 10))}"
    elif encoder == "FhG":
        mode_name = mode_name or "vbr"
    layer = int(getattr(info, "layer", 3))
    return HeaderFacts(
        codec="mp2" if layer == 2 else "mp3",
        lossless=False,
        bitrate_kbps=round(info.bitrate / 1000.0, 1) if info.bitrate else None,
        bitrate_mode=mode_name,
        sample_rate=int(info.sample_rate) if info.sample_rate else None,
        channels=int(info.channels) if info.channels else None,
        channel_mode=_CHANNEL_MODES.get(int(getattr(info, "mode", 0))),
        encoder=encoder,
        encoder_settings=settings,
        lowpass_hz=lowpass,
        duration_seconds=round(float(info.length), 3) if info.length else None,
        replaygain=_has_replaygain(audio.tags) or getattr(info, "track_gain", None) is not None,
        sound_note=note_text(audio.tags),
        crc_protected=bool(getattr(info, "protected", False)),
    )


def _flac_header(path: Path) -> HeaderFacts:
    from mutagen.flac import FLAC

    audio = cast(Any, FLAC)(path)
    info = audio.info
    vendor = getattr(audio.tags, "vendor", None) if audio.tags is not None else None
    md5 = int(getattr(info, "md5_signature", 0) or 0)
    return HeaderFacts(
        codec="flac",
        lossless=True,
        bitrate_kbps=round(info.bitrate / 1000.0, 1) if info.bitrate else None,
        sample_rate=int(info.sample_rate) if info.sample_rate else None,
        channels=int(info.channels) if info.channels else None,
        bits_per_sample=int(info.bits_per_sample) if info.bits_per_sample else None,
        encoder=str(vendor).strip() or None if vendor else None,
        duration_seconds=round(float(info.length), 3) if info.length else None,
        md5_present=md5 != 0,
        replaygain=_has_replaygain(audio.tags),
        sound_note=note_text(audio.tags),
    )


def flac_md5(path: Path) -> str | None:
    """The STREAMINFO MD5 of a FLAC file as hex (None: unset or unreadable)."""

    from mutagen.flac import FLAC

    try:
        md5 = int(getattr(cast(Any, FLAC)(path).info, "md5_signature", 0) or 0)
    except Exception:
        return None
    return None if md5 == 0 else f"{md5:032x}"


def _mp4_protected(path: Path) -> bool:
    try:
        with path.open("rb") as stream:
            head = stream.read(_HEADER_SCAN_BYTES)
    except OSError:
        return False
    return any(b"stsd" in head and entry.encode() in head for entry in _MP4_PROTECTED_ENTRIES)


def _mp4_header(path: Path) -> HeaderFacts:
    from mutagen.mp4 import MP4

    from beatneat.audio.mp4_reader import mp4_channels

    audio = cast(Any, MP4)(path)
    info = audio.info
    codec_name = str(getattr(info, "codec", "") or "").casefold()
    lossless = codec_name.startswith("alac")
    tool = None
    if audio.tags is not None:
        values = audio.tags.get("\xa9too")
        if values:
            tool = str(values[0]).strip() or None
    drm = path.suffix.casefold() == ".m4p" or codec_name[:4] in _MP4_PROTECTED_ENTRIES
    if not drm and not codec_name:
        drm = _mp4_protected(path)
    return HeaderFacts(
        codec="alac" if lossless else "aac",
        lossless=lossless,
        drm=drm,
        bitrate_kbps=round(info.bitrate / 1000.0, 1) if info.bitrate else None,
        sample_rate=int(info.sample_rate) if info.sample_rate else None,
        channels=mp4_channels(info, path),
        bits_per_sample=int(info.bits_per_sample)
        if lossless and getattr(info, "bits_per_sample", None)
        else None,
        encoder=tool,
        encoder_settings=str(getattr(info, "codec_description", "") or "") or None,
        duration_seconds=round(float(info.length), 3) if info.length else None,
        replaygain=_has_replaygain(audio.tags),
        sound_note=note_text(audio.tags),
    )


def _asf_header(path: Path) -> HeaderFacts:
    from mutagen.asf import ASF

    audio = cast(Any, ASF)(path)
    info = audio.info
    name = str(getattr(info, "codec_name", "") or "")
    lossless = "lossless" in name.casefold()
    try:
        with path.open("rb") as stream:
            head = stream.read(_HEADER_SCAN_BYTES)
    except OSError:
        head = b""
    return HeaderFacts(
        codec="wma_lossless" if lossless else "wma",
        lossless=lossless,
        drm=any(guid in head for guid in _ASF_ENCRYPTION_GUIDS),
        bitrate_kbps=round(info.bitrate / 1000.0, 1) if info.bitrate else None,
        sample_rate=int(info.sample_rate) if info.sample_rate else None,
        channels=int(info.channels) if info.channels else None,
        encoder=name or None,
        duration_seconds=round(float(info.length), 3) if info.length else None,
        replaygain=_has_replaygain(audio.tags),
        sound_note=note_text(audio.tags),
    )


def _generic_header(path: Path, codec: str) -> HeaderFacts:
    import mutagen

    audio = cast(Any, mutagen.File)(path)
    if audio is None:
        raise ValueError("Mutagen does not recognize the file.")
    info = audio.info
    vendor = getattr(audio.tags, "vendor", None) if audio.tags is not None else None
    found = codec
    kind = type(audio).__name__.casefold()
    if "opus" in kind:
        found = "opus"
    elif "flac" in kind:
        found = "flac"
    bits = getattr(info, "bits_per_sample", None)
    bitrate = getattr(info, "bitrate", 0)
    if found in DSD_CODECS:
        bits = 1
        bitrate = info.sample_rate * info.channels if found == "dsf" else info.bitrate
    lossless = found in LOSSLESS_CODECS
    if found == "wavpack":
        from beatneat.audio.wavpack_media import wavpack_is_hybrid

        lossless = not wavpack_is_hybrid(path)
    return HeaderFacts(
        codec=found,
        lossless=lossless,
        bitrate_kbps=round(bitrate / 1000.0, 1) if bitrate else None,
        sample_rate=int(info.sample_rate) if getattr(info, "sample_rate", 0) else None,
        channels=int(info.channels) if getattr(info, "channels", 0) else None,
        bits_per_sample=int(bits) if lossless and bits else None,
        encoder=str(vendor).strip() or None if vendor else None,
        duration_seconds=round(float(info.length), 3) if getattr(info, "length", 0) else None,
        replaygain=_has_replaygain(audio.tags),
        sound_note=note_text(audio.tags),
    )


def read_header(path: Path) -> HeaderFacts:
    """The header facts of one audio file (see the module); raises when unreadable."""

    suffix = PureWindowsPath(str(path)).suffix.casefold()
    codec = _SUFFIX_CODECS.get(suffix, "unknown")
    if suffix in {".mp3", ".mp2"}:
        return _mpeg_header(path)
    if suffix == ".flac":
        return _flac_header(path)
    if suffix in {".m4a", ".mp4", ".m4p"}:
        return _mp4_header(path)
    if suffix == ".wma":
        return _asf_header(path)
    if suffix in {".mka", ".mkv", ".webm"}:
        # 0.8.62: BeatNeat's own Matroska reader (Mutagen has none).
        from beatneat.audio.matroska_media import header_facts

        return header_facts(path)
    return _generic_header(path, codec)


def decoded_pcm_rate(header: HeaderFacts) -> int:
    """The rate of PCM used to measure decoded audio."""

    # DSD stores several million 1-bit samples per second. Keep the measurement PCM bounded.
    return 176_400 if header.codec in DSD_CODECS else header.sample_rate or 44_100


# -- the decode ---------------------------------------------------------------------------------


@dataclass(slots=True)
class _Run:
    stdout: bytearray = field(default_factory=bytearray)
    returncode: int | None = None
    timed_out: bool = False
    cancelled: bool = False
    overflow: bool = False
    errors: int = 0
    warnings: int = 0
    messages: list[str] = field(default_factory=list)
    tail: list[str] = field(default_factory=list)
    # 0.8.64: the counted warnings and errors by kind (message_kind).
    warning_kinds: Counter[str] = field(default_factory=Counter)
    error_kinds: Counter[str] = field(default_factory=Counter)
    # 0.8.64: why the input could not be read to its end (None: it could), that ffmpeg opened it,
    # and that ffmpeg said it holds no audio it can decode (input_finding).
    read_error: str | None = None
    opened: bool = False
    no_audio: bool = False
    # ffmpeg 4's MP3 demuxer reached the end of the file without a frame (seeks_past_end).
    no_frame: bool = False


def _decoder_error(who: str, message: str) -> bool:
    if who.startswith("Parsed_") or who.startswith("out#") or who.startswith("in#"):
        return False
    if _BENIGN.search(message):
        return False
    if who in _DECODERS:
        return True
    return who in _AMBIGUOUS and bool(_ERROR_WORDS.search(message))


@read_slot()
def _run(
    command: Sequence[str],
    *,
    timeout: float,
    max_stdout: int,
    is_cancelled: Callable[[], bool] | None,
    on_stdout: Callable[[bytes], None] | None = None,
    on_stderr: Callable[[bytes], None] | None = None,
) -> _Run:
    """Run ffmpeg without a shell or stdin: stdout collected up to ``max_stdout`` bytes (the
    process is killed beyond it), stderr read line by line for the decoder's errors and the
    filters' summaries, a watchdog for the deadline and cancellation.

    0.8.37 (part RP): ``on_stdout`` receives each chunk of stdout instead (nothing is collected
    and ``max_stdout`` does not apply), so the full-decode verification measures a decode of any
    length in a bounded amount of memory. An optional stderr reader sees each raw line before
    decoding and error classification, allowing FFmpeg to send a second measurement on that pipe."""

    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    process = subprocess.Popen(  # nosec B603
        list(command),
        shell=False,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=creation_flags,
    )
    if process.stdout is None or process.stderr is None:  # pragma: no cover - Popen contract
        process.kill()
        raise RuntimeError("ffmpeg output pipes could not be created.")
    result = _Run()
    finished = threading.Event()
    source = next((value for option, value in itertools.pairwise(command) if option == "-i"), None)
    # What the last decoder message counted as: "error", "warning" or "" (nothing), and its kind
    # (0.8.64: a repeat counts as that kind too).
    last_counted = ["", ""]

    def drain_stderr(stream: BinaryIO) -> None:
        for raw in iter(stream.readline, b""):
            if on_stderr is not None:
                on_stderr(raw)
            line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
            result.tail.append(line)
            if len(result.tail) > _STDERR_TAIL_LINES:
                del result.tail[: len(result.tail) - _STDERR_TAIL_LINES]
            if line and not line[0].isspace():
                if result.read_error is None:
                    result.read_error = read_failure(line, source)
                result.opened = result.opened or _OPENED.match(line) is not None
                result.no_frame = result.no_frame or seeks_past_end(line, source)
                result.no_audio = result.no_audio or input_finding(
                    line, source, no_frame=result.no_frame
                )
            repeated = _REPEATED.search(line)
            if repeated is not None:
                times = int(repeated.group(1))
                if last_counted[0] == "error":
                    result.errors += times
                    result.error_kinds[last_counted[1]] += times
                elif last_counted[0] == "warning":
                    result.warnings += times
                    result.warning_kinds[last_counted[1]] += times
                continue
            if "Error while decoding stream" in line:
                result.errors += 1
                last_counted[:] = ["error", message_kind(line, warning=False)]
                result.error_kinds[last_counted[1]] += 1
                if len(result.messages) < MAX_ERROR_MESSAGES:
                    result.messages.append(line[:200])
                continue
            match = _LOG_LINE.match(line)
            counted = match is not None and _decoder_error(
                match.group("who"), match.group("message")
            )
            if not counted or match is None:
                last_counted[:] = ["", ""]
                continue
            if _NONCONFORMANT.search(match.group("message")):
                result.warnings += 1
                last_counted[:] = ["warning", message_kind(match.group("message"), warning=True)]
                result.warning_kinds[last_counted[1]] += 1
                continue
            result.errors += 1
            last_counted[:] = ["error", message_kind(match.group("message"), warning=False)]
            result.error_kinds[last_counted[1]] += 1
            if len(result.messages) < MAX_ERROR_MESSAGES:
                result.messages.append(f"{match.group('who')}: {match.group('message')}"[:200])

    def watchdog() -> None:
        deadline = time.monotonic() + timeout
        while not finished.wait(0.2):
            if time.monotonic() >= deadline:
                result.timed_out = True
            elif is_cancelled is not None and is_cancelled():
                result.cancelled = True
            else:
                continue
            with suppress(OSError):
                process.kill()
            return

    stderr_thread = threading.Thread(target=drain_stderr, args=(process.stderr,), daemon=True)
    watchdog_thread = threading.Thread(target=watchdog, daemon=True)
    stderr_thread.start()
    watchdog_thread.start()
    try:
        while chunk := process.stdout.read(_CHUNK):
            if on_stdout is not None:
                on_stdout(chunk)
                continue
            if len(result.stdout) + len(chunk) > max_stdout:
                result.overflow = True
                with suppress(OSError):
                    process.kill()
                break
            result.stdout.extend(chunk)
        result.returncode = process.wait()
    except BaseException:
        with suppress(OSError):
            process.kill()
        process.wait()
        raise
    finally:
        finished.set()
        stderr_thread.join(timeout=5)
        watchdog_thread.join(timeout=5)
        with suppress(OSError):
            process.stdout.close()
    return result


@dataclass(frozen=True, slots=True)
class _Summary:
    effective_bits: int | None
    loudness_lufs: float | None
    loudness_range_lu: float | None


def _summary(lines: Sequence[str]) -> _Summary:
    bits: int | None = None
    loudness: float | None = None
    loudness_range: float | None = None
    for line in lines:
        depth = _BIT_DEPTH.search(line)
        if depth is not None:
            bits = int(depth.group(2))
            continue
        integrated = _LOUDNESS.match(line)
        if integrated is not None:
            text = integrated.group(1)
            loudness = None if text == "-inf" else float(text)
            continue
        found = _RANGE.match(line)
        if found is not None:
            loudness_range = float(found.group(1))
    return _Summary(bits, loudness, loudness_range)


def _base_command(ffmpeg: str) -> list[str]:
    return [ffmpeg, "-nostdin", "-hide_banner", "-nostats", "-v", "info", "-err_detect", "crccheck"]


# The bits a lossless file really uses, measured on the PCM output itself.
_ASTATS_FILTER: Final = "astats=measure_perchannel=none:measure_overall=Bit_depth"
# Loudness, on an output of its own (0.7.95, ffmpeg 4.4 as on Ubuntu 22.04 and the CI runners):
# * ebur128 there accepts only 48 kHz, so in the PCM output's chain ffmpeg resampled the PCM
#   itself to 48 kHz, which was then measured at the header's rate (an 8 s 44.1 kHz file decoded
#   to 8.707 s, every spectral and timing measurement off); its own null output keeps the PCM
#   exactly the decoded samples on every version;
# * ``framelog=quiet`` is a value newer releases added: 4.4 refused the filter graph ("Error
#   setting option framelog to value quiet", "Conversion failed!"), so every decode failed.
#   ``verbose`` puts the per-frame lines below ``-v info`` as well; the summary stays at info.
_EBUR128_FILTER: Final = "ebur128=peak=sample:framelog=verbose"


def _timeout(path: Path, configured: float | None) -> float:
    if configured is not None:
        return configured
    try:
        size = path.stat().st_size
    except OSError:
        size = 0
    return max(MIN_TIMEOUT_SECONDS, size / (1024 * 1024) * SECONDS_PER_MEBIBYTE)


@dataclass(frozen=True, slots=True)
class DecodeOptions:
    """How a file is decoded: the ffmpeg path, the seconds analysed (0: the whole file)."""

    ffmpeg: str
    seconds: int = 0
    max_pcm_bytes: int = MAX_PCM_BYTES
    timeout_seconds: float | None = None


def _decode_window(
    path: Path,
    header: HeaderFacts,
    options: DecodeOptions,
    *,
    start: float | None,
    length: float | None,
    md5_target: Path | None,
    is_cancelled: Callable[[], bool] | None,
) -> tuple[_Run, int, int]:
    channels = min(2, header.channels or 2)
    command = _base_command(options.ffmpeg)
    if start is not None:
        command += ["-ss", f"{start:.3f}"]
    if length is not None:
        command += ["-t", f"{length:.3f}"]
    command += ["-i", str(path), "-map", "0:a:0", "-vn", "-sn", "-dn"]
    if header.lossless:
        command += ["-af", _ASTATS_FILTER]
    if (header.channels or 2) > 2:
        command += ["-ac", "2"]
    rate = decoded_pcm_rate(header)
    if header.codec in DSD_CODECS:
        command += ["-ar", str(rate)]
    command += ["-f", "s16le", "-c:a", "pcm_s16le", "pipe:1"]
    command += ["-map", "0:a:0", "-af", _EBUR128_FILTER, "-f", "null", "-"]
    if md5_target is not None:
        pcm = "pcm_s16le" if (header.bits_per_sample or 16) <= 16 else "pcm_s24le"
        command += ["-map", "0:a:0", "-c:a", pcm, "-f", "md5", f"file:{md5_target}"]
    run = _run(
        command,
        timeout=_timeout(path, options.timeout_seconds),
        max_stdout=options.max_pcm_bytes,
        is_cancelled=is_cancelled,
    )
    if run.cancelled:
        raise AnalysisCancelled("Cancelled while decoding.")
    if run.timed_out:
        raise RuntimeError("ffmpeg did not finish in time.")
    return run, rate, channels


def _windows(duration: float, seconds: int) -> list[tuple[float, float, bool]]:
    """(start, length, is the tail) of the three windows of ``seconds`` together."""

    length = max(1.0, seconds / WINDOWS)
    middle = max(0.0, (duration - length) / 2.0)
    tail = max(0.0, duration - length)
    return [
        (0.0, length, False),
        (middle, length, False),
        (tail, length + TAIL_SLACK_SECONDS, True),
    ]


def decode_profile(
    path: Path,
    header: HeaderFacts,
    options: DecodeOptions,
    *,
    is_cancelled: Callable[[], bool] | None = None,
) -> DecodedFacts:
    """Decode and measure one file (see the module). Raises when ffmpeg fails."""

    duration = header.duration_seconds or 0.0
    rate = decoded_pcm_rate(header)
    channels = min(2, header.channels or 2)
    pcm_bytes = duration * rate * channels * 2
    whole = options.seconds <= 0 or duration <= options.seconds or not duration
    if whole and pcm_bytes > options.max_pcm_bytes:
        whole = False
    if not whole and options.seconds <= 0:
        # Too long for one decode in memory: three windows of five minutes together.
        options = DecodeOptions(
            ffmpeg=options.ffmpeg,
            seconds=300,
            max_pcm_bytes=options.max_pcm_bytes,
            timeout_seconds=options.timeout_seconds,
        )
    expected_md5 = flac_md5(path) if header.codec == "flac" and header.md5_present else None
    if whole:
        md5_target: Path | None = None
        handle: int | None = None
        if expected_md5 is not None:
            handle, name = tempfile.mkstemp(prefix="beatneat-md5-", suffix=".txt")
            os.close(handle)
            md5_target = Path(name)
            md5_target.unlink(missing_ok=True)
        try:
            run, rate, channels = _decode_window(
                path,
                header,
                options,
                start=None,
                length=None,
                md5_target=md5_target,
                is_cancelled=is_cancelled,
            )
            md5_ok: bool | None = None
            if md5_target is not None and run.returncode == 0 and not run.overflow:
                with suppress(OSError):
                    text = md5_target.read_text(encoding="ascii", errors="replace").strip()
                    if text.startswith("MD5="):
                        md5_ok = text[4:].strip().casefold() == expected_md5
        finally:
            if md5_target is not None:
                md5_target.unlink(missing_ok=True)
        if run.overflow:
            return decode_profile(
                path,
                header,
                DecodeOptions(
                    ffmpeg=options.ffmpeg,
                    seconds=300,
                    max_pcm_bytes=options.max_pcm_bytes,
                    timeout_seconds=options.timeout_seconds,
                ),
                is_cancelled=is_cancelled,
            )
        if run.returncode != 0 and not run.stdout:
            raise RuntimeError(_failure(run))
        pcm = metrics.PcmFormat(rate, channels)
        measured = metrics.measure(bytes(run.stdout), pcm)
        summary = _summary(run.tail)
        decoded_seconds = measured.seconds
        truncated = (
            round(duration - decoded_seconds, 2)
            if duration and duration - decoded_seconds > 0
            else 0.0
        )
        return _facts(
            measured,
            summary,
            whole_file=True,
            decoded_seconds=decoded_seconds,
            truncated=truncated,
            errors=run.errors,
            messages=run.messages,
            md5_ok=md5_ok,
            lossless=header.lossless,
            warnings=run.warnings,
        )
    parts: list[metrics.PcmMetrics] = []
    loudness: list[tuple[float, float]] = []
    ranges: list[float] = []
    bits: list[int] = []
    errors = 0
    warnings = 0
    messages: list[str] = []
    truncated = 0.0
    tail_start: float | None = None
    tail_seconds: float | None = None
    for index, (start, length, tail) in enumerate(_windows(duration, options.seconds)):
        run, rate, channels = _decode_window(
            path,
            header,
            options,
            start=start,
            length=length,
            md5_target=None,
            is_cancelled=is_cancelled,
        )
        if run.returncode != 0 and not run.stdout:
            raise RuntimeError(_failure(run))
        pcm = metrics.PcmFormat(rate, channels)
        part = metrics.measure(bytes(run.stdout), pcm, at_start=index == 0, at_end=tail)
        parts.append(part)
        summary = _summary(run.tail)
        if summary.loudness_lufs is not None:
            loudness.append((summary.loudness_lufs, part.seconds))
        if summary.loudness_range_lu is not None:
            ranges.append(summary.loudness_range_lu)
        if summary.effective_bits is not None:
            bits.append(summary.effective_bits)
        errors += run.errors
        warnings += run.warnings
        messages.extend(run.messages[: max(0, MAX_ERROR_MESSAGES - len(messages))])
        if tail:
            tail_start = round(start, 3)
            tail_seconds = part.seconds
        if tail and duration:
            expected = max(0.0, duration - start)
            truncated = round(max(0.0, expected - part.seconds), 2)
    combined = metrics.combine(parts)
    total = sum(weight for _value, weight in loudness)
    mean_loudness = (
        round(
            10.0
            * math.log10(sum(10 ** (value / 10.0) * weight for value, weight in loudness) / total),
            1,
        )
        if total > 0
        else None
    )
    return _facts(
        combined,
        _Summary(max(bits) if bits else None, mean_loudness, max(ranges) if ranges else None),
        whole_file=False,
        decoded_seconds=None,
        truncated=truncated,
        errors=errors,
        messages=messages,
        md5_ok=None,
        lossless=header.lossless,
        warnings=warnings,
        tail_start=tail_start,
        tail_seconds=tail_seconds,
    )


def _failure(run: _Run) -> str:
    detail = next((line for line in reversed(run.tail) if line.strip()), "")
    return f"ffmpeg could not decode the file (exit {run.returncode}): {detail}"[:300]


def _facts(
    measured: metrics.PcmMetrics,
    summary: _Summary,
    *,
    whole_file: bool,
    decoded_seconds: float | None,
    truncated: float,
    errors: int,
    messages: Sequence[str],
    md5_ok: bool | None,
    lossless: bool,
    warnings: int = 0,
    tail_start: float | None = None,
    tail_seconds: float | None = None,
) -> DecodedFacts:
    return DecodedFacts(
        whole_file=whole_file,
        seconds=measured.seconds,
        decoded_seconds=decoded_seconds,
        truncated_seconds=truncated or None,
        decode_errors=errors,
        decode_warnings=warnings,
        tail_start_seconds=tail_start,
        tail_seconds=tail_seconds,
        error_messages=tuple(messages),
        md5_ok=md5_ok,
        cutoff_hz=measured.cutoff_hz,
        cutoff_sharpness_db=measured.cutoff_sharpness_db,
        spectrum_db=tuple(measured.spectrum_db),
        above_22k_db=measured.above_22k_db,
        effective_bits=summary.effective_bits if lossless else None,
        stereo_side_db=measured.stereo_side_db,
        peak_dbfs=measured.peak_dbfs,
        rms_dbfs=measured.rms_dbfs,
        loudness_lufs=summary.loudness_lufs,
        loudness_range_lu=summary.loudness_range_lu,
        dynamic_range_db=measured.dynamic_range_db,
        dc_offset=measured.dc_offset,
        clipped_runs=measured.clipped_runs,
        clipped_samples=measured.clipped_samples,
        dropouts=measured.dropouts,
        silent_gaps=measured.silent_gaps,
        longest_gap_seconds=measured.longest_gap_seconds,
        abrupt_start=measured.abrupt_start,
        abrupt_end=measured.abrupt_end,
    )


def analyse_file(
    path: Path,
    *,
    ffmpeg: str | None,
    seconds: int = 0,
    decode: bool = True,
    is_cancelled: Callable[[], bool] | None = None,
    timeout_seconds: float | None = None,
) -> QualityProfile:
    """One file's profile: its header facts and (``decode`` and ffmpeg found) its decoded
    measurements. A failure is the profile's status, never an exception (except a cancel)."""

    started = time.monotonic()
    try:
        header = read_header(path)
    except Exception as exc:
        suffix = PureWindowsPath(str(path)).suffix.casefold()
        codec = _SUFFIX_CODECS.get(suffix, "unknown")
        return QualityProfile(
            header=HeaderFacts(codec=codec, lossless=codec in LOSSLESS_CODECS),
            status="failed",
            error=f"The header could not be read: {type(exc).__name__}: {exc}"[:300],
            analysis_seconds=round(time.monotonic() - started, 3),
        )
    if not decode:
        return QualityProfile(
            header=header,
            status="header_only",
            analysis_seconds=round(time.monotonic() - started, 3),
        )
    if ffmpeg is None:
        return QualityProfile(
            header=header,
            status="decoder_missing",
            error="Check the FFmpeg location in Settings. Only header facts are known.",
            analysis_seconds=round(time.monotonic() - started, 3),
        )
    try:
        decoded = decode_profile(
            path,
            header,
            DecodeOptions(ffmpeg=ffmpeg, seconds=seconds, timeout_seconds=timeout_seconds),
            is_cancelled=is_cancelled,
        )
    except AnalysisCancelled:
        raise
    except Exception as exc:
        return QualityProfile(
            header=header,
            status="failed",
            error=f"{type(exc).__name__}: {exc}"[:300],
            analysis_seconds=round(time.monotonic() - started, 3),
        )
    return QualityProfile(
        header=header,
        decoded=decoded,
        status="analysed",
        analysis_seconds=round(time.monotonic() - started, 3),
    )


def _identity(path: str) -> tuple[int, int] | None:
    try:
        info = os.stat(path)
    except OSError:
        return None
    return int(info.st_size), int(info.st_mtime_ns)


def file_state(path: str) -> tuple[int, int, int] | None:
    """The size, modification time and file id of ``path`` (0.7.90 part B), or ``None``.

    The analysis runs beside media writes (``automation/lanes.CACHE_ONLY_OPERATIONS``): a write
    promotes a new file over the old one, which changes its file id even when a tag write keeps
    the size and the time, so a profile read across a write is never stored. A file system that
    reports no file id (0) compares by size and time only.
    """

    try:
        info = os.stat(path)
    except OSError:
        return None
    return int(info.st_size), int(info.st_mtime_ns), int(getattr(info, "st_ino", 0) or 0)


def changed_while_read(
    before: tuple[int, int, int] | None, after: tuple[int, int, int] | None
) -> bool:
    """Whether a file changed between two ``file_state`` reads (0.7.90 part B)."""

    if before is None or after is None:
        return True
    if before[:2] != after[:2]:
        return True
    return bool(before[2] and after[2] and before[2] != after[2])


def analyse_detached(
    path: str, ffmpeg: str | None, seconds: int, decode: bool
) -> tuple[str, dict[str, Any] | None, tuple[int, int] | None, str | None]:
    """:func:`analyse_file` in a worker process (``library.audio_quality.missing`` with more than
    one worker: the measurements are pure Python and hold the GIL, so threads would not run them
    side by side). Returns (path, the profile's document, the size and modification time it was
    measured on, why it is not to be stored): plain values that cross the process boundary."""

    before = file_state(path)
    if before is None:
        return path, None, None, "unavailable"
    try:
        profile = analyse_file(Path(path), ffmpeg=ffmpeg, seconds=seconds, decode=decode)
    except Exception as error:  # one file's surprise is its outcome, never the run's end
        return path, None, None, f"{type(error).__name__}: {error}"[:300]
    if changed_while_read(before, file_state(path)):
        return path, profile.document(), None, "changed_during_analysis"
    return path, profile.document(), (before[0], before[1]), None


__all__ = [
    "MAX_PCM_BYTES",
    "WARNING_OVERREAD",
    "AnalysisCancelled",
    "DecodeOptions",
    "DecoderUnavailable",
    "LameTag",
    "analyse_detached",
    "analyse_file",
    "changed_while_read",
    "decode_profile",
    "file_state",
    "flac_md5",
    "message_kind",
    "read_header",
    "read_lame_tag",
    "resolve_ffmpeg",
]
