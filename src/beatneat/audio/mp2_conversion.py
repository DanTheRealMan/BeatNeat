"""MPEG Layer II audio under an .mp3 name: detection and conversion to a real MP3 (0.7.97 part B).

Example (a write refused for Marty Stuart "High On A Mountain Top"): the file is MPEG-1 Layer II
audio named ``.mp3``. The MP3 writer refuses it ("not a verified MPEG Layer III stream") and
``library.content_mismatch.audit`` did not list it (Layer II is MPEG audio too). Rule (dj): by
default the tool renames such a file and converts it to .mp3 when it can
(``mp2_in_mp3_container``).

* :func:`mpeg_stream_facts` reads at most :data:`SCAN_BYTES` after the ID3v2 tag and names the
  MPEG version, layer, sample rate, channel mode and bitrate of the first run of two consecutive
  frame headers (one sync pattern alone is no proof).
* :func:`convert_to_layer3` decodes the source with ffmpeg and encodes an MPEG Layer III file with
  libmp3lame at the bitrate ``mp2_conversion_bitrate`` names (:func:`layer3_bitrate`), keeping the
  sample rate and the channels, with no tags of its own; :func:`copy_id3_tags` then gives the
  staged file the source's ID3v2 tag frame for frame (mutagen; the embedded cover is an APIC
  frame), with an ID3v1 tag when the source had one.
* :func:`verify_conversion` checks the staged file: a run of Layer III frames, a decode without
  errors, the decoded length within :data:`DURATION_TOLERANCE_SECONDS` of the source's (both
  decoded at the source's sample rate; ffmpeg trims LAME's encoder delay and padding), the same
  level as the source from moment to moment (``audio/song_level.py``), and the same ID3v2 frames
  as the source.

Nothing here touches the source; the orchestration (journal, managed recovery, Undo) is
``automation/mp2_in_mp3_operations.py``.
"""

from __future__ import annotations

import hashlib
import subprocess  # nosec B404
import sys
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from os import PathLike
from pathlib import Path
from threading import Lock
from typing import Any, Final

from beatneat.audio.decoded_audio import DecodeUnavailableError, decode_audio
from beatneat.audio.song_level import LOSSY_ROOM, SongLevel, level_fault
from beatneat.media_reads import read_slot

SCAN_BYTES: Final = 64 * 1024
DURATION_TOLERANCE_SECONDS: Final = 0.050
ENCODER: Final = "libmp3lame"
_TIMEOUT_SECONDS: Final = 600.0
_ENCODER_CACHE: dict[str, bool] = {}
_ENCODER_LOCK = Lock()

_SAMPLE_RATES: Final[dict[str, tuple[int, int, int]]] = {
    "1": (44_100, 48_000, 32_000),
    "2": (22_050, 24_000, 16_000),
    "2.5": (11_025, 12_000, 8_000),
}
_BITRATES: Final[dict[tuple[str, int], tuple[int, ...]]] = {
    ("1", 1): (0, 32, 64, 96, 128, 160, 192, 224, 256, 288, 320, 352, 384, 416, 448),
    ("1", 2): (0, 32, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384),
    ("1", 3): (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320),
    ("2", 1): (0, 32, 48, 56, 64, 80, 96, 112, 128, 144, 160, 176, 192, 224, 256),
    ("2", 2): (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160),
    ("2", 3): (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160),
}
_CHANNEL_MODES: Final = ("stereo", "joint_stereo", "dual_channel", "mono")
# The standard Layer III bitrates (kbps) of MPEG-1 (32, 44.1, 48 kHz) and MPEG-2/2.5.
LAYER3_MPEG1_BITRATES: Final = _BITRATES[("1", 3)][1:]
LAYER3_MPEG2_BITRATES: Final = _BITRATES[("2", 3)][1:]


