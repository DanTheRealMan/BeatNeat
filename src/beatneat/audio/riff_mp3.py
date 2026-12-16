"""MPEG audio wrapped in a RIFF/WAVE container under an .mp3 name: detection and a lossless remux
to a plain MP3 (0.8.1).

Example: ``Scorpians - Rock You Like A Hurricane.mp3`` (in an iPod backup folder) is an MPEG
Layer III stream inside a RIFF/WAVE container (``fmt `` format tag 0x0055) with an ID3v2 tag
inserted before the RIFF header. ffmpeg refuses it ("invalid start code ID3 in RIFF header"),
Mutagen reads a 253 s MP3 stream, Full Auto holds it ``source_recovery_required``, and every
backup copy holds the same bytes, so no clean source exists. 0.7.98 part B reports such a
file in ``review.damaged_sources.list`` (``container`` ``wav`` under ``.mp3``).

* :func:`inspect_riff_mp3` reads the layout: an ID3v2 tag before the RIFF header (zero padding
  after it skipped), the RIFF chunks (``fmt `` format tag 0x0055 MPEG Layer III or 0x0050 MPEG,
  ``data``, an ``id3 ``/``ID3 `` chunk holding an ID3v2 tag, ``LIST``/``INFO``), a trailing ID3v1
  tag, and the MPEG frames: the ``data`` chunk's frames, or a frame-sync scan when the chunk sizes
  are wrong (a chunk that runs past the file, frames that run on past the chunk, a chunk walk that
  breaks). A frame run starts only where two consecutive valid headers of one stream agree, as in
  ``mp2_conversion.mpeg_stream_facts``; the walk counts every frame of that stream (version, layer
  and sample rate), resynchronising only on three consecutive headers (a gap is damage, not a
  wrapper, and refuses the remux). A RIFF size larger than the file, odd chunks with or without
  their pad byte and bytes before the first frame sync inside the ``data`` chunk are tolerated.
  A real PCM WAV (any other format tag) or a plain MP3 is not a layout (None).
* :func:`remux_to_mp3` writes the staged plain MP3 (which must not exist): the ID3v2 tag, wherever
  it sat (the tag before the RIFF header first, else the one in the ``id3 `` chunk), copied byte
  for byte (every frame, the cover's APIC frame included, and its padding), then the MPEG frames
  byte for byte (no re-encode), then the ID3v1 tag when the file ended with one. The RIFF header,
  its chunks, bytes before the first frame and a partial frame after the last one are left out
  (the original keeps them; the orchestration moves it to managed recovery).
* :func:`verify_remux` checks the staged file: plain MPEG (an ID3 tag or a frame sync first, the
  first frame right after the tag, no RIFF), the same frame count and duration (frames x samples
  per frame / sample rate) as the source stream, the frames byte-identical, a clean ffmpeg decode,
  the decoded length within :data:`DECODED_TOLERANCE_FRAMES` frames of what the frames imply
  (an Info/Xing frame decodes to nothing and a LAME tag's encoder delay and padding are trimmed,
  as ffmpeg does), and the same tags (the ID3v2 bytes and Mutagen frames, the ID3v1 bytes). Without
  ffmpeg it says so and ``decodes_cleanly`` does not pass.

Nothing here touches the source; the orchestration (journal, managed recovery, Undo) is
``automation/riff_wrapped_mp3_operations.py``.
"""

from __future__ import annotations

import hashlib
import io
import os
import struct
from collections.abc import Mapping
from dataclasses import dataclass, field
from os import PathLike
from pathlib import Path
from typing import Any, BinaryIO, Final, Literal

from beatneat.audio.mp2_conversion import MpegStreamFacts, decoded_samples, frame_header

# The WAVE format tags of MPEG audio (MPEGLAYER3WAVEFORMAT and MPEG1WAVEFORMAT).
MPEG_FORMAT_TAGS: Final[dict[int, str]] = {0x0055: "MPEG Layer III", 0x0050: "MPEG"}
# How far into the frame region the first frame run is looked for.
SCAN_BYTES: Final = 256 * 1024
# The decoded length may differ from the frames' by this many frames (the decoder's handling of
# the stream's ends); a decode that stops early differs by far more.
DECODED_TOLERANCE_FRAMES: Final = 2
_PADDING_WINDOW: Final = 64 * 1024
_MAX_CHUNKS: Final = 1024
_MAX_INFO_BYTES: Final = 64 * 1024
_MAX_INFO_ENTRIES: Final = 64
_BLOCK: Final = 1024 * 1024
_RESYNC_FRAMES: Final = 3
_MAX_FRAME_BYTES: Final = 2_881  # MPEG-1 Layer II/III at 384/320 kbps, 32 kHz, padded
_ID3V1_BYTES: Final = 128
_LAME_ENCODERS: Final = (b"LAME", b"Lavf", b"Lavc")
_ID3_CHUNKS: Final = frozenset({"id3 ", "ID3 ", "ID32"})
_KNOWN_CHUNKS: Final = frozenset(
    {
        b"fmt ",
        b"fact",
        b"data",
        b"LIST",
        b"id3 ",
        b"ID3 ",
        b"ID32",
        b"JUNK",
        b"PAD ",
        b"bext",
        b"cue ",
        b"smpl",
        b"inst",
        b"PEAK",
        b"DISP",
        b"iXML",
        b"acid",
        b"plst",
    }
)

