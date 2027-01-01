"""Read-only, bounded evidence for an M4A with *no* file type box.

Never substitute a missing brand in the writer, repair or duplicate paths. Require one
self-contained AAC-LC stream. Bind its sample boundaries and timing as well as the data.
"""

from __future__ import annotations

import hashlib
import struct
from typing import BinaryIO

from beatneat.audio import mp4_samples as mp4
from beatneat.audio.aac_global_gain import parse_audio_specific_config

_MAX_SAMPLES = 500_000
type _Box = tuple[bytes, int, int]


def _children(stream: BinaryIO, bounds: tuple[int, int]) -> list[_Box]:
    boxes = mp4._children(stream, *bounds)
    if not boxes or boxes[-1][2] != bounds[1]:
        raise ValueError("Incomplete container.")
    return boxes


def _one(boxes: list[_Box], tag: bytes) -> tuple[int, int]:
    (bounds,) = [(start, end) for key, start, end in boxes if key == tag]
    return bounds


def _check_metadata(stream: BinaryIO, boxes: list[_Box]) -> None:
    """Do not assume arbitrary freeform tags are decorative (e.g. gapless trim)."""
    if any(tag == b"meta" for tag, _, _ in boxes):
        raise ValueError("Unsupported metadata.")
    if not any(tag == b"udta" for tag, _, _ in boxes):
        return
    user = _children(stream, _one(boxes, b"udta"))
    if len(user) != 1:
        raise ValueError("Unsupported user data.")
    start, end = _one(user, b"meta")
    meta = _children(stream, (start + 4, end))
    items = _children(stream, _one(meta, b"ilst"))
    if any(
        tag
        not in (
            b"\xa9nam",
            b"\xa9ART",
            b"\xa9alb",
            b"\xa9too",
            b"covr",
            b"trkn",
            b"disk",
            b"aART",
            b"\xa9day",
            b"\xa9gen",
            b"\xa9wrt",
            b"\xa9cmt",
        )
        for tag, _, _ in items
    ):
        raise ValueError("Unverified playback metadata.")


def _valid_aac(data: bytes, timescale: int, track_id: int) -> bool:
    entry, codec, config = mp4._sample_description(data)
    if (
        entry != b"mp4a"
        or codec != 0x40
        or data[:4] != bytes(4)
        or data[16:26] != bytes(7) + b"\1\0\0"
        or int.from_bytes(data[40:44]) != timescale << 16
    ):
        return False
    boxes = mp4._memory_children(data, 44, len(data))
    start, end = _one(boxes, b"esds")
    esds = data[start:end]
    _, _, es = mp4._descriptor(esds, 4)
    if (
        esds[:4] != bytes(4)
        or esds[es + 2] != 0
        or int.from_bytes(esds[es : es + 2]) not in (0, track_id)
    ):
        return False
    _, _, decoder = mp4._descriptor(esds, es + 3)
    return (
        esds[decoder + 1] == 0x15 and parse_audio_specific_config(config).sample_rate == timescale
    )


