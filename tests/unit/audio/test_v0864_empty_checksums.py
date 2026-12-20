"""0.8.64: an MP3 whose encoder left every frame checksum empty is not damaged on that alone.

Found on the Library: about 240 of the 326 results with CRC mismatch errors were judged damaged
because their encoder set each frame's protection bit and stored 0x0000 where the checksum goes
(every frame of all 18 sampled files): ffmpeg reports a mismatch in every frame and decodes them
like any other. The others have right checksums but for a few frames: garbled by bit errors, or
no audio at all (a cut last frame, a tag, the VBR header frame).

Synthetic MP3s only: LAME frames repacked as CRC-protected frames (each holding its own audio data,
so the decode is the same whatever the checksum says) with right checksums, empty ones (0x0000),
or wrong non-zero ones in every frame; and real corruption (side information garbled in twelve
frames) on top of right or empty checksums. Skipped where ffmpeg is not installed.
"""

from __future__ import annotations

import os
import shutil
import subprocess  # nosec B404
from pathlib import Path

import pytest

from beatneat.audio import decode_verify
from beatneat.audio.mpeg_duration import parse_frame_header
from beatneat.audio.mpeg_header_repair import _mpeg_checksum, read_layout
from beatneat.audio.mpeg_stream_continuity import stream_continuity
from beatneat.domain.decode_verify import verdict

_FOUND = shutil.which("ffmpeg")
FFMPEG = os.path.realpath(_FOUND) if _FOUND else None
needs_ffmpeg = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg is not installed")
_FRAME_320 = 1044  # an MPEG-1 Layer III frame at 320 kb/s and 44.1 kHz, without padding


def _run(*arguments: str) -> bytes:
    assert FFMPEG is not None
    return subprocess.run(  # nosec B603
        [FFMPEG, "-nostdin", "-hide_banner", "-v", "error", *arguments],
        check=True,
        capture_output=True,
    ).stdout