FrameMethod = Literal["data_chunk", "frame_scan"]


@dataclass(frozen=True, slots=True)
class ByteSpan:
    """A byte range of a file."""

    offset: int
    size: int

    @property
    def end(self) -> int:
        return self.offset + self.size

    def document(self) -> dict[str, int]:
        return {"offset": self.offset, "size": self.size}


@dataclass(frozen=True, slots=True)
class GaplessInfo:
    """What the first frame says about the stream's ends: an Info/Xing/VBRI header frame (no
    audio) and a LAME tag's encoder delay and padding."""

    info_frame: bool = False
    tag: str | None = None
    encoder: str | None = None
    delay: int | None = None
    padding: int | None = None
    header_frames: int | None = None

    def document(self) -> dict[str, Any]:
        return {
            "info_frame": self.info_frame,
            "tag": self.tag,
            "encoder": self.encoder,
            "encoder_delay": self.delay,
            "encoder_padding": self.padding,
            "header_frames": self.header_frames,
        }


@dataclass(frozen=True, slots=True)
class RiffMpegLayout:
    """Where the parts of a RIFF-wrapped MPEG file sit (see the module)."""

    size_bytes: int
    leading_id3v2: ByteSpan | None
    riff_offset: int
    riff_declared_size: int
    riff_end: int  # the declared end, at most the file's size
    format_tag: int | None
    wave_format: Mapping[str, int]
    data_chunk: ByteSpan | None  # the payload as declared
    data_chunk_clamped: bool
    riff_id3_chunk: ByteSpan | None  # the ID3v2 tag inside an ``id3 `` chunk
    riff_chunks: tuple[str, ...]
    riff_info: Mapping[str, str]
    chunk_walk_complete: bool
    trailing_id3v1: bool
    first_frame: MpegStreamFacts
    frames: ByteSpan  # the first frame to the end of the last complete frame
    frame_count: int
    method: FrameMethod
    leading_junk_bytes: int
    trailing_bytes: int
    gap_bytes: int
    gaps: int
    min_kbps: int
    max_kbps: int
    average_kbps: float
    gapless: GaplessInfo = field(default_factory=GaplessInfo)

    @property
    def samples_per_frame(self) -> int:
        return samples_per_frame(self.first_frame)

    @property
    def duration_seconds(self) -> float:
        return self.frame_count * self.samples_per_frame / self.first_frame.sample_rate

    @property
    def carried_id3v2(self) -> ByteSpan | None:
        """The ID3v2 tag the remux carries: the one before the RIFF header (what Mutagen and the
        Library read), else the one in the ``id3 `` chunk."""

        return self.leading_id3v2 or self.riff_id3_chunk

    @property
    def carried_id3v2_source(self) -> str | None:
        if self.leading_id3v2 is not None:
            return "before_riff"
        return "riff_id3_chunk" if self.riff_id3_chunk is not None else None

    @property
    def id3v1(self) -> ByteSpan | None:
        if not self.trailing_id3v1:
            return None
        return ByteSpan(self.size_bytes - _ID3V1_BYTES, _ID3V1_BYTES)

    def expected_decoded_samples(self) -> int:
        """The samples a decoder that honours the Info frame and a LAME tag (ffmpeg) yields."""

        audio_frames = self.frame_count - (1 if self.gapless.info_frame else 0)
        samples = max(0, audio_frames) * self.samples_per_frame
        if self.gapless.delay is not None:
            samples -= self.gapless.delay
            if self.gapless.padding is not None and self.gapless.header_frames == audio_frames:
                samples -= self.gapless.padding
        return max(0, samples)

    def document(self) -> dict[str, Any]:
        declared_end = self.riff_offset + 8 + self.riff_declared_size
        return {
            "container": "riff_wave",
            "size_bytes": self.size_bytes,
            "leading_id3v2": None if self.leading_id3v2 is None else self.leading_id3v2.document(),
            "carried_id3v2": self.carried_id3v2_source,
            "trailing_id3v1": self.trailing_id3v1,
            "riff": {
                "offset": self.riff_offset,
                "declared_size": self.riff_declared_size,
                "declared_end": declared_end,
                "end": self.riff_end,
                "declared_end_past_file": declared_end > self.size_bytes,
                "chunks": list(self.riff_chunks),
                "chunk_walk_complete": self.chunk_walk_complete,
                "format_tag": None if self.format_tag is None else f"0x{self.format_tag:04x}",
                "format": MPEG_FORMAT_TAGS.get(self.format_tag or -1),
                "wave_format": dict(self.wave_format),
                "data_chunk": None if self.data_chunk is None else self.data_chunk.document(),
                "data_chunk_clamped": self.data_chunk_clamped,
                "id3_chunk": None
                if self.riff_id3_chunk is None
                else self.riff_id3_chunk.document(),
                "info": dict(self.riff_info),
            },
            "frames": {
                "method": self.method,
                "offset": self.frames.offset,
                "size": self.frames.size,
                "count": self.frame_count,
                "samples_per_frame": self.samples_per_frame,
                "duration_seconds": round(self.duration_seconds, 4),
                "leading_junk_bytes": self.leading_junk_bytes,
                "trailing_bytes": self.trailing_bytes,
                "gap_bytes": self.gap_bytes,
                "gaps": self.gaps,
                "min_kbps": self.min_kbps,
                "max_kbps": self.max_kbps,
                "average_kbps": round(self.average_kbps, 1),
                "gapless": self.gapless.document(),
            },
            "stream": self.first_frame.document(),
        }


