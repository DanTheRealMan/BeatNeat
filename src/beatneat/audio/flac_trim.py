"""Cut the start and end off a FLAC to the sample (0.9.1).

FLAC is lossless, so the kept samples are encoded again and nothing is lost: ffmpeg decodes the
file, keeps ``[keep_from, keep_to)`` and writes a new FLAC of the same sample rate, bit depth and
channels. Then every metadata block of the original is carried over, except the two that describe
the old audio: STREAMINFO (the new file's own) and the seek table, which is built again when the
original had one. ``audio/audio_trim`` proves the result by decoding both files.
"""

from __future__ import annotations

import struct
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from beatneat.audio.decoded_audio import SampleFormat, audio_complaints, decode_timeout
from beatneat.audio.flac_media import (
    FlacStructureError,
    audit_flac_structure,
    parse_frame_header,
    read_flac_layout,
)
from beatneat.audio.flac_rebuild import (
    FlacRebuildError,
    carried_blocks,
    carry_flac_metadata,
    read_flac_blocks,
    sample_format_for,
    write_flac_blocks,
)
from beatneat.audio.lossless_codec import (
    LosslessCodecError,
    StreamingRunner,
    read_flac_streaminfo,
    run_streaming,
)
from beatneat.media_reads import read_song_bytes

SUPPORTED_BITS: Final = frozenset({16, 24})
_SEEK_SECONDS: Final = 10
_BLOCK_SAMPLES: Final = 4_096
# An APPLICATION block with one of these holds the old file's WAV or AIFF headers.
_FOREIGN_HEADERS: Final = frozenset({b"riff", b"aiff", b"w64 "})


class FlacTrimError(ValueError):
    """The FLAC cannot be cut safely; nothing was changed."""

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class FlacSource:
    sample_rate: int
    channels: int
    bits_per_sample: int
    total_samples: int
    md5: str | None
    seek_table: bool

    @property
    def sample_format(self) -> SampleFormat:
        return sample_format_for(self.bits_per_sample)


def read_source(path: Path) -> FlacSource:
    """The stream's shape and its structure checks; nothing is decoded."""

    size = path.stat().st_size
    with path.open("rb") as stream:
        if stream.read(3) == b"ID3":
            raise FlacTrimError(
                "An ID3 tag sits in front of the FLAC stream; the trim does not carry it.",
                code="id3_before_flac",
            )
        try:
            read_flac_layout(stream, size)
            stream.seek(0)
            audit = audit_flac_structure(stream, size)
        except FlacStructureError as error:
            raise FlacTrimError(
                f"The FLAC metadata cannot be read: {error}", code="damaged"
            ) from error
    if audit.findings:
        raise FlacTrimError(
            f"The file is damaged. {audit.findings[0].summary} Repair it or replace it first.",
            code="damaged",
        )
    try:
        info = read_flac_streaminfo(path)
    except LosslessCodecError as error:
        raise FlacTrimError(str(error), code="damaged") from error
    if info.bits_per_sample not in SUPPORTED_BITS:
        raise FlacTrimError(
            f"A {info.bits_per_sample}-bit FLAC is not supported yet (16 and 24 bits are).",
            code="unsupported_depth",
        )
    if not info.total_samples:
        raise FlacTrimError(
            "The FLAC does not say how long it is. Rebuild it first, then trim.",
            code="length_unknown",
        )
    blocks = read_flac_blocks(path)
    if any(code == 5 for code, _content in blocks):
        raise FlacTrimError(
            "The file holds a cue sheet whose times the cut would move.", code="cue_sheet"
        )
    if any(code == 6 and not _picture_fits(content) for code, content in blocks):
        raise FlacTrimError(
            "A picture in the file is damaged: its size is wrong. Replace the cover first, then "
            "trim.",
            code="picture_damaged",
        )
    try:
        carried_blocks(path)
    except FlacRebuildError as error:
        raise FlacTrimError(str(error), code=error.code) from error
    if any(code == 2 and content[:4] in _FOREIGN_HEADERS for code, content in blocks):
        raise FlacTrimError(
            "The file holds the headers of the WAV or AIFF file it was made from; they would no "
            "longer fit the audio.",
            code="foreign_headers",
        )
    return FlacSource(
        sample_rate=info.sample_rate,
        channels=info.channels,
        bits_per_sample=info.bits_per_sample,
        total_samples=info.total_samples,
        md5=info.md5 if info.md5.strip("0") else None,
        seek_table=any(code == 3 for code, _content in blocks),
    )


def _picture_fits(content: bytes) -> bool:
    """The picture block ends where its picture does. Most readers trust the picture's own size
    and would look for the next block in the wrong place."""

    position = 4
    try:
        for _ in range(2):  # the type and the description
            position += 4 + int(struct.unpack_from(">I", content, position)[0])
        size = int(struct.unpack_from(">I", content, position + 16)[0])
    except struct.error:
        return False
    return position + 20 + size == len(content)