def _protected(data: bytes, checksum: str) -> bytes:
    """``data``'s LAME frames as CRC-protected 320 kb/s frames whose audio data sits in the frame
    itself (main_data_begin 0), with ``checksum`` ``right``, ``empty`` (0x0000) or ``garbled``."""

    layout = read_layout(data)
    assert layout is not None and layout.vbr is not None
    stream = bytearray()
    parts = []
    for offset in layout.frame_offsets:
        header = parse_frame_header(data, offset)
        assert header is not None and header.channel_mode != 3
        parts.append((offset, data[offset + 4 : offset + 36], len(stream)))
        stream += data[offset + 36 : offset + header.length]
    frames = []
    for offset, side, start in parts:
        value = int.from_bytes(side, "big")
        begin = value >> (256 - 9)
        used = sum((value >> (256 - (20 + block * 59) - 12)) & 0xFFF for block in range(4))
        main = bytes(stream[start - begin : start - begin + (used + 7) // 8])
        own_side = (value & ~(0x1FF << (256 - 9))).to_bytes(32, "big")
        header_bytes = bytes(
            [0xFF, data[offset + 1] & 0xFE, (14 << 4) | (data[offset + 2] & 0x0C), data[offset + 3]]
        )
        right = _mpeg_checksum(header_bytes[2:4] + own_side)
        crc = {
            "right": right,
            "empty": b"\x00\x00",
            "garbled": bytes([right[0] ^ 0x13, right[1]]),
        }[checksum]
        body = header_bytes + crc + own_side + main
        assert len(body) <= _FRAME_320
        frames.append(body + bytes(_FRAME_320 - len(body)))
    return data[: layout.vbr.offset] + b"".join(frames)


def _garbled_side_information(data: bytes) -> bytes:
    """Twelve frames' side information garbled: real damage, whatever the checksums say."""

    layout = read_layout(data)
    assert layout is not None
    damaged = bytearray(data)
    for index in range(100, 1100, 85):
        offset = layout.frame_offsets[index]
        for position in range(offset + 8, offset + 20):
            damaged[position] ^= 0x5A
    return bytes(damaged)


@pytest.fixture(scope="module")
def lame(tmp_path_factory: pytest.TempPathFactory) -> bytes:
    if FFMPEG is None:
        pytest.skip("ffmpeg is not installed")
    path = tmp_path_factory.mktemp("lame") / "plain.mp3"
    _run(
        "-y",
        "-f",
        "lavfi",
        "-i",
        "anoisesrc=d=30:c=pink:r=44100:a=0.3",
        "-ac",
        "2",
        "-c:a",
        "libmp3lame",
        "-b:a",
        "128k",
        str(path),
    )
    return path.read_bytes()


def _measured(path: Path, data: bytes) -> decode_verify.DecodeMeasurement:
    path.write_bytes(data)
    measurement = decode_verify.verify_file(path, ffmpeg=FFMPEG)
    assert measurement.status == "decoded"
    return measurement


@needs_ffmpeg
def test_right_checksums_are_studied_and_verified(tmp_path: Path, lame: bytes) -> None:
    right = _protected(lame, "right")
    continuity = stream_continuity(right)
    assert continuity is not None and continuity.crc_frames == continuity.frames > 1_000
    assert continuity.crc_placeholders == 0 and continuity.crc_wrong == 0
    measurement = _measured(tmp_path / "right.mp3", right)
    assert measurement.decode_errors == 0 and measurement.crc_frames == continuity.frames
    assert verdict(measurement).verdict == "verified"
    # An MP3 without checksums has none to study.
    plain = stream_continuity(lame)
    assert plain is not None and plain.crc_frames == 0


@needs_ffmpeg
def test_empty_checksums_on_intact_audio_are_verified(tmp_path: Path, lame: bytes) -> None:
    right, empty = _protected(lame, "right"), _protected(lame, "empty")
    (tmp_path / "right.mp3").write_bytes(right)
    measurement = _measured(tmp_path / "empty.mp3", empty)
    # The decoder reports a mismatch in every frame, and decodes the same audio.
    assert measurement.error_kinds.get("crc_mismatch", 0) >= measurement.crc_placeholders > 1_000
    assert measurement.empty_checksums and measurement.counted_errors == 0
    pcm = ["-map", "0:a:0", "-f", "s16le", "pipe:1"]
    assert _run("-i", str(tmp_path / "empty.mp3"), *pcm) == _run(
        "-i", str(tmp_path / "right.mp3"), *pcm
    )
    for sensitivity in ("strict", "standard", "lenient"):
        assert verdict(measurement, sensitivity).verdict == "verified"


@needs_ffmpeg
def test_wrong_checksums_that_are_not_empty_still_count(tmp_path: Path, lame: bytes) -> None:
    measurement = _measured(tmp_path / "garbled.mp3", _protected(lame, "garbled"))
    assert measurement.crc_wrong > 1_000 and not measurement.empty_checksums
    assert measurement.counted_errors == measurement.decode_errors
    assert verdict(measurement).verdict == "damaged"


@needs_ffmpeg
def test_real_corruption_stays_damaged_with_right_or_empty_checksums(
    tmp_path: Path, lame: bytes
) -> None:
    right = _measured(
        tmp_path / "right-damaged.mp3", _garbled_side_information(_protected(lame, "right"))
    )
    assert right.crc_wrong == 12 and right.counted_errors == right.decode_errors
    assert verdict(right).verdict == "damaged"
    empty = _measured(
        tmp_path / "empty-damaged.mp3", _garbled_side_information(_protected(lame, "empty"))
    )
    # Frames whose side information cannot be right were not walked, so nothing is excused.
    assert empty.stream_invalid_frames == 12 and not empty.empty_checksums
    assert empty.counted_errors == empty.decode_errors and verdict(empty).verdict == "damaged"


def _overlong_frames(data: bytes) -> bytes:
    """Twelve frames whose side information claims far more audio data than they hold (bit errors
    in ``part2_3_length``), so each next frame seems to start before they ended."""

    layout = read_layout(data)
    assert layout is not None
    damaged = bytearray(data)
    for index in range(100, 1100, 85):
        side = layout.frame_offsets[index] + 6
        value = int.from_bytes(damaged[side : side + 32], "big")
        for block in range(4):
            value |= 0xFFF << (256 - (20 + block * 59) - 12)
        damaged[side : side + 32] = value.to_bytes(32, "big")
    return bytes(damaged)


@needs_ffmpeg
def test_frames_that_claim_more_data_than_there_is_are_decoder_errors_not_glitches(
    tmp_path: Path, lame: bytes
) -> None:
    for checksum in ("right", "empty"):
        data = _overlong_frames(_protected(lame, checksum))
        found = stream_continuity(data)
        assert found is not None and found.invalid_frames == 12 and found.breaks == 0
        measurement = _measured(tmp_path / f"overlong-{checksum}.mp3", data)
        codes = [finding.code for finding in verdict(measurement).findings]
        assert "glitches" not in codes and "decoder_errors" in codes


def _dense(begin: int, used: int, checksum: bytes | None) -> bytes:
    """A 24-byte protected frame (one byte of audio data); ``checksum`` None: the right one."""

    side = ((begin << (136 - 8)) | (used << (136 - 10 - 12))).to_bytes(17, "big")
    right = _mpeg_checksum(b"\x14\x00" + side)
    return b"\xff\xf2\x14\x00" + (right if checksum is None else checksum) + side + b"\0"


@pytest.mark.parametrize(
    ("others", "garbled", "breaks"),
    [
        # The checksum proves the frame garbled: it cannot say that frames are missing.
        ("right", "wrong", 0),
        ("empty", "wrong", 0),
        # Nothing speaks against the break: the side information is what the encoder wrote.
        ("right", "right", 20),
        ("empty", "empty", 20),
        # Checksums that are wrong everywhere prove nothing.
        ("wrong", "wrong", 20),
    ],
)
def test_only_frames_the_checksum_does_not_contradict_are_breaks(
    others: str, garbled: str, breaks: int
) -> None:
    """In four files of the sample every break sat at or right after a frame whose checksum was
    wrong: such a frame cannot say where its audio data starts or ends."""

    checksums = {"right": None, "empty": b"\x00\x00", "wrong": b"\x12\x34"}
    plain = _dense(0, 8, checksums[others])
    # Points two bytes back, into the data of the frames before it.
    reaching = _dense(2, 24, checksums[garbled])
    data = b"".join(reaching if index and index % 50 == 0 else plain for index in range(50 * 21))
    found = stream_continuity(data)
    assert found is not None and found.frames == 1_050 and found.invalid_frames == 0
    assert found.breaks == breaks
