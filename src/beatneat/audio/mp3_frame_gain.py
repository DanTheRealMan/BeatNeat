"""Uniform MPEG Layer III gain changes confined to a transaction's disposable stage."""

from __future__ import annotations

import array
import hashlib
import math
import os
import stat
import sys
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from queue import Empty, Full, Queue
from threading import Event
from typing import Final

from beatneat.audio.decoded_audio import decode_timeout
from beatneat.audio.lossless_codec import LOCAL_AUDIO_INPUT_OPTIONS, run_streaming
from beatneat.audio.mpeg_duration import FrameHeader, parse_frame_header
from beatneat.audio.mpeg_header_repair import (
    MpegStreamLayout,
    _crc16_arc,
    _mpeg_checksum,
    _side_info_size,
    read_layout,
)
from beatneat.media_reads import paired_verification, read_slot

MP3_GAIN_STEP_DB: Final = 20.0 * math.log10(2.0) / 4.0
# Match the size bound for the existing repair-copy source read. Compare the larger decoded
# reference a chunk at a time through a bounded queue.
_MAX_SOURCE_BYTES: Final = 256 * 1024 * 1024
_PCM_WIDTH: Final = 4
_PIPE_POLL_SECONDS: Final = 0.1
# Allow floating-point synthesis rounding about 114 dB below full scale.
_SAMPLE_ABSOLUTE_TOLERANCE: Final = 2e-6
_SAMPLE_RELATIVE_TOLERANCE: Final = 2e-6
_LAME_ENCODERS: Final = (b"LAME", b"Lavc", b"Lavf")
# FFmpeg's MP3 muxer computes the checksum across 190 bytes regardless of frame layout.
_FFMPEG_TAG_CHECKSUM_BYTES: Final = 190
_ARC_TABLE: Final = tuple(_crc16_arc(bytes((byte,))) for byte in range(256))


class Mp3FrameGainError(RuntimeError):
    """The Layer III edit or its complete decoded proof could not be established."""


@dataclass(frozen=True, slots=True)
class Mp3FrameGainPlan:
    steps: int
    source_size: int
    source_sha256: str
    sample_rate: int
    channels: int
    frame_count: int
    expected_sample_frames: int

    @property
    def gain_db(self) -> float:
        return self.steps * MP3_GAIN_STEP_DB


@dataclass(frozen=True, slots=True)
class Mp3FrameGainVerification:
    staged_sha256: str
    output_pcm_sha256: str
    sample_rate: int
    channels: int
    sample_frames: int
    maximum_error: float


@dataclass(frozen=True, slots=True)
class _HeaderDetails:
    trimmed_samples: int = 0
    music_crc_offset: int | None = None


def plan_mp3_frame_gain(
    source: Path,
    steps: int,
    *,
    is_cancelled: Callable[[], bool] | None = None,
) -> Mp3FrameGainPlan:
    """Read and bind the exact source bytes and check that every gain field can be changed."""
    if source.suffix.casefold() != ".mp3":
        raise Mp3FrameGainError("Lossless frame gain requires an MP3 file.")
    _check_steps(steps)
    _check_cancelled(is_cancelled)
    data = _read_media(source)
    plan, layout, _header = _analyze(data, steps)
    _adjust_frames(data, layout, steps, None, is_cancelled)
    return plan


def write_mp3_frame_gain_copy(
    source: Path,
    staged: Path,
    plan: Mp3FrameGainPlan,
    *,
    is_cancelled: Callable[[], bool] | None = None,
) -> None:
    """Create a new disposable stage from the confirmed source bytes."""
    _write_stage(source, staged, plan, is_cancelled)


def verify_mp3_frame_gain(
    source: Path,
    staged: Path,
    plan: Mp3FrameGainPlan,
    *,
    ffmpeg: str,
    is_cancelled: Callable[[], bool] | None = None,
) -> Mp3FrameGainVerification:
    """Check the exact staged bytes and compare every decoded sample with the source."""
    _check_cancelled(is_cancelled)
    expected = _adjusted_bytes(source, plan, is_cancelled)
    staged_sha = hashlib.sha256(expected).hexdigest()
    del expected
    _require_hash(staged, plan.source_size, staged_sha, is_cancelled)
    maximum_error, output_pcm_sha = _compare_pcm(source, staged, plan, ffmpeg, is_cancelled)
    _require_hash(source, plan.source_size, plan.source_sha256, is_cancelled)
    _require_hash(staged, plan.source_size, staged_sha, is_cancelled)
    return Mp3FrameGainVerification(
        staged_sha,
        output_pcm_sha,
        plan.sample_rate,
        plan.channels,
        plan.expected_sample_frames,
        maximum_error,
    )


