"""The audio track's sample sizes and durations of an MP4/M4A file, from its tables (0.7.58).

Mutagen reports an MP4's bit rate from one header field, the ``avgBitrate`` of the audio track's
``esds`` decoder configuration. Some writers leave that field 0. Example: M4A files without a bit
rate (some audited as damaged for ``bitrate_missing`` alone) were YouTube DASH audio ("ISO Media
file produced by Google Inc.") stored as a *fragmented* MP4, whose ``moov`` sample tables are empty
(the samples live in ``moof``/``traf``/``trun`` boxes, one per fragment) and whose ``esds`` declares
no average. ffmpeg decoded every one of them completely; the audio was intact. The rate is a
property of the audio itself: the bytes of its samples over its playing time. This module reads
exactly that, bounded, without reading any media data:

* the first ``soun`` track of ``moov`` (the track Mutagen reports): its ``tkhd`` track id, its
  ``mdhd`` time scale and duration, and its sample table: ``stsz`` (or ``stz2``) sizes and ``stts``
  durations;
* for a fragmented file, the ``mvex/trex`` defaults of that track and every top-level ``moof``:
  each ``traf`` of that track, its ``tfhd`` defaults and each ``trun``'s sample sizes and
  durations.

Nothing here writes, decodes or trusts anything outside the declared box bounds; a malformed or
oversized structure gives ``None`` (no rate), never an exception or a guess from the file size
(which counts embedded artwork: one "Blinding Lights" M4A is 345 kb/s by file size, 128 kb/s
by its samples).
"""

from __future__ import annotations

import io
import struct
from dataclasses import dataclass
from os import PathLike
from pathlib import Path
from typing import BinaryIO, Final

# Bounds of one walk: top-level boxes (a fragmented file has two per fragment), the payload of
# one sample table or fragment header box read into memory, and the samples counted.
_TOP_LEVEL_BOX_LIMIT: Final = 200_000
_CHILD_BOX_LIMIT: Final = 4_096
_TABLE_BYTES_LIMIT: Final = 64 * 1024 * 1024
_FRAGMENT_BYTES_LIMIT: Final = 16 * 1024 * 1024
_SAMPLE_LIMIT: Final = 50_000_000
_UNKNOWN_DURATION_32: Final = 0xFFFFFFFF
_UNKNOWN_DURATION_64: Final = 0xFFFFFFFFFFFFFFFF


class _Malformed(Exception):
    """The structure is not one this walk can account for exactly."""


@dataclass(frozen=True, slots=True)
class Mp4AudioSamples:
    """What the audio track's tables declare: its time scale, length and samples."""

    timescale: int
    duration_ticks: int
    sample_count: int
    sample_bytes: int
    sample_ticks: int
    fragmented: bool

    @property
    def seconds(self) -> float | None:
        """The playing time: the media header's duration, else the samples' durations."""

        if self.timescale <= 0:
            return None
        ticks = self.duration_ticks or self.sample_ticks
        return ticks / self.timescale if ticks > 0 else None

    @property
    def sample_seconds(self) -> float | None:
        """The playing time the samples themselves declare (``None`` without durations)."""

        if self.timescale <= 0 or self.sample_ticks <= 0:
            return None
        return self.sample_ticks / self.timescale

    @property
    def average_bitrate(self) -> int | None:
        """Bits per second of the audio samples over the playing time, or ``None``."""

        seconds = self.seconds
        if seconds is None or self.sample_bytes <= 0 or self.sample_count <= 0:
            return None
        return max(1, round(self.sample_bytes * 8 / seconds))


def read_mp4_audio_samples(path: str | PathLike[str]) -> Mp4AudioSamples | None:
    """The audio track's samples of one MP4/M4A file, or ``None`` when they cannot be counted."""

    try:
        target = Path(path)
        size = target.stat().st_size
        with target.open("rb") as stream:
            return _walk(stream, size)
    except (OSError, struct.error, _Malformed, ValueError):
        return None