def samples_per_frame(facts: MpegStreamFacts) -> int:
    """The PCM samples one frame of this stream holds."""

    if facts.layer == 1:
        return 384
    if facts.layer == 3 and facts.version != "1":
        return 576
    return 1152


# -- reading -------------------------------------------------------------------------------------


def _read_at(stream: BinaryIO, offset: int, count: int) -> bytes:
    stream.seek(offset)
    return stream.read(max(0, count))


def _id3v2_length(head: bytes) -> int | None:
    """The full length of an ID3v2 tag (header, frames, padding, footer) starting ``head``."""

    if (
        len(head) < 10
        or not head.startswith(b"ID3")
        or head[3] == 0xFF
        or head[4] == 0xFF
        or any(value & 0x80 for value in head[6:10])
    ):
        return None
    size = (head[6] << 21) | (head[7] << 14) | (head[8] << 7) | head[9]
    return 10 + size + (10 if head[5] & 0x10 else 0)


def _chunk_id_ok(identifier: bytes) -> bool:
    return len(identifier) == 4 and all(0x20 <= value <= 0x7E for value in identifier)


class _Window:
    """Block reads of one file region, cached (a frame walk reads every header once)."""

    def __init__(self, stream: BinaryIO, end: int) -> None:
        self._stream = stream
        self._end = end
        self._start = 0
        self._data = b""

    def block(self, position: int, minimum: int = 4) -> tuple[int, bytes]:
        """The cached block holding ``position`` and at least ``minimum`` bytes after it (fewer
        at the region's end)."""

        cached_end = self._start + len(self._data)
        if not (
            self._start <= position <= cached_end
            and (position + minimum <= cached_end or cached_end >= self._end)
        ):
            self._start = position
            self._data = _read_at(self._stream, position, min(_BLOCK, self._end - position))
        return self._start, self._data

    def header(self, position: int) -> tuple[MpegStreamFacts, int] | None:
        if position + 4 > self._end:
            return None
        start, data = self.block(position)
        parsed = frame_header(data, position - start)
        if parsed is None:
            return None
        facts, length = parsed
        return (
            MpegStreamFacts(
                facts.version,
                facts.layer,
                facts.sample_rate,
                facts.channel_mode,
                facts.bitrate_kbps,
                position,
            ),
            length,
        )


def _same_stream(facts: MpegStreamFacts, first: MpegStreamFacts) -> bool:
    return (facts.version, facts.layer, facts.sample_rate) == (
        first.version,
        first.layer,
        first.sample_rate,
    )


def _run_at(
    window: _Window, position: int, end: int, count: int, first: MpegStreamFacts | None
) -> MpegStreamFacts | None:
    """The first frame's facts when ``count`` consecutive headers of one stream start at
    ``position`` (each frame but the last within ``end``)."""

    head: MpegStreamFacts | None = None
    cursor = position
    for number in range(count):
        parsed = window.header(cursor)
        if parsed is None:
            return None
        facts, length = parsed
        reference = first or head
        if reference is not None and not _same_stream(facts, reference):
            return None
        if head is None:
            head = facts
        if number < count - 1 and cursor + length > end:
            return None
        cursor += length
    return head


def _find_run(
    window: _Window,
    start: int,
    stop: int,
    end: int,
    *,
    count: int,
    first: MpegStreamFacts | None = None,
) -> MpegStreamFacts | None:
    """The first run of ``count`` consecutive frame headers starting in ``[start, stop)``."""

    position = start
    while position < stop and position + 4 <= end:
        block_start, data = window.block(position)
        if not data:
            return None
        index = data.find(b"\xff", position - block_start)
        if index < 0:
            position = max(position + 1, block_start + len(data))
            continue
        candidate = block_start + index
        if candidate >= stop:
            return None
        found = _run_at(window, candidate, end, count, first)
        if found is not None:
            return found
        position = candidate + 1
    return None


