"""Tell why a file's audio cannot be read (0.8.x, unreleased; part Y).

Two read-only checks the fingerprint service runs when a fingerprint fails
(``application/fingerprint_service``) and the audio-integrity audit runs on its bounded samples:

* :func:`sniff_unreadable` reads at most the first and last 1 MiB: an ASF file with a Content
  Encryption or Extended Content Encryption Object, or an MP4 with FairPlay-protected sample
  entries (``drms``, ``drmi``, ``sinf``; any ``.m4p``), is ``drm_protected``; an MPEG file whose
  frame headers are valid but whose frames' audio bytes are all zero (0.8.34: or all one other
  byte value; a CRC and a leading Xing, Info or VBRI header frame aside) is ``audio_all_zero``;
  an MP3 or MP2 whose bytes behind the ID3 tag are text, a Windows program (``MZ``), a database
  ("Standard Jet DB"), zero bytes without any frame, or nothing known is ``not_audio``.
* :func:`decode_facts` runs ffmpeg's error-tolerant decode (``-err_detect ignore_err``, mono,
  11,025 Hz, 16-bit) and streams the samples: how many seconds decode and whether every sample is
  digital silence. Nothing is written; the decode is bounded in time.
* :func:`filled_with` (0.8.34, part SC) reads an MPEG file's audio bytes back from their end: the
  one byte value (zero, or another constant) that fills them from a small first block of frames
  and stray bytes to the end. Example: 7 MP3s kept their tags and
  their first 16 KiB of frames (about 1 s of sound), then zero bytes to the end; they were
  classified ``mostly_undecodable`` (1 s of 270 s decodes) or ``damaged_frames`` (no length known)
  and are ``audio_all_zero`` now.

:func:`classify_failure` combines them (and fpcalc's own words) into one kind of
``domain/unreadable_audio``.
"""

from __future__ import annotations

import subprocess  # nosec B404
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Final

from beatneat.domain.unreadable_audio import MOSTLY_UNDECODABLE_SHARE
from beatneat.media_reads import read_slot

ASF_HEADER_GUID: Final = bytes.fromhex("3026B2758E66CF11A6D900AA0062CE6C")


def _guid(text: str) -> bytes:
    import uuid

    return uuid.UUID(text).bytes_le


ASF_ENCRYPTION_GUIDS: Final[tuple[bytes, ...]] = (
    _guid("2211B3FB-BD23-11D2-B4B7-00A0C955FC6E"),  # Content Encryption Object
    _guid("298AE614-2622-4C17-B935-DAE07EE9289C"),  # Extended Content Encryption Object
)
_MP4_PROTECTED: Final[tuple[bytes, ...]] = (b"drms", b"drmi", b"sinf")
_WINDOW: Final = 1024 * 1024
_SAMPLE_FRAMES: Final = 64
_DECODE_RATE: Final = 11_025
_DECODE_TIMEOUT_SECONDS: Final = 300.0
_SILENCE_LEVEL: Final = 1  # |sample| at or below this is digital silence (LSB noise)
_CHUNK: Final = 64 * 1024
# A VBR header frame's tags (a first frame that describes the stream instead of holding audio).
_VBR_TAGS: Final = (b"Xing", b"Info", b"VBRI")
# 0.8.34 (part SC): how much may come before the fill that runs to the end of an MPEG file's
# audio bytes (a first block of frames, stray bytes) for :func:`filled_with`: 64 KiB or 1 % of
# the bytes, whichever is more, and never more than a tenth of them.
FILL_SLACK_BYTES: Final = 64 * 1024
FILL_SLACK_SHARE: Final = 0.01
FILL_MAXIMUM_SHARE: Final = 0.1
# fpcalc's and ffmpeg's words for a file with no audio in it.
_NO_STREAM_WORDS: Final = (
    "could not find any audio stream",
    "stream not found",
    "does not contain any stream",
    "invalid data found when processing input",
)


@dataclass(frozen=True, slots=True)
class SniffResult:
    """What the bytes say: a kind (or None: nothing decisive) and its detail."""

    kind: str | None
    detail: str = ""
    # Valid MPEG frames were found (an MP3/MP2 stream exists).
    frames: bool = False


@dataclass(frozen=True, slots=True)
class DecodeFacts:
    """What ffmpeg's error-tolerant decode produced."""

    seconds: float
    silent: bool
    error: str = ""


