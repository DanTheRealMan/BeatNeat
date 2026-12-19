"""Whether an MPEG Layer III stream's frames follow one another (0.8.64).

A Layer III frame's audio data (its "main data": the scale factors and Huffman codes of its
granules) need not sit in the frame itself: ``main_data_begin`` in the side information says how
many bytes before the frame's own slot it starts, in the space the previous frames left free (the
bit reservoir), and ``part2_3_length`` says how many bits each granule and channel uses. An encoder
writes them so that each frame's main data starts where the previous frame's ended, or later.

When frames are lost from the middle of a stream (a download that missed blocks, then "repaired" by
dropping the broken frames; a careless cut or join), the frame after the gap still points back the
same number of bytes, but those bytes now belong to another frame: its main data starts *before*
the previous frame's ended. A decoder need not report that. ffmpeg decodes the borrowed bytes and
goes on; the listener hears the music jump forward. Found on 2026-11-29: Genesis "Tonight, Tonight,
Tonight" (record 1601), every frame byte for byte the same as its second copy's, 5,430 frames
(142 s) missing in 351 places, no decoder error, no silence; 130 of its 351 joins break the
reservoir by two bytes or more, the second copy's 20,298 frames none.

:func:`walk_stream` reads the stream from its start to its end and counts the **breaks**: frames
whose main data starts at least :data:`MIN_OVERLAP_BYTES` before the previous frame's ended. A
frame whose main data starts *later* than needed is no break: some encoders leave padding there
(LAME at a constant 320 kb/s, for example, in thousands of frames).

**Only what can be trusted counts.** A run of frames is followed once three in a row agree on the
kind of stream (version, layer, sample rate) and have side information that fits their size
(:func:`_facts`). Where the run ends (another kind of stream, or bytes that are no frame), the next
run starts with nothing known about what came before, so the span between two runs is never taken
for missing frames; neither is a frame that points back beyond its run's start (nor is it what the
next frame is compared with), nor one whose side information does not fit, nor the frame after one.

**The walk was whole** (``checked``) only when nothing was left out: no frame with side information
that does not fit, no byte between two runs, and at the ends only tags (ID3v2, APEv2, Lyrics3,
ID3v1), zero padding, a last frame cut short, or less than :data:`EDGE_TOLERANCE_BYTES` of anything
else. Otherwise it is ``partial``: what it found counts, what it did not find proves nothing.
``unwalked_headers`` counts the Layer III frame headers among the bytes left out: when there are
none, no frame was. A VBR header frame (Xing, Info, VBRI) is metadata wherever it stands.

**The checksums** (CRC-16 over the header's last two bytes and the side information, which a frame
carries when its protection bit says so) are studied on the way: how many protected frames there
are, how many store 0x0000 where the right checksum is another value (**placeholders**), and how
many store another wrong value. Found on 2026-11-29: the files ffmpeg reports a CRC mismatch for in
every frame store 0x0000 in every frame (18 of 18 sampled): their encoder set the protection bit and
never filled it in. A decoder plays a frame the same whatever its checksum says. A frame with a
wrong checksum in a stream whose checksums are otherwise right is garbled: neither it nor the frame
after it is a break. In a stream of placeholders, a checksum that is there and wrong says the same.

**Bounds** (reviews T1008 and T1008b): the stream is read :data:`CHUNK_BYTES` at a time and nothing
is read past the size it had when it was opened; only counts and the first
:data:`MAX_BREAK_POSITIONS` positions are kept, whatever the length. A stream over
:data:`MAX_STREAM_BYTES` or :data:`MAX_STREAM_FRAMES` is ``too_large``, one not walked within
:data:`MAX_WALK_SECONDS` is ``too_slow``, one that ends before its size does (a share that answered
with less) is ``unread``; none reports anything of what was counted until then. The deadline and a
cancel are looked at before and after every read and before the result; a read that hangs cannot be
interrupted. About 4 microseconds a frame.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from io import BytesIO
from typing import BinaryIO, Final, Literal, Protocol, cast

from beatneat.audio.mpeg_duration import (
    FrameHeader,
    _audio_end,
    parse_frame_header,
    read_vbr_header,
)

# A frame overlapping its predecessor by less than this is an encoder's rounding (seen: 4-8 bits
# in an intact file), never a lost frame.
MIN_OVERLAP_BYTES: Final = 2
MAX_BREAK_POSITIONS: Final = 20
# The largest stream walked, the most frames (about 29 hours at 44.1 kHz; the Library's longest MP3
# is 20.6 hours) and the longest the walk may take.
MAX_STREAM_BYTES: int = 1024 * 1024 * 1024
MAX_STREAM_FRAMES: int = 4_000_000
MAX_WALK_SECONDS: Final = 120.0
CHUNK_BYTES: Final = 256 * 1024
# What is left at the ends of a stream besides tags and zero padding, up to this, is no gap.
EDGE_TOLERANCE_BYTES: Final = 512
# A stream's checksums tell a garbled frame when at least this share of them is right, or (in a
# stream of placeholders) empty.
TRUSTED_CHECKSUM_SHARE: Final = 0.5
# A run of frames is followed once this many in a row agree.
_CONFIRM_FRAMES: Final = 3
# More than _CONFIRM_FRAMES frames of any size: what the window holds ahead of a position.
_LOOKAHEAD: Final = 8192
_MAX_LEADING_TAGS: Final = 16
_VERSION_MPEG1: Final = 3
_MAX_BIG_VALUES: Final = 288

type StreamState = Literal["checked", "partial", "too_large", "too_slow", "unwalkable", "unread"]


class WalkCancelled(RuntimeError):
    """The caller cancelled while the stream was walked."""


class _TooSlow(RuntimeError):
    pass


class _TooLarge(RuntimeError):
    pass


class _EndedEarly(RuntimeError):
    pass


class Readable(Protocol):
    """What the walk needs of an opened file."""

    def seek(self, offset: int, whence: int = 0, /) -> int: ...

    def read(self, size: int = -1, /) -> bytes | None: ...


@dataclass(frozen=True, slots=True)
class StreamContinuity:
    """What the walk found. ``state``: ``checked`` (the whole stream), ``partial`` (some of it was
    left out, see the module), or why nothing is reported: ``too_large``, ``too_slow``,
    ``unwalkable`` (no Layer III frames), ``unread`` (the file could not be read to its end)."""

    frames: int = 0
    breaks: int = 0
    # Where the first breaks are (seconds).
    break_seconds: tuple[float, ...] = ()
    # The checksums: protected frames walked, those storing 0x0000 where the right checksum is
    # another value, and those storing another wrong value.
    crc_frames: int = 0
    crc_placeholders: int = 0
    crc_wrong: int = 0
    state: StreamState = "checked"
    # The kinds of stream in a row, frames whose side information does not fit their size (not
    # among ``frames``), the bytes between the tags that belong to no frame walked, and the Layer
    # III frame headers among them.
    segments: int = 0
    invalid_frames: int = 0
    skipped_bytes: int = 0
    unwalked_headers: int = 0


@dataclass(frozen=True, slots=True)
class _Layout:
    """Where a frame's side information keeps what the walk needs (bit shifts from its end)."""

    side_bytes: int
    begin_shift: int
    # For each granule and channel: the shifts of part2_3_length (12 bits) and big_values (9).
    blocks: tuple[tuple[int, int], ...]


