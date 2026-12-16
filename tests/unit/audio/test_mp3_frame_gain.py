from __future__ import annotations

import hashlib
import math
import struct
from pathlib import Path
from threading import Event

import pytest

from beatneat.audio.decoded_audio import decode_audio
from beatneat.audio.lossless_codec import CompletedRun, FfmpegCodec, run_streaming
from beatneat.audio.mp3_frame_gain import (
    MP3_GAIN_STEP_DB,
    Mp3FrameGainError,
    plan_mp3_frame_gain,
    stage_mp3_frame_gain,
    verify_mp3_frame_gain,
    write_mp3_frame_gain_copy,
)
from beatneat.audio.mpeg_duration import parse_frame_header
from beatneat.audio.mpeg_header_repair import _crc16_arc, _mpeg_checksum, read_layout


def _frame(gains: tuple[int, ...], *, protected: bool = False, mono: bool = False) -> bytes:
    header = bytes((0xFF, 0xFA if protected else 0xFB, 0x90, 0xC0 if mono else 0x00))
    facts = parse_frame_header(header)
    assert facts is not None
    side_size = 17 if mono else 32
    side_bits = side_size * 8
    fields = sum(
        gain << (side_bits - (18 if mono else 20) - 21 - 59 * index - 8)
        for index, gain in enumerate(gains)
    )
    side = fields.to_bytes(side_size, "big")
    checksum = _mpeg_checksum(header[2:] + side) if protected else b""
    return (header + checksum + side).ljust(facts.length, b"\0")


def _write_frames(path: Path, *, protected: bool = False) -> bytes:
    stream = _frame((165, 172, 188, 201), protected=protected) * 6
    path.write_bytes(stream)
    return stream


def test_plan_binds_exact_source_and_does_not_write(tmp_path: Path) -> None:
    source = tmp_path / "Source.mp3"
    stream = _write_frames(source)

    plan = plan_mp3_frame_gain(source, -2)

    assert (plan.frame_count, plan.channels, plan.sample_rate) == (6, 2, 44_100)
    assert plan.source_size == len(stream)
    assert plan.source_sha256 == hashlib.sha256(stream).hexdigest()
    assert plan.gain_db == pytest.approx(-2 * MP3_GAIN_STEP_DB)
    assert source.read_bytes() == stream
    assert list(tmp_path.iterdir()) == [source]


@pytest.mark.parametrize("gain,steps", [(254, 2), (1, -2)])
def test_a_gain_field_cannot_wrap_or_saturate(tmp_path: Path, gain: int, steps: int) -> None:
    source = tmp_path / "Source.mp3"
    source.write_bytes(_frame((165, 172, 188, gain)) * 6)

    with pytest.raises(Mp3FrameGainError, match="gain range"):
        plan_mp3_frame_gain(source, steps)


@pytest.mark.parametrize("steps", [True, 0, 1.5, 256, -256])
def test_a_nonzero_whole_representable_step_is_required(tmp_path: Path, steps) -> None:
    source = tmp_path / "Source.mp3"
    _write_frames(source)

    with pytest.raises(Mp3FrameGainError, match="whole"):
        plan_mp3_frame_gain(source, steps)


@pytest.mark.parametrize("bad_boundary", ["leading", "between", "truncated", "channels", "crc"])
def test_the_plan_refuses_unproven_frames(tmp_path: Path, bad_boundary: str) -> None:
    source = tmp_path / "Source.mp3"
    frame = _frame((165, 172, 188, 201), protected=True)
    changed_checksum = bytes((frame[4] ^ 1,)) + frame[5:]
    data = {
        "leading": b"junk" + frame * 5,
        "between": frame * 3 + b"junk" + frame * 3,
        "truncated": frame * 5 + frame[:-10],
        "channels": frame * 4 + _frame((192, 195), mono=True),
        "crc": frame * 4 + frame[:4] + changed_checksum,
    }[bad_boundary]
    source.write_bytes(data)

    with pytest.raises(Mp3FrameGainError):
        plan_mp3_frame_gain(source, -2)


def test_stale_plan_and_existing_stage_preserve_their_bytes(tmp_path: Path) -> None:
    source = tmp_path / "Source.mp3"
    stream = _write_frames(source)
    plan = plan_mp3_frame_gain(source, -2)
    stage = tmp_path / "Stage.mp3"
    changed = stream[:-1] + b"!"
    source.write_bytes(changed)

    with pytest.raises(Mp3FrameGainError, match="changed"):
        stage_mp3_frame_gain(source, stage, plan, ffmpeg="unused")

    assert not stage.exists()
    source.write_bytes(stream)
    stage.write_bytes(b"occupied")
    with pytest.raises(Mp3FrameGainError, match="already exists"):
        stage_mp3_frame_gain(source, stage, plan, ffmpeg="unused")
    with pytest.raises(Mp3FrameGainError, match="already exists"):
        stage_mp3_frame_gain(source, source, plan, ffmpeg="unused")
    assert stage.read_bytes() == b"occupied"
    assert source.read_bytes() == stream