@dataclass(frozen=True, slots=True)
class _Walk:
    frames: int
    end: int
    gaps: int
    gap_bytes: int
    min_kbps: int
    max_kbps: int
    kbps_total: int


def _walk_frames(window: _Window, first: MpegStreamFacts, end: int) -> _Walk:
    """Every frame of ``first``'s stream from ``first.offset`` to ``end`` (a frame that would
    cross ``end`` is not counted); a broken header resynchronises on the next run of
    :data:`_RESYNC_FRAMES` headers (a gap), else the walk ends there."""

    position = first.offset
    frames = gaps = gap_bytes = kbps_total = 0
    low = high = first.bitrate_kbps
    last_end = position
    while position + 4 <= end:
        parsed = window.header(position)
        if parsed is not None and _same_stream(parsed[0], first) and position + parsed[1] <= end:
            facts, length = parsed
            frames += 1
            kbps_total += facts.bitrate_kbps
            low = min(low, facts.bitrate_kbps)
            high = max(high, facts.bitrate_kbps)
            position += length
            last_end = position
            continue
        resumed = _find_run(window, position + 1, end, end, count=_RESYNC_FRAMES, first=first)
        if resumed is None:
            break
        gaps += 1
        gap_bytes += resumed.offset - position
        position = resumed.offset
    return _Walk(frames, last_end, gaps, gap_bytes, low, high, kbps_total)


def _gapless(stream: BinaryIO, first: MpegStreamFacts, length: int) -> GaplessInfo:
    """The Info/Xing/VBRI header frame and the LAME tag of the first frame, if any."""

    frame = _read_at(stream, first.offset, length)
    if len(frame) < 4:
        return GaplessInfo()
    crc = 0 if frame[1] & 0x01 else 2
    if first.version == "1":
        side = 17 if first.channel_mode == "mono" else 32
    else:
        side = 9 if first.channel_mode == "mono" else 17
    offset = 4 + crc + side
    tag = frame[offset : offset + 4]
    if tag in (b"Xing", b"Info") and len(frame) >= offset + 8:
        flags = struct.unpack(">I", frame[offset + 4 : offset + 8])[0]
        cursor = offset + 8
        header_frames: int | None = None
        if flags & 0x1 and len(frame) >= cursor + 4:
            header_frames = struct.unpack(">I", frame[cursor : cursor + 4])[0]
        cursor += (4 if flags & 0x1 else 0) + (4 if flags & 0x2 else 0)
        cursor += (100 if flags & 0x4 else 0) + (4 if flags & 0x8 else 0)
        encoder = frame[cursor : cursor + 9]
        if encoder[:4] in _LAME_ENCODERS and len(frame) >= cursor + 24:
            packed = frame[cursor + 21 : cursor + 24]
            return GaplessInfo(
                info_frame=True,
                tag=tag.decode("ascii"),
                encoder=encoder.decode("latin-1").rstrip("\x00 "),
                delay=(packed[0] << 4) | (packed[1] >> 4),
                padding=((packed[1] & 0x0F) << 8) | packed[2],
                header_frames=header_frames,
            )
        return GaplessInfo(True, tag.decode("ascii"), None, None, None, header_frames)
    if frame[36:40] == b"VBRI" and len(frame) >= 54:
        return GaplessInfo(True, "VBRI", None, None, None, struct.unpack(">I", frame[50:54])[0])
    return GaplessInfo()


# -- the RIFF chunks -----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Chunk:
    identifier: str
    offset: int  # of the payload
    size: int  # as declared


def _walk_chunks(
    stream: BinaryIO, start: int, riff_end: int, limit: int
) -> tuple[list[_Chunk], bool]:
    """The chunks from ``start``, and whether the walk ended cleanly (at the RIFF's or the
    file's end, or at the first non-chunk bytes after the RIFF's declared end). An odd chunk's
    pad byte is skipped, or not when the writer left it out; a chunk running past ``limit``
    (the file before an ID3v1 tag) ends the walk."""

    chunks: list[_Chunk] = []
    position = start
    while len(chunks) < _MAX_CHUNKS:
        if position + 8 > limit:
            return chunks, True
        header = _read_at(stream, position, 8)
        if len(header) < 8 or not _chunk_id_ok(header[:4]):
            return chunks, position >= riff_end
        declared = struct.unpack("<I", header[4:8])[0]
        chunk = _Chunk(header[:4].decode("ascii"), position + 8, declared)
        chunks.append(chunk)
        following = chunk.offset + declared
        if following > limit:
            return chunks, True
        position = following
        if declared % 2:
            # The pad byte is 0; a known chunk right at the odd end means the writer left it out.
            unpadded = _read_at(stream, following, 4)
            if unpadded[:1] == b"\x00" or unpadded not in _KNOWN_CHUNKS:
                position = following + 1
    return chunks, False