def stage_mp3_frame_gain(
    source: Path,
    staged: Path,
    plan: Mp3FrameGainPlan,
    *,
    ffmpeg: str,
    is_cancelled: Callable[[], bool] | None = None,
) -> Mp3FrameGainVerification:
    """Create and verify a disposable stage, removing that stage if verification fails."""
    owned = _write_stage(source, staged, plan, is_cancelled)
    try:
        return verify_mp3_frame_gain(source, staged, plan, ffmpeg=ffmpeg, is_cancelled=is_cancelled)
    except BaseException:
        _discard_owned_stage(staged, owned)
        raise


def _check_steps(steps: int) -> None:
    if type(steps) is not int or not steps or abs(steps) > 255:
        raise Mp3FrameGainError("Choose a nonzero whole MPEG gain step from -255 to 255.")


def _check_cancelled(is_cancelled: Callable[[], bool] | None) -> None:
    if is_cancelled is not None and is_cancelled():
        raise Mp3FrameGainError("The MP3 gain check was cancelled.")


@read_slot()
def _read_media(path: Path, *, expected_size: int | None = None) -> bytes:
    try:
        with path.open("rb") as stream:
            info = os.fstat(stream.fileno())
            size = info.st_size
            if not stat.S_ISREG(info.st_mode) or not 0 < size <= _MAX_SOURCE_BYTES:
                raise Mp3FrameGainError("The MP3 source is empty or exceeds the 256 MiB limit.")
            if expected_size is not None and size != expected_size:
                raise Mp3FrameGainError("The file changed after the MP3 gain preview.")
            data = stream.read(size + 1)
            after = os.fstat(stream.fileno())
        if (
            len(data) != size
            or not _same_snapshot(info, after)
            or not _same_snapshot(info, path.stat())
        ):
            raise Mp3FrameGainError("The MP3 file changed while it was being read.")
    except OSError as exc:
        raise Mp3FrameGainError("The MP3 file could not be read.") from exc
    return data


def _same_snapshot(first: os.stat_result, last: os.stat_result) -> bool:
    return (
        os.path.samestat(first, last)
        and first.st_size == last.st_size
        and first.st_mtime_ns == last.st_mtime_ns
    )


@read_slot()
def _require_hash(
    path: Path, size: int, sha256: str, is_cancelled: Callable[[], bool] | None
) -> None:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            before = os.fstat(stream.fileno())
            if before.st_size != size or not stat.S_ISREG(before.st_mode):
                raise Mp3FrameGainError("The file changed during MP3 gain staging or verification.")
            consumed = 0
            while chunk := stream.read(1024 * 1024):
                _check_cancelled(is_cancelled)
                consumed += len(chunk)
                if consumed > size:
                    raise Mp3FrameGainError("The file changed during MP3 gain verification.")
                digest.update(chunk)
            after = os.fstat(stream.fileno())
        if (
            consumed != size
            or digest.hexdigest() != sha256
            or not _same_snapshot(before, after)
            or not _same_snapshot(before, path.stat())
        ):
            raise Mp3FrameGainError("The file changed during MP3 gain staging or verification.")
    except OSError as exc:
        raise Mp3FrameGainError("The exact MP3 gain file could not be verified.") from exc


def _analyze(data: bytes, steps: int) -> tuple[Mp3FrameGainPlan, MpegStreamLayout, _HeaderDetails]:
    try:
        layout = read_layout(data)
    except ValueError as exc:
        raise Mp3FrameGainError("The MP3 stream has an unreadable tag layout.") from exc
    if layout is None or not layout.complete_stream or layout.leading_junk or layout.lame_leftover:
        raise Mp3FrameGainError("The MP3 is not one complete Layer III stream.")
    if layout.mpeg_crc_patches:
        raise Mp3FrameGainError("The MP3 has invalid frame checksums.")
    header = _check_metadata_frame(data, layout)
    expected = layout.samples - header.trimmed_samples
    if expected <= 0:
        raise Mp3FrameGainError("The MP3 has no complete decoded samples.")
    return (
        Mp3FrameGainPlan(
            steps,
            len(data),
            hashlib.sha256(data).hexdigest(),
            layout.sample_rate,
            1 if layout.channel_mode == 3 else 2,
            layout.frame_count,
            expected,
        ),
        layout,
        header,
    )