def _read_windows(path: Path) -> tuple[bytes, bytes, int]:
    with path.open("rb") as handle:
        handle.seek(0, 2)
        size = handle.tell()
        handle.seek(0)
        head = handle.read(_WINDOW)
        if size > _WINDOW:
            handle.seek(max(_WINDOW, size - _WINDOW))
            tail = handle.read(_WINDOW)
        else:
            tail = b""
    return head, tail, size


def _id3v2_end(data: bytes) -> int:
    if len(data) >= 10 and data.startswith(b"ID3") and not any(v & 0x80 for v in data[6:10]):
        size = (data[6] << 21) | (data[7] << 14) | (data[8] << 7) | data[9]
        return 10 + size + (10 if data[5] & 0x10 else 0)
    return 0


def _frame(data: bytes, position: int) -> int | None:
    """The length of a valid MPEG audio frame at ``position`` (Layer I-III), else None."""

    from beatneat.audio.mp2_conversion import frame_header

    found = frame_header(data, position)
    return None if found is None else found[1]


def _frame_run(data: bytes, start: int, limit: int = _SAMPLE_FRAMES) -> list[tuple[int, int]]:
    """Consecutive frames (offset, length) from the first offset where three frames chain."""

    end = len(data)
    position = start
    while position + 4 <= end:
        if data[position] == 0xFF:
            frames: list[tuple[int, int]] = []
            cursor = position
            while len(frames) < limit and cursor + 4 <= end:
                length = _frame(data, cursor)
                if length is None or cursor + length > end:
                    break
                frames.append((cursor, length))
                cursor += length
            if len(frames) >= 3 or (frames and cursor >= end):
                return frames
        position += 1
    return []


def _payload_fill(data: bytes, frames: list[tuple[int, int]]) -> int | None:
    """The one byte value every sampled frame's bytes after its header (side information and
    audio) hold, or None. 0.8.34 (part SC): any one value, not only zero; a frame's CRC (when its
    header says it has one) and a leading Xing, Info or VBRI header frame are left out."""

    if frames:
        offset, length = frames[0]
        if len(frames) > 1 and any(tag in data[offset : offset + 64] for tag in _VBR_TAGS):
            frames = frames[1:]
    fill: int | None = None
    for offset, length in frames:
        body = data[offset + (4 if data[offset + 1] & 0x01 else 6) : offset + length]
        if not body:
            continue
        value = body[0]
        if (fill is not None and value != fill) or body.count(value) != len(body):
            return None
        fill = value
    return fill


def _looks_like_text(data: bytes) -> bool:
    sample = data[:512]
    if len(sample) < 16:
        return False
    printable = sum(1 for value in sample if value in (9, 10, 13) or 32 <= value < 127)
    letters = sum(1 for value in sample if 65 <= value <= 90 or 97 <= value <= 122)
    return printable >= 0.95 * len(sample) and letters >= 0.3 * len(sample)


def _asf_encrypted(head: bytes) -> bool:
    if not head.startswith(ASF_HEADER_GUID) or len(head) < 30:
        return False
    size = int.from_bytes(head[16:24], "little")
    header = head[: max(30, min(size, len(head)))]
    return any(guid in header for guid in ASF_ENCRYPTION_GUIDS)


def _mp4_protected(path: Path, head: bytes, tail: bytes) -> bool:
    if path.suffix.casefold() == ".m4p":
        return True
    for window in (head, tail):
        at = window.find(b"stsd")
        if at >= 0 and any(entry in window[at : at + 4096] for entry in _MP4_PROTECTED):
            return True
    return False


def sniff_unreadable(path: Path) -> SniffResult:
    """The kind the file's first and last bytes decide, or ``SniffResult(None)`` (see the
    module). Raises OSError when the file cannot be read."""

    head, tail, _size = _read_windows(path)
    return sniff_bytes(path, head, tail)


