"""The measured length of an MPEG audio stream: its frames counted (0.7.85).

Mutagen (and other header readers) take an MP3's length from a Xing/Info/LAME or VBRI header's frame
count. Without one, the length is an estimate: the bytes between the first frame and the tags at the
first frame's bitrate. For a constant-bitrate stream that is right; for a variable-bitrate stream
without such a header it can be several times wrong (examples: Cathy Dennis "Touch Me (All Night
Long)" read 19:51 and decodes to 4:03; Mariah Carey "I Don't Wanna Cry" 23:29 for 4:48; Uncle
Kracker "Follow Me" 2:23 for 3:34). fpcalc's reported duration is the same kind of estimate for such
files (643 s for a 220 s file), so it does not settle the length either.

:func:`measure_mpeg_duration` decides whether a file's header length is an estimate and, when
the stream's bitrate varies (or a header's byte count disagrees with the stream), walks every
frame header and sums the frames' samples: the length a decoder plays, without decoding. The
walk reads the file once (as a hash does), only for files whose header cannot be trusted.
Nothing is written.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from io import BytesIO
from os import PathLike
from typing import BinaryIO, Final, Literal

from beatneat.audio import read_failures
from beatneat.media_reads import read_slot

_CHUNK: Final = 1024 * 1024
# A constant-bitrate stream is judged on this many frames after the first (the sample a reader
# needs to tell VBR from CBR without reading the whole file).
SAMPLE_FRAMES: Final = 200
# After lost synchronization a frame counts only when the frame after it parses too.
_RESYNC_CONFIRM: Final = 2
# A Xing/Info header whose byte count is this far from the stream's own bytes describes another
# stream (a file cut or joined after it was encoded).
HEADER_BYTES_TOLERANCE: Final = 0.10

_MONO: Final = 3
_VERSION_MPEG1: Final = 3
_VERSION_MPEG2: Final = 2
_VERSION_MPEG25: Final = 0
_BITRATES: Final[dict[tuple[int, int], tuple[int, ...]]] = {
    # (version is MPEG-1, layer): kbps for indexes 1-14
    (1, 1): (32, 64, 96, 128, 160, 192, 224, 256, 288, 320, 352, 384, 416, 448),
    (1, 2): (32, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384),
    (1, 3): (32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320),
    (0, 1): (32, 48, 56, 64, 80, 96, 112, 128, 144, 160, 176, 192, 224, 256),
    (0, 2): (8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160),
    (0, 3): (8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160),
}
_SAMPLE_RATES: Final[tuple[int, int, int]] = (44_100, 48_000, 32_000)

DurationSource = Literal["header", "frame_count"]


@dataclass(frozen=True, slots=True)
class FrameHeader:
    """One MPEG audio frame header."""

    version_bits: int
    layer: int
    kbps: int
    sample_rate: int
    padding: int
    channel_mode: int
    length: int
    samples: int

    @property
    def signature(self) -> tuple[int, int, int]:
        """What every frame of one stream shares: version, layer and sample rate."""

        return self.version_bits, self.layer, self.sample_rate


def parse_frame_header(data: bytes | bytearray | memoryview, offset: int = 0) -> FrameHeader | None:
    """The frame header at ``offset`` (Layer I, II or III; MPEG-1, 2 or 2.5), else None."""

    if offset < 0 or offset + 4 > len(data):
        return None
    first, second, third, fourth = (
        data[offset],
        data[offset + 1],
        data[offset + 2],
        data[offset + 3],
    )
    if first != 0xFF or second & 0xE0 != 0xE0:
        return None
    version_bits = (second >> 3) & 0x03
    layer_bits = (second >> 1) & 0x03
    bitrate_index = (third >> 4) & 0x0F
    sample_index = (third >> 2) & 0x03
    if version_bits == 1 or layer_bits == 0 or bitrate_index in {0, 15} or sample_index == 3:
        return None
    layer = 4 - layer_bits
    mpeg1 = version_bits == _VERSION_MPEG1
    kbps = _BITRATES[(1 if mpeg1 else 0, layer)][bitrate_index - 1]
    divisor = 1 if mpeg1 else 2 if version_bits == _VERSION_MPEG2 else 4
    sample_rate = _SAMPLE_RATES[sample_index] // divisor
    padding = (third >> 1) & 0x01
    if layer == 1:
        length = (12 * kbps * 1000 // sample_rate + padding) * 4
        samples = 384
    elif layer == 2 or mpeg1:
        length = 144 * kbps * 1000 // sample_rate + padding
        samples = 1152
    else:
        length = 72 * kbps * 1000 // sample_rate + padding
        samples = 576
    if length < 24:
        return None
    return FrameHeader(
        version_bits=version_bits,
        layer=layer,
        kbps=kbps,
        sample_rate=sample_rate,
        padding=padding,
        channel_mode=(fourth >> 6) & 0x03,
        length=length,
        samples=samples,
    )


def _side_info_size(header: FrameHeader) -> int:
    mono = header.channel_mode == 3
    if header.version_bits == _VERSION_MPEG1:
        return 17 if mono else 32
    return 9 if mono else 17


@dataclass(frozen=True, slots=True)
class VbrHeader:
    """A first frame's Xing/Info (LAME) or VBRI header."""

    kind: Literal["Xing", "Info", "VBRI"]
    frames: int | None
    bytes: int | None