def _check_metadata_frame(data: bytes, layout: MpegStreamLayout) -> _HeaderDetails:
    start = layout.first_frame
    header = parse_frame_header(data, start)
    if header is None:
        raise Mp3FrameGainError("The first MP3 frame could not be verified.")
    side_size = _side_info_size(header)
    crc_bytes = 0 if data[start + 1] & 1 else 2
    marker = start + 4 + crc_bytes + side_size
    vbr = layout.vbr
    if vbr is None:
        if data[marker : marker + 4] in {b"Xing", b"Info"}:
            raise Mp3FrameGainError("The MP3 has an unsupported seek header.")
        return _HeaderDetails()
    if (
        not vbr.skipped_by_decoders
        or vbr.frames not in {layout.frame_count, layout.frame_count + 1}
        or vbr.byte_count not in {layout.stream_bytes, layout.stream_bytes - vbr.length}
    ):
        raise Mp3FrameGainError("The MP3 seek header does not match the complete audio stream.")
    if crc_bytes:
        checksum = _mpeg_checksum(data[start + 2 : start + 4] + data[start + 6 : marker])
        if data[start + 4 : start + 6] != checksum:
            raise Mp3FrameGainError("The MP3 seek frame has an invalid checksum.")
        # LAME may place the first-frame marker over the final CRC-adjusted side bits.
        marker -= crc_bytes
    if vbr.kind == "VBRI":
        return _HeaderDetails()
    flags = vbr.flags
    if flags is None or flags & ~0xF:
        raise Mp3FrameGainError("The MP3 seek header format could not be verified.")
    encoder = marker + 16 + (100 if flags & 4 else 0) + (4 if flags & 8 else 0)
    if data[encoder : encoder + 4] not in _LAME_ENCODERS:
        return _HeaderDetails()
    if encoder + 36 > layout.frames_start:
        raise Mp3FrameGainError("The MP3 gapless information is incomplete.")
    gapless = int.from_bytes(data[encoder + 21 : encoder + 24], "big")
    delay, padding = divmod(gapless, 4096)
    music_crc_at = encoder + 32
    music_crc = int.from_bytes(data[music_crc_at : music_crc_at + 2], "big")
    tag_crc = int.from_bytes(data[music_crc_at + 2 : music_crc_at + 4], "big")
    if not (music_crc or tag_crc) and data[encoder : encoder + 4] != b"LAME":
        return _HeaderDetails(delay + padding)
    if not _matches_tag_checksum(data, layout, music_crc_at, tag_crc) or (
        music_crc != _music_checksum(memoryview(data)[layout.frames_start : layout.frames_end])
    ):
        raise Mp3FrameGainError("The MP3 music or seek-header checksum does not match.")
    return _HeaderDetails(delay + padding, music_crc_at)


def _matches_tag_checksum(data: bytes, layout: MpegStreamLayout, offset: int, crc: int) -> bool:
    start = layout.first_frame
    if crc == _crc16_arc(data[start : offset + 2]):
        return True
    # The old muxer behavior can include uninitialized checksum positions in the nominal
    # range. Those positions were zero before the muxer wrote the result.
    if data[offset - 32 : offset - 28] not in {b"Lavc", b"Lavf"}:
        return False
    frame = bytearray(data[start : layout.frames_start])
    frame[offset - start + 2 : offset - start + 4] = b"\0\0"
    check = frame[:_FFMPEG_TAG_CHECKSUM_BYTES].ljust(_FFMPEG_TAG_CHECKSUM_BYTES, b"\0")
    return crc == _crc16_arc(bytes(check))


def _music_checksum(data: memoryview) -> int:
    crc = 0
    for byte in data:
        crc = (crc >> 8) ^ _ARC_TABLE[(crc ^ byte) & 0xFF]
    return crc