@dataclass(frozen=True, slots=True)
class MpegStreamFacts:
    """The first confirmed frame run of an MPEG audio stream."""

    version: str  # "1", "2" or "2.5"
    layer: int  # 1, 2 or 3
    sample_rate: int
    channel_mode: str
    bitrate_kbps: int
    offset: int  # of the first frame, from the start of the file

    @property
    def channels(self) -> int:
        return 1 if self.channel_mode == "mono" else 2

    def document(self) -> dict[str, Any]:
        return {
            "mpeg_version": self.version,
            "layer": self.layer,
            "sample_rate": self.sample_rate,
            "channel_mode": self.channel_mode,
            "channels": self.channels,
            "bitrate_kbps": self.bitrate_kbps,
            "first_frame_offset": self.offset,
        }


def frame_header(data: bytes, position: int) -> tuple[MpegStreamFacts, int] | None:
    """The facts and frame length of a valid MPEG audio frame header at ``position``."""

    if position + 4 > len(data):
        return None
    b0, b1, b2, b3 = data[position : position + 4]
    if b0 != 0xFF or b1 & 0xE0 != 0xE0:
        return None
    version = {0: "2.5", 2: "2", 3: "1"}.get((b1 >> 3) & 0x03)
    layer = {1: 3, 2: 2, 3: 1}.get((b1 >> 1) & 0x03)
    bitrate_index = (b2 >> 4) & 0x0F
    rate_index = (b2 >> 2) & 0x03
    if version is None or layer is None or bitrate_index in {0, 15} or rate_index == 3:
        return None
    table = _BITRATES[("1" if version == "1" else "2", layer)]
    bitrate = table[bitrate_index]
    sample_rate = _SAMPLE_RATES[version][rate_index]
    padding = (b2 >> 1) & 0x01
    if layer == 1:
        length = (12 * bitrate * 1000 // sample_rate + padding) * 4
    elif layer == 3 and version != "1":
        length = 72 * bitrate * 1000 // sample_rate + padding
    else:
        length = 144 * bitrate * 1000 // sample_rate + padding
    if length < 4:
        return None
    facts = MpegStreamFacts(
        version=version,
        layer=layer,
        sample_rate=sample_rate,
        channel_mode=_CHANNEL_MODES[(b3 >> 6) & 0x03],
        bitrate_kbps=bitrate,
        offset=position,
    )
    return facts, length


def _audio_start(head: bytes, size: int) -> int:
    """Where the audio starts: after an ID3v2 tag (and its footer), else 0."""

    if not head.startswith(b"ID3") or len(head) < 10 or any(value & 0x80 for value in head[6:10]):
        return 0
    tag = (head[6] << 21) | (head[7] << 14) | (head[8] << 7) | head[9]
    start = 10 + tag + (10 if head[5] & 0x10 else 0)
    return start if start < size else 0


def mpeg_stream_facts(path: str | PathLike[str]) -> MpegStreamFacts | None:
    """The MPEG version, layer, rate, mode and bitrate of the first two consecutive frame headers
    within :data:`SCAN_BYTES` after the ID3v2 tag; None when there is no such run (another
    container, damaged audio) or the file cannot be read."""

    try:
        source = Path(path)
        size = source.stat().st_size
        with source.open("rb") as stream:
            head = stream.read(10)
            start = _audio_start(head, size)
            stream.seek(start)
            data = stream.read(SCAN_BYTES)
    except OSError:
        return None
    for position in range(max(0, len(data) - 4)):
        if data[position] != 0xFF:
            continue
        first = frame_header(data, position)
        if first is None:
            continue
        facts, length = first
        following = frame_header(data, position + length)
        if following is None:
            continue
        other = following[0]
        if (other.version, other.layer, other.sample_rate) == (
            facts.version,
            facts.layer,
            facts.sample_rate,
        ):
            return MpegStreamFacts(
                version=facts.version,
                layer=facts.layer,
                sample_rate=facts.sample_rate,
                channel_mode=facts.channel_mode,
                bitrate_kbps=facts.bitrate_kbps,
                offset=start + position,
            )
    return None


def is_layer2_under_mp3(path: str | PathLike[str]) -> bool:
    """An ``.mp3`` name whose audio is MPEG Layer II (ruling dj)."""

    if Path(path).suffix.casefold() != ".mp3":
        return False
    facts = mpeg_stream_facts(path)
    return facts is not None and facts.layer == 2


# -- the encoder ---------------------------------------------------------------------------------


@read_slot()
def _run(arguments: Sequence[str], *, timeout: float = _TIMEOUT_SECONDS) -> tuple[int, bytes, str]:
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    completed = subprocess.run(  # nosec B603 # fixed argument list, no shell
        list(arguments),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=timeout,
        check=False,
        creationflags=creation_flags,
    )
    return completed.returncode, completed.stdout, completed.stderr.decode("utf-8", "replace")


def encoder_available(ffmpeg: str | None) -> bool:
    """Whether ``ffmpeg`` has the libmp3lame encoder (asked once per executable)."""

    if not ffmpeg:
        return False
    with _ENCODER_LOCK:
        known = _ENCODER_CACHE.get(ffmpeg)
    if known is not None:
        return known
    try:
        code, output, _errors = _run([ffmpeg, "-hide_banner", "-encoders"], timeout=60.0)
        available = code == 0 and ENCODER.encode() in output
    except (OSError, subprocess.SubprocessError):
        available = False
    with _ENCODER_LOCK:
        _ENCODER_CACHE[ffmpeg] = available
    return available


def layer3_bitrate(choice: str, source: MpegStreamFacts) -> tuple[list[str], dict[str, Any]]:
    """The libmp3lame bitrate arguments ``mp2_conversion_bitrate`` names for this source, and
    what they are: ``cbr_320`` (the most Layer III holds: 320 kbps at MPEG-1 rates, 160 kbps at
    MPEG-2/2.5 rates), ``match_source`` (the smallest standard Layer III bitrate at least the
    source's, capped at that maximum) or ``vbr_v0`` (LAME's highest-quality VBR)."""

    rates = LAYER3_MPEG1_BITRATES if source.version == "1" else LAYER3_MPEG2_BITRATES
    maximum = rates[-1]
    if choice == "vbr_v0":
        return ["-q:a", "0"], {"mode": "vbr", "quality": "V0", "choice": choice}
    if choice == "match_source":
        kbps = next((rate for rate in rates if rate >= source.bitrate_kbps), maximum)
    else:
        kbps = maximum
    return [
        "-b:a",
        f"{kbps}k",
    ], {"mode": "cbr", "bitrate_kbps": kbps, "choice": choice, "source_kbps": source.bitrate_kbps}


def decoded_samples(ffmpeg: str, path: Path, *, sample_rate: int) -> tuple[int | None, str]:
    """How many mono samples at ``sample_rate`` the file decodes to (None when the decode
    failed) and ffmpeg's error output (empty for a clean decode)."""

    try:
        code, output, errors = _run(
            [
                ffmpeg,
                "-nostdin",
                "-hide_banner",
                "-v",
                "error",
                "-i",
                str(path),
                "-map",
                "0:a:0",
                "-ac",
                "1",
                "-ar",
                str(sample_rate),
                "-f",
                "s16le",
                "-",
            ]
        )
    except (OSError, subprocess.SubprocessError) as error:
        return None, str(error)[:500]
    if code != 0:
        return None, _audio_errors(errors)[:500] or f"ffmpeg exited with {code}"
    return len(output) // 2, _audio_errors(errors)[:500]


# The decoders of an embedded cover: their complaints while ffmpeg probes the input are about
# the picture, not the audio (a damaged cover never blocks a conversion; the tag copy keeps it).
_IMAGE_DECODERS: Final = ("png", "mjpeg", "jpeg", "bmp", "gif", "webp", "tiff", "image2")


def _audio_errors(errors: str) -> str:
    """ffmpeg's error lines without the embedded cover's decoders' lines."""

    kept = [
        line
        for line in errors.splitlines()
        if line.strip()
        and not any(line.lstrip().startswith(f"[{name} @") for name in _IMAGE_DECODERS)
    ]
    return " | ".join(kept).strip()


@dataclass(frozen=True, slots=True)
class Conversion:
    """A staged Layer III copy of a Layer II source and how it was made."""

    staged: Path
    encoder: dict[str, Any]
    source_samples: int
    sample_rate: int
    # How loud the source is, read while the copy was written.
    song: SongLevel | None = None


class ConversionError(RuntimeError):
    """The source could not be converted (no encoder, a decode failure, a failed check)."""

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


def convert_to_layer3(
    ffmpeg: str | None,
    source: Path,
    staged: Path,
    *,
    facts: MpegStreamFacts,
    bitrate_choice: str,
) -> Conversion:
    """Decode ``source`` and encode ``staged`` (which must not exist) as MPEG Layer III with
    libmp3lame, the source's sample rate and channels, no tags; raises :class:`ConversionError`
    (``no_encoder``, ``decode_failed``, ``encode_failed``)."""

    if not encoder_available(ffmpeg) or ffmpeg is None:
        raise ConversionError(
            "FFmpeg with the libmp3lame encoder is unavailable. Check the FFmpeg executable.",
            code="no_encoder",
        )
    if staged.exists():
        raise ConversionError("The staging path is occupied.", code="encode_failed")
    samples, errors = decoded_samples(ffmpeg, source, sample_rate=facts.sample_rate)
    if samples is None or errors:
        raise ConversionError(
            f"The Layer II audio did not decode cleanly: {errors or 'no audio'}",
            code="decode_failed",
        )
    if samples == 0:
        raise ConversionError("The Layer II audio decodes to no samples.", code="decode_failed")
    bitrate, encoder = layer3_bitrate(bitrate_choice, facts)
    arguments = [
        ffmpeg,
        "-nostdin",
        "-hide_banner",
        "-v",
        "error",
        "-i",
        str(source),
        "-map",
        "0:a:0",
        "-vn",
        "-map_metadata",
        "-1",
        "-c:a",
        ENCODER,
        *bitrate,
        "-ar",
        str(facts.sample_rate),
        "-ac",
        str(facts.channels),
        "-id3v2_version",
        "0",
        "-write_id3v1",
        "0",
        "-write_xing",
        "1",
        "-f",
        "mp3",
        str(staged),
    ]
    try:
        with ThreadPoolExecutor(1, "mp2-song") as beside:
            level = beside.submit(_level, ffmpeg, source, facts.channels, facts.sample_rate)
            code, _output, failure = _run(arguments)
    except (OSError, subprocess.SubprocessError) as error:
        staged.unlink(missing_ok=True)
        raise ConversionError(f"ffmpeg did not run: {error}"[:500], code="encode_failed") from error
    if code != 0 or not staged.is_file():
        staged.unlink(missing_ok=True)
        raise ConversionError(
            f"ffmpeg could not encode the MP3: {failure.strip()[:400]}", code="encode_failed"
        )
    encoder = {
        **encoder,
        "encoder": ENCODER,
        "sample_rate": facts.sample_rate,
        "channels": facts.channels,
    }
    return Conversion(staged, encoder, samples, facts.sample_rate, level.result())


# -- tags ----------------------------------------------------------------------------------------


def _id3_frames(path: Path) -> list[str]:
    """Each ID3v2 frame of a file as a stable digest of its key and contents (sorted)."""

    from mutagen.id3 import ID3, ID3NoHeaderError

    try:
        tags = ID3(path)  # type: ignore[no-untyped-call]
    except ID3NoHeaderError:
        return []
    return sorted(
        f"{key}:{hashlib.sha256(repr(frame).encode('utf-8', 'replace')).hexdigest()}"
        for key, frame in tags.items()  # type: ignore[no-untyped-call]
    )


def _has_id3v1(path: Path) -> bool:
    try:
        with path.open("rb") as stream:
            stream.seek(-128, 2)
            return stream.read(3) == b"TAG"
    except OSError:
        return False


def copy_id3_tags(source: Path, staged: Path) -> dict[str, Any]:
    """Give ``staged`` the source's ID3v2 tag, frame for frame (its version kept), and an ID3v1
    tag when the source had one; what was copied."""

    from mutagen.id3 import ID3, ID3NoHeaderError

    try:
        tags = ID3(source)  # type: ignore[no-untyped-call]
    except ID3NoHeaderError:
        return {"id3v2": False, "frames": 0, "covers": 0, "id3v1": False}
    version = 3 if tags.version[1] == 3 else 4
    v1 = _has_id3v1(source)
    tags.save(staged, v2_version=version, v1=2 if v1 else 0)
    return {
        "id3v2": True,
        "id3v2_version": f"2.{version}",
        "frames": len(tags),
        "covers": len(tags.getall("APIC")),  # type: ignore[no-untyped-call]
        "id3v1": v1,
    }


def _level(ffmpeg: str, path: Path, channels: int, sample_rate: int) -> SongLevel | None:
    """How loud a file is from moment to moment. None when it does not decode."""

    level = SongLevel(channels, sample_rate, sample_rate)
    try:
        decode_audio(
            path,
            ffmpeg=ffmpeg,
            sample_format="s32le",
            channels=channels,
            sample_rate=sample_rate,
            listener=level.feed,
            needs_md5=False,
        )
    except DecodeUnavailableError:
        return None
    return level


def verify_conversion(ffmpeg: str, source: Path, conversion: Conversion) -> dict[str, Any]:
    """The staged copy's checks (see the module); ``verified`` is true only when every one
    passed."""

    staged = conversion.staged
    facts = mpeg_stream_facts(staged)
    with ThreadPoolExecutor(1, "mp2-proof") as beside:
        level = beside.submit(
            _level, ffmpeg, staged, conversion.encoder["channels"], conversion.sample_rate
        )
        samples, errors = decoded_samples(ffmpeg, staged, sample_rate=conversion.sample_rate)
    song, copy = conversion.song, level.result()
    both = song is not None and copy is not None
    fault = level_fault(song, copy, LOSSY_ROOM, bits=None) if song and copy else None
    source_seconds = conversion.source_samples / conversion.sample_rate
    staged_seconds = None if samples is None else samples / conversion.sample_rate
    difference = None if staged_seconds is None else abs(staged_seconds - source_seconds)
    source_frames = _id3_frames(source)
    staged_frames = _id3_frames(staged)
    checks = {
        "layer3": facts is not None and facts.layer == 3,
        "decodes_cleanly": samples is not None and not errors,
        "duration_within_tolerance": difference is not None
        and difference <= DURATION_TOLERANCE_SECONDS,
        "same_level": both and fault is None,
        "tags_equal": source_frames == staged_frames,
    }
    return {
        "verified": all(checks.values()),
        "checks": checks,
        "source_seconds": round(source_seconds, 4),
        "converted_seconds": None if staged_seconds is None else round(staged_seconds, 4),
        "difference_ms": None if difference is None else round(difference * 1000, 1),
        "tolerance_ms": round(DURATION_TOLERANCE_SECONDS * 1000),
        "decode_errors": errors[:300],
        "level_fault": fault,
        "frames": len(staged_frames),
        "converted": None if facts is None else facts.document(),
    }


__all__ = [
    "DURATION_TOLERANCE_SECONDS",
    "ENCODER",
    "LAYER3_MPEG1_BITRATES",
    "LAYER3_MPEG2_BITRATES",
    "SCAN_BYTES",
    "Conversion",
    "ConversionError",
    "MpegStreamFacts",
    "convert_to_layer3",
    "copy_id3_tags",
    "decoded_samples",
    "encoder_available",
    "frame_header",
    "is_layer2_under_mp3",
    "layer3_bitrate",
    "mpeg_stream_facts",
    "verify_conversion",
]
