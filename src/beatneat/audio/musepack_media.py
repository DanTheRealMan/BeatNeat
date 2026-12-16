"""Musepack inventory and payload-preserving APEv2 rewrites."""

from __future__ import annotations

import zlib
from functools import partial
from typing import Any, BinaryIO, Final, cast

from mutagen.musepack import Musepack

from beatneat.audio.ape_media import ApeLayout, ApeStructureError
from beatneat.audio.ape_tagged_media import ApeTaggedBackend, PacketStructure

_SV7_READ_ONLY: Final = (
    "The Musepack SV7 audio boundary could not be verified. "
    "The file stays read-only for tags and covers."
)
_HEADER_LIMIT: Final = 128
_MAX_PACKETS: Final = 65_536
_MAX_SV7_FRAMES: Final = 262_144
_SAMPLES_PER_FRAME: Final = 1152
_SV7_SYNTHESIS_DELAY: Final = 481


def _sv7_bits(stream: BinaryIO, start: int, limit: int, offset: int, width: int) -> int:
    """Read at most two little-endian words, interpreting each from its most significant bit."""
    if offset + width > limit:
        raise ApeStructureError(_SV7_READ_ONLY)
    word, skipped = divmod(offset, 32)
    word_bytes = 4 if skipped + width <= 32 else 8
    stream.seek(start + 4 * word)
    data = stream.read(word_bytes)
    if len(data) != word_bytes:
        raise ApeStructureError(_SV7_READ_ONLY)
    value = int.from_bytes(data[:4], "little")
    if word_bytes == 8:
        value = (value << 32) | int.from_bytes(data[4:], "little")
    return (value >> (word_bytes * 8 - skipped - width)) & ((1 << width) - 1)


def _sv7_frame_end(stream: BinaryIO, start: int, limit: int, offset: int) -> int:
    payload_bits = _sv7_bits(stream, start, limit, offset, 20)
    end = offset + 20 + payload_bits
    if not payload_bits or end > limit:
        raise ApeStructureError(_SV7_READ_ONLY)
    return end


def _validate_sv7(
    stream: BinaryIO, layout: ApeLayout, version: int, *, verify_frames: bool
) -> PacketStructure:
    header_size = 24
    header = stream.read(header_size - 4)
    frames = int.from_bytes(header[:4], "little")
    if len(header) != header_size - 4 or not frames or layout.audio_end < layout.audio_start + 28:
        raise ApeStructureError("The Musepack SV7 header or frame data is incomplete.")
    if not verify_frames:
        return PacketStructure(0, header_size)
    start = layout.audio_start + header_size
    limit = (layout.audio_end - start) * 8
    if version not in {0x07, 0x17} or frames > _MAX_SV7_FRAMES or limit % 32:
        return PacketStructure(0, header_size, _SV7_READ_ONLY)

    # The first byte of the word after the fixed header is the encoder version.
    offset = 8
    gapless = int.from_bytes(header[-4:], "little")
    try:
        for _ in range(frames):
            offset = _sv7_frame_end(stream, start, limit, offset)
        final_samples = _sv7_bits(stream, start, limit, offset, 11) or _SAMPLES_PER_FRAME
        offset += 11
        if final_samples > _SAMPLES_PER_FRAME:
            raise ApeStructureError(_SV7_READ_ONLY)
        if gapless >> 31:
            header_samples = ((gapless >> 20) & 0x7FF) or _SAMPLES_PER_FRAME
            if header_samples != final_samples:
                raise ApeStructureError(_SV7_READ_ONLY)
            if final_samples + _SV7_SYNTHESIS_DELAY >= _SAMPLES_PER_FRAME:
                offset = _sv7_frame_end(stream, start, limit, offset)
        padding = limit - offset
        if padding >= 32 or (padding and _sv7_bits(stream, start, limit, offset, padding)):
            raise ApeStructureError(_SV7_READ_ONLY)
    except ApeStructureError:
        return PacketStructure(
            0, min(layout.audio_end - layout.audio_start, 8 * frames + 48), _SV7_READ_ONLY
        )
    return PacketStructure(frames, min(layout.audio_end - layout.audio_start, 8 * frames + 48))