def _adjust_frames(
    data: bytes,
    layout: MpegStreamLayout,
    steps: int,
    output: bytearray | None,
    is_cancelled: Callable[[], bool] | None,
) -> None:
    mono = layout.channel_mode == 3
    for offset in layout.frame_offsets:
        _check_cancelled(is_cancelled)
        header = parse_frame_header(data, offset)
        if header is None or (header.channel_mode == 3) != mono:
            raise Mp3FrameGainError("The MP3 changes channel count inside the stream.")
        protected = not data[offset + 1] & 1
        side_start = offset + (6 if protected else 4)
        side_end = side_start + _side_info_size(header)
        if side_end > offset + header.length:
            raise Mp3FrameGainError("The MP3 frame side information is incomplete.")
        for bit in _gain_offsets(header):
            byte_offset = side_start + bit // 8
            shift = 8 - bit % 8
            pair = (data[byte_offset] << 8) | data[byte_offset + 1]
            new_gain = ((pair >> shift) & 0xFF) + steps
            if not 0 <= new_gain <= 255:
                raise Mp3FrameGainError("The requested step exceeds an MP3 frame's gain range.")
            if output is not None:
                # Neighboring side information bits stay exactly as read.
                updated = (pair & ~(0xFF << shift)) | (new_gain << shift)
                output[byte_offset : byte_offset + 2] = updated.to_bytes(2, "big")
        if protected and output is not None:
            output[offset + 4 : offset + 6] = _mpeg_checksum(
                bytes(output[offset + 2 : offset + 4] + output[side_start:side_end])
            )


def _gain_offsets(header: FrameHeader) -> range:
    mono = header.channel_mode == 3
    channels = 1 if mono else 2
    if header.version_bits == 3:
        # Reservoir pointer, private bits and scfsi precede the two granules. Each channel
        # then has 12 bits of main-data length and 9 bits of big-values count before gain.
        start = (18 if mono else 20) + 21
        stride = 59
        count = 2 * channels
    else:
        start = (9 if mono else 10) + 21
        stride = 63
        count = channels
    return range(start, start + stride * count, stride)


def _adjusted_bytes(
    source: Path, plan: Mp3FrameGainPlan, is_cancelled: Callable[[], bool] | None
) -> bytearray:
    _check_steps(plan.steps)
    data = _read_media(source, expected_size=plan.source_size)
    if hashlib.sha256(data).hexdigest() != plan.source_sha256:
        raise Mp3FrameGainError("The source changed after the MP3 gain preview.")
    current, layout, header = _analyze(data, plan.steps)
    if current != plan:
        raise Mp3FrameGainError("The source no longer matches the MP3 gain plan.")
    changed = bytearray(data)
    _adjust_frames(data, layout, plan.steps, changed, is_cancelled)
    if (offset := header.music_crc_offset) is not None:
        music_crc = _music_checksum(memoryview(changed)[layout.frames_start : layout.frames_end])
        changed[offset : offset + 2] = music_crc.to_bytes(2, "big")
        tag_crc = _crc16_arc(bytes(changed[layout.first_frame : offset + 2]))
        changed[offset + 2 : offset + 4] = tag_crc.to_bytes(2, "big")
    return changed


def _write_stage(
    source: Path, staged: Path, plan: Mp3FrameGainPlan, is_cancelled: Callable[[], bool] | None
) -> os.stat_result:
    _check_cancelled(is_cancelled)
    changed = _adjusted_bytes(source, plan, is_cancelled)
    owned = None
    try:
        with staged.open("xb") as output:
            owned = os.fstat(output.fileno())
            output.write(changed)
            output.flush()
            os.fsync(output.fileno())
    except FileExistsError as exc:
        raise Mp3FrameGainError("The disposable MP3 gain stage already exists.") from exc
    except OSError as exc:
        if owned is not None:
            _discard_owned_stage(staged, owned)
        raise Mp3FrameGainError("The disposable MP3 gain stage could not be written.") from exc
    return owned


def _discard_owned_stage(staged: Path, owned: os.stat_result) -> None:
    with suppress(OSError):
        if os.path.samestat(staged.lstat(), owned):
            staged.unlink()


