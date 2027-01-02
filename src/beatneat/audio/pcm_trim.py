"""Cut the start and end off a WAV or AIFF to the sample (0.9.1).

Both hold plain samples in one chunk, so the cut copies the kept samples and every other chunk as
it is. Three numbers follow the new length: the sample chunk's size, the container's size and the
sample count (AIFF's COMM, WAV's optional ``fact``). A chunk that says where something happens in
the audio (cue points, loops, markers, a broadcast time) would point to another place: such a file
is refused. Only whole-number PCM is read, as everywhere in BeatNeat.
"""

from __future__ import annotations

import os
import struct
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Final, Literal

from beatneat.audio import aiff_media, wav_media
from beatneat.audio.decoded_audio import SampleFormat
from beatneat.audio.id3_writer import CodecMismatchError
from beatneat.media_reads import read_slot

type Container = Literal["wav", "aiff"]
_COPY_BYTES: Final = 1024 * 1024
# The chunk with the samples and the one that counts them. The other format's names mean nothing
# here: such a chunk is someone's own and stays as it is.
_SOUND: Final[dict[Container, bytes]] = {"wav": b"data", "aiff": b"SSND"}
_COUNT: Final[dict[Container, bytes]] = {"wav": b"fact", "aiff": b"COMM"}
_TAGS: Final = frozenset({b"id3 ", b"ID3 "})
# Chunks whose content is a place in the audio or describes all of it, in plain words.
_PLACES: Final[dict[bytes, str]] = {
    b"cue ": "cue points",
    b"plst": "a playlist of cue points",
    b"smpl": "sample loops",
    b"inst": "instrument settings",
    b"acid": "loop information",
    b"bext": "broadcast information with a start time",
    b"cart": "radio information with timers",
    b"iXML": "recorder information with a start time",
    b"levl": "a volume envelope",
    b"PEAK": "peak positions",
    b"MARK": "markers",
    b"INST": "loops",
    b"COMT": "comments tied to markers",
}


class PcmTrimError(ValueError):
    """The file cannot be cut safely; nothing was changed."""

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class _Chunk:
    name: bytes
    start: int
    data: int
    size: int
    end: int


@dataclass(frozen=True, slots=True)
class PcmSource:
    container: Container
    sample_rate: int
    channels: int
    bits_per_sample: int
    total_samples: int
    frame_bytes: int
    # Where the first sample is in the file.
    samples_at: int
    size_bytes: int
    chunks: tuple[_Chunk, ...]

    @property
    def sample_format(self) -> SampleFormat:
        return "s16le" if self.bits_per_sample <= 16 else "s32le"


def read_source(path: Path, container: Container) -> PcmSource:
    """The file's chunks and the shape of its samples, checked by the format's own reader."""

    facts = read_shape(path, container)
    with path.open("rb") as stream:
        for chunk in facts.chunks:
            place = _PLACES.get(chunk.name)
            if chunk.name == b"LIST":
                stream.seek(chunk.data)
                place = "labels for places in the audio" if stream.read(4) == b"adtl" else None
            if place is not None:
                raise PcmTrimError(
                    f"The file holds {place}; the cut would leave them in the wrong place.",
                    code="positions_in_audio",
                )
    return facts


def read_shape(path: Path, container: Container) -> PcmSource:
    """The same for a file that is only read (0.9.13): places in its audio stay with it."""

    size = path.stat().st_size
    order = "<" if container == "wav" else ">"
    with path.open("rb") as stream:
        try:
            if container == "wav":
                wav_media.read_layout(stream, size)
            else:
                aiff_media._layout(stream, size)
        except CodecMismatchError as error:
            raise PcmTrimError(
                f"This kind of {container.upper()} is not supported yet: {error}",
                code="unsupported_audio",
            ) from error
        except (ValueError, struct.error) as error:
            raise PcmTrimError(
                f"The file's structure is damaged: {error}", code="damaged"
            ) from error
        chunks = _chunks(stream, size, order)
        return _wav(stream, size, chunks) if container == "wav" else _aiff(stream, size, chunks)


def _chunks(stream: BinaryIO, size: int, order: str) -> tuple[_Chunk, ...]:
    found: list[_Chunk] = []
    position = 12
    while position < size:
        stream.seek(position)
        name, length = struct.unpack(f"{order}4sI", stream.read(8))
        end = position + 8 + length + (length & 1)
        found.append(_Chunk(name, position, position + 8, length, end))
        position = end
    return tuple(found)