def test_failure_to_decode_discards_only_the_stage(tmp_path: Path) -> None:
    source = tmp_path / "Source.mp3"
    stream = _write_frames(source)
    stage = tmp_path / "Stage.mp3"
    plan = plan_mp3_frame_gain(source, -2)

    with pytest.raises(Mp3FrameGainError, match="decode"):
        stage_mp3_frame_gain(source, stage, plan, ffmpeg=str(tmp_path / "Missing.exe"))

    assert not stage.exists()
    assert source.read_bytes() == stream


def test_separate_verification_checks_the_entire_staged_byte_identity(tmp_path: Path) -> None:
    source = tmp_path / "Source.mp3"
    original = _write_frames(source)
    stage = tmp_path / "Stage.mp3"
    plan = plan_mp3_frame_gain(source, -2)
    write_mp3_frame_gain_copy(source, stage, plan)
    changed = stage.read_bytes()[:-1] + b"!"
    stage.write_bytes(changed)

    with pytest.raises(Mp3FrameGainError, match="changed"):
        verify_mp3_frame_gain(source, stage, plan, ffmpeg="unused")

    assert stage.read_bytes() == changed
    assert source.read_bytes() == original


@pytest.fixture(scope="module")
def ffmpeg() -> str:
    result = FfmpegCodec().availability()
    if not result.available or not result.ffmpeg:
        pytest.skip("FFmpeg is required for the generated MP3 fixtures")
    return result.ffmpeg


def _encode(
    ffmpeg: str, path: Path, *, rate: int = 44_100, channels: int = 2, codec: str = "libmp3lame"
) -> bytes:
    result = run_streaming(
        [
            ffmpeg,
            "-nostdin",
            "-v",
            "error",
            "-n",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=913:sample_rate={rate}:duration=0.75",
            "-af",
            "volume=0.5",
            "-ac",
            str(channels),
            "-c:a",
            codec,
            "-b:a",
            "48k",
            "-metadata",
            "title=Synthetic track",
            str(path),
        ],
        timeout=20,
        on_stdout=None,
        is_cancelled=None,
    )
    assert result.returncode == 0 and not result.stderr, result.stderr
    return path.read_bytes()


@pytest.mark.parametrize(
    "rate,channels,steps", [(44_100, 2, -3), (48_000, 1, 3), (22_050, 2, 1), (11_025, 1, -1)]
)
def test_gain_scales_entire_decoded_mp3_with_tags_and_gapless_data_intact(
    tmp_path: Path, ffmpeg: str, rate: int, channels: int, steps: int
) -> None:
    source = tmp_path / "Source.mp3"
    encoded = _encode(ffmpeg, source, rate=rate, channels=channels)
    id3v1 = b"TAG" + b"Synthetic".ljust(125, b"\0")
    original = encoded + id3v1
    source.write_bytes(original)
    stage = tmp_path / "Stage.mp3"
    plan = plan_mp3_frame_gain(source, steps)

    result = stage_mp3_frame_gain(source, stage, plan, ffmpeg=ffmpeg)

    layout = read_layout(original)
    assert layout is not None and layout.vbr is not None
    written = stage.read_bytes()
    encoder = written.index(b"Lav", layout.first_frame, layout.frames_start)
    music_crc = encoder + 32
    assert written[:music_crc] == original[:music_crc]
    assert (
        written[music_crc + 4 : layout.frames_start]
        == original[music_crc + 4 : layout.frames_start]
    )
    assert int.from_bytes(written[music_crc : music_crc + 2], "big") == _crc16_arc(
        written[layout.frames_start : layout.frames_end]
    )
    assert int.from_bytes(written[music_crc + 2 : music_crc + 4], "big") == _crc16_arc(
        written[layout.first_frame : music_crc + 2]
    )
    assert written[-128:] == id3v1
    assert len(written) == len(original)
    assert written != original
    assert source.read_bytes() == original
    assert (result.sample_rate, result.channels) == (rate, channels)
    source_decode = decode_audio(
        source, ffmpeg=ffmpeg, sample_format="f32le", channels=channels, sample_rate=rate
    )
    assert source_decode.clean
    staged_decode = decode_audio(
        stage,
        ffmpeg=ffmpeg,
        sample_format="f32le",
        channels=channels,
        sample_rate=rate,
        require_valid_frame_checksums=True,
        local_audio_only=True,
    )
    assert staged_decode.clean
    assert result.sample_frames == source_decode.sample_frames
    assert result.sample_frames == staged_decode.sample_frames
    assert result.output_pcm_sha256 == staged_decode.sha256
    assert abs(result.sample_frames - round(rate * 0.75)) < layout.samples_per_frame
    assert math.isfinite(result.maximum_error)
    assert hashlib.sha256(written).hexdigest() == result.staged_sha256


