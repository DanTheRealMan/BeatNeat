"""DSDIFF chunk bounds and verified embedded ID3 rewrites.

A DSDIFF file is one ``FRM8`` container of big-endian chunks with 64-bit sizes: the format
version, the sound properties, the sound data (uncompressed ``DSD `` or compressed ``DST ``) and
optional chunks such as the edited-master ``DIIN`` (an artist and a title) and ``COMT``
comments. DSDIFF defines no general tag chunk; taggers store an ID3v2 tag in an ``ID3 `` chunk,
which is what BeatNeat reads and writes. Every other chunk, ``DIIN`` and ``COMT`` included,
is kept byte for byte, and the staged digest covers every byte outside the ID3 chunk and the
container size. DST-compressed files are read, and their tags and covers stay read-only, as
are those of a file that keeps a tag in a chunk of another spelling (`id3 `), which is kept and
not read.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO, Final, cast

from mutagen.dsdiff import DSDIFF

from beatneat.audio.embedded_id3_media import EmbeddedID3Backend, EmbeddedID3Region
from beatneat.audio.id3_reader import TechnicalMetadata
from beatneat.audio.id3_writer import (
    CodecMismatchError,
    EmbeddedArtwork,
    ID3WriteError,
    ManagedID3Values,
)

_CHUNK: Final = struct.Struct(">4sQ")
_MAX_CHUNKS: Final = 4_096
_MAX_PROPERTY_BYTES: Final = 64 * 1024
_DSD_BASE_RATES: Final = (44_100 * 64, 48_000 * 64)
_SOUND: Final = {b"DSD ": b"DSD ", b"DST ": b"DST "}


@dataclass(frozen=True, slots=True)
class DffLayout:
    """The verified chunk layout of one DSDIFF file."""

    region: EmbeddedID3Region
    sample_rate: int
    channels: int
    compression: bytes
    # A tag chunk under another spelling (``id3 ``): kept and not read, and writes are refused,
    # since a write would add a second tag beside it.
    other_tag_chunk: bytes | None = None


def read_layout(stream: BinaryIO, size: int) -> DffLayout:
    """Walk every top-level chunk once (bounded) and check the DSDIFF structure."""

    stream.seek(0)
    head = stream.read(16)
    if len(head) < 16 or head[:4] != b"FRM8" or head[12:16] != b"DSD ":
        raise CodecMismatchError("The file does not have a DSDIFF FRM8 header.")
    if struct.unpack_from(">Q", head, 4)[0] + 12 != size:
        raise ValueError("The DSDIFF container size does not match the file.")
    position = bytes_read = 16
    tag = (size, size, size, 0)
    properties: tuple[int, int, bytes] | None = None
    sound: tuple[bytes, int] | None = None
    other_tag: bytes | None = None
    for index in range(_MAX_CHUNKS):
        if position == size:
            break
        stream.seek(position)
        header = stream.read(_CHUNK.size)
        if len(header) != _CHUNK.size:
            raise ValueError("A DSDIFF chunk header is incomplete.")
        name, length = _CHUNK.unpack(header)
        data_offset = position + _CHUNK.size
        end = data_offset + length + (length & 1)
        if end > size:
            raise ValueError("A DSDIFF chunk extends beyond the file.")
        bytes_read += _CHUNK.size
        if index == 0:
            if name != b"FVER" or length != 4:
                raise ValueError("The DSDIFF file does not start with its format version.")
        elif name == b"PROP":
            if properties is not None or sound is not None:
                raise ValueError("The DSDIFF sound properties are repeated or out of order.")
            if not 4 <= length <= _MAX_PROPERTY_BYTES:
                raise ValueError("The DSDIFF sound properties have an unsafe size.")
            body = stream.read(length)
            bytes_read += len(body)
            properties = _properties(body)
        elif name in _SOUND:
            if properties is None or sound is not None:
                raise ValueError("The DSDIFF sound data is repeated or precedes its properties.")
            sound = (name, length)
        elif name == b"ID3 ":
            if tag[0] != size or length < 10:
                raise ValueError("The DSDIFF file has an incomplete or duplicate ID3 chunk.")
            tag = (position, end, data_offset, length)
        elif name.lower() == b"id3 ":
            other_tag = name
        position = end
    if position != size:
        raise ValueError("The DSDIFF file exceeds the safe chunk-count limit.")
    if properties is None or sound is None:
        raise ValueError("The DSDIFF file has no sound properties or sound data.")
    rate, channels, compression = properties
    if sound[0] != compression:
        raise ValueError("The DSDIFF sound data does not match its compression type.")
    if compression == b"DSD " and (not sound[1] or sound[1] % channels):
        raise ValueError("The DSDIFF sound data does not hold complete channel bytes.")
    if compression == b"DST " and sound[1] < _CHUNK.size + 6:
        raise ValueError("The DSDIFF DST sound data is incomplete.")
    region = EmbeddedID3Region(_CHUNK.size, *tag, bytes_read)
    return DffLayout(region, rate, channels, compression, other_tag)


def _properties(body: bytes) -> tuple[int, int, bytes]:
    if body[:4] != b"SND ":
        raise ValueError("The DSDIFF properties do not describe sound.")
    found: dict[bytes, bytes] = {}
    offset = 4
    while offset < len(body):
        if offset + _CHUNK.size > len(body):
            raise ValueError("A DSDIFF property header is incomplete.")
        name, length = _CHUNK.unpack_from(body, offset)
        start = offset + _CHUNK.size
        if start + length > len(body):
            raise ValueError("A DSDIFF property extends beyond the sound properties.")
        if name in {b"FS  ", b"CHNL", b"CMPR"}:
            if name in found:
                raise ValueError("A DSDIFF sound property is repeated.")
            found[name] = body[start : start + length]
        offset = start + length + (length & 1)
    if offset != len(body) or set(found) != {b"FS  ", b"CHNL", b"CMPR"}:
        raise ValueError("The DSDIFF sample rate, channels or compression is missing.")
    rate_data, channel_data, compression = found[b"FS  "], found[b"CHNL"], found[b"CMPR"]
    if len(rate_data) != 4 or len(channel_data) < 2 or len(compression) < 4:
        raise ValueError("A DSDIFF sound property is incomplete.")
    rate = struct.unpack(">I", rate_data)[0]
    channels = struct.unpack_from(">H", channel_data)[0]
    if not any(rate == base * factor for base in _DSD_BASE_RATES for factor in (1, 2, 4, 8, 16)):
        raise ValueError("The DSDIFF sample rate is not a DSD rate.")
    if not 1 <= channels <= 64 or len(channel_data) != 2 + 4 * channels:
        raise ValueError("The DSDIFF channel list is invalid.")
    if compression[:4] not in _SOUND:
        raise ValueError("The DSDIFF compression type is unknown.")
    return rate, channels, compression[:4]


def _layout(stream: BinaryIO, size: int) -> EmbeddedID3Region:
    return read_layout(stream, size).region


def _technical(info: Any) -> TechnicalMetadata:
    channels = int(info.channels)
    rate = int(info.sample_rate)
    bitrate = rate * channels if info.compression == "DSD" else int(info.bitrate)
    return TechnicalMetadata(
        duration_seconds=float(info.length),
        bitrate=bitrate,
        sample_rate=rate,
        channels=channels,
    )


def _require_writable_layout(path: Path) -> None:
    try:
        with path.open("rb") as stream:
            layout = read_layout(stream, path.stat().st_size)
    except OSError:
        return  # The shared writer reports an unavailable source in its own words.
    except ValueError as exc:
        raise ID3WriteError(f"The DSDIFF structure could not be verified: {exc}") from exc
    if layout.compression != b"DSD ":
        raise ID3WriteError(
            "DST-compressed DSDIFF files are read in the Library; their tags and covers stay "
            "read-only."
        )
    if layout.other_tag_chunk is not None:
        spelling = layout.other_tag_chunk.decode("latin-1")
        raise ID3WriteError(
            f"This DSDIFF file keeps a tag in a chunk named '{spelling}', which BeatNeat does "
            "not read. A write would add a second tag in an 'ID3 ' chunk, so its tags and "
            "covers stay read-only."
        )


class _DffBackend(EmbeddedID3Backend):
    """The shared embedded ID3 rules, for uncompressed DSD with one readable tag chunk."""

    def require_writable(self, path: Path) -> None:
        _require_writable_layout(path)
        super().require_writable(path)

    def stage_metadata_copy(
        self, source: Path, destination: Path, values: ManagedID3Values
    ) -> Path:
        _require_writable_layout(source)
        return super().stage_metadata_copy(source, destination, values)

    def replace_artwork_in_staged_copy(self, path: Path, artwork: EmbeddedArtwork) -> Path:
        _require_writable_layout(path)
        return super().replace_artwork_in_staged_copy(path, artwork)


BACKEND = _DffBackend("DSDIFF", ".dff", cast(Any, DSDIFF), _layout, _technical).backend()
