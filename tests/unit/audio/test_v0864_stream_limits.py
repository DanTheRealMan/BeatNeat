"""0.8.64: the stream check's limits (review T1008): bounded memory and time, the whole stream or a
plain "not checked", and no missing frames counted across a span it cannot trust.

Found by the review of the first version: it held the file, an offset per frame and a tuple per
break in memory, trusted the first header's kind of stream for the whole file (a joined file was
walked in part, and four malformed leading headers hid a real stream behind three false breaks),
and dropped the whole checksum category of a file that mixes empty checksums with wrong ones.
Synthetic streams and local LAME encodes only.
"""

from __future__ import annotations

import io
import itertools
import os
import shutil
import subprocess  # nosec B404
import tracemalloc
from pathlib import Path
from typing import Any

import pytest
from tests.unit.audio.test_v0864_empty_checksums import _measured, _protected, lame

from beatneat.audio import decode_verify
from beatneat.audio import mpeg_stream_continuity as walk
from beatneat.audio.mpeg_header_repair import read_layout
from beatneat.audio.mpeg_stream_continuity import stream_continuity, walk_stream
from beatneat.domain.decode_verify import (
    STREAM_UNCHECKED_CODE,
    DecodeMeasurement,
    verdict,
)

__all__ = ["lame"]  # the module-scoped LAME encode, as a fixture here too

_FOUND = shutil.which("ffmpeg")
FFMPEG = os.path.realpath(_FOUND) if _FOUND else None
needs_ffmpeg = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg is not installed")


def _encode(
    path: Path, sample_rate: int, channels: int, *rate: str, duration: float = 2.4
) -> bytes:
    assert FFMPEG is not None
    subprocess.run(  # nosec B603
        [
            FFMPEG,
            "-nostdin",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"anoisesrc=d={duration}:c=pink:r={sample_rate}:a=0.3:seed=42",
            "-ac",
            str(channels),
            "-c:a",
            "libmp3lame",
            "-threads",
            "1",
            *rate,
            str(path),
        ],
        check=True,
        capture_output=True,
    )
    return path.read_bytes()


def _dense_frame(begin: int, used: int) -> bytes:
    """One 24-byte frame: MPEG-2 Layer III, 8 kb/s, 24 kHz, protected stereo (one byte of audio
    data), its data starting ``begin`` bytes back and ``used`` bits long."""

    side = ((begin << (136 - 8)) | (used << (136 - 10 - 12))).to_bytes(17, "big")
    frame = b"\xff\xf2\x14\x00" + b"\0\0" + side + b"\0"
    assert len(frame) == 24
    return frame