def test_aac_does_not_get_an_mp3_gain_plan(tmp_path: Path, ffmpeg: str) -> None:
    source = tmp_path / "Source.m4a"
    original = _encode(ffmpeg, source, codec="aac")
    misleading = tmp_path / "Not an MP3.mp3"
    misleading.write_bytes(original)

    for path in (source, misleading):
        with pytest.raises(Mp3FrameGainError, match="MP3"):
            plan_mp3_frame_gain(path, -1)


def test_valid_existing_frame_checksums_follow_the_side_information(tmp_path: Path, ffmpeg: str):
    source = tmp_path / "Source.mp3"
    # Zero main data and synthetic gain fields exercise the exact protected bit layout. Each
    # decoded sample remains zero, so compare the staged stream with independent expected bytes.
    original = _write_frames(source, protected=True)
    stage = tmp_path / "Stage.mp3"
    plan = plan_mp3_frame_gain(source, -2)

    stage_mp3_frame_gain(source, stage, plan, ffmpeg=ffmpeg)

    expected = _frame((163, 170, 186, 199), protected=True) * 6
    assert stage.read_bytes() == expected
    assert source.read_bytes() == original


def test_verification_uses_no_decoded_scratch_file(
    tmp_path: Path, ffmpeg: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "Source.mp3"
    stage = tmp_path / "Stage.mp3"
    _encode(ffmpeg, source)
    plan = plan_mp3_frame_gain(source, -2)
    write_mp3_frame_gain_copy(source, stage, plan)

    def forbidden(*_args, **_kwargs):
        pytest.fail("MP3 gain verification must stream its PCM comparisons")

    monkeypatch.setattr("tempfile.TemporaryFile", forbidden)
    checked = verify_mp3_frame_gain(source, stage, plan, ffmpeg=ffmpeg)
    assert checked.sample_frames == plan.expected_sample_frames


@pytest.mark.parametrize(
    "fault,message",
    [
        ("altered", "uniform gain"),
        ("shortened", "sample count"),
        ("extended", "sample count"),
        ("nonfinite", "invalid audio"),
        ("clipped", "clipping"),
    ],
)
def test_complete_pcm_comparison_refuses_any_unproved_change(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fault: str,
    message: str,
) -> None:
    source = tmp_path / "Source.mp3"
    _write_frames(source)
    stage = tmp_path / "Stage.mp3"
    plan = plan_mp3_frame_gain(source, -4)
    expected = [0.125] * (plan.frame_count * 1152 * plan.channels)

    def decode(_command, *, timeout, on_stdout, is_cancelled):
        values = expected.copy()
        if str(stage) in _command:
            values = [value / 2 for value in values]
            if fault == "altered":
                values[-3] += 0.001
            elif fault == "shortened":
                values.pop()
            elif fault == "extended":
                values.append(0.0)
            elif fault == "nonfinite":
                values[-3] = math.nan
            else:
                values[-3] = 1.01
            # Deliberately send a different number of samples per read from the source.
            on_stdout(struct.pack("<3f", *values[:3]))
            values = values[3:]
        on_stdout(struct.pack(f"<{len(values)}f", *values))
        return CompletedRun(0, "")

    monkeypatch.setattr("beatneat.audio.mp3_frame_gain.run_streaming", decode)
    with pytest.raises(Mp3FrameGainError, match=message):
        stage_mp3_frame_gain(source, stage, plan, ffmpeg="fake")
    assert not stage.exists()


def test_cancelled_stage_creation_leaves_no_output(tmp_path: Path) -> None:
    source = tmp_path / "Source.mp3"
    original = _write_frames(source)
    stage = tmp_path / "Stage.mp3"
    plan = plan_mp3_frame_gain(source, 1)

    with pytest.raises(Mp3FrameGainError, match="cancelled"):
        write_mp3_frame_gain_copy(source, stage, plan, is_cancelled=lambda: True)

    assert not stage.exists()
    assert source.read_bytes() == original


def test_cancelled_verification_releases_the_bounded_source_reader(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "Source.mp3"
    original = _write_frames(source)
    stage = tmp_path / "Stage.mp3"
    plan = plan_mp3_frame_gain(source, 1)
    cancelled = Event()
    source_queue_full = Event()
    source_exited = Event()

    def decode(command, *, timeout, on_stdout, is_cancelled):
        if str(stage) in command:
            assert source_queue_full.wait(2)
            cancelled.set()
            return CompletedRun(0, "")
        try:
            for index in range(3):
                if index == 2:
                    source_queue_full.set()
                on_stdout(b"\0" * 4)
        finally:
            source_exited.set()
        return CompletedRun(0, "")

    monkeypatch.setattr("beatneat.audio.mp3_frame_gain.run_streaming", decode)
    with pytest.raises(Mp3FrameGainError, match="cancelled"):
        stage_mp3_frame_gain(source, stage, plan, ffmpeg="fake", is_cancelled=cancelled.is_set)

    assert source_exited.is_set()
    assert not stage.exists()
    assert source.read_bytes() == original