def read_mp4_decoder_config(path: str | PathLike[str]) -> bytes:
    """0.9.10: what the first audio track's ``esds`` says to a decoder (empty: nothing readable)."""

    try:
        target = Path(path)
        size = target.stat().st_size
        with target.open("rb") as stream:
            movie = _child(stream, b"moov", 0, size)
            for kind, start, end in _children(stream, *movie) if movie else ():
                media = _child(stream, b"mdia", start, end) if kind == b"trak" else None
                hdlr = _child(stream, b"hdlr", *media) if media else None
                if not media or not hdlr or _payload(stream, *hdlr, 1024)[8:12] != b"soun":
                    continue
                place: tuple[int, int] | None = media
                for name in (b"minf", b"stbl", b"stsd"):
                    place = _child(stream, name, *place) if place else None
                return _sample_description(_payload(stream, *place, 65_536))[2] if place else b""
    except (OSError, struct.error, _Malformed, ValueError, IndexError):
        pass
    return b""


def readable_mp4_audio_header(stream: BinaryIO, size: int) -> bool:
    """Require a file type and a usable sound track before comparing media boxes alone."""
    try:
        if _read(stream, 4, 4) != b"ftyp":
            return False
        track = _walk(stream, size)
        if not track or not track.sample_count or not track.sample_bytes:
            return False
        if track.fragmented:
            return True
        end = _audio_sample_end(stream, size)
        return end is not None and end <= size
    except (struct.error, _Malformed, ValueError, IndexError):
        return False


def _walk(stream: BinaryIO, size: int) -> Mp4AudioSamples | None:
    top = _children(stream, 0, size, limit=_TOP_LEVEL_BOX_LIMIT)
    moov = next(((start, end) for kind, start, end in top if kind == b"moov"), None)
    if moov is None:
        return None
    track = _sound_track(stream, *moov)
    if track is None:
        return None
    track_id, timescale, duration, count, sample_bytes, sample_ticks = track
    defaults = _trex_defaults(stream, *moov).get(track_id, (0, 0))
    fragmented = False
    for kind, start, end in top:
        if kind != b"moof":
            continue
        fragmented = True
        added = _fragment_samples(stream, start, end, track_id, defaults)
        count += added[0]
        sample_bytes += added[1]
        sample_ticks += added[2]
        if count > _SAMPLE_LIMIT:
            raise _Malformed("too many samples")
    return Mp4AudioSamples(
        timescale=timescale,
        duration_ticks=duration,
        sample_count=count,
        sample_bytes=sample_bytes,
        sample_ticks=sample_ticks,
        fragmented=fragmented,
    )


def _read(stream: BinaryIO, offset: int, count: int) -> bytes:
    stream.seek(offset)
    data = stream.read(count)
    if len(data) != count:
        raise _Malformed("short read")
    return data


def _children(
    stream: BinaryIO, start: int, end: int, *, limit: int = _CHILD_BOX_LIMIT
) -> list[tuple[bytes, int, int]]:
    """``(type, payload start, payload end)`` of each complete box in ``[start, end)``."""

    found: list[tuple[bytes, int, int]] = []
    position = start
    while position + 8 <= end:
        if len(found) >= limit:
            raise _Malformed("too many boxes")
        size, kind = struct.unpack(">I4s", _read(stream, position, 8))
        header = 8
        if size == 1:
            if position + 16 > end:
                break
            size = struct.unpack(">Q", _read(stream, position + 8, 8))[0]
            header = 16
        elif size == 0:
            size = end - position
        if size < header or position + size > end:
            # A box running past its parent (a truncated download): stop at the last complete one.
            break
        found.append((kind, position + header, position + size))
        position += size
    return found


def _child(stream: BinaryIO, kind: bytes, start: int, end: int) -> tuple[int, int] | None:
    for found, payload_start, payload_end in _children(stream, start, end):
        if found == kind:
            return payload_start, payload_end
    return None


def _payload(stream: BinaryIO, start: int, end: int, limit: int) -> bytes:
    if end - start > limit:
        raise _Malformed("box too large")
    return _read(stream, start, end - start)