class _Repeated(io.RawIOBase):
    """A stream of ``count`` copies of ``frame`` that is never in memory as a whole."""

    def __init__(self, frame: bytes, count: int) -> None:
        self._frame = frame
        self.size = len(frame) * count
        self._position = 0
        self.largest_read = 0

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def seek(self, offset: int, whence: int = 0) -> int:
        base = {0: 0, 1: self._position, 2: self.size}[whence]
        self._position = base + offset
        return self._position

    def tell(self) -> int:
        return self._position

    def read(self, size: int = -1) -> bytes:
        assert size >= 0, "the walk reads a bounded amount at a time"
        self.largest_read = max(self.largest_read, size)
        size = max(0, min(size, self.size - self._position))
        lead = self._position % len(self._frame)
        data = (self._frame * (size // len(self._frame) + 2))[lead : lead + size]
        self._position += size
        return data


# -- the checksums of a mixed file ---------------------------------------------------------------


@needs_ffmpeg
def test_empty_checksums_do_not_hide_wrong_ones(tmp_path: Path, lame: bytes) -> None:
    """1,133 empty checksums and 17 that are there and wrong, each over audio that was changed:
    the empty ones prove nothing, the 17 prove damage."""

    empty, right = _protected(lame, "empty"), _protected(lame, "right")
    layout = read_layout(empty)
    assert layout is not None
    mixed = bytearray(empty)
    corrupted = 0
    for offset in layout.frame_offsets[30:1050:60]:
        stored = right[offset + 4 : offset + 6]
        if stored == b"\0\0":
            continue
        mixed[offset + 4 : offset + 6] = stored
        mixed[offset + 11] ^= 0x20  # the first granule's global gain: valid, but other audio
        corrupted += 1
    measurement = _measured(tmp_path / "mixed.mp3", bytes(mixed))
    assert measurement.empty_checksums and measurement.crc_wrong == corrupted >= 12
    # What counts is what the walk itself found, not a difference of two counts of lines: ffmpeg
    # reports one mismatch more than there are frames.
    assert measurement.error_kinds["crc_mismatch"] > measurement.crc_placeholders + corrupted
    assert measurement.counted_errors == corrupted
    for sensitivity in ("strict", "standard"):
        assert verdict(measurement, sensitivity).verdict == "damaged"


def test_a_stream_walked_in_part_excuses_no_checksum() -> None:
    whole = DecodeMeasurement(
        status="decoded",
        codec="mp3",
        decoded_seconds=120.0,
        header_seconds=120.0,
        decode_errors=4_600,
        error_kinds={"crc_mismatch": 4_600},
        crc_frames=4_600,
        crc_placeholders=4_600,
        stream_state="checked",
        stream_unwalked_headers=0,
    )
    assert whole.empty_checksums and verdict(whole).verdict == "verified"
    for state in ("partial", "too_large", "too_slow", "unwalkable", "unread", None):
        part = DecodeMeasurement(
            status="decoded",
            codec="mp3",
            decoded_seconds=120.0,
            header_seconds=120.0,
            decode_errors=4_600,
            error_kinds={"crc_mismatch": 4_600},
            crc_frames=4_600,
            crc_placeholders=4_600,
            stream_state=state,
        )
        assert not part.empty_checksums and verdict(part).verdict == "damaged"


# -- memory and time -----------------------------------------------------------------------------


@pytest.mark.parametrize(("begin", "used", "breaks"), [(0, 8, False), (2, 24, True)])
# GitHub's hosted runner (2 physical cores, branch coverage) took 134 s, near the 180 s limit.
@pytest.mark.timeout(600)
def test_the_walk_keeps_no_more_for_a_long_stream(
    monkeypatch: pytest.MonkeyPatch, begin: int, used: int, breaks: bool
) -> None:
    """The densest frames there are, without and with a break at (nearly) every one: 8 times the
    frames take the same memory (the first version took about 11 bytes for each byte of input)."""

    # Memory is measured here, not time: under coverage a slow runner passed the 120 s walk limit.
    monkeypatch.setattr(walk, "MAX_WALK_SECONDS", 3600.0)
    peaks = []
    for count in (20_000, 160_000):
        source = _Repeated(_dense_frame(begin, used), count)
        tracemalloc.start()
        try:
            found = walk_stream(source, source.size)
            _now, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        assert found.state == "checked" and found.frames == count
        assert (found.breaks > count * 0.9) is breaks
        assert len(found.break_seconds) == (walk.MAX_BREAK_POSITIONS if breaks else 0)
        assert source.largest_read <= walk.CHUNK_BYTES
        peaks.append(peak)
    assert peaks[1] < 3 * 1024 * 1024
    assert peaks[1] < peaks[0] * 1.5


def test_frames_that_claim_more_data_than_there_is_are_not_walked() -> None:
    """The review's stress fixture: every frame declares 4,095 bits where it has one byte."""

    assert stream_continuity(_dense_frame(0, 4_095) * 2_000) is None


@pytest.mark.parametrize("limit", ["bytes", "frames"])
def test_a_stream_over_the_limit_is_too_large_to_check(
    monkeypatch: pytest.MonkeyPatch, limit: str
) -> None:
    if limit == "bytes":
        monkeypatch.setattr(walk, "MAX_STREAM_BYTES", 24 * 999)
    else:
        monkeypatch.setattr(walk, "MAX_STREAM_FRAMES", 999)
    source = _Repeated(_dense_frame(2, 24), 1_000)
    found = walk_stream(source, source.size)
    # Nothing that was counted up to the limit is passed off as the whole file's.
    assert found.state == "too_large"
    assert (found.frames, found.breaks, found.break_seconds) == (0, 0, ())
    assert (found.crc_frames, found.crc_placeholders, found.crc_wrong) == (0, 0, 0)
    if limit == "bytes":
        assert source.largest_read == 0  # refused by its size, before a byte is read


def test_a_file_that_grows_while_it_is_walked_is_read_no_further() -> None:
    source = _Repeated(_dense_frame(0, 8), 5_000)
    found = walk_stream(source, 24 * 1_000)  # the size it had when it was opened
    assert found.state == "checked" and found.frames == 1_000
    assert source.tell() <= 24 * 1_000


@pytest.mark.parametrize("content", ["frames", "no sync at all", "false syncs"])
def test_the_walk_stops_at_its_time_limit(content: str) -> None:
    unit = {
        "frames": _dense_frame(0, 8),
        "no sync at all": bytes(24),
        "false syncs": b"\xff\xfb\x90\x00" * 6,
    }[content]
    source = _Repeated(unit, 200_000)
    ticks = iter(range(0, 10_000_000, 30))
    found = walk_stream(source, source.size, clock=lambda: float(next(ticks)))
    assert found.state == "too_slow" and found.frames == 0 and found.breaks == 0
    assert source.tell() < source.size  # it did not read the rest either


def test_a_cancel_stops_the_walk() -> None:
    source = _Repeated(_dense_frame(0, 8), 200_000)
    calls = iter([False, True])
    with pytest.raises(walk.WalkCancelled):
        walk_stream(source, source.size, is_cancelled=lambda: next(calls, True))
    assert source.tell() < source.size


@needs_ffmpeg
def test_too_large_is_said_plainly_and_is_no_finding_against_the_file(
    tmp_path: Path, lame: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(walk, "MAX_STREAM_BYTES", 10)
    measurement = _measured(tmp_path / "large.mp3", lame)
    assert measurement.stream_state == "too_large"
    assert measurement.stream_breaks is None and measurement.crc_frames is None
    judged = verdict(measurement)
    assert judged.verdict == "verified"
    (note,) = judged.findings
    assert (note.code, note.severity) == (STREAM_UNCHECKED_CODE, "note")
    assert note.text == "not checked for glitches: the file is too large to check"
    assert judged.summary == f"No damage found; {note.text}"
    # The note survives being stored.
    from beatneat.domain.decode_verify import judgement_from_document

    again = judgement_from_document(
        [finding.document() for finding in judged.findings], judged.verdict
    )
    assert again == judged


# -- the whole stream, and only what can be trusted ----------------------------------------------


@needs_ffmpeg
def test_two_kinds_of_stream_in_one_file_are_both_walked(tmp_path: Path) -> None:
    first = _encode(tmp_path / "first.mp3", 44_100, 2, "-b:a", "128k")
    second = _encode(tmp_path / "second.mp3", 22_050, 1, "-b:a", "48k")
    one, two = read_layout(first), read_layout(second)
    assert one is not None and two is not None
    joined = stream_continuity(first + second[two.frame_offsets[0] :])
    assert joined is not None and joined.state == "checked"
    assert joined.frames == one.frame_count + two.frame_count and joined.segments == 2
    assert joined.breaks == 0  # the join itself is no missing frame


@needs_ffmpeg
def test_malformed_leading_headers_do_not_hide_the_real_stream(tmp_path: Path) -> None:
    data = _encode(tmp_path / "real.mp3", 44_100, 2, "-b:a", "128k")
    layout = read_layout(data)
    assert layout is not None
    # Four matching MPEG-2 headers whose side information claims more data than there is.
    side = (4_095 << (136 - 10 - 12)).to_bytes(17, "big")
    fake = b"\xff\xf3\x14\x00" + side + bytes(3)
    found = stream_continuity(fake * 4 + data[layout.frame_offsets[0] :])
    assert found is not None and found.frames == layout.frame_count and found.breaks == 0


@needs_ffmpeg
def test_a_span_that_is_no_mp3_is_recorded_and_counts_no_break(tmp_path: Path) -> None:
    data = _encode(tmp_path / "gap.mp3", 44_100, 2, "-b:a", "128k", duration=12)
    layout = read_layout(data)
    assert layout is not None
    offsets = layout.frame_offsets
    junk = bytes((index * 37 + 11) & 0x7F for index in range(4_000))
    # Twelve frames are gone and 4,000 bytes of something else stand in their place, three times.
    spoiled = data[: offsets[100]]
    for start, stop in ((112, 200), (212, 300), (312, len(offsets) - 1)):
        spoiled += junk + data[offsets[start] : offsets[stop]]
    found = stream_continuity(spoiled)
    assert found is not None and found.state == "partial"
    assert found.skipped_bytes == 3 * len(junk)
    # What lies across such a span says nothing about missing frames.
    assert found.breaks == 0
    measurement = _measured(tmp_path / "spoiled.mp3", spoiled)
    note = next(
        finding
        for finding in verdict(measurement).findings
        if finding.code == STREAM_UNCHECKED_CODE
    )
    assert note.severity == "note"
    assert note.text == (
        "checked for glitches only in part: 12,000 bytes inside the stream are no MP3 frames "
        "the check can follow"
    )


@needs_ffmpeg
def test_a_frame_with_impossible_side_information_is_no_evidence(tmp_path: Path) -> None:
    data = _encode(tmp_path / "impossible.mp3", 44_100, 2, "-b:a", "128k", duration=12)
    layout = read_layout(data)
    assert layout is not None
    spoiled = bytearray(data)
    for index in range(60, 400, 40):
        side = layout.frame_offsets[index] + 4
        value = int.from_bytes(spoiled[side : side + 32], "big")
        for block in range(4):  # part2_3_length: 4,095 bits for each granule and channel
            value |= 0xFFF << (256 - (20 + block * 59) - 12)
        spoiled[side : side + 32] = value.to_bytes(32, "big")
    found = stream_continuity(bytes(spoiled))
    assert found is not None and found.frames + found.invalid_frames == layout.frame_count
    assert found.invalid_frames == 9 and found.breaks == 0 and found.state == "partial"


@needs_ffmpeg
@pytest.mark.parametrize(
    ("sample_rate", "channels", "rate"),
    [
        (44_100, 2, ("-b:a", "320k")),
        (44_100, 1, ("-q:a", "3")),
        (44_100, 2, ("-q:a", "3", "-joint_stereo", "1")),
        (22_050, 1, ("-b:a", "48k")),
        (24_000, 2, ("-q:a", "4")),
        (11_025, 1, ("-b:a", "24k")),
        (12_000, 2, ("-q:a", "4")),
    ],
)
def test_clean_encodes_are_walked_whole(
    tmp_path: Path, sample_rate: int, channels: int, rate: tuple[str, ...]
) -> None:
    data = _encode(tmp_path / "clean.mp3", sample_rate, channels, *rate)
    layout = read_layout(data)
    found = stream_continuity(data)
    assert layout is not None and found is not None
    assert found.state == "checked" and found.frames == layout.frame_count > 30
    assert found.breaks == 0 and found.invalid_frames == 0 and found.segments == 1


@needs_ffmpeg
def test_a_few_lost_frames_can_break_the_stream_without_one_warning(tmp_path: Path) -> None:
    """Why the targeted re-check cannot find every such file: warnings are an incomplete selector
    (documented; a full re-check finds it)."""

    encoded = _encode(tmp_path / "seeded.mp3", 44_100, 2, "-b:a", "128k", duration=12)
    layout = read_layout(encoded)
    assert layout is not None
    offsets = [*layout.frame_offsets, layout.frames_end]
    frames = [encoded[a:b] for a, b in itertools.pairwise(offsets)]
    removed: set[int] = set()
    measurement = None
    cuts = 0
    for center in (60, 200, 350):
        for start in range(center, center + 30):
            for count in (1, 2, 3):
                candidate = removed | set(range(start, start + count))
                data = b"".join(frame for i, frame in enumerate(frames) if i not in candidate)
                found = stream_continuity(data)
                assert found is not None
                if found.breaks <= cuts:
                    continue
                tried = _measured(tmp_path / "cut.mp3", data)
                if tried.decode_warnings == tried.decode_errors == 0:
                    removed, measurement, cuts = candidate, tried, cuts + 1
                    break
            else:
                continue
            break
    assert cuts == 3 and measurement is not None
    assert measurement.glitches and measurement.decode_warnings == 0


def test_free_format_is_not_walked() -> None:
    assert stream_continuity((b"\xff\xfb\x00\x00" + bytes(413)) * 10) is None


@needs_ffmpeg
def test_a_decoder_that_fails_midway_is_no_completed_measurement(
    tmp_path: Path, lame: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "midway.mp3"
    path.write_bytes(lame)
    real = decode_verify._run

    def failing(*arguments: Any, **options: Any) -> Any:
        run = real(*arguments, **options)
        run.returncode = 1
        return run

    monkeypatch.setattr(decode_verify, "_run", failing)
    measurement = decode_verify.verify_file(path, ffmpeg=FFMPEG)
    assert measurement.status == "incomplete" and not measurement.completed
    assert measurement.error == "ffmpeg ended with exit code 1 before the decode was complete"
    monkeypatch.setattr(decode_verify, "_run", real)
    whole = decode_verify.verify_file(path, ffmpeg=FFMPEG)
    assert whole.completed and whole.error is None


def test_a_file_that_cannot_be_read_again_is_said_and_due(tmp_path: Path) -> None:
    from beatneat.domain.decode_verify import VERIFY_VERSION, due_again

    missing = decode_verify._continuity(tmp_path / "gone.mp3", "mp3", None)
    assert missing is not None and missing.state == "unread"
    assert decode_verify._continuity(tmp_path / "gone.flac", "flac", None) is None
    measurement = DecodeMeasurement(status="decoded", codec="mp3", stream_state="unread")
    assert due_again(VERIFY_VERSION, measurement)
    again = DecodeMeasurement.from_document(measurement.document())
    assert again.stream_state == "unread" and due_again(VERIFY_VERSION, again)
