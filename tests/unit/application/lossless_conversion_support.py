"""Synthetic WAV/SHN fixtures and an ffmpeg double for the lossless conversion tests (0.7.42).

Everything here is generated in Python: tiny PCM WAV files (optionally with a LIST/INFO chunk), a
minimal but valid Shorten (SHN) encoder that ffmpeg's shorten decoder reads bit-exactly (verbatim
WAV header, DIFF0 blocks of Rice-coded residuals), and :class:`FakeCodec`, which stands in for
ffmpeg without running anything. The fake "encodes" a FLAC-shaped file: a real ``fLaC`` marker, a
real STREAMINFO block (rate, channels, depth, samples, MD5 of the samples) and a real Vorbis
comment block, followed by the raw PCM it decodes back. Fault switches make it lie the ways a
broken encoder, decoder or share could.
"""

from __future__ import annotations

import hashlib
import math
import struct
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from beatneat.audio.flac_media import _crc8, _crc16, flac_audio_payload_digest
from beatneat.audio.lossless_codec import (
    AudioStreamFacts,
    FfmpegAvailability,
    LosslessCodecCancelled,
    LosslessCodecError,
    LosslessDecodeError,
    PcmDigest,
)

_FAKE_FLAC_PAYLOAD = b"FAKEPCM!"


def pcm_frames(
    *, sample_count: int = 2_205, channels: int = 2, bits: int = 16, seed: int = 3
) -> bytes:
    """Deterministic interleaved little-endian signed PCM."""

    width = bits // 8
    peak = 2 ** (bits - 1) - 1
    data = bytearray()
    for index in range(sample_count):
        for channel in range(channels):
            value = int(
                0.4 * peak * math.sin((index + seed) * (channel + 1) / 9.0)
                + ((index * 7 + channel * 13 + seed) % 23)
                - 11
            )
            if bits == 8:  # WAV stores 8-bit audio unsigned
                data.append(max(0, min(255, value + 128)))
            else:
                data += value.to_bytes(width, "little", signed=True)
    return bytes(data)


def wav_bytes(
    pcm: bytes,
    *,
    rate: int = 44_100,
    channels: int = 2,
    bits: int = 16,
    info: Mapping[str, str] | None = None,
    info_after_data: bool = False,
    format_tag: int = 1,
) -> bytes:
    block_align = channels * bits // 8
    fmt = struct.pack("<HHIIHH", format_tag, channels, rate, rate * block_align, block_align, bits)
    chunks = [b"fmt " + struct.pack("<I", len(fmt)) + fmt]
    data_chunk = b"data" + struct.pack("<I", len(pcm)) + pcm + (b"\0" if len(pcm) % 2 else b"")
    list_chunk = b""
    if info:
        body = b"INFO"
        for key, value in info.items():
            encoded = value.encode("utf-8") + b"\0"
            body += key.encode("ascii") + struct.pack("<I", len(encoded)) + encoded
            if len(encoded) % 2:
                body += b"\0"
        list_chunk = b"LIST" + struct.pack("<I", len(body)) + body
    if info_after_data:
        chunks += [data_chunk, list_chunk]
    else:
        chunks += [list_chunk, data_chunk]
    payload = b"WAVE" + b"".join(chunks)
    return b"RIFF" + struct.pack("<I", len(payload)) + payload


def write_wav(
    path: Path,
    *,
    sample_count: int = 2_205,
    channels: int = 2,
    bits: int = 16,
    info: Mapping[str, str] | None = None,
    seed: int = 3,
) -> bytes:
    """Write a WAV and return its PCM."""

    pcm = pcm_frames(sample_count=sample_count, channels=channels, bits=bits, seed=seed)
    path.write_bytes(wav_bytes(pcm, channels=channels, bits=bits, info=info))
    return pcm