def read_vbr_header(frame: bytes | bytearray | memoryview, header: FrameHeader) -> VbrHeader | None:
    """The Xing/Info or VBRI header a Layer III first frame carries, else None."""

    if header.layer != 3:
        return None
    data = bytes(frame[: header.length])
    xing = 4 + _side_info_size(header)
    tag = data[xing : xing + 4]
    if tag in {b"Xing", b"Info"} and len(data) >= xing + 8:
        flags = int.from_bytes(data[xing + 4 : xing + 8], "big")
        position = xing + 8
        frames = byte_count = None
        if flags & 0x1 and len(data) >= position + 4:
            frames = int.from_bytes(data[position : position + 4], "big")
            position += 4
        if flags & 0x2 and len(data) >= position + 4:
            byte_count = int.from_bytes(data[position : position + 4], "big")
        return VbrHeader("Xing" if tag == b"Xing" else "Info", frames, byte_count)
    if data[36:40] == b"VBRI" and len(data) >= 36 + 18:
        byte_count = int.from_bytes(data[36 + 10 : 36 + 14], "big")
        frames = int.from_bytes(data[36 + 14 : 36 + 18], "big")
        return VbrHeader("VBRI", frames, byte_count)
    return None


@dataclass(frozen=True, slots=True)
class FrameCount:
    """What walking every frame of a stream found."""

    frames: int
    samples: int
    sample_rate: int
    audio_bytes: int
    junk_bytes: int
    bitrates: frozenset[int]
    # Where the first frame starts, which may hold the header of the whole stream.
    first_frame: int = 0
    # Some frames hold one channel, others two.
    changes_channels: bool = False

    @property
    def seconds(self) -> float:
        return self.samples / self.sample_rate if self.sample_rate else 0.0

    @property
    def average_bitrate(self) -> int | None:
        seconds = self.seconds
        return None if seconds <= 0 else max(1, round(self.audio_bytes * 8 / seconds))


def _chunks(stream: BinaryIO, start: int, end: int) -> Iterator[bytes]:
    stream.seek(start)
    remaining = end - start
    while remaining > 0:
        chunk = stream.read(min(_CHUNK, remaining))
        if not chunk:
            return
        remaining -= len(chunk)
        yield chunk