def _layout(mpeg1: bool, mono: bool) -> _Layout:
    channels = 1 if mono else 2
    if mpeg1:
        side_bytes, begin_bits = (17 if mono else 32), 9
        prefix, block_bits, count = 9 + (5 if mono else 3) + 4 * channels, 59, 2 * channels
    else:
        side_bytes, begin_bits = (9 if mono else 17), 8
        prefix, block_bits, count = 8 + (1 if mono else 2), 63, channels
    total = side_bytes * 8
    shifts = tuple(total - (prefix + index * block_bits) - 12 for index in range(count))
    return _Layout(side_bytes, total - begin_bits, tuple((shift, shift - 9) for shift in shifts))


_LAYOUTS: Final = {
    (mpeg1, mono): _layout(mpeg1, mono) for mpeg1 in (True, False) for mono in (True, False)
}


@lru_cache(maxsize=1024)
def _header(second: int, third: int) -> FrameHeader | None:
    """The Layer III header of these two bytes (the fourth says only the channel mode)."""

    header = parse_frame_header(bytes((0xFF, second, third, 0)))
    return header if header is not None and header.layer == 3 else None


def _facts(data: bytes, offset: int, header: FrameHeader) -> tuple[int, int, int, int, bool]:
    """(side information start, its size, main_data_begin, bits used, whether it fits) of the frame
    at ``offset``: a frame's data can be no longer than what it points back to and its own slot."""

    mono = data[offset + 3] >> 6 == 3
    layout = _LAYOUTS[header.version_bits == _VERSION_MPEG1, mono]
    start = offset + 4 + (0 if data[offset + 1] & 1 else 2)
    side = int.from_bytes(data[start : start + layout.side_bytes], "big")
    begin = side >> layout.begin_shift
    used = 0
    fits = True
    for length_shift, big_shift in layout.blocks:
        used += (side >> length_shift) & 0xFFF
        if (side >> big_shift) & 0x1FF > _MAX_BIG_VALUES:
            fits = False
    slot = header.length - (start - offset) - layout.side_bytes
    if slot < 0 or used > 8 * (begin + slot):
        fits = False
    return start, layout.side_bytes, begin, used, fits


