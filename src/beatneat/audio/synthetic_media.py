"""Small synthetic media files for tests and the writable UAT sandbox (0.7.41).

Each builder writes a structurally valid file of one supported container from byte templates,
without an encoder: FLAC with verbatim (uncompressed) subframes and a correct STREAMINFO MD5,
which any decoder plays; an Ogg Vorbis, APE or WMA container whose headers, pages, objects and
tags are exact but whose codec payload is a deterministic placeholder (Mutagen and the integrity
audit read them; a decoder would not). Nothing here touches existing files: every builder refuses
an existing destination.
"""

from __future__ import annotations

import hashlib
import io
import math
import struct
import uuid
import zlib
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final, cast

from mutagen import id3
from mutagen.apev2 import BINARY, APEv2, APEValue

from beatneat.audio.flac_media import _crc8, _crc16

_BITSWAP = bytes(sum(((value >> bit) & 1) << (7 - bit) for bit in range(8)) for value in range(256))
_FLAC_SAMPLE_RATE_CODES = {
    88_200: 1,
    176_400: 2,
    192_000: 3,
    8_000: 4,
    16_000: 5,
    22_050: 6,
    24_000: 7,
    32_000: 8,
    44_100: 9,
    48_000: 10,
    96_000: 11,
}

type Comments = Mapping[str, str | Sequence[str]]