def count_frames(
    stream: BinaryIO, start: int, end: int, *, skip_info_frame: bool = True
) -> FrameCount | None:
    """Walk every frame header of the stream between ``start`` and ``end`` and sum its samples.

    Synchronization lost on junk bytes is regained at the next header of the same stream
    (version, layer, sample rate) whose following frame parses too; the bytes between are
    junk, not audio. A first frame carrying a Xing/Info/VBRI header is metadata (a decoder
    plays no samples of it). None when no two consecutive frames are found.
    """

    buffer = bytearray()
    base = start  # file offset of buffer[0]
    position = 0  # offset in buffer of the next expected frame
    signature: tuple[int, int, int] | None = None
    frames = samples = audio_bytes = junk = 0
    bitrates: set[int] = set()
    mono: set[bool] = set()
    first_frame = start
    synced = False
    first = True
    sample_rate = 0
    exhausted = False
    source = _chunks(stream, start, end)

    def fill(needed: int) -> bool:
        nonlocal exhausted
        while len(buffer) - position < needed and not exhausted:
            chunk = next(source, None)
            if chunk is None:
                exhausted = True
                break
            buffer.extend(chunk)
        return len(buffer) - position >= needed

    while True:
        if position > _CHUNK and position > len(buffer) // 2:
            del buffer[:position]
            base += position
            position = 0
        if not fill(4):
            junk += len(buffer) - position
            break
        header = parse_frame_header(buffer, position)
        if header is not None and (signature is None or header.signature == signature):
            if synced:
                if first:
                    first_frame = base + position
                mono.add(header.channel_mode == _MONO)
                if not fill(header.length):
                    # A frame cut short at the end of the stream: counted (a decoder plays what
                    # it can), its missing bytes never were audio.
                    audio_bytes += len(buffer) - position
                    frames += 1
                    samples += header.samples
                    bitrates.add(header.kbps)
                    break
                if (
                    first
                    and skip_info_frame
                    and read_vbr_header(
                        memoryview(buffer)[position : position + header.length], header
                    )
                ):
                    junk += header.length
                else:
                    frames += 1
                    samples += header.samples
                    audio_bytes += header.length
                    bitrates.add(header.kbps)
                first = False
                position += header.length
                continue
            # Not yet synchronized: this header counts when the following ones parse too.
            confirmed = True
            probe = position
            current = header
            for _ in range(_RESYNC_CONFIRM):
                probe += current.length
                if not fill(probe - position + 4):
                    confirmed = probe + 4 > len(buffer) and frames > 0
                    break
                following = parse_frame_header(buffer, probe)
                if following is None or following.signature != header.signature:
                    confirmed = False
                    break
                current = following
            if confirmed:
                synced = True
                signature = header.signature
                sample_rate = header.sample_rate
                continue
        # Synchronization lost (or never found): junk up to the next possible sync byte.
        synced = False
        next_sync = buffer.find(0xFF, position + 1)
        if next_sync < 0:
            junk += len(buffer) - position
            position = len(buffer)
        else:
            junk += next_sync - position
            position = next_sync
    if frames < 2 or sample_rate <= 0:
        return None
    return FrameCount(
        frames=frames,
        samples=samples,
        sample_rate=sample_rate,
        audio_bytes=audio_bytes,
        junk_bytes=junk,
        bitrates=frozenset(bitrates),
        first_frame=first_frame,
        changes_channels=len(mono) > 1,
    )


def sample_bitrates(data: bytes, start: int, limit: int = SAMPLE_FRAMES) -> tuple[int, set[int]]:
    """The frames walked from ``start`` (at most ``limit`` after the first) and their bitrates."""

    position = start
    first = parse_frame_header(data, position)
    if first is None:
        return 0, set()
    rates: set[int] = set()
    count = 0
    while count <= limit:
        header = parse_frame_header(data, position)
        if header is None or header.signature != first.signature:
            break
        if count > 0 or read_vbr_header(data[position : position + header.length], header) is None:
            rates.add(header.kbps)
        count += 1
        position += header.length
    return count, rates


@dataclass(frozen=True, slots=True)
class MeasuredDuration:
    """A stream's length and how it was obtained."""

    seconds: float
    source: DurationSource
    # The header (Mutagen) length when it was set aside for the counted one.
    header_seconds: float | None
    bitrate: int | None
    # Why the header length was not trusted: ``vbr_without_header`` (the bitrate varies and no
    # Xing/Info/VBRI header gives the frame count), ``first_frame_differs`` (the frame the
    # header reader took is not the stream's: a bogus leading frame) or ``header_disagrees``
    # (a Xing/Info/VBRI header's byte count is not the stream's).
    reason: str | None = None


# The head of the stream read to tell a constant-bitrate stream from one whose header length is
# an estimate (about 25 s of a 160 kbps stream), and the windows of its middle and its end read
# too: a stream of joined parts can change its bitrate after the head (example: a 445 s file
# whose first 33 s are 128 kbps read 501 s).
HEAD_SAMPLE_BYTES: Final = 512 * 1024
WINDOW_SAMPLE_BYTES: Final = 128 * 1024
# The first read: the first frame and its Xing/Info/VBRI header (an MPEG frame is at most a few
# KB). A file with such a header is decided from it and its byte count; only a file without one
# reads the head and the windows (every MP3 is inspected again after the upgrade, on a share too).
FIRST_FRAME_BYTES: Final = 8 * 1024