def write_trimmed(
    source: Path,
    staged: Path,
    facts: FlacSource,
    keep_from: int,
    keep_to: int,
    *,
    ffmpeg: str,
    compression_level: int,
    is_cancelled: Callable[[], bool] | None = None,
    runner: StreamingRunner = run_streaming,
) -> dict[str, Any]:
    """Encode the kept samples to ``staged`` (which must not exist) and carry the metadata."""

    if staged.exists():
        raise FlacTrimError("The staging name is taken.", code="staging_exists")
    command = [
        ffmpeg,
        "-nostdin",
        "-hide_banner",
        "-n",
        "-v",
        "error",
        "-xerror",
        "-i",
        str(source),
        "-map",
        "0:a:0",
        "-map_metadata",
        "-1",
        "-map_chapters",
        "-1",
        "-af",
        # FFmpeg 9.1 encodes the blocks as they come out of the filter, 240 samples each, and the
        # file grows. The last block keeps its own length.
        f"atrim=start_sample={keep_from}:end_sample={keep_to},asetpts=PTS-STARTPTS,"
        f"asetnsamples=n={_BLOCK_SAMPLES}:p=0",
        "-fflags",
        "+bitexact",
        "-flags:a",
        "+bitexact",
        "-c:a",
        "flac",
        "-compression_level",
        str(compression_level),
        "-bits_per_raw_sample",
        str(facts.bits_per_sample),
        "-f",
        "flac",
        str(staged),
    ]
    try:
        done = runner(
            command,
            timeout=2 * decode_timeout(source),
            on_stdout=None,
            is_cancelled=is_cancelled,
        )
    except OSError as error:
        raise FlacTrimError(f"ffmpeg could not start: {error}", code="ffmpeg") from error
    if done.cancelled or done.timed_out:
        raise FlacTrimError("The trim was cancelled or ran out of time.", code="cancelled")
    complaints = audio_complaints(done.stderr).split()
    if done.returncode or complaints or not staged.is_file():
        raise FlacTrimError(
            "ffmpeg could not encode the kept part: " + " ".join(complaints)[:300],
            code="encode_failed",
        )
    try:
        info = read_flac_streaminfo(staged)
        if (
            info.sample_rate,
            info.channels,
            info.bits_per_sample,
            info.total_samples,
        ) != (
            facts.sample_rate,
            facts.channels,
            facts.bits_per_sample,
            keep_to - keep_from,
        ):
            raise FlacTrimError(
                "The new FLAC does not have the planned shape and length.", code="verification"
            )
        carried = carry_flac_metadata(source, staged)
        points = _write_seek_table(staged) if facts.seek_table else 0
        with staged.open("rb") as stream:
            audit = audit_flac_structure(stream, staged.stat().st_size)
    except (FlacRebuildError, LosslessCodecError) as error:
        raise FlacTrimError(str(error)[:300], code="verification") from error
    if audit.findings:
        raise FlacTrimError(
            f"The new FLAC failed its checks: {audit.findings[0].summary}", code="verification"
        )
    return {"carried_blocks": carried, "seek_points": points, "new_md5": info.md5}


def seek_points(data: bytes, audio_start: int, sample_rate: int) -> list[tuple[int, int, int]]:
    """(first sample, offset from the first frame, samples) of one frame every ten seconds."""

    points: list[tuple[int, int, int]] = []
    position = audio_start
    sample = 0
    number = 0
    wanted = 0
    while position < len(data):
        header = parse_frame_header(data[position : position + 24], 0)
        expected = sample if header is not None and header.variable_blocksize else number
        if header is None or header.number != expected:
            position = data.find(b"\xff", position + 1)
            if position < 0:
                break
            continue
        if sample >= wanted:
            points.append((sample, position - audio_start, header.blocksize))
            wanted = sample - sample % (_SEEK_SECONDS * sample_rate) + _SEEK_SECONDS * sample_rate
        sample += header.blocksize
        number += 1
        position += header.length
    return points


def _write_seek_table(path: Path) -> int:
    data = read_song_bytes(path)
    with path.open("rb") as stream:
        layout = read_flac_layout(stream, len(data))
    points = seek_points(data, layout.audio_offset, layout.sample_rate)
    if not points:
        return 0
    streaminfo, *others = read_flac_blocks(path)
    table = b"".join(struct.pack(">QQH", *point) for point in points)
    write_flac_blocks(
        path, [streaminfo, (3, table), *(block for block in others if block[0] not in {1, 3})]
    )
    return len(points)


__all__ = [
    "SUPPORTED_BITS",
    "FlacSource",
    "FlacTrimError",
    "read_source",
    "seek_points",
    "write_trimmed",
]