class _Window:
    """The part of the stream in memory: at most a chunk and the bytes looked ahead at."""

    def __init__(
        self,
        stream: Readable,
        length: int,
        *,
        deadline: float,
        clock: Callable[[], float],
        is_cancelled: Callable[[], bool] | None,
    ) -> None:
        self._stream = stream
        self._left = length
        self._deadline = deadline
        self._clock = clock
        self._is_cancelled = is_cancelled
        self.data = b""

    @property
    def ended(self) -> bool:
        return self._left <= 0

    def go_on(self) -> None:
        """Raise when the caller cancelled or the time is up."""

        if self._is_cancelled is not None and self._is_cancelled():
            raise WalkCancelled("Cancelled while the stream was checked.")
        if self._clock() > self._deadline:
            raise _TooSlow

    def advance(self, offset: int) -> None:
        """Forget what is before ``offset`` and read until enough is ahead (or the end)."""

        parts = [self.data[offset:]]
        held = len(parts[0])
        while held < _LOOKAHEAD and self._left > 0:
            self.go_on()
            chunk = self._stream.read(min(CHUNK_BYTES, self._left))
            self.go_on()
            if not chunk:
                raise _EndedEarly
            self._left -= len(chunk)
            held += len(chunk)
            parts.append(chunk)
        self.data = b"".join(parts)


def _audio_start(stream: Readable, size: int) -> int:
    """After the ID3v2 tags at the start (several can follow one another)."""

    start = 0
    for _ in range(_MAX_LEADING_TAGS):
        if size - start < 10:
            return start
        stream.seek(start)
        head = stream.read(10) or b""
        if len(head) < 10 or head[:3] != b"ID3" or any(byte & 0x80 for byte in head[6:10]):
            return start
        length = (head[6] << 21) | (head[7] << 14) | (head[8] << 7) | head[9]
        after = start + 10 + length + (10 if head[5] & 0x10 else 0)
        if after > size:
            return start
        start = after
    return start


def _lyrics_start(stream: Readable, end: int) -> int:
    """Before a Lyrics3 tag (version 2) that ends at ``end``, else ``end``."""

    if end < 26:
        return end
    stream.seek(end - 15)
    tail = stream.read(15) or b""
    if len(tail) != 15 or tail[6:] != b"LYRICS200" or not tail[:6].isdigit():
        return end
    start = end - 15 - int(tail[:6])
    if start < 0:
        return end
    stream.seek(start)
    return start if stream.read(11) == b"LYRICSBEGIN" else end


def _headers_in(data: bytes, start: int, stop: int) -> int:
    """The positions from ``start`` to ``stop`` where a Layer III frame header stands (one that
    begins before ``stop`` can go on after it)."""

    count = 0
    position = data.find(b"\xff", start, stop)
    while 0 <= position < len(data) - 2:
        if _header(data[position + 1], data[position + 2]) is not None:
            count += 1
        position = data.find(b"\xff", position + 1, stop)
    return count


def _confirmed(data: bytes, offset: int, ended: bool) -> FrameHeader | None:
    """The header at ``offset`` when a run of frames starts there: three in a row (or all there are
    to the end of the stream, at least two) of one kind whose side information fits."""

    first: FrameHeader | None = None
    position = offset
    for count in range(_CONFIRM_FRAMES):
        if position + 4 > len(data):
            return first if ended and count >= 2 and position == len(data) else None
        if data[position] != 0xFF:
            return None
        header = _header(data[position + 1], data[position + 2])
        if header is None or (first is not None and header.signature != first.signature):
            return None
        if position + header.length > len(data):
            # The last frame, cut short, after two whole ones.
            return first if ended and count >= 2 else None
        if not _facts(data, position, header)[4]:
            return None
        first = first or header
        position += header.length
    return first