@read_slot()
def measure_mpeg_duration(
    path: str | PathLike[str],
    *,
    header_seconds: float | None,
    header_bitrate: int | None,
    frame_offset: int | None,
    has_vbr_header: bool,
) -> MeasuredDuration | None:
    """The stream's length when the header length (``header_seconds``, Mutagen's) is an
    estimate, else None (the header length stands).

    Without a Xing/Info/VBRI header (``has_vbr_header`` false) the header length is the stream's
    bytes at the first frame's bitrate (``header_bitrate``). The head of the stream
    (``HEAD_SAMPLE_BYTES``) is walked: when its frames have more than one bitrate, or one other
    than the first frame's (a bogus leading frame), the length is an estimate. With a header,
    the length is in doubt when its byte count disagrees with the stream's own bytes by more
    than ``HEADER_BYTES_TOLERANCE``. Then every frame is counted (:func:`count_frames`).
    """

    if header_seconds is None or header_seconds <= 0 or frame_offset is None or frame_offset < 0:
        return None
    try:
        with open(path, "rb") as stream:
            size = stream.seek(0, 2)
            end = _audio_end(stream, size)
            if end <= frame_offset:
                return None
            stream.seek(frame_offset)
            head = stream.read(min(end - frame_offset, FIRST_FRAME_BYTES))
            first = parse_frame_header(head, 0)
            vbr = None if first is None else read_vbr_header(head[: first.length], first)
            reason: str | None = None
            if vbr is None and not has_vbr_header:
                head += stream.read(max(min(end - frame_offset, HEAD_SAMPLE_BYTES) - len(head), 0))
                sample = count_frames(BytesIO(head), 0, len(head))
                if sample is None:
                    return None
                kbps = None if not header_bitrate else round(header_bitrate / 1000)
                rates = set(sample.bitrates)
                for window in _windows(stream, frame_offset + len(head), end):
                    counted_window = count_frames(BytesIO(window), 0, len(window))
                    if counted_window is not None:
                        rates |= counted_window.bitrates
                if len(rates) > 1:
                    reason = "vbr_without_header"
                elif kbps is not None and kbps not in rates:
                    reason = "first_frame_differs"
            elif vbr is not None and vbr.bytes:
                stream_bytes = end - frame_offset
                if abs(stream_bytes - vbr.bytes) > stream_bytes * HEADER_BYTES_TOLERANCE:
                    reason = "header_disagrees"
            if reason is None:
                return None
            counted = count_frames(stream, frame_offset, end)
    except OSError as error:
        read_failures.note(error)  # 0.8.64: an I/O error is no verdict on the file
        return None
    if counted is None or counted.seconds <= 0:
        return None
    return MeasuredDuration(
        seconds=counted.seconds,
        source="frame_count",
        header_seconds=header_seconds,
        bitrate=counted.average_bitrate,
        reason=reason,
    )


def _windows(stream: BinaryIO, start: int, end: int) -> list[bytes]:
    """The middle and the end of the stream after the head (``WINDOW_SAMPLE_BYTES`` each)."""

    if end - start <= 0:
        return []
    if end - start <= 2 * WINDOW_SAMPLE_BYTES:
        stream.seek(start)
        return [stream.read(end - start)]
    found: list[bytes] = []
    for offset in ((start + end) // 2 - WINDOW_SAMPLE_BYTES // 2, end - WINDOW_SAMPLE_BYTES):
        stream.seek(offset)
        found.append(stream.read(WINDOW_SAMPLE_BYTES))
    return found


def _audio_end(stream: BinaryIO, size: int) -> int:
    """The end of the MPEG stream: before an ID3v1 trailer and an APEv2 tag before it."""

    end = size
    if end >= 128:
        stream.seek(end - 128)
        if stream.read(3) == b"TAG":
            end -= 128
    if end >= 32:
        stream.seek(end - 32)
        footer = stream.read(32)
        if footer[:8] == b"APETAGEX":
            tag_size = int.from_bytes(footer[12:16], "little")
            flags = int.from_bytes(footer[20:24], "little")
            total = tag_size + (32 if flags & (1 << 31) else 0)
            if 32 <= total <= end:
                end -= total
    return end


__all__ = [
    "FIRST_FRAME_BYTES",
    "HEADER_BYTES_TOLERANCE",
    "HEAD_SAMPLE_BYTES",
    "SAMPLE_FRAMES",
    "WINDOW_SAMPLE_BYTES",
    "DurationSource",
    "FrameCount",
    "FrameHeader",
    "MeasuredDuration",
    "VbrHeader",
    "count_frames",
    "measure_mpeg_duration",
    "parse_frame_header",
    "read_vbr_header",
    "sample_bitrates",
]
