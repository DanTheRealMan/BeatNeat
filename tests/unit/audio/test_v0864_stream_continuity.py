"""0.8.64: an MPEG Layer III stream whose frames do not follow one another plays with glitches.

A skipping MP3 had every frame of its intact copy, except
5,430 frames missing in 351 places; ffmpeg decoded it without one error and its overread warnings
came at the intact copy's rate. Where frames are missing, the frame after the gap points back into
the bit reservoir for data that now belongs to another frame (its main data starts before the
previous frame's ended): ``audio/mpeg_stream_continuity`` counts those breaks, and enough of them
make the Full decode check's finding Plays with glitches.

Synthetic MP3s only (ffmpeg encodes pink noise with LAME): frames dropped in many places are
found; the harmless cases stay clean: a padded tag area with junk before the first frame and tags
after the last, a garbled Xing/LAME header, a file cut at the start or with a truncated last
frame, one join of two encodes, and overread warnings in every frame (an old encoder's short
Huffman parts), which are counted by kind. Skipped where ffmpeg is not installed.
"""

from __future__ import annotations

import itertools
import os
import shutil
import subprocess  # nosec B404
from pathlib import Path

import pytest

from beatneat.audio import decode_verify
from beatneat.audio.mpeg_header_repair import read_layout
from beatneat.audio.mpeg_stream_continuity import (
    MIN_OVERLAP_BYTES,
    StreamContinuity,
    stream_continuity,
)
from beatneat.domain.decode_verify import GLITCH_CODE, GLITCH_MIN_BREAKS, verdict

_FOUND = shutil.which("ffmpeg")
# The real file, not a link to it (starting a program through a link costs the system memory).
FFMPEG = os.path.realpath(_FOUND) if _FOUND else None
needs_ffmpeg = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg is not installed")


def _encode(path: Path, seconds: float = 40.0) -> bytes:
    assert FFMPEG is not None
    subprocess.run(  # nosec B603
        [
            FFMPEG,
            "-nostdin",
            "-hide_banner",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"anoisesrc=d={seconds}:c=pink:r=44100:a=0.3",
            "-ac",
            "2",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "128k",
            str(path),
        ],
        check=True,
        capture_output=True,
    )
    return path.read_bytes()


def _frames(data: bytes) -> tuple[bytes, list[bytes], bytes]:
    """The bytes before the first audio frame, each audio frame, and the bytes after the last."""

    layout = read_layout(data)
    assert layout is not None
    offsets = [*layout.frame_offsets, layout.frames_end]
    frames = [data[offsets[index] : offsets[index + 1]] for index in range(len(offsets) - 1)]
    return data[: layout.frame_offsets[0]], frames, data[layout.frames_end :]


def _judged(path: Path, data: bytes) -> tuple[decode_verify.DecodeMeasurement, list[str]]:
    path.write_bytes(data)
    measurement = decode_verify.verify_file(path, ffmpeg=FFMPEG)
    assert measurement.status == "decoded"
    return measurement, [finding.code for finding in verdict(measurement).findings]


@pytest.fixture(scope="module")
def encoded(tmp_path_factory: pytest.TempPathFactory) -> bytes:
    if FFMPEG is None:
        pytest.skip("ffmpeg is not installed")
    return _encode(tmp_path_factory.mktemp("encoded") / "clean.mp3")


def test_not_an_mpeg_stream_is_not_walked() -> None:
    assert stream_continuity(b"") is None
    assert stream_continuity(b"This is not audio at all. " * 400) is None
    assert MIN_OVERLAP_BYTES == 2


@needs_ffmpeg
def test_a_clean_mp3_has_no_breaks_and_stays_verified(tmp_path: Path, encoded: bytes) -> None:
    continuity = stream_continuity(encoded)
    assert isinstance(continuity, StreamContinuity)
    assert continuity.frames > 1_000 and continuity.breaks == 0
    measurement, codes = _judged(tmp_path / "clean.mp3", encoded)
    assert measurement.stream_frames == continuity.frames and measurement.stream_breaks == 0
    assert measurement.warning_kinds == {} and codes == []


@needs_ffmpeg
def test_frames_missing_in_many_places_play_with_glitches(tmp_path: Path, encoded: bytes) -> None:
    head, frames, tail = _frames(encoded)
    layout = read_layout(encoded)
    assert layout is not None and layout.vbr is not None
    # Keep 20 frames, lose 4, again and again: about 0.1 s missing every half second. As in the
    # Library's damaged file, no VBR header frame counts the frames, so the header's length is
    # the bytes' (no "decodes shorter" finding).
    kept = [frame for index, frame in enumerate(frames) if index % 24 < 20]
    damaged = head[: layout.vbr.offset] + b"".join(kept) + tail
    continuity = stream_continuity(damaged)
    assert continuity is not None and continuity.breaks >= GLITCH_MIN_BREAKS
    assert continuity.break_seconds and all(
        later > earlier for earlier, later in itertools.pairwise(continuity.break_seconds)
    )
    measurement, codes = _judged(tmp_path / "skips.mp3", damaged)
    assert measurement.stream_breaks == continuity.breaks
    assert GLITCH_CODE in codes
    judged = verdict(measurement)
    # Information: worth a look, never damage on account of the glitches.
    assert judged.verdict == "attention"
    text = next(finding.text for finding in judged.findings if finding.code == GLITCH_CODE)
    assert text.startswith("plays with glitches (the music jumps at ")
    assert "where MPEG frames are missing or damaged: 0:0" in text and "more)" in text
    glitch = next(finding for finding in judged.findings if finding.code == GLITCH_CODE)
    assert glitch.severity == "attention"