def _sound_track(
    stream: BinaryIO, start: int, end: int
) -> tuple[int, int, int, int, int, int] | None:
    """``(track id, time scale, duration, samples, sample bytes, sample ticks)`` of ``soun``."""

    for kind, trak_start, trak_end in _children(stream, start, end):
        if kind != b"trak":
            continue
        mdia = _child(stream, b"mdia", trak_start, trak_end)
        if mdia is None:
            continue
        hdlr = _child(stream, b"hdlr", *mdia)
        if hdlr is None or hdlr[1] - hdlr[0] < 12 or _read(stream, hdlr[0] + 8, 4) != b"soun":
            continue
        tkhd = _child(stream, b"tkhd", trak_start, trak_end)
        mdhd = _child(stream, b"mdhd", *mdia)
        if tkhd is None or mdhd is None:
            return None
        track_id = _track_id(_payload(stream, *tkhd, 128))
        timescale, duration = _media_header(_payload(stream, *mdhd, 128))
        count = sample_bytes = sample_ticks = 0
        minf = _child(stream, b"minf", *mdia)
        stbl = None if minf is None else _child(stream, b"stbl", *minf)
        if stbl is not None:
            for table, table_start, table_end in _children(stream, *stbl):
                if table in {b"stsz", b"stz2"}:
                    count, sample_bytes = _sample_sizes(
                        table, _payload(stream, table_start, table_end, _TABLE_BYTES_LIMIT)
                    )
                elif table == b"stts":
                    sample_ticks = _sample_durations(
                        _payload(stream, table_start, table_end, _TABLE_BYTES_LIMIT)
                    )
        return track_id, timescale, duration, count, sample_bytes, sample_ticks
    return None


def _track_id(data: bytes) -> int:
    version = data[0]
    offset = 20 if version == 1 else 12
    return int(struct.unpack(">I", data[offset : offset + 4])[0])


def _media_header(data: bytes) -> tuple[int, int]:
    if data[0] == 1:
        timescale, duration = struct.unpack(">IQ", data[20:32])
        unknown = duration == _UNKNOWN_DURATION_64
    else:
        timescale, duration = struct.unpack(">II", data[12:20])
        unknown = duration == _UNKNOWN_DURATION_32
    return int(timescale), 0 if unknown else int(duration)