def _tables(stream: BinaryIO, movie: tuple[int, int]) -> tuple[int, dict[bytes, bytes]]:
    boxes = _children(stream, movie)
    _check_metadata(stream, boxes)
    if any(key == b"mvex" for key, _, _ in boxes):
        raise ValueError("Fragmented movie.")
    movie_header = mp4._payload(stream, *_one(boxes, b"mvhd"), 128)
    track = _children(stream, _one(boxes, b"trak"))
    _check_metadata(stream, track)
    track_header = mp4._payload(stream, *_one(track, b"tkhd"), 128)
    if not mp4._track_id(track_header) or not mp4._media_header(movie_header)[0]:
        raise ValueError("Missing track or movie timebase.")
    edits = b""
    if any(key == b"edts" for key, _, _ in track):
        edit_boxes = _children(stream, _one(track, b"edts"))
        edits = mp4._payload(stream, *_one(edit_boxes, b"elst"), 65_536)
        width = {0: 12, 1: 20}.get(edits[0])
        entries = int.from_bytes(edits[4:8])
        if not width or not entries or len(edits) != 8 + width * entries:
            raise ValueError("Invalid playback edit list.")
    media = _children(stream, _one(track, b"mdia"))
    handler = mp4._payload(stream, *_one(media, b"hdlr"), 1024)
    if handler[:4] != bytes(4) or handler[8:12] != b"soun":
        raise ValueError("Not an audio track.")
    media_header = mp4._payload(stream, *_one(media, b"mdhd"), 128)
    for header, minimum in ((movie_header, 100), (track_header, 84), (media_header, 24)):
        if header[0] not in (0, 1) or len(header) != minimum + 12 * header[0]:
            raise ValueError("Unsupported header.")
    timescale, _ = mp4._media_header(media_header)
    info = _children(stream, _one(media, b"minf"))
    balance = mp4._payload(stream, *_one(info, b"smhd"), 8)
    if len(balance) != 8 or balance[:4] != bytes(4):
        raise ValueError("Invalid sound header.")
    references = _children(stream, _one(info, b"dinf"))
    reference = mp4._payload(stream, *_one(references, b"dref"), 128)
    if reference != struct.pack(">III4sI", 0, 1, 12, b"url ", 1):
        raise ValueError("Not a single local media reference.")
    boxes = _children(stream, _one(info, b"stbl"))
    if any(key in (b"stz2", b"co64", b"ctts") for key, _, _ in boxes):
        raise ValueError("Unsupported sample table.")
    tables = {
        b"mvhd": movie_header,
        b"tkhd": track_header,
        b"mdhd": media_header,
        b"elst": edits,
        b"smhd": balance,
    }
    for tag, width in ((b"stts", 8), (b"stco", 4), (b"stsc", 12), (b"stsz", 4)):
        body = mp4._payload(stream, *_one(boxes, tag), _MAX_SAMPLES * width + 12)
        start = 12 if tag == b"stsz" else 8
        count = int.from_bytes(body[start - 4 : start])
        if (
            body[: start - 4] != bytes(start - 4)
            or not 0 < count <= _MAX_SAMPLES
            or len(body) != start + count * width
        ):
            raise ValueError("Invalid sample table.")
        tables[tag] = body
    tables[b"stsd"] = mp4._payload(stream, *_one(boxes, b"stsd"), 65_536)
    return timescale, tables


def legacy_audio_digest(stream: BinaryIO, size: int) -> bytes | None:
    """Return no sound evidence on any ambiguity, retaining the whole-file comparison."""
    try:
        top = _children(stream, (0, size))
        if any(key not in (b"moov", b"mdat", b"free", b"skip", b"wide") for key, _, _ in top):
            return None
        start, end = _one(top, b"mdat")
        timescale, tables = _tables(stream, _one(top, b"moov"))
        description = tables[b"stsd"]
        if not _valid_aac(description, timescale, mp4._track_id(tables[b"tkhd"])):
            return None
        if any(not n for _, n, _ in struct.iter_unpack(">III", tables[b"stsc"][8:])):
            return None
        spans = mp4._sample_spans(tables)
        durations = struct.iter_unpack(">II", tables[b"stts"][8:])
        count = 0
        duration = 0
        for number, ticks in durations:
            if not number or not ticks:
                return None
            count += number
            duration += number * ticks
        if count != len(spans) or duration != mp4._media_header(tables[b"mdhd"])[1]:
            return None
        cursor = start
        for offset, length in spans:
            if not length or offset != cursor:
                return None
            cursor += length
        if cursor != end:
            return None
        digest = hashlib.sha256(b"BeatNeat legacy M4A comparison v1\0")
        for tag in (b"mvhd", b"tkhd", b"mdhd", b"smhd", b"elst", b"stsd", b"stts", b"stsz"):
            part = tables[tag]
            if tag in (b"mvhd", b"tkhd", b"mdhd"):
                # Exclude creation and modification dates, preserving flags and playback data.
                part = part[:4] + part[20 if part[0] else 12 :]
            digest.update(struct.pack(">I", len(part)))
            digest.update(part)
        while start < end:
            block = mp4._read(stream, start, min(256 * 1024, end - start))
            digest.update(block)
            start += len(block)
        return digest.digest()
    except (ValueError, mp4._Malformed, struct.error, IndexError):
        return None