class _Tally:
    """The counts of one walk; the positions are kept for the first breaks only."""

    def __init__(self) -> None:
        self.frames = 0
        self.frame_bytes = 0  # the frames walked, metadata frames and a last frame cut short
        self.seconds = 0.0
        self.segments = 0
        self.invalid = 0
        # The bytes of the span being looked through for a run: how many, how many of them are not
        # zero, and the frame headers among them; and those of the spans before it.
        self.span = 0
        self.span_nonzero = 0
        self.span_headers = 0
        self.gap_bytes = 0
        self.edge_bytes = 0
        self.unwalked_headers = 0
        self.protected = 0
        self.placeholders = 0
        self.wrong = 0
        # The breaks by what their checksums say: 0 nothing against it, 1 next to an empty
        # checksum, 2 next to a wrong one. Which of them count is known at the end.
        self.breaks = [0, 0, 0]
        self.positions: tuple[list[float], list[float], list[float]] = ([], [], [])

    def left_out(self, data: bytes, start: int, stop: int) -> None:
        """The bytes from ``start`` to ``stop`` belong to no frame walked."""

        self.span += stop - start
        self.span_nonzero += stop - start - data.count(0, start, stop)
        self.span_headers += _headers_in(data, start, stop)

    def span_over(self, *, at_end: bool) -> None:
        """A run begins after the span (or the stream ends): between two runs it is a gap, at an
        end of the stream only what is not zero padding counts."""

        if self.span and not at_end and self.frames + self.invalid:
            self.gap_bytes += self.span
        else:
            self.edge_bytes += self.span_nonzero
        self.unwalked_headers += self.span_headers
        self.span = self.span_nonzero = self.span_headers = 0

    def found_break(self, kind: int) -> None:
        self.breaks[kind] += 1
        if len(self.positions[kind]) < MAX_BREAK_POSITIONS:
            self.positions[kind].append(round(self.seconds, 3))

    def result(self, stream_bytes: int) -> StreamContinuity:
        if not self.frames:
            return StreamContinuity(state="unwalkable", skipped_bytes=stream_bytes)
        right = self.protected - self.placeholders - self.wrong
        if self.protected and right >= TRUSTED_CHECKSUM_SHARE * self.protected:
            counted: tuple[int, ...] = (0,)
        elif self.protected and right + self.placeholders >= (
            TRUSTED_CHECKSUM_SHARE * self.protected
        ):
            counted = (0, 1)
        else:
            counted = (0, 1, 2)
        positions = sorted(value for kind in counted for value in self.positions[kind])
        whole = not (self.invalid or self.gap_bytes) and self.edge_bytes <= EDGE_TOLERANCE_BYTES
        return StreamContinuity(
            frames=self.frames,
            breaks=sum(self.breaks[kind] for kind in counted),
            break_seconds=tuple(positions[:MAX_BREAK_POSITIONS]),
            crc_frames=self.protected,
            crc_placeholders=self.placeholders,
            crc_wrong=self.wrong,
            state="checked" if whole else "partial",
            segments=self.segments,
            invalid_frames=self.invalid,
            skipped_bytes=max(0, stream_bytes - self.frame_bytes),
            unwalked_headers=self.unwalked_headers + self.invalid,
        )


def _metadata(data: bytes, offset: int) -> bool:
    """The frame at ``offset`` is a Xing, Info or VBRI header: metadata, which decoders skip."""

    header = parse_frame_header(data, offset)  # its fourth byte says where the marker would be
    return (
        header is not None
        and read_vbr_header(data[offset : offset + header.length], header) is not None
    )


