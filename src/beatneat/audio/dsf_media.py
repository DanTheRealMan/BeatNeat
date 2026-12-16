"""DSF DSD block bounds and verified embedded ID3 rewrites."""

from __future__ import annotations

import struct
from typing import Any, BinaryIO, Final, cast

from mutagen.dsf import DSF

from beatneat.audio.embedded_id3_media import EmbeddedID3Backend, EmbeddedID3Region
from beatneat.audio.formats import DSF_SAMPLE_RATES
from beatneat.audio.id3_reader import TechnicalMetadata
from beatneat.audio.id3_writer import CodecMismatchError

_DSD_HEADER: Final = struct.Struct("<4sQQQ")
_FORMAT: Final = struct.Struct("<4sQIIIIIIQII")
_DATA: Final = struct.Struct("<4sQ")
_CHANNELS: Final = {1: 1, 2: 2, 3: 3, 4: 4, 5: 4, 6: 5, 7: 6}
_BLOCK_SIZE: Final = 4096


def _layout(stream: BinaryIO, size: int) -> EmbeddedID3Region:
    stream.seek(0)
    head = stream.read(_DSD_HEADER.size)
    if not head.startswith(b"DSD "):
        raise CodecMismatchError("The file does not have a DSF DSD header.")
    if len(head) != _DSD_HEADER.size:
        raise ValueError("The DSF header is incomplete.")
    _, header_size, declared_size, tag = _DSD_HEADER.unpack(head)
    if header_size != _DSD_HEADER.size or declared_size != size:
        raise ValueError("The DSF header size or total file size does not match.")
    raw_format = stream.read(_FORMAT.size)
    if len(raw_format) != _FORMAT.size:
        raise ValueError("The DSF format chunk is incomplete.")
    label, length, version, codec, layout, channels, rate, order, samples, block, reserved = (
        _FORMAT.unpack(raw_format)
    )
    if (
        label != b"fmt "
        or length != _FORMAT.size
        or version != 1
        or codec != 0
        or _CHANNELS.get(layout) != channels
        or rate not in DSF_SAMPLE_RATES
        or order not in {1, 8}
        or samples == 0
        or block != _BLOCK_SIZE
        or reserved != 0
    ):
        raise ValueError("The DSF audio format or block geometry is invalid or unsupported.")
    raw_data = stream.read(_DATA.size)
    if len(raw_data) != _DATA.size:
        raise ValueError("The DSF audio chunk header is incomplete.")
    label, length = _DATA.unpack(raw_data)
    blocks = (samples + 8 * block - 1) // (8 * block)
    if label != b"data" or length != _DATA.size + blocks * block * channels:
        raise ValueError("The DSF audio chunk length does not match the declared sample count.")
    end = _DSD_HEADER.size + _FORMAT.size + length
    if end > size:
        raise ValueError("The DSF audio chunk is truncated.")
    if (not tag and end != size) or (tag and (tag != end or size - tag < 10)):
        raise ValueError("The DSF metadata pointer does not identify an ID3 tag after the audio.")
    return EmbeddedID3Region(
        digest_start=_DSD_HEADER.size,
        tag_start=end,
        tag_end=size,
        tag_offset=end,
        tag_size=size - end,
        bytes_read=_DSD_HEADER.size + _FORMAT.size + _DATA.size,
    )


def _technical(info: Any) -> TechnicalMetadata:
    channels = int(info.channels)
    rate = int(info.sample_rate)
    # The on-disk value 8 describes MSB-first packing of 1-bit samples.
    return TechnicalMetadata(
        duration_seconds=float(info.length),
        bitrate=rate * channels,
        sample_rate=rate,
        channels=channels,
    )


BACKEND = EmbeddedID3Backend("DSF", ".dsf", cast(Any, DSF), _layout, _technical).backend()