def _wave_format(stream: BinaryIO, chunk: _Chunk) -> tuple[int | None, dict[str, int]]:
    payload = _read_at(stream, chunk.offset, min(chunk.size, 64))
    if len(payload) < 16:
        return None, {}
    tag, channels, rate, average, align, bits = struct.unpack("<HHIIHH", payload[:16])
    document = {
        "channels": channels,
        "sample_rate": rate,
        "average_bytes_per_second": average,
        "block_align": align,
        "bits_per_sample": bits,
    }
    if tag == 0x0055 and len(payload) >= 30:
        _extra, _id, flags, block, per_block, delay = struct.unpack("<HHIHHH", payload[16:30])
        document.update(
            mp3_flags=flags, mp3_block_size=block, mp3_frames_per_block=per_block, codec_delay=delay
        )
    return tag, document


def _riff_info(stream: BinaryIO, chunk: _Chunk) -> dict[str, str]:
    payload = _read_at(stream, chunk.offset, min(chunk.size, _MAX_INFO_BYTES))
    if not payload.startswith(b"INFO"):
        return {}
    found: dict[str, str] = {}
    position = 4
    while position + 8 <= len(payload) and len(found) < _MAX_INFO_ENTRIES:
        identifier = payload[position : position + 4]
        if not _chunk_id_ok(identifier):
            break
        size = struct.unpack("<I", payload[position + 4 : position + 8])[0]
        value = payload[position + 8 : position + 8 + size]
        found[identifier.decode("ascii")] = value.split(b"\x00", 1)[0].decode("latin-1")[:300]
        position += 8 + size + (size % 2)
    return found


def _riff_id3(stream: BinaryIO, chunk: _Chunk, limit: int) -> ByteSpan | None:
    length = _id3v2_length(_read_at(stream, chunk.offset, 10))
    if length is None or length > chunk.size or chunk.offset + length > limit:
        return None
    return ByteSpan(chunk.offset, length)


# -- the layout ----------------------------------------------------------------------------------


def inspect_riff_mp3(path: str | PathLike[str]) -> RiffMpegLayout | None:
    """The layout of MPEG audio wrapped in RIFF/WAVE (see the module); None when the file is no
    such thing (a plain MP3, a PCM WAV, another container), has no confirmed frame run, or
    cannot be read. Reads the headers, the chunk headers and the frame headers (block reads)."""

    try:
        with Path(path).open("rb") as stream:
            size = os.fstat(stream.fileno()).st_size
            return _inspect(stream, size)
    except OSError:
        return None


def _inspect(stream: BinaryIO, size: int) -> RiffMpegLayout | None:
    leading: ByteSpan | None = None
    riff_offset = 0
    tag_length = _id3v2_length(_read_at(stream, 0, 10))
    if tag_length is not None:
        if tag_length + 12 > size:
            return None
        leading = ByteSpan(0, tag_length)
        padding = _read_at(stream, tag_length, _PADDING_WINDOW)
        riff_offset = tag_length + len(padding) - len(padding.lstrip(b"\x00"))
    header = _read_at(stream, riff_offset, 12)
    if len(header) < 12 or header[:4] != b"RIFF" or header[8:12] != b"WAVE":
        return None
    declared = struct.unpack("<I", header[4:8])[0]
    riff_end = min(riff_offset + 8 + declared, size)
    trailing_id3v1 = (
        size - _ID3V1_BYTES >= riff_offset + 12
        and _read_at(stream, size - _ID3V1_BYTES, 3) == b"TAG"
    )
    limit = size - _ID3V1_BYTES if trailing_id3v1 else size
    chunks, complete = _walk_chunks(stream, riff_offset + 12, riff_end, limit)

    format_tag: int | None = None
    wave_format: dict[str, int] = {}
    fmt = next((chunk for chunk in chunks if chunk.identifier == "fmt "), None)
    if fmt is not None:
        format_tag, wave_format = _wave_format(stream, fmt)
        if format_tag is not None and format_tag not in MPEG_FORMAT_TAGS:
            return None  # PCM, float, extensible ...: a real WAVE file
    data = next((chunk for chunk in chunks if chunk.identifier == "data"), None)

    window = _Window(stream, limit)
    method: FrameMethod = "data_chunk"
    first: MpegStreamFacts | None = None
    region_start = region_end = 0
    if data is not None:
        region_start, region_end = data.offset, min(data.offset + data.size, limit)
        first = _find_run(
            window, region_start, min(region_end, region_start + SCAN_BYTES), region_end, count=2
        )
    if first is None:
        # No data chunk, or no frames where it says: scan from the WAVE id on.
        method = "frame_scan"
        region_start, region_end = riff_offset + 12, limit
        first = _find_run(window, region_start, region_start + SCAN_BYTES, region_end, count=2)
        if first is None:
            return None
    walk = _walk_frames(window, first, region_end)
    if method == "data_chunk" and walk.end < limit and walk.end + _MAX_FRAME_BYTES > region_end:
        # The frames run on past the data chunk's declared end: its size is wrong.
        onward = _run_at(window, walk.end, limit, 2, first)
        if onward is not None and walk.end + _length_at(window, walk.end) > region_end:
            method = "frame_scan"
            region_end = limit
            walk = _walk_frames(window, first, region_end)
    if walk.frames == 0:
        return None

    if walk.end < region_end and walk.end + 8 <= limit:
        # Chunks after the frames that a wrong data chunk size hid (an id3 chunk at the end),
        # with or without the data chunk's pad byte.
        more, _clean = _walk_chunks(stream, walk.end, riff_end, limit)
        if not more:
            more, _clean = _walk_chunks(stream, walk.end + 1, riff_end, limit)
        known = {chunk.offset for chunk in chunks}
        chunks.extend(chunk for chunk in more if chunk.offset not in known)

    info: dict[str, str] = {}
    riff_id3: ByteSpan | None = None
    for chunk in chunks:
        if chunk.identifier == "LIST" and not info:
            info = _riff_info(stream, chunk)
        elif chunk.identifier in _ID3_CHUNKS and riff_id3 is None:
            riff_id3 = _riff_id3(stream, chunk, limit)
    audio_start = data.offset if data is not None and data.offset <= first.offset else region_start
    first_length = _length_at(window, first.offset)
    return RiffMpegLayout(
        size_bytes=size,
        leading_id3v2=leading,
        riff_offset=riff_offset,
        riff_declared_size=declared,
        riff_end=riff_end,
        format_tag=format_tag,
        wave_format=wave_format,
        data_chunk=None if data is None else ByteSpan(data.offset, data.size),
        data_chunk_clamped=data is not None and data.offset + data.size > limit,
        riff_id3_chunk=riff_id3,
        riff_chunks=tuple(chunk.identifier for chunk in chunks),
        riff_info=info,
        chunk_walk_complete=complete,
        trailing_id3v1=trailing_id3v1,
        first_frame=first,
        frames=ByteSpan(first.offset, walk.end - first.offset),
        frame_count=walk.frames,
        method=method,
        leading_junk_bytes=max(0, first.offset - audio_start),
        trailing_bytes=max(0, region_end - walk.end),
        gap_bytes=walk.gap_bytes,
        gaps=walk.gaps,
        min_kbps=walk.min_kbps,
        max_kbps=walk.max_kbps,
        average_kbps=walk.kbps_total / walk.frames,
        gapless=_gapless(stream, first, first_length),
    )