def sniff_bytes(path: Path, head: bytes, tail: bytes) -> SniffResult:
    """:func:`sniff_unreadable` on bytes already read: ``head`` from the file's start, ``tail``
    (may be empty) from near its end (the integrity audit's bounded samples)."""

    if head.startswith(ASF_HEADER_GUID):
        if _asf_encrypted(head):
            return SniffResult("drm_protected", "asf_encryption")
        return SniffResult(None, "asf")
    if len(head) >= 12 and head[4:8] == b"ftyp":
        if _mp4_protected(path, head, tail):
            return SniffResult("drm_protected", "mp4_protected_entry")
        return SniffResult(None, "mp4")
    if path.suffix.casefold() == ".m4p":
        return SniffResult("drm_protected", "m4p")
    start = _id3v2_end(head)
    if start >= len(head) and start > 0:
        # A tag larger than the window: the bytes behind it are not sampled.
        return SniffResult(None, "large_tag")
    after = head[start:]
    stripped = after.lstrip(b"\x00")
    if stripped.startswith((b"fLaC", b"OggS", b"MAC ", b"RIFF")) or stripped[4:8] == b"ftyp":
        return SniffResult(None, "other_container")
    frames = _frame_run(head, start)
    if frames:
        tail_frames = _frame_run(tail, 0) if tail else []
        fill = _payload_fill(head, frames)
        if fill is not None and (not tail_frames or _payload_fill(tail, tail_frames) == fill):
            detail = "zero_frames" if fill == 0 else "constant_frames"
            return SniffResult("audio_all_zero", detail, frames=True)
        return SniffResult(None, "frames", frames=True)
    if suffix_is_mpeg(path):
        if stripped.startswith(b"MZ"):
            return SniffResult("not_audio", "program")
        if b"Standard Jet DB" in stripped[:64] or b"Standard ACE DB" in stripped[:64]:
            return SniffResult("not_audio", "database")
        if not stripped:
            return SniffResult("not_audio", "zeros")
        if _looks_like_text(stripped):
            return SniffResult("not_audio", "text")
        return SniffResult("not_audio", "unknown")
    return SniffResult(None, "unknown_format")


def suffix_is_mpeg(path: Path) -> bool:
    return path.suffix.casefold() in {".mp3", ".mp2", ".mpga"}


def _audio_end(handle: BinaryIO, start: int, size: int) -> int:
    """Where the audio behind ``start`` ends: before an ID3v1 tag and an APEv2 tag at the end."""

    end = size
    if end - start >= 128:
        handle.seek(end - 128)
        if handle.read(3) == b"TAG":
            end -= 128
    if end - start >= 32:
        handle.seek(end - 32)
        footer = handle.read(32)
        if footer.startswith(b"APETAGEX"):
            tag = int.from_bytes(footer[12:16], "little")
            header = 32 if int.from_bytes(footer[20:24], "little") & 0x80000000 else 0
            end = max(start, end - tag - header)
    return end


@read_slot()
def filled_with(path: Path) -> int | None:
    """The byte value (0: zero bytes) that fills the audio bytes behind the file's tags from a
    small first block (a few frames, stray bytes) to the end, or None (0.8.34, part SC).

    The fill is the last audio byte's value; it must run back from the end over all but
    ``FILL_SLACK_BYTES`` or ``FILL_SLACK_SHARE`` of the audio bytes, whichever is more, and never
    less than ``1 - FILL_MAXIMUM_SHARE`` of them. The file is read backwards from its end and
    left at the first byte that differs, so a file whose frames run to its end is left after one
    read. Raises OSError when the file cannot be read."""

    with path.open("rb") as handle:
        handle.seek(0, 2)
        size = handle.tell()
        handle.seek(0)
        start = min(size, _id3v2_end(handle.read(10)))
        end = _audio_end(handle, start, size)
        length = end - start
        if length <= 0:
            return None
        handle.seek(end - 1)
        fill = handle.read(1)
        if not fill:
            return None
        run = 0
        position = end
        while position > start:
            step = min(_WINDOW, position - start)
            handle.seek(position - step)
            chunk = handle.read(step)
            kept = chunk.rstrip(fill)
            run += len(chunk) - len(kept)
            if kept or len(chunk) < step:
                break
            position -= step
        first_block = length - run
        allowed = min(
            max(FILL_SLACK_BYTES, int(length * FILL_SLACK_SHARE)),
            int(length * FILL_MAXIMUM_SHARE),
        )
        return fill[0] if first_block <= allowed else None