@needs_ffmpeg
def test_a_padded_tag_area_and_junk_stay_clean(tmp_path: Path, encoded: bytes) -> None:
    head, frames, _tail = _frames(encoded)
    body = bytes(65_536)  # an ID3v2 tag of nothing but padding
    size = len(body)
    syncsafe = bytes((size >> shift) & 0x7F for shift in (21, 14, 7, 0))
    padded = (
        b"ID3\x03\x00\x00"
        + syncsafe
        + body
        + bytes(range(250)) * 4  # junk before the first frame
        + head[head.find(b"\xff") :]  # the VBR header frame
        + b"".join(frames)
        + b"APETAGEX"
        + bytes(24)
        + b"TAG"
        + b" " * 125
    )
    measurement, codes = _judged(tmp_path / "padded.mp3", padded)
    # The junk is said to be left out (it could be frames), and is no finding against the file.
    assert measurement.stream_breaks == 0 and codes == ["stream_unchecked"]
    assert verdict(measurement).verdict == "verified"


@needs_ffmpeg
def test_a_garbled_vbr_header_or_one_bad_frame_is_no_glitch(tmp_path: Path, encoded: bytes) -> None:
    layout = read_layout(encoded)
    assert layout is not None and layout.vbr is not None
    garbled = bytearray(encoded)
    for index in range(layout.vbr.offset + 4, layout.vbr.offset + 200):
        garbled[index] = (index * 37) & 0xFF
    measurement, codes = _judged(tmp_path / "bad-xing.mp3", bytes(garbled))
    assert (measurement.stream_breaks or 0) < GLITCH_MIN_BREAKS and GLITCH_CODE not in codes
    first, second = layout.frame_offsets[0], layout.frame_offsets[1]
    bad_first = bytearray(encoded)
    for index in range(first + 4, second):
        bad_first[index] = (index * 91) & 0xFF
    measurement, codes = _judged(tmp_path / "bad-first.mp3", bytes(bad_first))
    assert (measurement.stream_breaks or 0) < GLITCH_MIN_BREAKS and GLITCH_CODE not in codes


@needs_ffmpeg
def test_a_cut_start_a_truncated_end_and_one_join_are_no_glitch(
    tmp_path: Path, encoded: bytes
) -> None:
    layout = read_layout(encoded)
    assert layout is not None
    cut_start = encoded[layout.frame_offsets[50] :]
    measurement, codes = _judged(tmp_path / "cut-start.mp3", cut_start)
    assert measurement.stream_breaks == 0 and codes == []
    cut_end = encoded[: layout.frames_end - 200]
    measurement, codes = _judged(tmp_path / "cut-end.mp3", cut_end)
    assert measurement.stream_breaks == 0 and GLITCH_CODE not in codes
    other = _encode(tmp_path / "other.mp3")
    other_layout = read_layout(other)
    assert other_layout is not None
    half = len(layout.frame_offsets) // 2
    joined = encoded[: layout.frame_offsets[half]] + other[other_layout.frame_offsets[half] :]
    measurement, codes = _judged(tmp_path / "joined.mp3", joined)
    assert (measurement.stream_breaks or 0) < GLITCH_MIN_BREAKS and GLITCH_CODE not in codes


@needs_ffmpeg
def test_overreads_in_every_frame_are_counted_by_kind_and_harmless(
    tmp_path: Path, encoded: bytes
) -> None:
    layout = read_layout(encoded)
    assert layout is not None
    short = bytearray(encoded)
    for offset in layout.frame_offsets:
        # MPEG-1 stereo: 32 bytes of side information; each granule and channel's
        # part2_3_length is 12 bits, 20 bits in and then every 59 bits.
        side = offset + 4 + (0 if short[offset + 1] & 1 else 2)
        value = int.from_bytes(short[side : side + 32], "big")
        for block in range(4):
            shift = 256 - (20 + block * 59) - 12
            used = (value >> shift) & 0xFFF
            if used > 6:
                value = (value & ~(0xFFF << shift)) | ((used - 6) << shift)
        short[side : side + 32] = value.to_bytes(32, "big")
    measurement, codes = _judged(tmp_path / "overread.mp3", bytes(short))
    assert measurement.decode_warnings > 100
    assert measurement.warning_kinds == {"overread": measurement.decode_warnings}
    assert measurement.stream_breaks == 0 and codes == []
    assert verdict(measurement).verdict == "verified"


def test_a_file_too_large_is_not_walked(monkeypatch: pytest.MonkeyPatch) -> None:
    from beatneat.audio import mpeg_stream_continuity

    monkeypatch.setattr(mpeg_stream_continuity, "MAX_STREAM_BYTES", 10)
    found = mpeg_stream_continuity.stream_continuity(bytes(11))
    assert found is not None and found.state == "too_large"