def _length_at(window: _Window, position: int) -> int:
    parsed = window.header(position)
    return 0 if parsed is None else parsed[1]


def is_riff_wrapped_mp3(path: str | PathLike[str]) -> bool:
    """An ``.mp3`` name whose bytes are MPEG audio wrapped in RIFF/WAVE."""

    return Path(path).suffix.casefold() == ".mp3" and inspect_riff_mp3(path) is not None


# -- the remux -----------------------------------------------------------------------------------


class RemuxError(RuntimeError):
    """The staged MP3 could not be written (``staging_occupied``, ``source_changed``,
    ``frames_interrupted``, ``no_frames``, ``remux_failed``)."""

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class RemuxResult:
    """The staged plain MP3 and what went into it."""

    staged: Path
    frames_copied: int
    frame_bytes: int
    frames_sha256: str
    id3v2_source: str | None
    id3v2_bytes: int
    id3v2_sha256: str | None
    id3v2_frames: tuple[str, ...] | None  # Mutagen frame digests; None when unreadable
    id3v2_summary: Mapping[str, Any]
    id3v1_sha256: str | None
    size_bytes: int
    sha256: str
    left_out_bytes: int

    def document(self) -> dict[str, Any]:
        return {
            "staged_path": str(self.staged),
            "frames_copied": self.frames_copied,
            "frame_bytes": self.frame_bytes,
            "frames_sha256": self.frames_sha256,
            "id3v2": {
                "carried": self.id3v2_source is not None,
                "source": self.id3v2_source,
                "bytes": self.id3v2_bytes,
                **dict(self.id3v2_summary),
            },
            "id3v1": self.id3v1_sha256 is not None,
            "size_bytes": self.size_bytes,
            "sha256": self.sha256,
            "left_out_bytes": self.left_out_bytes,
        }