@read_slot()
def decode_facts(
    path: Path,
    ffmpeg: str,
    *,
    timeout_seconds: float = _DECODE_TIMEOUT_SECONDS,
) -> DecodeFacts:
    """Decode ``path`` error-tolerantly and count the seconds and the silence (see the module).
    Raises OSError when ffmpeg cannot start."""

    command = [
        ffmpeg,
        "-hide_banner",
        "-nostdin",
        "-v",
        "error",
        "-err_detect",
        "ignore_err",
        "-i",
        str(path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(_DECODE_RATE),
        "-f",
        "s16le",
        "-",
    ]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    process = subprocess.Popen(  # nosec B603
        command,
        shell=False,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=flags,
    )
    errors = bytearray()
    stdout, stderr = process.stdout, process.stderr
    if stdout is None or stderr is None:
        process.kill()
        raise OSError("ffmpeg's output pipes could not be created.")

    def drain_errors() -> None:
        while chunk := stderr.read(_CHUNK):
            if len(errors) < 4_096:
                errors.extend(chunk[: 4_096 - len(errors)])

    reader = threading.Thread(target=drain_errors, daemon=True)
    reader.start()
    total = 0
    loud = False
    carry = b""
    deadline = time.monotonic() + timeout_seconds
    try:
        while chunk := stdout.read(_CHUNK):
            if time.monotonic() > deadline:
                process.kill()
                break
            data = carry + chunk
            usable = len(data) - (len(data) % 2)
            carry = data[usable:]
            total += usable
            if not loud and any(data[:usable]):
                samples = memoryview(data[:usable]).cast("h")
                loud = max(samples) > _SILENCE_LEVEL or min(samples) < -_SILENCE_LEVEL
        process.wait(timeout=max(1.0, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
    finally:
        reader.join(timeout=5)
    seconds = total / (2 * _DECODE_RATE)
    return DecodeFacts(
        seconds=round(seconds, 2),
        silent=total > 0 and not loud,
        error=bytes(errors).decode("utf-8", errors="replace").strip()[:300],
    )


@dataclass(frozen=True, slots=True)
class FailureClass:
    """One classified failure: the kind, the decoded share (None: not measured) and a detail."""

    kind: str
    decoded_share: float | None = None
    detail: str = ""


def classify_failure(
    path: Path,
    *,
    duration_seconds: float | None,
    reason: str = "",
    decoder: Callable[[Path], DecodeFacts] | None = None,
) -> FailureClass:
    """The kind of one fingerprint failure (see the module). ``decoder`` decodes the file (None:
    no ffmpeg; the bytes and fpcalc's words decide alone). Never raises for the file's
    content; a file that cannot be read at all is ``damaged_frames``."""

    try:
        sniff = sniff_unreadable(path)
    except OSError:
        return FailureClass("damaged_frames", None, "unreadable")
    if sniff.kind in {"drm_protected", "audio_all_zero"}:
        return FailureClass(sniff.kind, None, sniff.detail)
    if sniff.kind == "not_audio":
        return FailureClass("not_audio", 0.0, sniff.detail)
    if sniff.frames or sniff.detail == "large_tag":
        # 0.8.34 (part SC): frames, then zero bytes (or one other value) to the end.
        try:
            fill = filled_with(path)
        except OSError:
            fill = None
        if fill is not None:
            return FailureClass(
                "audio_all_zero", None, "zero_filled" if fill == 0 else "constant_filled"
            )
    facts: DecodeFacts | None = None
    if decoder is not None:
        try:
            facts = decoder(path)
        except (OSError, ValueError):
            facts = None
    words = f"{reason} {'' if facts is None else facts.error}".casefold()
    if facts is not None and facts.seconds <= 0:
        if not sniff.frames and any(word in words for word in _NO_STREAM_WORDS):
            return FailureClass("not_audio", 0.0, "no_audio_stream")
        return FailureClass("mostly_undecodable", 0.0, "nothing_decodes")
    if facts is None and not sniff.frames and "could not find any audio stream" in words:
        return FailureClass("not_audio", None, "no_audio_stream")
    if facts is not None and facts.silent:
        return FailureClass("audio_all_zero", _share(facts.seconds, duration_seconds), "silence")
    share = None if facts is None else _share(facts.seconds, duration_seconds)
    if share is not None and share < MOSTLY_UNDECODABLE_SHARE:
        return FailureClass("mostly_undecodable", share, "short_decode")
    return FailureClass("damaged_frames", share, sniff.detail)


def _share(seconds: float, duration: float | None) -> float | None:
    if duration is None or isinstance(duration, bool) or duration <= 0:
        return None
    return round(min(1.0, max(0.0, seconds / float(duration))), 3)


__all__ = [
    "ASF_ENCRYPTION_GUIDS",
    "DecodeFacts",
    "FailureClass",
    "SniffResult",
    "classify_failure",
    "decode_facts",
    "filled_with",
    "sniff_bytes",
    "sniff_unreadable",
    "suffix_is_mpeg",
]