def _compare_pcm(
    source: Path,
    staged: Path,
    plan: Mp3FrameGainPlan,
    ffmpeg: str,
    is_cancelled: Callable[[], bool] | None,
) -> tuple[float, str]:
    limit = plan.expected_sample_frames * plan.channels * _PCM_WIDTH
    factor = 2.0 ** (plan.steps / 4.0)
    reference: Queue[bytes] = Queue(maxsize=2)
    stop = Event()
    output_pcm = hashlib.sha256()
    source_bytes = compared_bytes = 0
    pending = b""
    maximum_error = 0.0

    def reference_cancelled() -> bool:
        return stop.is_set() or (is_cancelled is not None and is_cancelled())

    def publish(chunk: bytes) -> None:
        nonlocal source_bytes
        source_bytes += len(chunk)
        if source_bytes > limit or len(chunk) % _PCM_WIDTH:
            raise Mp3FrameGainError("The full MP3 decode has an unexpected sample count.")
        while True:
            _check_cancelled(reference_cancelled)
            try:
                reference.put(chunk, timeout=_PIPE_POLL_SECONDS)
                return
            except Full:
                continue

    with paired_verification() as decoder:
        source_done = decoder.submit(_decode_pcm, source, ffmpeg, publish, reference_cancelled)

        def next_reference_chunk() -> bytes:
            while True:
                _check_cancelled(is_cancelled)
                try:
                    return reference.get(timeout=_PIPE_POLL_SECONDS)
                except Empty:
                    if source_done.done():
                        source_done.result()
                        with suppress(Empty):
                            return reference.get_nowait()
                        raise Mp3FrameGainError(
                            "The full MP3 decode has an unexpected sample count."
                        ) from None

        def compare(chunk: bytes) -> None:
            nonlocal compared_bytes, maximum_error, pending
            if compared_bytes + len(chunk) > limit or len(chunk) % _PCM_WIDTH:
                raise Mp3FrameGainError("The MP3 gain changed the decoded sample count.")
            offset = 0
            while offset < len(chunk):
                if not pending:
                    pending = next_reference_chunk()
                count = min(len(chunk) - offset, len(pending))
                error = _compare_samples(pending[:count], chunk[offset : offset + count], factor)
                maximum_error = max(maximum_error, error)
                pending = pending[count:]
                offset += count
            compared_bytes += len(chunk)
            output_pcm.update(chunk)

        try:
            _decode_pcm(staged, ffmpeg, compare, is_cancelled)
            if compared_bytes != limit:
                raise Mp3FrameGainError("The MP3 gain changed the decoded sample count.")
            source_done.result()
        finally:
            # Either side can fail first. Release a blocked publisher and its subprocess before
            # the executor joins the reader, including when a staging attempt is cancelled.
            stop.set()
    return maximum_error, output_pcm.hexdigest()


def _decode_pcm(
    path: Path,
    ffmpeg: str,
    consume: Callable[[bytes], None],
    is_cancelled: Callable[[], bool] | None,
) -> None:
    command = [
        ffmpeg,
        "-nostdin",
        "-hide_banner",
        "-v",
        "error",
        "-xerror",
        "-err_detect",
        "crccheck+explode",
        *LOCAL_AUDIO_INPUT_OPTIONS,
        "-f",
        "mp3",
        "-c:a",
        "mp3float",
        "-i",
        str(path),
        "-map",
        "0:a:0",
        "-c:a",
        "pcm_f32le",
        "-f",
        "f32le",
        "pipe:1",
    ]
    try:
        result = run_streaming(
            command, timeout=decode_timeout(path), on_stdout=consume, is_cancelled=is_cancelled
        )
    except OSError as exc:
        raise Mp3FrameGainError("The full MP3 gain decode could not be verified.") from exc
    _check_cancelled(is_cancelled)
    if result.returncode or result.stderr or result.timed_out or result.cancelled:
        raise Mp3FrameGainError("The MP3 gain requires a full, clean decode of both files.")


def _compare_samples(reference: bytes, output: bytes, factor: float) -> float:
    original = array.array("f", reference)
    adjusted = array.array("f", output)
    if sys.byteorder == "big":
        original.byteswap()
        adjusted.byteswap()
    maximum_error = 0.0
    for before, after in zip(original, adjusted, strict=True):
        if not math.isfinite(before) or not math.isfinite(after) or abs(after) > 1.0:
            raise Mp3FrameGainError("The MP3 gain produced clipping or invalid audio.")
        expected = before * factor
        difference = abs(expected - after)
        # The decoder's floating-point synthesis and the float gain arithmetic have different
        # rounding orders. Check every sample against a bounded absolute/relative tolerance.
        if difference > max(_SAMPLE_ABSOLUTE_TOLERANCE, abs(expected) * _SAMPLE_RELATIVE_TOLERANCE):
            raise Mp3FrameGainError(
                "The complete decoded MP3 does not have the planned uniform gain."
            )
        maximum_error = max(maximum_error, difference)
    return maximum_error