def remux_to_mp3(source: Path, staged: Path, layout: RiffMpegLayout) -> RemuxResult:
    """Write ``staged`` (which must not exist) as a plain MP3: the carried ID3v2 tag, the MPEG
    frames and the ID3v1 tag, each copied byte for byte from ``source`` (see the module);
    raises :class:`RemuxError`."""

    if staged.exists():
        raise RemuxError("The staging path is occupied.", code="staging_occupied")
    if layout.gap_bytes:
        raise RemuxError(
            "The MPEG stream inside the RIFF is interrupted (damaged audio, not only a wrapper).",
            code="frames_interrupted",
        )
    if layout.frame_count <= 0 or layout.frames.size <= 0:
        raise RemuxError("No MPEG frames to copy.", code="no_frames")
    created = False
    try:
        with source.open("rb") as stream:
            if os.fstat(stream.fileno()).st_size != layout.size_bytes:
                raise RemuxError("The file changed after it was inspected.", code="source_changed")
            tag = b""
            span = layout.carried_id3v2
            if span is not None:
                tag = _read_at(stream, span.offset, span.size)
                if len(tag) != span.size or not tag.startswith(b"ID3"):
                    raise RemuxError("The ID3v2 tag moved.", code="source_changed")
            tail = b""
            if layout.id3v1 is not None:
                tail = _read_at(stream, layout.id3v1.offset, _ID3V1_BYTES)
                if not tail.startswith(b"TAG"):
                    raise RemuxError("The ID3v1 tag moved.", code="source_changed")
            whole = hashlib.sha256()
            frames = hashlib.sha256()
            with staged.open("xb") as output:
                created = True
                output.write(tag)
                whole.update(tag)
                stream.seek(layout.frames.offset)
                remaining = layout.frames.size
                while remaining:
                    chunk = stream.read(min(_BLOCK, remaining))
                    if not chunk:
                        raise RemuxError("The frames ended early.", code="source_changed")
                    output.write(chunk)
                    whole.update(chunk)
                    frames.update(chunk)
                    remaining -= len(chunk)
                output.write(tail)
                whole.update(tail)
                output.flush()
                os.fsync(output.fileno())
    except RemuxError:
        if created:
            staged.unlink(missing_ok=True)
        raise
    except OSError as error:
        if created:
            staged.unlink(missing_ok=True)
        raise RemuxError(
            f"The staged MP3 could not be written: {error}"[:500], code="remux_failed"
        ) from error
    written = len(tag) + layout.frames.size + len(tail)
    return RemuxResult(
        staged=staged,
        frames_copied=layout.frame_count,
        frame_bytes=layout.frames.size,
        frames_sha256=frames.hexdigest(),
        id3v2_source=layout.carried_id3v2_source,
        id3v2_bytes=len(tag),
        id3v2_sha256=hashlib.sha256(tag).hexdigest() if tag else None,
        id3v2_frames=tag_frames(tag) if tag else (),
        id3v2_summary=tag_summary(tag),
        id3v1_sha256=hashlib.sha256(tail).hexdigest() if tail else None,
        size_bytes=written,
        sha256=whole.hexdigest(),
        left_out_bytes=layout.size_bytes - written,
    )


# -- tags ----------------------------------------------------------------------------------------


def _load_tag(data: bytes) -> Any:
    from mutagen.id3 import ID3

    return ID3(io.BytesIO(data), load_v1=False)  # type: ignore[no-untyped-call]


def tag_frames(data: bytes) -> tuple[str, ...] | None:
    """Each frame of an ID3v2 tag's bytes as a stable digest of its key and contents (sorted);
    None when Mutagen cannot read the tag."""

    try:
        tags = _load_tag(data)
    except Exception:  # a damaged tag is carried byte for byte, unread
        return None
    return tuple(
        sorted(
            f"{key}:{hashlib.sha256(repr(frame).encode('utf-8', 'replace')).hexdigest()}"
            for key, frame in tags.items()
        )
    )


def tag_summary(data: bytes) -> dict[str, Any]:
    """The version, frame count, covers and title of an ID3v2 tag's bytes."""

    if not data:
        return {"version": None, "frames": 0, "covers": 0, "title": None, "readable": True}
    try:
        tags = _load_tag(data)
    except Exception:
        return {"version": f"2.{data[3]}", "frames": None, "covers": None, "readable": False}
    return {
        "version": f"2.{data[3]}",
        "frames": len(tags),
        "covers": len(tags.getall("APIC")),
        "title": str(tags["TIT2"].text[0]) if "TIT2" in tags and tags["TIT2"].text else None,
        "readable": True,
    }


def read_carried_tag(path: Path, layout: RiffMpegLayout) -> bytes:
    """The bytes of the ID3v2 tag the remux would carry (empty when there is none)."""

    span = layout.carried_id3v2
    if span is None:
        return b""
    with path.open("rb") as stream:
        return _read_at(stream, span.offset, span.size)


# -- verification --------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _PlainFacts:
    tag: bytes
    first_frame_at_audio_start: bool
    riff: bool
    frames: int
    frames_sha256: str | None
    trailing_bytes: int
    gaps: int
    id3v1_sha256: str | None
    stream: MpegStreamFacts | None