def _sample_sizes(kind: bytes, data: bytes) -> tuple[int, int]:
    if kind == b"stsz":
        uniform, count = struct.unpack(">II", data[4:12])
        if uniform:
            return int(count), int(uniform) * int(count)
        if len(data) < 12 + 4 * count or count > _SAMPLE_LIMIT:
            raise _Malformed("stsz")
        return int(count), sum(struct.unpack(f">{count}I", data[12 : 12 + 4 * count]))
    field_size = data[7]
    count = struct.unpack(">I", data[8:12])[0]
    if field_size not in {4, 8, 16} or count > _SAMPLE_LIMIT:
        raise _Malformed("stz2")
    table = data[12:]
    if field_size == 16:
        if len(table) < 2 * count:
            raise _Malformed("stz2")
        return int(count), sum(struct.unpack(f">{count}H", table[: 2 * count]))
    if field_size == 8:
        if len(table) < count:
            raise _Malformed("stz2")
        return int(count), sum(table[:count])
    if len(table) < (count + 1) // 2:
        raise _Malformed("stz2")
    total = 0
    for index in range(count):
        byte = table[index // 2]
        total += (byte >> 4) if index % 2 == 0 else (byte & 0x0F)
    return int(count), total


def _sample_durations(data: bytes) -> int:
    entries = struct.unpack(">I", data[4:8])[0]
    if len(data) < 8 + 8 * entries:
        raise _Malformed("stts")
    values = struct.unpack(f">{2 * entries}I", data[8 : 8 + 8 * entries])
    return sum(values[index] * values[index + 1] for index in range(0, len(values), 2))


def _trex_defaults(stream: BinaryIO, start: int, end: int) -> dict[int, tuple[int, int]]:
    """Each track's default sample duration and size for its fragments (``mvex/trex``)."""

    mvex = _child(stream, b"mvex", start, end)
    if mvex is None:
        return {}
    defaults: dict[int, tuple[int, int]] = {}
    for kind, box_start, box_end in _children(stream, *mvex):
        if kind == b"trex" and box_end - box_start >= 24:
            data = _read(stream, box_start, 24)
            _flags, track_id, _index, duration, size, _sample_flags = struct.unpack(">6I", data)
            defaults[int(track_id)] = (int(duration), int(size))
    return defaults


def _fragment_samples(
    stream: BinaryIO, start: int, end: int, track_id: int, defaults: tuple[int, int]
) -> tuple[int, int, int]:
    """``(samples, bytes, ticks)`` of one ``moof`` for the audio track."""

    data = _payload(stream, start, end, _FRAGMENT_BYTES_LIMIT)
    count = sample_bytes = sample_ticks = 0
    for kind, traf_start, traf_end in _memory_children(data, 0, len(data)):
        if kind != b"traf":
            continue
        boxes = _memory_children(data, traf_start, traf_end)
        tfhd = next(((s, e) for k, s, e in boxes if k == b"tfhd"), None)
        if tfhd is None:
            raise _Malformed("traf without tfhd")
        fragment_track, duration, size = _fragment_defaults(data[tfhd[0] : tfhd[1]], defaults)
        if fragment_track != track_id:
            continue
        for run_kind, run_start, run_end in boxes:
            if run_kind == b"trun":
                added = _run_samples(data[run_start:run_end], duration, size)
                count += added[0]
                sample_bytes += added[1]
                sample_ticks += added[2]
    return count, sample_bytes, sample_ticks


def _memory_children(data: bytes, start: int, end: int) -> list[tuple[bytes, int, int]]:
    found: list[tuple[bytes, int, int]] = []
    position = start
    while position + 8 <= end:
        if len(found) >= _CHILD_BOX_LIMIT:
            raise _Malformed("too many boxes")
        size, kind = struct.unpack(">I4s", data[position : position + 8])
        header = 8
        if size == 1:
            if position + 16 > end:
                raise _Malformed("box header")
            size = struct.unpack(">Q", data[position + 8 : position + 16])[0]
            header = 16
        elif size == 0:
            size = end - position
        if size < header or position + size > end:
            raise _Malformed("box bounds")
        found.append((kind, position + header, position + size))
        position += size
    return found


def _fragment_defaults(data: bytes, defaults: tuple[int, int]) -> tuple[int, int, int]:
    """The ``tfhd`` track id and the fragment's default sample duration and size."""

    flags = int.from_bytes(data[1:4], "big")
    track_id = struct.unpack(">I", data[4:8])[0]
    offset = 8
    if flags & 0x01:  # base-data-offset
        offset += 8
    if flags & 0x02:  # sample-description-index
        offset += 4
    duration, size = defaults
    if flags & 0x08:
        duration = struct.unpack(">I", data[offset : offset + 4])[0]
        offset += 4
    if flags & 0x10:
        size = struct.unpack(">I", data[offset : offset + 4])[0]
        offset += 4
    if len(data) < offset:
        raise _Malformed("tfhd")
    return int(track_id), int(duration), int(size)


def _run_samples(data: bytes, duration: int, size: int) -> tuple[int, int, int]:
    """``(samples, bytes, ticks)`` of one ``trun``, its per-sample fields or the defaults."""

    flags = int.from_bytes(data[1:4], "big")
    count = struct.unpack(">I", data[4:8])[0]
    offset = 8
    if flags & 0x001:  # data-offset
        offset += 4
    if flags & 0x004:  # first-sample-flags
        offset += 4
    has_duration = bool(flags & 0x100)
    has_size = bool(flags & 0x200)
    fields = sum(bool(flags & bit) for bit in (0x100, 0x200, 0x400, 0x800))
    if count > _SAMPLE_LIMIT or len(data) < offset + 4 * fields * count:
        raise _Malformed("trun")
    if not fields:
        return int(count), size * count, duration * count
    values = struct.unpack(f">{fields * count}I", data[offset : offset + 4 * fields * count])
    duration_index = 0
    size_index = 1 if has_duration else 0
    ticks = sum(values[duration_index::fields]) if has_duration else duration * count
    total = sum(values[size_index::fields]) if has_size else size * count
    return int(count), int(total), int(ticks)


__all__ = ["Mp4AudioSamples", "read_mp4_audio_samples"]


def mp4_audio_samples_within(path: str | PathLike[str]) -> bool | None:
    """Whether every sample of the audio track lies inside the file (0.8.x unreleased).

    The sample table says where each chunk starts (``stco`` or ``co64``), how many samples each
    chunk holds (``stsc``) and how big each sample is (``stsz`` or ``stz2``). True: every
    chunk's samples end within the file, so the audio is complete whatever a ``mdat`` header
    declares. Example: audio extracted from YouTube 360p H.264+AAC downloads
    ("..._H264_AAC_360p.m4a") whose ``mdat`` still declares the original audio-and-video
    payload (5,675,573 bytes, 2,352,839 present) while ffmpeg decoded all 196 s. False: a sample
    runs past the end (a truncated copy). None: not counted (a fragmented file, no sample table,
    or a structure this bounded walk cannot account for exactly).
    """

    try:
        target = Path(path)
        size = target.stat().st_size
        with target.open("rb") as stream:
            end = _audio_sample_end(stream, size)
    except (OSError, struct.error, _Malformed, ValueError):
        return None
    return None if end is None else end <= size


def _audio_sample_end(stream: BinaryIO, size: int) -> int | None:
    """The byte offset where the audio track's last sample ends, or None (not countable)."""

    top = _children(stream, 0, size, limit=_TOP_LEVEL_BOX_LIMIT)
    if any(kind == b"moof" for kind, _start, _end in top):
        return None
    moov = next(((start, end) for kind, start, end in top if kind == b"moov"), None)
    if moov is None:
        return None
    for kind, trak_start, trak_end in _children(stream, *moov):
        if kind != b"trak":
            continue
        mdia = _child(stream, b"mdia", trak_start, trak_end)
        if mdia is None:
            continue
        hdlr = _child(stream, b"hdlr", *mdia)
        if hdlr is None or hdlr[1] - hdlr[0] < 12 or _read(stream, hdlr[0] + 8, 4) != b"soun":
            continue
        minf = _child(stream, b"minf", *mdia)
        stbl = None if minf is None else _child(stream, b"stbl", *minf)
        if stbl is None:
            return None
        tables = {
            table: _payload(stream, start, end, _TABLE_BYTES_LIMIT)
            for table, start, end in _children(stream, *stbl)
            if table in {b"stsz", b"stz2", b"stsc", b"stco", b"co64"}
        }
        return _sample_table_end(tables)
    return None


def _sample_table_end(tables: dict[bytes, bytes]) -> int | None:
    sizes = _sample_size_list(tables)
    offsets = _chunk_offsets(tables)
    runs = tables.get(b"stsc")
    if sizes is None or offsets is None or runs is None or not offsets:
        return None
    entries = struct.unpack(">I", runs[4:8])[0]
    if len(runs) < 8 + 12 * entries or entries == 0:
        raise _Malformed("stsc")
    table = [
        struct.unpack(">III", runs[8 + 12 * index : 20 + 12 * index]) for index in range(entries)
    ]
    sample = 0
    end = 0
    for index, (first_chunk, per_chunk, _description) in enumerate(table):
        last_chunk = table[index + 1][0] - 1 if index + 1 < len(table) else len(offsets)
        if first_chunk < 1 or last_chunk > len(offsets) or per_chunk > _SAMPLE_LIMIT:
            raise _Malformed("stsc chunks")
        for chunk in range(first_chunk, last_chunk + 1):
            taken = sizes[sample : sample + per_chunk]
            if len(taken) != per_chunk:
                raise _Malformed("stsc samples")
            sample += per_chunk
            end = max(end, offsets[chunk - 1] + sum(taken))
    if sample != len(sizes):
        raise _Malformed("sample count")
    return end


def _sample_size_list(tables: dict[bytes, bytes]) -> list[int] | None:
    data = tables.get(b"stsz")
    if data is not None:
        uniform, count = struct.unpack(">II", data[4:12])
        if count > _SAMPLE_LIMIT:
            raise _Malformed("stsz")
        if uniform:
            return [int(uniform)] * int(count)
        if len(data) < 12 + 4 * count:
            raise _Malformed("stsz")
        return list(struct.unpack(f">{count}I", data[12 : 12 + 4 * count]))
    compact = tables.get(b"stz2")
    if compact is None:
        return None
    field_size = compact[7]
    count = struct.unpack(">I", compact[8:12])[0]
    body = compact[12:]
    if field_size == 16 and len(body) >= 2 * count and count <= _SAMPLE_LIMIT:
        return list(struct.unpack(f">{count}H", body[: 2 * count]))
    if field_size == 8 and len(body) >= count and count <= _SAMPLE_LIMIT:
        return list(body[:count])
    if field_size == 4 and len(body) >= (count + 1) // 2 and count <= _SAMPLE_LIMIT:
        return [
            (body[index // 2] >> 4) if index % 2 == 0 else (body[index // 2] & 0x0F)
            for index in range(count)
        ]
    raise _Malformed("stz2")


def _chunk_offsets(tables: dict[bytes, bytes]) -> list[int] | None:
    data = tables.get(b"stco")
    if data is not None:
        count = struct.unpack(">I", data[4:8])[0]
        if len(data) < 8 + 4 * count or count > _SAMPLE_LIMIT:
            raise _Malformed("stco")
        return list(struct.unpack(f">{count}I", data[8 : 8 + 4 * count]))
    wide = tables.get(b"co64")
    if wide is None:
        return None
    count = struct.unpack(">I", wide[4:8])[0]
    if len(wide) < 8 + 8 * count or count > _SAMPLE_LIMIT:
        raise _Malformed("co64")
    return list(struct.unpack(f">{count}Q", wide[8 : 8 + 8 * count]))


class Mp4LayoutError(ValueError):
    """The audio track's samples can't be located exactly (the plain reason is the message)."""


@dataclass(frozen=True, slots=True)
class Mp4AudioLayout:
    """Where every sample of the only audio track lies, and how the track is coded (0.8.61).

    ``sample_entry`` is the sample description's type (``mp4a`` for AAC), ``object_type`` the
    ``esds`` decoder configuration's object type indication (0x40 for MPEG-4 audio, ``None``
    without an ``esds``) and ``decoder_config`` its decoder-specific information (for AAC, the
    AudioSpecificConfig). ``samples`` holds each sample's ``(offset, size)`` in decoding order;
    every sample lies inside a top-level ``mdat`` box, and no two overlap.
    """

    sample_entry: bytes
    object_type: int | None
    decoder_config: bytes
    samples: tuple[tuple[int, int], ...]


def read_mp4_audio_layout(data: bytes) -> Mp4AudioLayout:
    """Locate every sample of the one audio track in the complete file ``data``.

    Refuses with :class:`Mp4LayoutError` a fragmented file (its samples are outside the sample
    tables), a file with no audio track or more than one, encrypted audio, more than one sample
    description, and any table or sample that this bounded walk can't account for exactly.
    Nothing is decoded or written.
    """

    stream = io.BytesIO(data)
    try:
        return _audio_layout(stream, len(data))
    except (struct.error, _Malformed, IndexError) as error:
        raise Mp4LayoutError("The MP4 sample tables could not be read exactly.") from error


def _audio_layout(stream: BinaryIO, size: int) -> Mp4AudioLayout:
    top = _children(stream, 0, size, limit=_TOP_LEVEL_BOX_LIMIT)
    media = [(start, end) for kind, start, end in top if kind == b"mdat"]
    tables = _only_audio_tables(stream, top, {b"stsd", b"stsz", b"stz2", b"stsc", b"stco", b"co64"})
    description = tables.get(b"stsd")
    if description is None:
        raise Mp4LayoutError("The MP4 audio track has no sample description.")
    entry, object_type, config = _sample_description(description)
    samples = _sample_spans(tables)
    _require_inside(samples, media)
    return Mp4AudioLayout(entry, object_type, config, samples)


def _only_audio_tables(
    stream: BinaryIO, top: list[tuple[bytes, int, int]], wanted: set[bytes]
) -> dict[bytes, bytes]:
    """The ``wanted`` sample-table boxes of the file's one audio track. Refuses with
    :class:`Mp4LayoutError` a fragmented file, no single movie box, no audio track or more
    than one, an audio track without a sample table, and (0.8.63) tables that say the same thing
    twice: one kind of box more than once, or both encodings of the chunk offsets (``stco`` and
    ``co64``) or of the sample sizes (``stsz`` and ``stz2``). Readers disagree on which one
    counts, so neither is proof."""

    if any(kind == b"moof" for kind, _start, _end in top):
        raise Mp4LayoutError("The MP4 is fragmented, so its samples are outside the tables.")
    movies = [(start, end) for kind, start, end in top if kind == b"moov"]
    if len(movies) != 1:
        raise Mp4LayoutError("The MP4 needs exactly one movie box.")
    sound: list[tuple[int, int]] = []
    for kind, trak_start, trak_end in _children(stream, *movies[0]):
        if kind != b"trak":
            continue
        mdia = _child(stream, b"mdia", trak_start, trak_end)
        if mdia is None:
            continue
        hdlr = _child(stream, b"hdlr", *mdia)
        if (
            hdlr is not None
            and hdlr[1] - hdlr[0] >= 12
            and _read(stream, hdlr[0] + 8, 4) == b"soun"
        ):
            sound.append(mdia)
    if not sound:
        raise Mp4LayoutError("The MP4 has no audio track.")
    if len(sound) > 1:
        raise Mp4LayoutError("The MP4 has more than one audio track.")
    minf = _child(stream, b"minf", *sound[0])
    stbl = None if minf is None else _child(stream, b"stbl", *minf)
    if stbl is None:
        raise Mp4LayoutError("The MP4 audio track has no sample table.")
    tables: dict[bytes, bytes] = {}
    for table, start, end in _children(stream, *stbl):
        if table not in wanted:
            continue
        if table in tables:
            name = table.decode("latin-1")
            raise Mp4LayoutError(f"The MP4 audio track has more than one '{name}' table.")
        tables[table] = _payload(stream, start, end, _TABLE_BYTES_LIMIT)
    for pair in ((b"stco", b"co64"), (b"stsz", b"stz2")):
        if all(kind in tables for kind in pair):
            names = " and ".join(f"'{kind.decode('latin-1')}'" for kind in pair)
            raise Mp4LayoutError(f"The MP4 audio track has both {names} tables.")
    return tables


def mp4_audio_samples_inside_media(path: str | PathLike[str]) -> bool:
    """Whether every sample of the file's one audio track lies in media data the file holds
    (0.8.63, for the MP4 container repair).

    Stricter than :func:`mp4_audio_samples_within`, which compares the first audio track's
    furthest sample with the file's length: an intact first track could hide a truncated second
    one. Here each sample's span must lie inside one top-level ``mdat`` payload, the last one cut
    at the end of the file, and no two samples may overlap. True: every sample is there. False: a
    sample runs past the end of the file (a truncated copy). Raises :class:`Mp4LayoutError` (the
    plain reason) for a layout this check cannot prove: a fragmented file, no audio track or more
    than one, no sample table, a sample outside the media data, or a table this bounded walk
    cannot account for exactly; and ``OSError`` when the file cannot be read.
    """

    target = Path(path)
    size = target.stat().st_size
    with target.open("rb") as stream:
        try:
            top = _children(stream, 0, size, limit=_TOP_LEVEL_BOX_LIMIT)
            tables = _only_audio_tables(stream, top, {b"stsz", b"stz2", b"stsc", b"stco", b"co64"})
            samples = _sample_spans(tables)
            if any(offset + length > size for offset, length in samples):
                return False
            _require_inside(samples, _media_payloads(stream, size))
        except (struct.error, _Malformed, IndexError) as error:
            raise Mp4LayoutError("The MP4 sample tables could not be read exactly.") from error
    return True


def _media_payloads(stream: BinaryIO, size: int) -> list[tuple[int, int]]:
    """``(start, end)`` of each top-level ``mdat`` payload as far as the file holds it: a last
    box whose size field counts more bytes than are present ends at the end of the file."""

    found: list[tuple[int, int]] = []
    position = 0
    boxes = 0
    while position + 8 <= size:
        boxes += 1
        if boxes > _TOP_LEVEL_BOX_LIMIT:
            raise _Malformed("too many boxes")
        box_size, kind = struct.unpack(">I4s", _read(stream, position, 8))
        header = 8
        if box_size == 1:
            if position + 16 > size:
                break
            box_size = struct.unpack(">Q", _read(stream, position + 8, 8))[0]
            header = 16
        elif box_size == 0:
            box_size = size - position
        if box_size < header:
            raise _Malformed("box size")
        if kind == b"mdat":
            found.append((position + header, min(position + box_size, size)))
        position += box_size
    return found


def _sample_description(data: bytes) -> tuple[bytes, int | None, bytes]:
    """``(sample entry type, esds object type, decoder-specific information)`` of ``stsd``."""

    if struct.unpack(">I", data[4:8])[0] != 1:
        raise Mp4LayoutError("The MP4 audio track has more than one sample description.")
    boxes = _memory_children(data, 8, len(data))
    if len(boxes) != 1:
        raise _Malformed("stsd entry")
    kind, start, end = boxes[0]
    if kind in {b"enca", b"drms"}:
        raise Mp4LayoutError("The MP4 audio is encrypted.")
    # An audio sample entry: 6 reserved bytes and the data reference index, then 20 bytes of
    # sound description. QuickTime's version 1 and 2 descriptions add 16 and 36 bytes.
    version = struct.unpack(">H", data[start + 8 : start + 10])[0]
    if version > 2:
        raise _Malformed("sound description version")
    children = start + 28 + (0, 16, 36)[version]
    if children > end:
        raise _Malformed("sound description")
    found = _memory_children(data, children, end)
    esds = next(((s, e) for k, s, e in found if k == b"esds"), None)
    if esds is None:
        wave = next(((s, e) for k, s, e in found if k == b"wave"), None)
        if wave is not None:
            inner = _memory_children(data, *wave)
            esds = next(((s, e) for k, s, e in inner if k == b"esds"), None)
    if esds is None:
        return kind, None, b""
    object_type, config = _decoder_config(data[esds[0] : esds[1]])
    return kind, object_type, config


def _descriptor(data: bytes, position: int) -> tuple[int, int, int]:
    """``(tag, length, payload start)`` of the MPEG-4 descriptor at ``position``."""

    tag = data[position]
    length = 0
    position += 1
    for _ in range(4):
        byte = data[position]
        position += 1
        length = length << 7 | byte & 0x7F
        if not byte & 0x80:
            break
    else:
        raise _Malformed("descriptor length")
    if position + length > len(data):
        raise _Malformed("descriptor bounds")
    return tag, length, position


def _decoder_config(esds: bytes) -> tuple[int, bytes]:
    """The object type indication and decoder-specific information of an ``esds`` payload."""

    tag, length, position = _descriptor(esds, 4)
    if tag != 0x03:
        raise _Malformed("ES descriptor")
    end = position + length
    flags = esds[position + 2]
    position += 3
    if flags & 0x80:  # stream dependence: the depended-on ES_ID
        position += 2
    if flags & 0x40:  # URL: its length and text
        position += 1 + esds[position]
    if flags & 0x20:  # OCR stream: its ES_ID
        position += 2
    tag, length, position = _descriptor(esds, position)
    if tag != 0x04 or position + length > end:
        raise _Malformed("decoder config descriptor")
    object_type = esds[position]
    config_end = position + length
    # The object type, stream type, buffer size and the maximum and average bit rates.
    tag, length, position = _descriptor(esds, position + 13)
    if tag != 0x05 or position + length > config_end:
        raise _Malformed("decoder specific information")
    return object_type, esds[position : position + length]


def _sample_spans(tables: dict[bytes, bytes]) -> tuple[tuple[int, int], ...]:
    sizes = _sample_size_list(tables)
    offsets = _chunk_offsets(tables)
    runs = tables.get(b"stsc")
    if sizes is None or offsets is None or runs is None or not sizes:
        raise Mp4LayoutError("The MP4 audio track has no complete sample table.")
    entries = struct.unpack(">I", runs[4:8])[0]
    if entries == 0 or len(runs) < 8 + 12 * entries:
        raise _Malformed("stsc")
    table = [
        struct.unpack(">III", runs[8 + 12 * index : 20 + 12 * index]) for index in range(entries)
    ]
    if table[0][0] != 1:
        raise _Malformed("stsc first chunk")
    spans: list[tuple[int, int]] = []
    sample = 0
    for index, (first_chunk, per_chunk, description) in enumerate(table):
        last_chunk = table[index + 1][0] - 1 if index + 1 < len(table) else len(offsets)
        if description != 1 or last_chunk < first_chunk or last_chunk > len(offsets):
            raise _Malformed("stsc chunks")
        for chunk in range(first_chunk, last_chunk + 1):
            if sample + per_chunk > len(sizes):
                raise _Malformed("stsc samples")
            position = offsets[chunk - 1]
            for size in sizes[sample : sample + per_chunk]:
                spans.append((position, size))
                position += size
            sample += per_chunk
    if sample != len(sizes):
        raise _Malformed("sample count")
    return tuple(spans)


def _require_inside(samples: tuple[tuple[int, int], ...], media: list[tuple[int, int]]) -> None:
    """Every sample lies inside one ``mdat`` payload, and no two samples overlap.

    0.8.63: one linear pass over both, sorted (top-level ``mdat`` payloads never overlap), in
    place of a search of every payload for each sample."""

    spans = sorted(media)
    index = 0
    end = -1
    for offset, size in sorted(samples):
        if size <= 0 or offset < end:
            raise Mp4LayoutError("Two audio samples overlap, or one is empty.")
        end = offset + size
        while index < len(spans) and spans[index][1] <= offset:
            index += 1  # this payload ends before the sample starts, and so before every later one
        if index == len(spans) or not (spans[index][0] <= offset and end <= spans[index][1]):
            raise Mp4LayoutError("An audio sample lies outside the media data.")


__all__ += [
    "Mp4AudioLayout",
    "Mp4LayoutError",
    "mp4_audio_samples_inside_media",
    "read_mp4_audio_layout",
]