def _new_file(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(data)
    return path


def _comment_items(comments: Comments) -> list[tuple[str, str]]:
    items: list[tuple[str, str]] = []
    for key, value in comments.items():
        for text in [value] if isinstance(value, str) else value:
            items.append((key, text))
    return items


def vorbis_comment_block(comments: Comments, *, vendor: str = "MP3 Cleaner synthetic") -> bytes:
    """A Vorbis comment structure (without the Ogg packet type or framing bit)."""

    items = _comment_items(comments)
    data = struct.pack("<I", len(vendor.encode())) + vendor.encode()
    data += struct.pack("<I", len(items))
    for key, value in items:
        entry = f"{key}={value}".encode()
        data += struct.pack("<I", len(entry)) + entry
    return data


def picture_block(data: bytes, mime_type: str, *, description: str = "", kind: int = 3) -> bytes:
    """A FLAC PICTURE structure (the METADATA_BLOCK_PICTURE payload)."""

    mime = mime_type.encode("ascii")
    desc = description.encode("utf-8")
    return (
        struct.pack(">II", kind, len(mime))
        + mime
        + struct.pack(">I", len(desc))
        + desc
        + struct.pack(">IIIII", 0, 0, 0, 0, len(data))
        + data
    )


def sine_samples(
    *, seconds: float, sample_rate: int, channels: int, frequency: float = 440.0
) -> list[list[int]]:
    """Deterministic 16-bit sine samples, one list per channel."""

    count = int(seconds * sample_rate)
    wave = [
        int(12_000 * math.sin(2 * math.pi * frequency * index / sample_rate))
        for index in range(count)
    ]
    return [wave if channel == 0 else [value // 2 for value in wave] for channel in range(channels)]


# ---------------------------------------------------------------------------------------------
# FLAC


def flac_bytes(
    *,
    comments: Comments | None = None,
    seconds: float = 1.0,
    sample_rate: int = 8_000,
    channels: int = 1,
    blocksize: int = 1_024,
    picture: tuple[bytes, str] | None = None,
    padding: int = 256,
) -> bytes:
    """A decodable 16-bit FLAC stream with verbatim subframes and a correct STREAMINFO MD5."""

    if sample_rate not in _FLAC_SAMPLE_RATE_CODES or not 1 <= channels <= 2:
        raise ValueError("Unsupported synthetic FLAC layout.")
    if blocksize != 1_024:
        raise ValueError("Synthetic FLAC uses 1,024-sample blocks.")
    samples = sine_samples(seconds=seconds, sample_rate=sample_rate, channels=channels)
    total = len(samples[0])
    frames: list[bytes] = []
    md5 = hashlib.md5(usedforsecurity=False)
    for frame_number, start in enumerate(range(0, total, blocksize)):
        block = [channel[start : start + blocksize] for channel in samples]
        size = len(block[0])
        header = bytearray(b"\xff\xf8")
        if size == blocksize:
            code_bytes = b""
            header.append((10 << 4) | _FLAC_SAMPLE_RATE_CODES[sample_rate])
        else:
            code_bytes = struct.pack(">H", size - 1)
            header.append((7 << 4) | _FLAC_SAMPLE_RATE_CODES[sample_rate])
        header.append(((channels - 1) << 4) | (4 << 1))
        header += _utf8(frame_number) + code_bytes
        header.append(_crc8(bytes(header)))
        body = bytearray(header)
        for channel in block:
            body.append(0x02)  # VERBATIM subframe, no wasted bits
            body += struct.pack(f">{size}h", *channel)
        body += struct.pack(">H", _crc16(bytes(body)))
        frames.append(bytes(body))
        interleaved = [value for group in zip(*block, strict=True) for value in group]
        md5.update(struct.pack(f"<{len(interleaved)}h", *interleaved))
    frame_sizes = [len(frame) for frame in frames]
    streaminfo = struct.pack(">HH", blocksize, blocksize)
    streaminfo += min(frame_sizes).to_bytes(3, "big") + max(frame_sizes).to_bytes(3, "big")
    packed = (sample_rate << 44) | ((channels - 1) << 41) | (15 << 36) | total
    streaminfo += packed.to_bytes(8, "big") + md5.digest()
    blocks: list[tuple[int, bytes]] = [(0, streaminfo)]
    if comments is not None:
        blocks.append((4, vorbis_comment_block(comments)))
    if picture is not None:
        blocks.append((6, picture_block(picture[0], picture[1], description="Front cover")))
    blocks.append((1, b"\x00" * padding))
    metadata = bytearray(b"fLaC")
    for index, (kind, payload) in enumerate(blocks):
        last = 0x80 if index == len(blocks) - 1 else 0
        metadata.append(last | kind)
        metadata += len(payload).to_bytes(3, "big") + payload
    return bytes(metadata) + b"".join(frames)


def write_flac(path: Path, **options: object) -> Path:
    return _new_file(path, flac_bytes(**options))  # type: ignore[arg-type]


def _utf8(value: int) -> bytes:
    if value < 0x80:
        return bytes([value])
    for count in range(1, 6):
        if value < 1 << (6 * count + 6 - count):
            break
    lead = (0xFF << (7 - count)) & 0xFF
    data = bytearray([lead | (value >> (6 * count))])
    for index in range(count - 1, -1, -1):
        data.append(0x80 | ((value >> (6 * index)) & 0x3F))
    return bytes(data)


# ---------------------------------------------------------------------------------------------
# Ogg Vorbis


def ogg_page(
    packets_data: bytes,
    lacing: bytes,
    *,
    serial: int,
    sequence: int,
    granule: int,
    flags: int = 0,
) -> bytes:
    header = struct.pack("<4sBBqIIIB", b"OggS", 0, flags, granule, serial, sequence, 0, len(lacing))
    page = header + lacing + packets_data
    crc = (~zlib.crc32(page.translate(_BITSWAP), -1)) & 0xFFFFFFFF
    return page[:22] + struct.pack(">I", crc).translate(_BITSWAP) + page[26:]


def _lacing(packet: bytes, *, complete: bool = True) -> bytes:
    full, rest = divmod(len(packet), 255)
    return bytes([255] * full + ([rest] if complete else []))


def ogg_vorbis_bytes(
    *,
    comments: Comments | None = None,
    seconds: float = 1.0,
    sample_rate: int = 44_100,
    channels: int = 2,
    nominal_bitrate: int = 96_000,
    serial: int = 0x5EED,
    audio_pages: int = 4,
    end_of_stream: bool = True,
    stray_after_comment: bytes = b"",
) -> bytes:
    """An Ogg Vorbis container with exact headers and placeholder audio packets.

    ``stray_after_comment`` puts the setup packet on its own page and those bytes between the
    comment page and it (as three library files have).
    """

    identification = (
        b"\x01vorbis"
        + struct.pack("<IBIiii", 0, channels, sample_rate, 0, nominal_bitrate, 0)
        + bytes([0xB8, 0x01])
    )
    comment = b"\x03vorbis" + vorbis_comment_block(comments or {}) + b"\x01"
    setup = b"\x05vorbis" + bytes(range(64)) + b"\x01"
    pages = [
        ogg_page(
            identification,
            _lacing(identification),
            serial=serial,
            sequence=0,
            granule=0,
            flags=0x02,
        ),
    ]
    if stray_after_comment:
        pages += [
            ogg_page(comment, _lacing(comment), serial=serial, sequence=1, granule=0),
            stray_after_comment,
            ogg_page(setup, _lacing(setup), serial=serial, sequence=2, granule=0),
        ]
    else:
        pages.append(
            ogg_page(
                comment + setup,
                _lacing(comment) + _lacing(setup),
                serial=serial,
                sequence=1,
                granule=0,
            )
        )
    first_audio_sequence = 3 if stray_after_comment else 2
    total = int(seconds * sample_rate)
    for index in range(audio_pages):
        packet = bytes([(index * 2) & 0xFE]) + hashlib.sha256(bytes([index])).digest() * 8
        granule = total * (index + 1) // audio_pages
        last = index == audio_pages - 1
        pages.append(
            ogg_page(
                packet,
                _lacing(packet),
                serial=serial,
                sequence=first_audio_sequence + index,
                granule=granule,
                flags=0x04 if last and end_of_stream else 0,
            )
        )
    return b"".join(pages)


def write_ogg_vorbis(path: Path, **options: object) -> Path:
    return _new_file(path, ogg_vorbis_bytes(**options))  # type: ignore[arg-type]


# ---------------------------------------------------------------------------------------------
# Ogg Opus


def write_ogg_opus(
    path: Path,
    *,
    comments: Comments,
    audio_seconds: int = 3,
    output_gain: int = 0,
    comment_extra: bytes = b"",
) -> Path:
    """One Ogg Opus stream with decodable 20 ms silence packets."""
    if not 1 <= audio_seconds <= 30:
        raise ValueError("The synthetic Opus duration must be between 1 and 30 seconds.")
    serial = 0x5EED
    pre_skip = 312
    head = struct.pack("<8sBBHIhB", b"OpusHead", 1, 1, pre_skip, 48_000, output_gain, 0)
    tags = b"OpusTags" + vorbis_comment_block(comments) + comment_extra
    pages = [ogg_page(head, _lacing(head), serial=serial, sequence=0, granule=0, flags=2)]
    lacing = _lacing(tags)
    for start in range(0, len(lacing), 255):
        part = lacing[start : start + 255]
        offset = start * 255
        pages.append(
            ogg_page(
                tags[offset : offset + sum(part)],
                part,
                serial=serial,
                sequence=len(pages),
                granule=0 if part[-1] < 255 else -1,
                flags=1 if start else 0,
            )
        )
    silence = b"\xf8\xff\xfe"
    for second in range(1, audio_seconds + 1):
        pages.append(
            ogg_page(
                silence * 50,
                bytes([len(silence)]) * 50,
                serial=serial,
                sequence=len(pages),
                granule=second * 48_000,
                flags=4 if second == audio_seconds else 0,
            )
        )
    return _new_file(path, b"".join(pages))


# MPEG audio (MP2 / MP3 frames)


def mpeg_frames(*, layer: int = 2, frames: int = 120, kbps: int = 128) -> bytes:
    """Consecutive MPEG-1 44.1 kHz stereo frames with all-zero bodies (silence for Layer II)."""

    tables = {
        2: (32, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384),
        3: (32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320),
    }
    if layer not in tables or kbps not in tables[layer]:
        raise ValueError("Unsupported synthetic MPEG frame layout.")
    layer_bits = {2: 0b10, 3: 0b01}[layer]
    header = bytes(
        [
            0xFF,
            0xE0 | (0b11 << 3) | (layer_bits << 1) | 0x01,
            (tables[layer].index(kbps) + 1) << 4,
            0x04,
        ]
    )
    length = 144 * kbps * 1000 // 44_100
    return (header + b"\x00" * (length - 4)) * frames


def write_mp2(
    path: Path,
    *,
    layer: int = 2,
    frames: int = 120,
    tags: Mapping[str, str] | None = None,
) -> Path:
    """An MPEG audio stream (Layer II by default) with an optional ID3v2.3 tag."""

    _new_file(path, mpeg_frames(layer=layer, frames=frames))
    if tags:
        frames_by_key = {
            "title": "TIT2",
            "artist": "TPE1",
            "album_artist": "TPE2",
            "album": "TALB",
            "track": "TRCK",
            "genre": "TCON",
        }
        tag = cast(Any, id3.ID3)()
        for key, value in tags.items():
            if key in frames_by_key:
                tag.add(getattr(id3, frames_by_key[key])(encoding=3, text=[value]))
            else:
                tag.add(cast(Any, id3.TXXX)(encoding=3, desc=key, text=[value]))
        tag.save(path, v2_version=3)
    return path


# ---------------------------------------------------------------------------------------------
# Monkey's Audio


def ape_bytes(
    *, seconds: float = 3.0, sample_rate: int = 44_100, frame_bytes: int = 4_096
) -> bytes:
    """A version 3.99 Monkey's Audio container (descriptor, header, seek table, WAV header and
    placeholder frame data) whose header declares exactly the bytes present."""

    blocks_per_frame = 73_728
    total_blocks = int(seconds * sample_rate)
    total_frames = max(1, -(-total_blocks // blocks_per_frame))
    final_frame_blocks = total_blocks - (total_frames - 1) * blocks_per_frame
    seek_table_bytes = 4 * total_frames
    wav_header = (
        b"RIFF"
        + struct.pack("<I", 36 + total_blocks * 4)
        + b"WAVEfmt "
        + struct.pack("<IHHIIHH", 16, 1, 2, sample_rate, sample_rate * 4, 4, 16)
        + b"data"
        + struct.pack("<I", total_blocks * 4)
    )
    frame_data = b"".join(
        hashlib.sha256(bytes([index % 256, index // 256])).digest() * (frame_bytes // 32)
        for index in range(total_frames)
    )
    descriptor = b"MAC " + struct.pack(
        "<HHIIIIIII",
        3990,
        0,
        52,
        24,
        seek_table_bytes,
        len(wav_header),
        len(frame_data),
        0,
        0,
    )
    descriptor += hashlib.md5(frame_data, usedforsecurity=False).digest()
    header = struct.pack(
        "<HHIIIHHI", 2000, 0, blocks_per_frame, final_frame_blocks, total_frames, 16, 2, sample_rate
    )
    first_frame = 52 + 24 + seek_table_bytes + len(wav_header)
    seek_table = b"".join(
        struct.pack("<I", first_frame + index * frame_bytes) for index in range(total_frames)
    )
    return descriptor + header + seek_table + wav_header + frame_data


def write_ape(
    path: Path,
    *,
    tags: Mapping[str, str] | None = None,
    cover: tuple[bytes, str] | None = None,
    id3v1: bool = False,
    **options: float,
) -> Path:
    """A Monkey's Audio file with an optional APEv2 tag, front cover and ID3v1 trailer."""

    _new_file(path, ape_bytes(**options))  # type: ignore[arg-type]
    if tags or cover:
        tag = cast(Any, APEv2)()
        for key, value in (tags or {}).items():
            tag[key] = value
        if cover is not None:
            data, name = cover
            tag["Cover Art (Front)"] = cast(Any, APEValue)(name.encode() + b"\x00" + data, BINARY)
        tag.save(path)
    if id3v1:
        trailer = b"TAG" + b"Synthetic ID3v1 title".ljust(30, b"\x00") + b"\x00" * 94 + b"\xff"
        with path.open("ab") as stream:
            stream.write(trailer)
    return path


# ---------------------------------------------------------------------------------------------
# WMA (ASF)


def _asf_guid(text: str) -> bytes:
    return uuid.UUID(text).bytes_le


def _asf_object(guid: bytes, payload: bytes) -> bytes:
    return guid + struct.pack("<Q", 24 + len(payload)) + payload


def _utf16z(text: str) -> bytes:
    return text.encode("utf-16-le") + b"\x00\x00"


def asf_bytes(
    *,
    tags: Mapping[str, str] | None = None,
    seconds: float = 3.0,
    sample_rate: int = 44_100,
    channels: int = 2,
    bitrate: int = 128_000,
    packets: int = 8,
    packet_size: int = 3_200,
    video: bool = False,
    drm: bool = False,
) -> bytes:
    """An ASF (WMA) container with exact header objects, the given text attributes and
    placeholder audio packets in its Data Object."""

    tags = dict(tags or {})
    file_id = uuid.UUID("6d703363-6c65-616e-6572-2d7377746100").bytes_le
    packet_data = b"".join(
        hashlib.sha256(index.to_bytes(4, "big")).digest() * (packet_size // 32)
        for index in range(packets)
    )
    data_object = _asf_object(
        _asf_guid("75B22636-668E-11CF-A6D9-00AA0062CE6C"),
        file_id + struct.pack("<QH", packets, 0x0101) + packet_data,
    )
    wave_format = struct.pack(
        "<HHIIHHH", 0x0161, channels, sample_rate, bitrate // 8, packet_size, 16, 10
    ) + bytes(10)
    stream_kind = (
        "BC19EFC0-5B4D-11CF-A8FD-00805F5C442B" if video else "F8699E40-5B4D-11CF-A8FD-00805F5C442B"
    )
    stream_properties = _asf_object(
        _asf_guid("B7DC0791-A9B7-11CF-8EE6-00C00C205365"),
        _asf_guid(stream_kind)
        + _asf_guid("20FB5700-5B55-11CF-A8FD-00805F5C442B")
        + struct.pack("<QIIHI", 0, len(wave_format), 0, 1, 0)
        + wave_format,
    )
    content = [_utf16z(tags.pop(name)) if name in tags else b"" for name in ("Title", "Author")]
    content_description = _asf_object(
        _asf_guid("75B22633-668E-11CF-A6D9-00AA0062CE6C"),
        struct.pack("<HHHHH", len(content[0]), len(content[1]), 0, 0, 0) + b"".join(content),
    )
    extended = struct.pack("<H", len(tags))
    for name, value in tags.items():
        encoded_name = _utf16z(name)
        encoded_value = _utf16z(value)
        extended += struct.pack("<H", len(encoded_name)) + encoded_name
        extended += struct.pack("<HH", 0, len(encoded_value)) + encoded_value
    extended_description = _asf_object(_asf_guid("D2D0A440-E307-11D2-97F0-00A0C95EA850"), extended)
    preroll_ms = 3_000

    def header(file_size: int) -> bytes:
        file_properties = _asf_object(
            _asf_guid("8CABDCA1-A947-11CF-8EE4-00C00C205365"),
            file_id
            + struct.pack(
                "<QQQQQQIIII",
                file_size,
                0,
                packets,
                int((seconds + preroll_ms / 1000) * 10_000_000),
                int(seconds * 10_000_000),
                preroll_ms,
                0x02,
                packet_size,
                packet_size,
                bitrate,
            ),
        )
        children = file_properties + stream_properties + content_description + extended_description
        if drm:
            children += _asf_object(
                _asf_guid("2211B3FB-BD23-11D2-B4B7-00A0C955FC6E"), struct.pack("<IIII", 0, 0, 0, 0)
            )
        return (
            _asf_guid("75B22630-668E-11CF-A6D9-00AA0062CE6C")
            + struct.pack("<QI", 30 + len(children), 5 if drm else 4)
            + b"\x01\x02"
            + children
        )

    size = len(header(0)) + len(data_object)
    return header(size) + data_object


def write_wma(path: Path, **options: Any) -> Path:
    return _new_file(path, asf_bytes(**options))


# ---------------------------------------------------------------------------------------------
# MP4/M4A (0.7.58): an AAC-LC track whose esds may declare no average bit rate, plain (samples in
# the moov sample tables) or fragmented (empty tables; samples in moof/traf/trun fragments, as
# YouTube DASH audio is stored). The payload is a deterministic placeholder: Mutagen and the
# integrity audit read the boxes; a decoder would not play it.


def _mp4_box(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I4s", 8 + len(payload), kind) + payload


def _mp4_full_box(kind: bytes, payload: bytes, *, version: int = 0, flags: int = 0) -> bytes:
    return _mp4_box(kind, bytes([version]) + flags.to_bytes(3, "big") + payload)


def _mp4_descriptor(tag: int, payload: bytes) -> bytes:
    if len(payload) >= 0x80:
        raise ValueError("Synthetic MP4 descriptors stay below 128 bytes.")
    return bytes([tag, len(payload)]) + payload


def _mp4_esds(*, avg_bitrate: int, max_bitrate: int, config: bytes) -> bytes:
    specific = _mp4_descriptor(0x05, config)
    decoder = _mp4_descriptor(
        0x04,
        bytes([0x40, 0x15]) + bytes(3) + struct.pack(">II", max_bitrate, avg_bitrate) + specific,
    )
    es = _mp4_descriptor(0x03, struct.pack(">HB", 1, 0) + decoder + _mp4_descriptor(0x06, b"\x02"))
    return _mp4_full_box(b"esds", es)


def _mp4_audio_entry(*, avg_bitrate: int, max_bitrate: int, config: bytes) -> bytes:
    entry = (
        bytes(6)
        + struct.pack(">H", 1)
        + bytes(8)
        + struct.pack(">HHHH", 2, 16, 0, 0)
        + struct.pack(">I", 44_100 << 16)
        + _mp4_esds(avg_bitrate=avg_bitrate, max_bitrate=max_bitrate, config=config)
    )
    return _mp4_box(b"mp4a", entry)


def mp4_aac_sample_sizes(*, seconds: float, kbps: int, frame_samples: int = 1024) -> list[int]:
    """Deterministic AAC frame sizes averaging ``kbps`` over ``seconds`` at 44.1 kHz."""

    frames = max(1, round(seconds * 44_100 / frame_samples))
    exact = kbps * 1000 / 8 * frame_samples / 44_100
    sizes: list[int] = []
    carried = 0.0
    for _index in range(frames):
        carried += exact
        size = int(carried)
        carried -= size
        sizes.append(size)
    return sizes


def mp4_aac_bytes(
    *,
    seconds: float = 3.0,
    kbps: int = 128,
    avg_bitrate: int | None = None,
    fragmented: bool = False,
    fragments: int = 3,
    media_header_duration: int | None = None,
    padding: int = 0,
    title: str | None = None,
    config: bytes = b"\x12\x10",
) -> bytes:
    """An M4A whose AAC track holds samples averaging ``kbps``.

    ``avg_bitrate`` is the esds average (default: the real rate; 0 as some encoders and DASH
    downloaders write it). ``fragmented`` keeps the moov sample tables empty and stores the
    samples in ``fragments`` moof/mdat pairs. ``media_header_duration`` overrides the mdhd
    duration in 44.1 kHz ticks (0: unknown). ``padding`` adds a ``free`` box of that many
    bytes inside moov, as embedded artwork would. ``title`` adds an ilst title. ``config`` is the
    AudioSpecificConfig (default: AAC LC, 44.1 kHz, two channels); the sample entry always says
    two channels, as FFmpeg before 7 and iTunes write it.
    """

    sizes = mp4_aac_sample_sizes(seconds=seconds, kbps=kbps)
    frame_ticks = 1024
    total_ticks = frame_ticks * len(sizes)
    declared = round(kbps * 1000) if avg_bitrate is None else avg_bitrate
    payload = bytes((index * 7 + 3) & 0xFF for index in range(sum(sizes)))
    duration = total_ticks if media_header_duration is None else media_header_duration
    matrix = struct.pack(">9I", 0x00010000, 0, 0, 0, 0x00010000, 0, 0, 0, 0x40000000)
    mvhd = _mp4_full_box(
        b"mvhd",
        struct.pack(">IIII", 0, 0, 44_100, duration)
        + struct.pack(">IH", 0x00010000, 0x0100)
        + bytes(10)
        + matrix
        + bytes(24)
        + struct.pack(">I", 2),
    )
    tkhd = _mp4_full_box(
        b"tkhd",
        struct.pack(">IIIII", 0, 0, 1, 0, duration)
        + bytes(8)
        + struct.pack(">HHHH", 0, 0, 0x0100, 0)
        + matrix
        + struct.pack(">II", 0, 0),
        flags=3,
    )
    mdhd = _mp4_full_box(b"mdhd", struct.pack(">IIIIHH", 0, 0, 44_100, duration, 0x55C4, 0))
    hdlr = _mp4_full_box(b"hdlr", bytes(4) + b"soun" + bytes(12) + b"SoundHandler\0")
    stsd = _mp4_full_box(
        b"stsd",
        struct.pack(">I", 1)
        + _mp4_audio_entry(
            avg_bitrate=declared, max_bitrate=max(declared, kbps * 1000), config=config
        ),
    )
    if fragmented:
        tables = (
            _mp4_full_box(b"stts", struct.pack(">I", 0))
            + _mp4_full_box(b"stsc", struct.pack(">I", 0))
            + _mp4_full_box(b"stsz", struct.pack(">II", 0, 0))
            + _mp4_full_box(b"stco", struct.pack(">I", 0))
        )
    else:
        tables = (
            _mp4_full_box(b"stts", struct.pack(">III", 1, len(sizes), frame_ticks))
            + _mp4_full_box(b"stsc", struct.pack(">IIII", 1, 1, len(sizes), 1))
            + _mp4_full_box(b"stsz", struct.pack(f">II{len(sizes)}I", 0, len(sizes), *sizes))
        )
    smhd = _mp4_full_box(b"smhd", bytes(4))
    dinf = _mp4_box(
        b"dinf",
        _mp4_full_box(b"dref", struct.pack(">I", 1) + _mp4_full_box(b"url ", b"", flags=1)),
    )
    udta = b""
    if title is not None:
        data = _mp4_box(b"data", struct.pack(">II", 1, 0) + title.encode("utf-8"))
        ilst = _mp4_box(b"ilst", _mp4_box(b"\xa9nam", data))
        meta_hdlr = _mp4_full_box(b"hdlr", bytes(4) + b"mdir" + b"appl" + bytes(9))
        udta = _mp4_box(b"udta", _mp4_full_box(b"meta", meta_hdlr + ilst))
    free = _mp4_box(b"free", bytes(padding)) if padding else b""
    mvex = (
        _mp4_box(b"mvex", _mp4_full_box(b"trex", struct.pack(">IIIII", 1, 1, frame_ticks, 0, 0)))
        if fragmented
        else b""
    )
    ftyp = _mp4_box(b"ftyp", b"M4A " + struct.pack(">I", 0) + b"M4A mp42isom")

    def moov(chunk_offset: int | None) -> bytes:
        stbl_tables = tables
        if chunk_offset is not None:
            stbl_tables += _mp4_full_box(b"stco", struct.pack(">II", 1, chunk_offset))
        minf = _mp4_box(b"minf", smhd + dinf + _mp4_box(b"stbl", stsd + stbl_tables))
        trak = _mp4_box(b"trak", tkhd + _mp4_box(b"mdia", mdhd + hdlr + minf))
        return _mp4_box(b"moov", mvhd + trak + mvex + udta + free)

    if not fragmented:
        head_size = len(ftyp) + len(moov(0))
        return ftyp + moov(head_size + 8) + _mp4_box(b"mdat", payload)
    body = b""
    count = max(1, min(fragments, len(sizes)))
    per = -(-len(sizes) // count)
    offset = 0
    for sequence, start in enumerate(range(0, len(sizes), per), start=1):
        chunk = sizes[start : start + per]
        data = payload[offset : offset + sum(chunk)]
        offset += len(data)
        body += _mp4_fragment(sequence, start * frame_ticks, chunk) + _mp4_box(b"mdat", data)
    return ftyp + moov(None) + body


def _mp4_fragment(sequence: int, decode_time: int, sizes: Sequence[int]) -> bytes:
    """One moof: tfhd (default-base-is-moof), tfdt and a trun with per-sample sizes."""

    def moof(data_offset: int) -> bytes:
        tfhd = _mp4_full_box(b"tfhd", struct.pack(">I", 1), flags=0x020000)
        tfdt = _mp4_full_box(b"tfdt", struct.pack(">I", decode_time))
        trun = _mp4_full_box(
            b"trun",
            struct.pack(f">Ii{len(sizes)}I", len(sizes), data_offset, *sizes),
            flags=0x000201,
        )
        mfhd = _mp4_full_box(b"mfhd", struct.pack(">I", sequence))
        return _mp4_box(b"moof", mfhd + _mp4_box(b"traf", tfhd + tfdt + trun))

    return moof(len(moof(0)) + 8)


def write_m4a(path: Path, **options: Any) -> Path:
    return _new_file(path, mp4_aac_bytes(**options))


# ---------------------------------------------------------------------------------------------
# ID3 chunks of RIFF/WAVE and DSDIFF files

_ID3_TEXT_FRAMES: Final = {
    "title": "TIT2",
    "artist": "TPE1",
    "album_artist": "TPE2",
    "album": "TALB",
    "track": "TRCK",
    "disc": "TPOS",
    "date": "TDRC",
    "genre": "TCON",
}


def id3_tag_bytes(tags: Mapping[str, str], *, cover: tuple[bytes, str] | None = None) -> bytes:
    """An ID3v2.3 tag of named fields (title, artist, album ...) and TXXX values."""

    tag = cast(Any, id3.ID3)()
    for key, value in tags.items():
        if key in _ID3_TEXT_FRAMES:
            tag.add(getattr(id3, _ID3_TEXT_FRAMES[key])(encoding=1, text=[value]))
        else:
            tag.add(cast(Any, id3.TXXX)(encoding=1, desc=key, text=[value]))
    if cover is not None:
        tag.add(
            cast(Any, id3.APIC)(
                encoding=1, mime=cover[1], type=3, desc="Front cover", data=cover[0]
            )
        )
    output = io.BytesIO()
    tag.save(output, v2_version=3)
    return output.getvalue()


def riff_chunk(name: bytes, data: bytes) -> bytes:
    """One little-endian RIFF chunk, padded to an even length."""

    return name + struct.pack("<I", len(data)) + data + (b"\0" if len(data) % 2 else b"")


def riff_info_list(info: Mapping[str, str]) -> bytes:
    """A ``LIST``/``INFO`` chunk of NUL-terminated UTF-8 texts."""

    entries = b"".join(
        riff_chunk(key.encode("ascii"), value.encode("utf-8") + b"\0")
        for key, value in info.items()
    )
    return riff_chunk(b"LIST", b"INFO" + entries)


def wav_bytes(
    *,
    seconds: float = 0.25,
    sample_rate: int = 8_000,
    channels: int = 1,
    info: Mapping[str, str] | None = None,
    tags: Mapping[str, str] | None = None,
    cover: tuple[bytes, str] | None = None,
    chunks: Sequence[tuple[bytes, bytes]] = (),
) -> bytes:
    """A 16-bit linear PCM RIFF/WAVE file of a decodable sine.

    ``info`` adds a ``LIST``/``INFO`` chunk before the samples and ``chunks`` adds other chunks
    there (an odd length is padded); ``tags`` or ``cover`` adds an ``id3 `` chunk after them.
    """

    samples = sine_samples(seconds=seconds, sample_rate=sample_rate, channels=channels)
    interleaved = [value for group in zip(*samples, strict=True) for value in group]
    pcm = struct.pack(f"<{len(interleaved)}h", *interleaved)
    align = 2 * channels
    body = b"WAVE" + riff_chunk(
        b"fmt ", struct.pack("<HHIIHH", 1, channels, sample_rate, sample_rate * align, align, 16)
    )
    if info is not None:
        body += riff_info_list(info)
    body += b"".join(riff_chunk(name, data) for name, data in chunks)
    body += riff_chunk(b"data", pcm)
    if tags is not None or cover is not None:
        body += riff_chunk(b"id3 ", id3_tag_bytes(tags or {}, cover=cover))
    return b"RIFF" + struct.pack("<I", len(body)) + body


def write_wav(path: Path, **options: Any) -> Path:
    return _new_file(path, wav_bytes(**options))


DSD64_RATE: Final = 2_822_400


def _dff_chunk(name: bytes, data: bytes) -> bytes:
    return name + struct.pack(">Q", len(data)) + data + (b"\0" if len(data) % 2 else b"")


def dsd_tone(*, seconds: float, rate: int = DSD64_RATE, frequency: int = 441) -> bytes:
    """A first-order pulse-density modulated sine, most significant bit first."""

    period = rate // frequency
    cycle = bytearray(period // 8)
    error = 0.0
    for index in range(period):
        error += 0.5 + 0.35 * math.sin(index / period * math.tau)
        if error >= 1:
            error -= 1
            cycle[index // 8] |= 0x80 >> (index % 8)
    count = int(rate * seconds) // 8
    return (bytes(cycle) * (count // len(cycle) + 1))[:count]


def dff_bytes(
    *,
    seconds: float = 0.25,
    channels: int = 2,
    tags: Mapping[str, str] | None = None,
    cover: tuple[bytes, str] | None = None,
    native: Mapping[str, str] | None = None,
    compression: bytes = b"DSD ",
) -> bytes:
    """A DSDIFF 1.5 file of uncompressed DSD64 channels (or a DST placeholder).

    ``native`` adds an edited-master ``DIIN`` chunk (``artist``, ``title``) before the sound
    data; ``tags`` or ``cover`` adds an ``ID3 `` chunk after it.
    """

    identifiers = {1: (b"C   ",), 2: (b"SLFT", b"SRGT")}.get(
        channels, tuple(f"C{index:03d}".encode("ascii") for index in range(channels))
    )
    name = b"not compressed" if compression == b"DSD " else b"DST Encoded"
    properties = b"SND " + b"".join(
        (
            _dff_chunk(b"FS  ", struct.pack(">I", DSD64_RATE)),
            _dff_chunk(b"CHNL", struct.pack(">H", channels) + b"".join(identifiers)),
            _dff_chunk(b"CMPR", compression + bytes([len(name)]) + name + b"\0"),
            _dff_chunk(b"ABSS", struct.pack(">HBBI", 0, 0, 0, 0)),
        )
    )
    body = b"DSD " + _dff_chunk(b"FVER", struct.pack(">I", 0x01050000))
    body += _dff_chunk(b"PROP", properties)
    if native is not None:
        items = b""
        for key, label in (("artist", b"DIAR"), ("title", b"DITI")):
            if key in native:
                text = native[key].encode("ascii")
                items += _dff_chunk(label, struct.pack(">I", len(text)) + text)
        body += _dff_chunk(b"DIIN", items)
    if compression == b"DSD ":
        channel_bytes = dsd_tone(seconds=seconds)
        interleaved = bytearray(len(channel_bytes) * channels)
        for channel in range(channels):
            interleaved[channel::channels] = channel_bytes
        body += _dff_chunk(b"DSD ", bytes(interleaved))
    else:
        frames = int(seconds * 75)
        info = _dff_chunk(b"FRTE", struct.pack(">IH", frames, 75))
        body += _dff_chunk(
            b"DST ", info + b"".join(_dff_chunk(b"DSTF", b"\x00" * 64) for _ in range(frames))
        )
    if tags is not None or cover is not None:
        body += _dff_chunk(b"ID3 ", id3_tag_bytes(tags or {}, cover=cover))
    return b"FRM8" + struct.pack(">Q", len(body)) + body


def write_dff(path: Path, **options: Any) -> Path:
    return _new_file(path, dff_bytes(**options))


# -- Matroska and WebM (0.8.62) --------------------------------------------------------------------

type MatroskaSimple = tuple[str, str] | tuple[str, str, str, bool]


def _mkv(element_id: int, data: bytes, *, size_length: int | None = None) -> bytes:
    from beatneat.audio import ebml

    return ebml.element(element_id, data, size_length=size_length)


def _mkv_uint(element_id: int, value: int, *, width: int | None = None) -> bytes:
    from beatneat.audio import ebml

    return _mkv(element_id, ebml.encode_uint(value, width))


def _mkv_master(element_id: int, parts: Sequence[bytes], *, crc: bool = False) -> bytes:
    from beatneat.audio import ebml

    return ebml.master(element_id, parts, with_crc=crc)


def matroska_tag(
    simple: Sequence[MatroskaSimple],
    *,
    level: int | None = None,
    track_uid: int | None = None,
    target_type: str | None = None,
) -> bytes:
    """One Tag: ``level`` None leaves TargetTypeValue out (FFmpeg's layout: 50 by default)."""

    targets: list[bytes] = []
    if level is not None:
        targets.append(_mkv_uint(0x68CA, level))
    if target_type is not None:
        targets.append(_mkv(0x63CA, target_type.encode("ascii")))
    if track_uid is not None:
        targets.append(_mkv_uint(0x63C5, track_uid))
    parts = [_mkv_master(0x63C0, targets)]
    for entry in simple:
        name, value = entry[0], entry[1]
        language, default = (entry[2], entry[3]) if len(entry) == 4 else ("und", True)
        parts.append(
            _mkv_master(
                0x67C8,
                (
                    _mkv(0x45A3, name.encode("utf-8")),
                    _mkv(0x447A, language.encode("ascii")),
                    _mkv_uint(0x4484, 1 if default else 0),
                    _mkv(0x4487, value.encode("utf-8")),
                ),
            )
        )
    return _mkv_master(0x7373, parts)


def _mkv_block(track: int, timecode: int, frames: Sequence[bytes], lacing: str | None) -> bytes:
    from beatneat.audio import ebml

    head = bytes((0x80 | track,)) + struct.pack(">h", timecode)
    if lacing is None or len(frames) == 1:
        return _mkv(0xA3, head + bytes((0x80,)) + b"".join(frames))
    count = bytes((len(frames) - 1,))
    if lacing == "xiph":
        sizes = b"".join(
            b"\xff" * (len(frame) // 255) + bytes((len(frame) % 255,)) for frame in frames[:-1]
        )
        return _mkv(0xA3, head + bytes((0x82,)) + count + sizes + b"".join(frames))
    if lacing == "fixed":
        return _mkv(0xA3, head + bytes((0x84,)) + count + b"".join(frames))
    # EBML lacing: the first size as a size VINT, then signed differences.
    laced = ebml.encode_size(len(frames[0]))
    previous = len(frames[0])
    for frame in frames[1:-1]:
        difference = len(frame) - previous
        width = 1
        while not -(2 ** (7 * width - 1)) + 1 <= difference <= 2 ** (7 * width - 1) - 1:
            width += 1
        laced += ebml.encode_size(difference + 2 ** (7 * width - 1) - 1, width)
        previous = len(frame)
    return _mkv(0xA3, head + bytes((0x86,)) + count + laced + b"".join(frames))


def matroska_bytes(
    *,
    doc_type: str = "matroska",
    seconds: float = 1.0,
    sample_rate: int = 8_000,
    channels: int = 1,
    title: str | None = None,
    muxing_app: str = "MP3 Cleaner synthetic",
    tags: Sequence[bytes] = (),
    attachments: Sequence[tuple[str, str, bytes]] = (),
    seek_head: bool = True,
    cues: bool = True,
    crc: bool = False,
    void_after_seek_head: int = 0,
    void_after_tags: int = 0,
    tags_at_end: bool = False,
    clusters: int = 2,
    unknown_size_clusters: bool = False,
    unknown_size_segment: bool = False,
    encrypted: bool = False,
    cluster_positions: bool = False,
    duration_ms: float | None = None,
    tail: bytes = b"",
    lacing: str | None = None,
    video: bool = False,
    second_audio: bool = False,
    chapters: bool = False,
    unknown_element: bool = False,
    duration: bool = True,
    subtitle: bool = False,
) -> bytes:
    """A Matroska or WebM file of 16-bit PCM (``A_PCM/INT/LIT``) any decoder plays.

    ``tags`` are stored Tag elements (``matroska_tag``). The SeekHead names every element it
    can, with eight-byte positions; the Cues name each Cluster. ``crc`` gives every top-level
    element a CRC-32 (as FFmpeg writes them); ``lacing`` stores two frames per block
    (``xiph``, ``ebml`` or ``fixed``). ``video`` and ``subtitle`` (0.8.62) add an empty video
    track and an empty text subtitle track (``S_TEXT/UTF8``) after the audio.
    """

    from beatneat.audio import ebml

    track_uid = 0x1234_5678
    samples = sine_samples(seconds=seconds, sample_rate=sample_rate, channels=channels)
    pcm = b"".join(struct.pack(f"<{channels}h", *frame) for frame in zip(*samples, strict=True))
    header = _mkv_master(
        0x1A45DFA3,
        (
            _mkv_uint(0x4286, 1),
            _mkv_uint(0x42F7, 1),
            _mkv_uint(0x42F2, 4),
            _mkv_uint(0x42F3, 8),
            _mkv(0x4282, doc_type.encode("ascii")),
            _mkv_uint(0x4287, 4 if doc_type == "matroska" else 2),
            _mkv_uint(0x4285, 2),
        ),
    )
    info_parts = [_mkv_uint(0x2AD7B1, 1_000_000)]
    if title is not None:
        info_parts.append(_mkv(0x7BA9, title.encode("utf-8")))
    info_parts += [
        _mkv(0x4D80, muxing_app.encode("utf-8")),
        _mkv(0x5741, muxing_app.encode("utf-8")),
    ]
    if duration:
        value = seconds * 1000.0 if duration_ms is None else duration_ms
        info_parts.append(_mkv(0x4489, struct.pack(">d", value)))
    info = _mkv_master(0x1549A966, info_parts, crc=crc)

    def audio_track(number: int, uid: int) -> bytes:
        # ``encrypted``: a ContentEncodings element of type 1 (encryption) on the first track.
        encodings = (
            [_mkv_master(0x6D80, (_mkv_master(0x6240, (_mkv_uint(0x5033, 1),)),))]
            if encrypted and number == 1
            else []
        )
        return _mkv_master(
            0xAE,
            (
                _mkv_uint(0xD7, number),
                _mkv_uint(0x73C5, uid),
                _mkv_uint(0x83, 2),
                *encodings,
                _mkv(0x86, b"A_PCM/INT/LIT"),
                _mkv_master(
                    0xE1,
                    (
                        _mkv(0xB5, struct.pack(">d", float(sample_rate))),
                        _mkv_uint(0x9F, channels),
                        _mkv_uint(0x6264, 16),
                    ),
                ),
            ),
        )

    entries = [audio_track(1, track_uid)]
    if second_audio:
        entries.append(audio_track(2, track_uid + 1))
    if video:
        entries.append(
            _mkv_master(
                0xAE,
                (
                    _mkv_uint(0xD7, len(entries) + 1),
                    _mkv_uint(0x73C5, track_uid + 7),
                    _mkv_uint(0x83, 1),
                    _mkv(0x86, b"V_UNCOMPRESSED"),
                ),
            )
        )
    if subtitle:
        entries.append(
            _mkv_master(
                0xAE,
                (
                    _mkv_uint(0xD7, len(entries) + 1),
                    _mkv_uint(0x73C5, track_uid + 11),
                    _mkv_uint(0x83, 0x11),
                    _mkv(0x86, b"S_TEXT/UTF8"),
                ),
            )
        )
    tracks = _mkv_master(0x1654AE6B, entries, crc=crc)
    front: list[tuple[int, bytes]] = [(0x1549A966, info), (0x1654AE6B, tracks)]
    if chapters:
        atom = _mkv_master(
            0xB6,
            (
                _mkv_uint(0x73C4, 77),
                _mkv_uint(0x91, 0),
                _mkv_master(0x80, (_mkv(0x85, b"Opening"), _mkv(0x437C, b"eng"))),
            ),
        )
        edition = _mkv_master(0x45B9, (_mkv_uint(0x45BC, 5), atom))
        front.append((0x1043A770, _mkv_master(0x1043A770, (edition,), crc=crc)))
    if attachments:
        files = [
            _mkv_master(
                0x61A7,
                (
                    _mkv(0x466E, name.encode("utf-8")),
                    _mkv(0x4660, mime.encode("ascii")),
                    _mkv(0x465C, data),
                    _mkv_uint(0x46AE, 1000 + index),
                ),
            )
            for index, (name, mime, data) in enumerate(attachments)
        ]
        front.append((0x1941A469, _mkv_master(0x1941A469, files, crc=crc)))
    tags_element = _mkv_master(0x1254C367, list(tags), crc=crc) if tags else None
    if tags_element is not None and not tags_at_end:
        front.append((0x1254C367, tags_element))
    if void_after_tags:
        front.append((0xEC, ebml.void(void_after_tags)))
    if unknown_element:
        front.append((0x1F43B676, _mkv(0x4DBC, b"kept by every write")))
    # Clusters: the samples split evenly, each block 20 ms (two frames per block when laced).
    frame_samples = max(1, sample_rate // 50)
    frame_bytes = frame_samples * channels * 2
    frames = [pcm[offset : offset + frame_bytes] for offset in range(0, len(pcm), frame_bytes)]
    per_cluster = max(1, -(-len(frames) // clusters))
    cluster_bodies: list[tuple[int, bytes]] = []
    cue_times: list[int] = []
    for start in range(0, len(frames), per_cluster):
        chunk = frames[start : start + per_cluster]
        cluster_time = start * 20
        cue_times.append(cluster_time)
        blocks: list[bytes] = []
        step = 2 if lacing else 1
        for index in range(0, len(chunk), step):
            group = chunk[index : index + step]
            if lacing == "fixed" and len({len(frame) for frame in group}) > 1:
                group = group[:1]
            blocks.append(_mkv_block(1, index * 20, group, lacing))
            if second_audio:
                blocks.append(_mkv_block(2, index * 20, group[:1], None))
        cluster_bodies.append((cluster_time, b"".join(blocks)))

    def cluster(time: int, blocks_data: bytes, where: int) -> bytes:
        # ``cluster_positions``: a Position child (eight bytes, so its value does not change the
        # Cluster's size), as old muxers wrote for error recovery.
        data = _mkv_uint(0xE7, time)
        if cluster_positions:
            data += _mkv(0xA7, ebml.encode_uint(where, 8))
        data += blocks_data
        if crc:
            data = _mkv(0xBF, ebml.crc32(data)) + data
        if unknown_size_clusters:
            return ebml.encode_id(0x1F43B675) + b"\x01" + b"\xff" * 7 + data
        return _mkv(0x1F43B675, data)

    cluster_elements = [cluster(time, data, 0) for time, data in cluster_bodies]
    # Positions: the SeekHead has a fixed size (eight-byte positions), so the front is known.
    seek_targets = [
        element_id for element_id, _data in front if element_id not in {0xEC, 0x1F43B676}
    ]
    if cues:
        seek_targets.append(0x1C53BB6B)
    if tags_element is not None and tags_at_end:
        seek_targets.append(0x1254C367)

    def seek_head_bytes(positions: Mapping[int, int]) -> bytes:
        return _mkv_master(
            0x114D9B74,
            [
                _mkv_master(
                    0x4DBB,
                    (
                        _mkv(0x53AB, ebml.encode_id(element_id)),
                        _mkv(0x53AC, ebml.encode_uint(positions.get(element_id, 0), 8)),
                    ),
                )
                for element_id in seek_targets
            ],
            crc=crc,
        )

    head_size = len(seek_head_bytes({})) if seek_head else 0
    pad = ebml.void(void_after_seek_head) if void_after_seek_head else b""
    positions: dict[int, int] = {}
    position = head_size + len(pad)
    for element_id, data in front:
        positions.setdefault(element_id, position)
        position += len(data)
    starts: list[int] = []
    for data in cluster_elements:
        starts.append(position)
        position += len(data)
    cluster_elements = [
        cluster(time, data, where)
        for (time, data), where in zip(cluster_bodies, starts, strict=True)
    ]
    cues_element = b""
    if cues:
        points = [
            _mkv_master(
                0xBB,
                (
                    _mkv_uint(0xB3, time),
                    _mkv_master(0xB7, (_mkv_uint(0xF7, 1), _mkv_uint(0xF1, where))),
                ),
            )
            for time, where in zip(cue_times, starts, strict=True)
        ]
        cues_element = _mkv_master(0x1C53BB6B, points, crc=crc)
        positions[0x1C53BB6B] = position
        position += len(cues_element)
    if tags_element is not None and tags_at_end:
        positions[0x1254C367] = position
    body = (seek_head_bytes(positions) if seek_head else b"") + pad
    body += b"".join(data for _element_id, data in front) + b"".join(cluster_elements)
    body += cues_element
    if tags_element is not None and tags_at_end:
        body += tags_element
    # ``tail``: stored elements after everything else (a test's own Cues, junk ...).
    body += tail
    if unknown_size_segment:
        return header + ebml.encode_id(0x18538067) + ebml.encode_unknown_size(8) + body
    return header + _mkv(0x18538067, body, size_length=8)


def write_matroska(path: Path, **options: Any) -> Path:
    return _new_file(path, matroska_bytes(**options))