def _wav(stream: BinaryIO, size: int, chunks: tuple[_Chunk, ...]) -> PcmSource:
    described = next(chunk for chunk in chunks if chunk.name == b"fmt ")
    sound = next(chunk for chunk in chunks if chunk.name == b"data")
    stream.seek(described.data)
    _format, channels, rate, _speed, frame, bits = struct.unpack("<HHIIHH", stream.read(16))
    return PcmSource(
        "wav", rate, channels, bits, sound.size // frame, frame, sound.data, size, chunks
    )


def _aiff(stream: BinaryIO, size: int, chunks: tuple[_Chunk, ...]) -> PcmSource:
    described = next(chunk for chunk in chunks if chunk.name == b"COMM")
    sound = next(chunk for chunk in chunks if chunk.name == b"SSND")
    stream.seek(described.data)
    channels, frames, bits, exponent, mantissa = struct.unpack(">HIHHQ", stream.read(18))
    shift = 16_383 + 63 - (exponent & 0x7FFF)
    if not 0 < shift < 64 or mantissa & ((1 << shift) - 1):
        raise PcmTrimError(
            "The AIFF's sample rate is not a whole number.", code="unsupported_audio"
        )
    stream.seek(sound.data)
    offset, block = struct.unpack(">II", stream.read(8))
    if offset or block:
        raise PcmTrimError(
            "The AIFF aligns its samples in blocks, which is not supported yet.",
            code="unsupported_audio",
        )
    frame = channels * ((bits + 7) // 8)
    if sound.size != 8 + frames * frame:
        raise PcmTrimError("The AIFF holds more sound data than its samples.", code="damaged")
    return PcmSource(
        "aiff",
        mantissa >> shift,
        channels,
        bits,
        frames,
        frame,
        sound.data + 8,
        size,
        chunks,
    )


def write_trimmed(
    source: Path,
    staged: Path,
    facts: PcmSource,
    keep_from: int,
    keep_to: int,
    *,
    is_cancelled: Callable[[], bool] | None = None,
) -> None:
    """Write the file with only the kept samples to ``staged`` (which must not exist)."""

    order = "<" if facts.container == "wav" else ">"
    kept = keep_to - keep_from
    sound_bytes = kept * facts.frame_bytes
    with source.open("rb") as reader, staged.open("xb") as writer:
        writer.write(reader.read(12))
        for chunk in facts.chunks:
            if is_cancelled is not None and is_cancelled():
                raise PcmTrimError("The trim was cancelled.", code="cancelled")
            if chunk.name == _SOUND[facts.container]:
                lead = b"" if facts.container == "wav" else bytes(8)  # AIFF's offset, block size
                size = len(lead) + sound_bytes
                writer.write(struct.pack(f"{order}4sI", chunk.name, size) + lead)
                _copy(reader, writer, facts.samples_at + keep_from * facts.frame_bytes, sound_bytes)
                writer.write(b"\0" * (size & 1))
                continue
            reader.seek(chunk.start)
            if chunk.name == _COUNT[facts.container] and chunk.size >= 4:
                content = bytearray(reader.read(chunk.end - chunk.start))
                at = 8 + (0 if facts.container == "wav" else 2)
                content[at : at + 4] = struct.pack(f"{order}I", kept)
                writer.write(content)
                continue
            _copy(reader, writer, chunk.start, chunk.end - chunk.start)
        size = writer.tell()
        writer.seek(4)
        writer.write(struct.pack(f"{order}I", size - 8))
        writer.flush()
        os.fsync(writer.fileno())


@read_slot()
def _copy(reader: BinaryIO, writer: BinaryIO, start: int, length: int) -> None:
    reader.seek(start)
    while length:
        block = reader.read(min(length, _COPY_BYTES))
        if not block:
            raise PcmTrimError("The file ended while it was copied.", code="source_changed")
        writer.write(block)
        length -= len(block)


def other_chunks(path: Path, container: Container) -> list[tuple[bytes, bytes]]:
    """Every chunk the cut does not touch (not the samples or the ID3 tag), and the one that
    counts the samples without its count."""

    count_at = 0 if container == "wav" else 2
    size = path.stat().st_size
    with path.open("rb") as stream:
        found = []
        for chunk in _chunks(stream, size, "<" if container == "wav" else ">"):
            if chunk.name in _TAGS or chunk.name == _SOUND[container]:
                continue
            stream.seek(chunk.data)
            content = stream.read(chunk.size)
            if chunk.name == _COUNT[container]:
                content = content[:count_at] + content[count_at + 4 :]
            found.append((chunk.name, content))
    return found


__all__ = [
    "Container",
    "PcmSource",
    "PcmTrimError",
    "other_chunks",
    "read_shape",
    "read_source",
    "write_trimmed",
]