def _uint(data: bytes, offset: int) -> tuple[int, int]:
    number = 0
    for pos in range(offset, min(len(data), offset + 9)):
        byte = data[pos]
        number = (number << 7) | (byte & 0x7F)
        if byte < 0x80:
            return number, pos + 1
    raise ApeStructureError("A Musepack SV8 size or sample count is unterminated.")


def _stream_header(payload: bytes) -> tuple[int, int]:
    if len(payload) < 9 or payload[4] != 8:
        raise ApeStructureError("The Musepack SV8 stream header is invalid.")
    expected = int.from_bytes(payload[:4], "big")
    if not expected or zlib.crc32(payload[4:]) != expected:
        raise ApeStructureError("The Musepack SV8 stream header checksum does not match.")
    samples, offset = _uint(payload, 5)
    skip, offset = _uint(payload, offset)
    if offset + 2 > len(payload) or payload[offset] >> 5 > 3 or (samples and skip >= samples):
        raise ApeStructureError("The Musepack SV8 sample information is invalid.")
    frames_per_packet = 4 ** (payload[offset + 1] & 7)
    return samples, frames_per_packet * _SAMPLES_PER_FRAME


def _validate(
    stream: BinaryIO, layout: ApeLayout, *, verify_sv7_frames: bool = True
) -> PacketStructure:
    stream.seek(layout.audio_start)
    magic = stream.read(4)
    if magic[:3] == b"MP+" and len(magic) == 4 and magic[3] & 0x0F == 7:
        return _validate_sv7(stream, layout, magic[3], verify_frames=verify_sv7_frames)
    if magic != b"MPCK":
        raise ApeStructureError("The file has no Musepack SV7 or SV8 signature.")

    cursor = layout.audio_start + 4
    bytes_read = 4
    audio_packets = 0
    geometry: tuple[int, int] | None = None
    replaygain = False
    for _ in range(_MAX_PACKETS):
        stream.seek(cursor)
        head = stream.read(min(11, layout.audio_end - cursor))
        bytes_read += len(head)
        key = head[:2]
        if len(key) != 2 or any(not 65 <= byte <= 90 for byte in key):
            raise ApeStructureError("The Musepack SV8 packet key or end marker is missing.")
        size, header_size = _uint(head, 2)
        end = cursor + size
        if size < header_size or end > layout.audio_end:
            raise ApeStructureError("A Musepack SV8 packet extends outside the audio data.")
        if key in {b"SH", b"RG"}:
            data_size = size - header_size
            if data_size > _HEADER_LIMIT or audio_packets:
                raise ApeStructureError(
                    "A Musepack SV8 header packet is too large or out of place."
                )
            stream.seek(cursor + header_size)
            payload = stream.read(data_size)
            bytes_read += len(payload)
            if len(payload) != data_size:
                raise ApeStructureError("A Musepack SV8 header packet is cut short.")
            if key == b"SH" and geometry is None:
                geometry = _stream_header(payload)
            elif key == b"RG" and not replaygain and len(payload) >= 9 and payload[0] == 1:
                replaygain = True
            else:
                raise ApeStructureError("A Musepack SV8 header packet is duplicated or invalid.")
        elif key == b"AP":
            if geometry is None or not replaygain or size == header_size:
                raise ApeStructureError("A Musepack SV8 audio packet or its header is incomplete.")
            audio_packets += 1
        elif key == b"SE":
            if (
                size != header_size
                or end != layout.audio_end
                or not audio_packets
                or geometry is None
            ):
                raise ApeStructureError("The Musepack SV8 stream does not end at its end marker.")
            if geometry[0] > audio_packets * geometry[1]:
                raise ApeStructureError(
                    "The Musepack SV8 packets cannot contain the declared samples."
                )
            return PacketStructure(audio_packets, bytes_read)
        cursor = end
    raise ApeStructureError("Too many Musepack SV8 packets to verify safely.")


BACKEND = ApeTaggedBackend(
    "Musepack",
    ".mpc",
    cast(Any, Musepack),
    _validate,
    inspect_audio=partial(_validate, verify_sv7_frames=False),
).backend()