def _plain_facts(path: Path) -> _PlainFacts:
    """The staged file read as a plain MP3: its tag, its frames from right after the tag to the
    ID3v1 tag (or the end), and the digest of those frame bytes."""

    with path.open("rb") as stream:
        size = os.fstat(stream.fileno()).st_size
        head = _read_at(stream, 0, 10)
        length = _id3v2_length(head) or 0
        tag = _read_at(stream, 0, length) if length else b""
        tail = _read_at(stream, size - _ID3V1_BYTES, _ID3V1_BYTES) if size >= 128 else b""
        has_v1 = tail.startswith(b"TAG") and size - _ID3V1_BYTES >= length
        end = size - _ID3V1_BYTES if has_v1 else size
        riff = _read_at(stream, length, 4) == b"RIFF"
        window = _Window(stream, end)
        first = _run_at(window, length, end, 2, None)
        if first is None:
            # A single-frame stream has no second header to agree with.
            parsed = window.header(length)
            first = parsed[0] if parsed is not None and length + parsed[1] == end else None
        if first is None:
            return _PlainFacts(tag, False, riff, 0, None, end - length, 0, None, None)
        walk = _walk_frames(window, first, end)
        digest = hashlib.sha256()
        stream.seek(length)
        remaining = walk.end - length
        while remaining:
            chunk = stream.read(min(_BLOCK, remaining))
            if not chunk:
                break
            digest.update(chunk)
            remaining -= len(chunk)
        return _PlainFacts(
            tag=tag,
            first_frame_at_audio_start=True,
            riff=riff,
            frames=walk.frames,
            frames_sha256=digest.hexdigest(),
            trailing_bytes=end - walk.end,
            gaps=walk.gaps,
            id3v1_sha256=hashlib.sha256(tail).hexdigest() if has_v1 else None,
            stream=first,
        )


def verify_remux(ffmpeg: str | None, layout: RiffMpegLayout, result: RemuxResult) -> dict[str, Any]:
    """The staged MP3's checks (see the module); ``verified`` is true only when every one
    passed."""

    from beatneat.audio.media import sniff_container

    staged = result.staged
    plain = _plain_facts(staged)
    container = sniff_container(staged)
    rate = layout.first_frame.sample_rate
    per_frame = layout.samples_per_frame
    staged_seconds = plain.frames * per_frame / rate
    samples: int | None = None
    errors = ""
    if ffmpeg:
        samples, errors = decoded_samples(ffmpeg, staged, sample_rate=rate)
    else:
        errors = "FFmpeg is unavailable. Check its location in Settings to verify the decode."
    expected = layout.expected_decoded_samples()
    difference = None if samples is None else abs(samples - expected)
    tolerance = DECODED_TOLERANCE_FRAMES * per_frame
    staged_tag_frames = tag_frames(plain.tag) if plain.tag else ()
    checks = {
        "plain_mpeg": (
            not plain.riff
            and plain.first_frame_at_audio_start
            and container in {"mpeg", "mpeg_layer_2"}
            and plain.stream is not None
            and _same_stream(plain.stream, layout.first_frame)
        ),
        "frame_count_equal": (
            plain.frames == result.frames_copied == layout.frame_count
            and plain.gaps == 0
            and plain.trailing_bytes == 0
        ),
        "frames_identical": plain.frames_sha256 == result.frames_sha256,
        "duration_equal": abs(staged_seconds - layout.duration_seconds) < 1e-9,
        "decodes_cleanly": bool(ffmpeg) and samples is not None and samples > 0 and not errors,
        "decoded_duration_within_tolerance": difference is not None and difference <= tolerance,
        "tags_equal": (
            (hashlib.sha256(plain.tag).hexdigest() if plain.tag else None) == result.id3v2_sha256
            and staged_tag_frames == result.id3v2_frames
            and plain.id3v1_sha256 == result.id3v1_sha256
        ),
    }
    return {
        "verified": all(checks.values()),
        "checks": checks,
        "ffmpeg": "available" if ffmpeg else "unavailable",
        "frames": {
            "source": layout.frame_count,
            "copied": result.frames_copied,
            "staged": plain.frames,
        },
        "source_seconds": round(layout.duration_seconds, 4),
        "staged_seconds": round(staged_seconds, 4),
        "decoded_seconds": None if samples is None else round(samples / rate, 4),
        "expected_decoded_seconds": round(expected / rate, 4),
        "difference_ms": None if difference is None else round(difference / rate * 1000, 1),
        "tolerance_ms": round(tolerance / rate * 1000, 1),
        "decode_errors": errors[:300],
        "staged_container": container,
        "tags": {
            "id3v2_bytes": len(plain.tag),
            "id3v2_frames": None if staged_tag_frames is None else len(staged_tag_frames),
            "id3v1": plain.id3v1_sha256 is not None,
        },
    }


__all__ = [
    "DECODED_TOLERANCE_FRAMES",
    "MPEG_FORMAT_TAGS",
    "SCAN_BYTES",
    "ByteSpan",
    "GaplessInfo",
    "RemuxError",
    "RemuxResult",
    "RiffMpegLayout",
    "inspect_riff_mp3",
    "is_riff_wrapped_mp3",
    "read_carried_tag",
    "remux_to_mp3",
    "samples_per_frame",
    "tag_frames",
    "tag_summary",
    "verify_remux",
]
