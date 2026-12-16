"""Bounded AIFF structure checks and verified embedded ID3 rewrites."""

from __future__ import annotations

import struct
from typing import Any, BinaryIO, cast

from mutagen.aiff import AIFF

from beatneat.audio.embedded_id3_media import EmbeddedID3Backend, EmbeddedID3Region
from beatneat.audio.id3_writer import CodecMismatchError

_MAX_CHUNKS = 16_384
_PCM_TYPES = {b"NONE", b"twos", b"sowt"}


def _layout(stream: BinaryIO, size: int) -> EmbeddedID3Region:
    stream.seek(0)
    header = stream.read(12)
    if len(header) < 12 or header[:4] != b"FORM" or header[8:] not in {b"AIFF", b"AIFC"}:
        raise CodecMismatchError("The file does not have an AIFF container header.")
    if struct.unpack_from(">I", header, 4)[0] + 8 != size:
        raise ValueError("The AIFF container size does not match the file.")

    position, bytes_read = 12, 12
    tag_span = (size, size, size, 0)
    sound_bytes: int | None = None
    sample_bytes: int | None = None
    for _ in range(_MAX_CHUNKS):
        if position == size:
            break
        stream.seek(position)
        chunk = stream.read(8)
        if len(chunk) != 8:
            raise ValueError("An AIFF chunk header is incomplete.")
        name, length = struct.unpack(">4sI", chunk)
        data_offset = position + 8
        next_chunk = data_offset + length + (length & 1)
        if next_chunk > size:
            raise ValueError("An AIFF chunk extends beyond the file.")
        bytes_read += 8
        if name == b"COMM":
            minimum = 22 if header[8:] == b"AIFC" else 18
            if sample_bytes is not None or not minimum <= length <= 262:
                raise ValueError("The AIFF sample description is missing or ambiguous.")
            common = stream.read(minimum)
            bytes_read += len(common)
            if len(common) != minimum:
                raise ValueError("The AIFF sample description is incomplete.")
            channels, frames, bits = struct.unpack_from(">HIH", common)
            if not 1 <= channels <= 8 or not frames or not 1 <= bits <= 32:
                raise ValueError("The AIFF sample count, width or channel count is invalid.")
            if minimum == 22 and common[18:] not in _PCM_TYPES:
                raise ValueError("Only linear PCM in AIFF-C is supported.")
            sample_bytes = frames * channels * ((bits + 7) // 8)
        elif name == b"SSND":
            if sound_bytes is not None or length < 8:
                raise ValueError("The AIFF sound data is incomplete or ambiguous.")
            sound_header = stream.read(8)
            bytes_read += len(sound_header)
            if len(sound_header) != 8:
                raise ValueError("The AIFF sound offset is incomplete.")
            offset = struct.unpack_from(">I", sound_header)[0]
            sound_bytes = length - 8 - offset
        elif name.lower() == b"id3 ":
            if tag_span[0] != size or length < 10:
                raise ValueError("The AIFF file has an incomplete or duplicate ID3 chunk.")
            tag_span = (position, next_chunk, data_offset, length)
        position = next_chunk
    if position != size:
        raise ValueError("The AIFF file exceeds the safe chunk-count limit.")
    if sample_bytes is None or sound_bytes is None or sound_bytes < sample_bytes:
        raise ValueError("The AIFF sound data does not contain the declared samples.")
    return EmbeddedID3Region(8, *tag_span, bytes_read)


BACKEND = EmbeddedID3Backend("AIFF", ".aiff", cast(Any, AIFF), _layout).backend()