class _Bits:
    def __init__(self) -> None:
        self.bits: list[int] = []

    def put(self, value: int, count: int) -> None:
        self.bits.extend((value >> shift) & 1 for shift in range(count - 1, -1, -1))

    def uvar(self, value: int, k: int) -> None:
        self.bits.extend([0] * (value >> k))
        self.bits.append(1)
        if k:
            self.put(value & ((1 << k) - 1), k)

    def svar(self, value: int, k: int) -> None:
        self.uvar((value << 1) if value >= 0 else (((~value) << 1) | 1), k + 1)

    def ulong(self, value: int) -> None:
        width = max(1, value.bit_length())
        self.uvar(width, 2)
        self.uvar(value, width)

    def payload(self) -> bytes:
        padded = self.bits + [0] * (-len(self.bits) % 8)
        return bytes(
            int("".join(str(bit) for bit in padded[index : index + 8]), 2)
            for index in range(0, len(padded), 8)
        )


def shorten_bytes(
    pcm: bytes, *, rate: int = 44_100, channels: int = 2, blocksize: int = 256
) -> bytes:
    """A Shorten v2 stream of 16-bit little-endian PCM (verbatim WAV header, DIFF0 blocks)."""

    samples = struct.unpack("<" + "h" * (len(pcm) // 2), pcm)
    by_channel = [list(samples[channel::channels]) for channel in range(channels)]
    header = wav_bytes(pcm, rate=rate, channels=channels)[:44]
    bits = _Bits()
    for value in (5, channels, blocksize, 0, 0, 0):  # s16 little-endian, no LPC, mean, skip
        bits.ulong(value)
    bits.uvar(9, 2)  # FN_VERBATIM
    bits.uvar(len(header), 5)
    for byte in header:
        bits.uvar(byte, 8)
    total = len(by_channel[0])
    position = 0
    current = blocksize
    while position < total:
        size = min(blocksize, total - position)
        if size != current:
            bits.uvar(5, 2)  # FN_BLOCKSIZE
            bits.ulong(size)
            current = size
        for channel in range(channels):
            bits.uvar(0, 2)  # FN_DIFF0
            bits.uvar(13, 3)  # residual energy
            for sample in by_channel[channel][position : position + size]:
                bits.svar(sample, 13)
        position += size
    bits.uvar(4, 2)  # FN_QUIT
    return b"ajkg" + bytes([2]) + bits.payload()


def wav_pcm(path: Path) -> tuple[bytes, int, int, int]:
    """(PCM, rate, channels, bits) of a synthetic WAV."""

    data = path.read_bytes()
    offset = 12
    rate = channels = bits = 0
    pcm = b""
    while offset + 8 <= len(data):
        chunk = data[offset : offset + 4]
        size = int.from_bytes(data[offset + 4 : offset + 8], "little")
        body = data[offset + 8 : offset + 8 + size]
        if chunk == b"fmt ":
            _tag, channels, rate, _rate, _align, bits = struct.unpack("<HHIIHH", body[:16])
        elif chunk == b"data":
            pcm = body
        offset += 8 + size + (size & 1)
    return pcm, rate, channels, bits


def fake_flac_bytes(
    pcm: bytes,
    *,
    rate: int,
    channels: int,
    bits: int,
    comments: Sequence[tuple[str, str]] = (),
    streaminfo_md5: str | None = None,
    total_samples: int | None = None,
) -> bytes:
    samples = total_samples if total_samples is not None else len(pcm) // (channels * bits // 8)
    packed = (rate << 44) | ((channels - 1) << 41) | ((bits - 1) << 36) | samples
    md5 = bytes.fromhex(streaminfo_md5 or hashlib.md5(pcm).hexdigest())
    streaminfo = struct.pack(">HH", 4096, 4096) + b"\0" * 6 + packed.to_bytes(8, "big") + md5
    vendor = b"fake"
    vorbis = struct.pack("<I", len(vendor)) + vendor + struct.pack("<I", len(comments))
    for key, value in comments:
        entry = f"{key}={value}".encode()
        vorbis += struct.pack("<I", len(entry)) + entry
    return (
        b"fLaC"
        + bytes([0]) + len(streaminfo).to_bytes(3, "big") + streaminfo
        + bytes([0x84]) + len(vorbis).to_bytes(3, "big") + vorbis
        + _FAKE_FLAC_PAYLOAD
        + pcm
    )  # fmt: skip


def _utf8_number(value: int) -> bytes:
    if value < 0x80:
        return bytes([value])
    if value < 0x800:
        return bytes([0xC0 | (value >> 6), 0x80 | (value & 0x3F)])
    return bytes([0xE0 | (value >> 12), 0x80 | ((value >> 6) & 0x3F), 0x80 | (value & 0x3F)])


def verbatim_flac_bytes(
    pcm: bytes,
    *,
    rate: int,
    channels: int,
    bits: int,
    streaminfo_md5: str | None = None,
    total_samples: int | None = None,
    blocksize: int = 1_024,
) -> bytes:
    """A real, decodable FLAC of exactly ``pcm`` (16- or 24-bit) with VERBATIM subframes.

    The sample rate comes from STREAMINFO (frame rate code 0) and every frame carries its
    size explicitly, so any rate and length work; the FLAC tag writer and the Library scanner
    read it like an encoder's output.
    """

    width = bits // 8
    frame_bytes = channels * width
    samples = len(pcm) // frame_bytes
    size_code = {16: 4, 24: 6}[bits]
    frames: list[bytes] = []
    for number, start in enumerate(range(0, samples, blocksize)):
        count = min(blocksize, samples - start)
        header = bytearray(b"\xff\xf8")
        header.append(7 << 4)  # 16-bit (blocksize - 1) follows; rate from STREAMINFO
        header.append(((channels - 1) << 4) | (size_code << 1))
        header += _utf8_number(number) + (count - 1).to_bytes(2, "big")
        header.append(_crc8(bytes(header)))
        body = bytearray(header)
        chunk = pcm[start * frame_bytes : (start + count) * frame_bytes]
        for channel in range(channels):
            body.append(0x02)  # VERBATIM subframe, no wasted bits
            for index in range(count):
                offset = index * frame_bytes + channel * width
                value = int.from_bytes(chunk[offset : offset + width], "little", signed=True)
                body += value.to_bytes(width, "big", signed=True)
        body += _crc16(bytes(body)).to_bytes(2, "big")
        frames.append(bytes(body))
    total = samples if total_samples is None else total_samples
    packed = (rate << 44) | ((channels - 1) << 41) | ((bits - 1) << 36) | total
    md5 = bytes.fromhex(streaminfo_md5 or hashlib.md5(pcm).hexdigest())
    streaminfo = struct.pack(">HH", blocksize, blocksize) + b"\0" * 6 + packed.to_bytes(8, "big")
    streaminfo += md5
    padding = b"\0" * 64
    return (
        b"fLaC"
        + bytes([0]) + len(streaminfo).to_bytes(3, "big") + streaminfo
        + bytes([0x81]) + len(padding).to_bytes(3, "big") + padding
        + b"".join(frames)
    )  # fmt: skip


@dataclass
class FakeCodec:
    """An ffmpeg stand-in for WAV sources; fault switches simulate broken tools or shares."""

    available: bool = True
    codec_name: str = "pcm_s16le"
    decode_errors: set[str] = field(default_factory=set)
    encode_errors: set[str] = field(default_factory=set)
    flac_decode_differs: bool = False
    flac_decode_shorter: bool = False
    streaminfo_md5_differs: bool = False
    streaminfo_samples_differ: bool = False
    decoded: dict[bytes, bytes] = field(default_factory=dict)
    on_encode: Callable[[Path, Path], None] | None = None
    encoded: list[tuple[Path, Path, int, tuple[tuple[str, str], ...]]] = field(default_factory=list)

    def availability(self) -> FfmpegAvailability:
        if not self.available:
            return FfmpegAvailability(False, None, None, "ffmpeg executable 'ffmpeg' was not found")
        return FfmpegAvailability(True, "fake-ffmpeg", "fake-ffprobe", "available")

    def probe(self, path: Path) -> AudioStreamFacts:
        if path.name in self.decode_errors:
            raise LosslessDecodeError("Invalid data found when processing input")
        _pcm, rate, channels, bits = wav_pcm(path)
        if not rate:
            raise LosslessDecodeError("ffprobe could not read the audio stream's format.")
        return AudioStreamFacts(
            codec_name="pcm_u8" if bits == 8 else self.codec_name,
            sample_format={8: "u8", 16: "s16"}.get(bits, "s32"),
            sample_rate=rate,
            channels=channels,
            bits_per_sample=bits,
            duration_seconds=None,
            format_name="wav",
        )

    def encode_flac(
        self,
        source: Path,
        destination: Path,
        *,
        sample_bits: int,
        compression_level: int,
        comments: Sequence[tuple[str, str]],
        is_cancelled: Callable[[], bool] | None = None,
    ) -> PcmDigest:
        if is_cancelled is not None and is_cancelled():
            raise LosslessCodecCancelled("The conversion was cancelled.")
        if source.name in self.decode_errors | self.encode_errors:
            destination.write_bytes(b"partial")
            raise LosslessDecodeError("Invalid data found when processing input (exit code 1)")
        pcm, rate, channels, bits = wav_pcm(source)
        if destination.exists():
            raise LosslessCodecError("File exists (-n)")
        if bits == 8:  # like ffmpeg: 8-bit audio becomes exactly widened 16-bit
            pcm, bits = widen_u8(pcm), 16
        frame = channels * bits // 8
        destination.write_bytes(
            verbatim_flac_bytes(
                pcm,
                rate=rate,
                channels=channels,
                bits=bits,
                streaminfo_md5=("0" * 32 if self.streaminfo_md5_differs else None),
                total_samples=(len(pcm) // frame + 1 if self.streaminfo_samples_differ else None),
            )
        )
        # Like a decoder, the double knows a FLAC by its audio frames (tags do not matter).
        self.decoded[flac_audio_payload_digest(destination)] = pcm
        self.encoded.append((source, destination, compression_level, tuple(comments)))
        if self.on_encode is not None:
            self.on_encode(source, destination)
        return PcmDigest(md5=hashlib.md5(pcm).hexdigest(), byte_count=len(pcm))

    def pcm_digest(
        self,
        path: Path,
        *,
        sample_bits: int,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> PcmDigest:
        data = path.read_bytes()
        if data[:4] == b"fLaC":
            try:
                pcm = self.decoded[flac_audio_payload_digest(path)]
            except (KeyError, ValueError) as exc:
                raise LosslessDecodeError("Invalid data found when processing input") from exc
            if self.flac_decode_differs:
                pcm = pcm[:-1] + bytes([pcm[-1] ^ 1])
            if self.flac_decode_shorter:
                pcm = pcm[:-4]
            if sample_bits == 8:
                pcm = narrow_s16(pcm)
        else:
            pcm, _rate, _channels, bits = wav_pcm(path)
            if bits == 8 and sample_bits == 16:
                pcm = widen_u8(pcm)
        return PcmDigest(md5=hashlib.md5(pcm).hexdigest(), byte_count=len(pcm))


def widen_u8(pcm: bytes) -> bytes:
    """Unsigned 8-bit samples as signed 16-bit little-endian (exact, as ffmpeg converts)."""

    return b"".join(((value - 128) << 8).to_bytes(2, "little", signed=True) for value in pcm)


def narrow_s16(pcm: bytes) -> bytes:
    return bytes(
        (int.from_bytes(pcm[index : index + 2], "little", signed=True) >> 8) + 128
        for index in range(0, len(pcm), 2)
    )