def _walk(window: _Window, tally: _Tally) -> None:
    from beatneat.audio.mpeg_header_repair import _mpeg_checksum

    data = window.data
    offset = 0
    signature: tuple[int, int, int] | None = None  # the run's kind of stream; None: no run
    last_signature: tuple[int, int, int] | None = None
    available = 0  # main-data bytes of the run's frames before this one
    previous_end: int | None = None  # the bit where the previous frame's main data ended
    doubt_before = 0  # what the previous frame's checksum said (0 nothing, 1 empty, 2 wrong)
    while True:
        if len(data) - offset < _LOOKAHEAD and not window.ended:
            window.advance(offset)
            data = window.data
            offset = 0
        if signature is None:
            # Candidates with enough after them to confirm a run.
            stop = len(data) if window.ended else len(data) - _LOOKAHEAD + 1
            found: FrameHeader | None = None
            candidate = data.find(b"\xff", offset, stop)
            while candidate >= 0:
                found = _confirmed(data, candidate, window.ended)
                if found is not None:
                    break
                candidate = data.find(b"\xff", candidate + 1, stop)
            if found is None:
                tally.left_out(data, offset, stop)
                offset = stop
                if window.ended:
                    tally.span_over(at_end=True)
                    return
                continue
            tally.left_out(data, offset, candidate)
            tally.span_over(at_end=False)
            offset = candidate
            signature = found.signature
            if signature != last_signature:
                tally.segments += 1
            last_signature = signature
            available, previous_end, doubt_before = 0, None, 0
            continue
        remaining = len(data) - offset
        if remaining < 4:
            tally.left_out(data, offset, len(data))
            tally.span_over(at_end=True)
            return
        header = _header(data[offset + 1], data[offset + 2]) if data[offset] == 0xFF else None
        if header is None or header.signature != signature:
            signature = None
            continue
        length = header.length
        if remaining < length:  # the last frame, cut short
            tally.frame_bytes += remaining
            return
        if tally.frames >= MAX_STREAM_FRAMES:
            raise _TooLarge
        side_start, side_bytes, begin, used, fits = _facts(data, offset, header)
        if fits and not begin and not used and _metadata(data, offset):
            # A VBR header frame: no audio (the run's reservoir keeps its empty slot).
            tally.frame_bytes += length
            available += length - (side_start - offset) - side_bytes
            doubt_before = 0
            offset += length
            continue
        doubt = 0
        if side_start != offset + 4:
            tally.protected += 1
            right = _mpeg_checksum(
                data[offset + 2 : offset + 4] + data[side_start : side_start + side_bytes]
            )
            stored = data[offset + 4 : offset + 6]
            if stored != right:
                if stored == b"\x00\x00":
                    tally.placeholders += 1
                    doubt = 1
                else:
                    tally.wrong += 1
                    doubt = 2
        if not fits:
            # Not a frame that was walked; its checksum is, and so is what it says of the next.
            tally.invalid += 1
            previous_end = None
            doubt_before = doubt
            available += length - (side_start - offset) - side_bytes
            offset += length
            continue
        if begin > available:
            # It needs data from before this run: where that ended is not known, so neither this
            # frame nor the next one is compared.
            previous_end = None
        else:
            data_start = 8 * (available - begin)
            if previous_end is not None and previous_end - data_start >= 8 * MIN_OVERLAP_BYTES:
                tally.found_break(max(doubt, doubt_before))
            previous_end = data_start + used
        doubt_before = doubt
        available += length - (side_start - offset) - side_bytes
        tally.frames += 1
        tally.frame_bytes += length
        tally.seconds += header.samples / header.sample_rate
        offset += length


def walk_stream(
    stream: Readable,
    size: int,
    *,
    is_cancelled: Callable[[], bool] | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> StreamContinuity:
    """Walk the Layer III stream of an opened file of ``size`` bytes (see the module). Raises
    :class:`WalkCancelled` when the caller cancels, and what reading raises."""

    if size > MAX_STREAM_BYTES:
        return StreamContinuity(state="too_large")
    deadline = clock() + MAX_WALK_SECONDS
    end = _lyrics_start(stream, _audio_end(cast(BinaryIO, stream), size))
    start = min(_audio_start(stream, size), end)
    stream.seek(start)
    window = _Window(stream, end - start, deadline=deadline, clock=clock, is_cancelled=is_cancelled)
    tally = _Tally()
    try:
        _walk(window, tally)
        window.go_on()
    except _TooSlow:
        return StreamContinuity(state="too_slow")
    except _TooLarge:
        return StreamContinuity(state="too_large")
    except _EndedEarly:
        return StreamContinuity(state="unread")
    return tally.result(end - start)


def stream_continuity(data: bytes | bytearray | memoryview) -> StreamContinuity | None:
    """:func:`walk_stream` of a whole file in memory; None when it holds no Layer III stream."""

    found = walk_stream(BytesIO(data), len(data))
    return None if found.state == "unwalkable" else found


__all__ = [
    "CHUNK_BYTES",
    "EDGE_TOLERANCE_BYTES",
    "MAX_BREAK_POSITIONS",
    "MAX_STREAM_BYTES",
    "MAX_STREAM_FRAMES",
    "MAX_WALK_SECONDS",
    "MIN_OVERLAP_BYTES",
    "StreamContinuity",
    "StreamState",
    "WalkCancelled",
    "stream_continuity",
    "walk_stream",
]
