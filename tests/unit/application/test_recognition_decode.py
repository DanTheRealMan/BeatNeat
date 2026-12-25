from __future__ import annotations

import io
import shutil
import wave
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest
from tests.unit.audio.clicking_song import FILE_SECONDS, clicking_song

from beatneat.audio import recognition_excerpt
from beatneat.audio.lossless_codec import MOST_SURPLUS_SAMPLES, CompletedRun

# One second at the clip's rate, and the millisecond past it that every read asks for.
SECOND = 16_000
ASKED = SECOND + 16


def test_preview_decoder_emits_only_the_auditioned_window(tmp_path: Path) -> None:
    source = tmp_path / "synthetic.mp3"
    requested_pcm = b"\x01\x02" * 16_000
    overflow_pcm = b"\x03\x04" * 16

    def decode(
        command: Sequence[str],
        *,
        timeout: float,
        on_stdout: Callable[[bytes], None] | None,
        is_cancelled: Callable[[], bool] | None,
    ) -> CompletedRun:
        assert command[command.index("-protocol_whitelist") + 1] == "file"
        assert "concat" not in command[command.index("-format_whitelist") + 1]
        assert command[command.index("-t") + 1] == "1.001"
        assert command[command.index("-ss") + 1] == "0.500"
        assert command[command.index("-i") + 1] == str(source)
        assert command[-1] == "pipe:1"
        assert timeout <= 30
        assert is_cancelled is None
        assert on_stdout is not None
        on_stdout(requested_pcm)
        on_stdout(overflow_pcm)
        return CompletedRun(0, "")

    result = recognition_excerpt.decode_recognition_excerpt(
        "synthetic-ffmpeg", source, start_ms=500, length_ms=1000, runner=decode
    )
    assert result.start_frame == 8000
    assert result.frame_count == 16_000
    with wave.open(io.BytesIO(result.wav_bytes), "rb") as clip:
        assert clip.getparams()[:4] == (1, 2, 16_000, 16_000)
        assert clip.readframes(16_001) == requested_pcm
    assert overflow_pcm not in result.wav_bytes


@pytest.mark.parametrize(
    "frame_count", [SECOND - 1, SECOND, ASKED + 2 * MOST_SURPLUS_SAMPLES + 1, 4 * SECOND]
)
def test_preview_rejects_short_or_oversized_decoding(tmp_path: Path, frame_count: int) -> None:
    def decode(
        _command: Sequence[str],
        *,
        timeout: float,
        on_stdout: Callable[[bytes], None] | None,
        is_cancelled: Callable[[], bool] | None,
    ) -> CompletedRun:
        assert timeout > 0
        assert is_cancelled is None
        assert on_stdout is not None
        on_stdout(bytes(frame_count * 2))
        return CompletedRun(0, "")

    with pytest.raises(ValueError, match="excerpt"):
        recognition_excerpt.decode_recognition_excerpt(
            "synthetic-ffmpeg",
            tmp_path / "synthetic.mp3",
            start_ms=0,
            length_ms=1000,
            runner=decode,
        )


def test_local_decoder_refuses_full_track_audio(tmp_path: Path) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        pytest.skip("optional ffmpeg executable is unavailable")
    source = tmp_path / "synthetic.wav"
    with wave.open(str(source), "wb") as writer:
        writer.setparams((1, 2, 16_000, 0, "NONE", "not compressed"))
        writer.writeframes(b"\x01\x00" * 16_000)
    with pytest.raises(ValueError, match="excerpt"):
        recognition_excerpt.decode_recognition_excerpt(ffmpeg, source, start_ms=0, length_ms=1000)
    clip = recognition_excerpt.decode_recognition_excerpt(
        ffmpeg, source, start_ms=200, length_ms=500
    )
    assert clip.frame_count == 8000
    with wave.open(io.BytesIO(clip.wav_bytes), "rb") as audio:
        assert audio.readframes(8000) == b"\x01\x00" * 8000


def _numbered(count: int) -> bytes:
    return b"".join(index.to_bytes(2, "little") for index in range(count))


def _answers(*counts: int, tail: bytes = b"") -> tuple[Callable[..., CompletedRun], list[str]]:
    """A decoder that gives the next number of samples on each read, and the lengths asked."""
    asked: list[str] = []

    def decode(
        command: Sequence[str], *, on_stdout: Callable[[bytes], None], **_options: object
    ) -> CompletedRun:
        asked.append(command[command.index("-t") + 1])
        on_stdout(_numbered(counts[len(asked) - 1]) + tail)
        return CompletedRun(0, "")

    return decode, asked


def _clip(runner: Callable[..., CompletedRun]) -> bytes:
    result = recognition_excerpt.decode_recognition_excerpt(
        "synthetic-ffmpeg", Path("song.ogg"), start_ms=500, length_ms=1000, runner=runner
    )
    assert result.frame_count == SECOND
    with wave.open(io.BytesIO(result.wav_bytes), "rb") as clip:
        assert clip.getnframes() == SECOND
        return clip.readframes(4 * SECOND)


@pytest.mark.parametrize("surplus", [0, 1, 150, MOST_SURPLUS_SAMPLES])
def test_samples_too_many_are_cut_off_before_the_clip_is_limited(surplus: int) -> None:
    runner, asked = _answers(ASKED + surplus)
    assert _clip(runner) == _numbered(ASKED + surplus)[2 * surplus :][: 2 * SECOND]
    assert asked == ["1.001"]


def test_an_answer_beyond_the_format_limit_is_refused() -> None:
    runner, asked = _answers(ASKED + MOST_SURPLUS_SAMPLES + 1)
    with pytest.raises(ValueError, match="exceeded the excerpt size limit"):
        _clip(runner)
    assert asked == ["1.001"]


@pytest.mark.parametrize("missing", [0, 203, MOST_SURPLUS_SAMPLES])
def test_a_place_that_came_back_short_is_read_once_more_a_little_further(missing: int) -> None:
    runner, asked = _answers(SECOND - missing, SECOND + 1)
    assert _clip(runner) == _numbered(SECOND)
    assert asked == ["1.001", "1.128"]


@pytest.mark.parametrize(
    ("counts", "tail"),
    [
        ((SECOND - 203, SECOND - 203), b""),
        ((SECOND, SECOND), b""),
        ((SECOND - MOST_SURPLUS_SAMPLES - 1,), b""),
        ((0,), b""),
        ((ASKED,), b"x"),
    ],
    ids=["ends-early", "ends-with-the-track", "far-too-short", "nothing", "half-a-sample"],
)
def test_a_place_without_audio_past_its_end_stays_refused(
    counts: tuple[int, ...], tail: bytes
) -> None:
    runner, asked = _answers(*counts, tail=tail)
    with pytest.raises(ValueError, match="ends before the track ends"):
        _clip(runner)
    assert len(asked) == len(counts)


def test_a_healthy_ogg_file_gives_a_whole_clip_from_any_place(tmp_path: Path) -> None:
    song = clicking_song(tmp_path, ".ogg")
    ffmpeg = shutil.which("ffmpeg")
    assert ffmpeg is not None
    refused = []
    for start_ms in range(200, 9_000, 220):
        try:
            clip = recognition_excerpt.decode_recognition_excerpt(
                ffmpeg, song, start_ms=start_ms, length_ms=1000
            )
        except ValueError as error:
            refused.append((start_ms, str(error)))
            continue
        assert clip.frame_count == SECOND and clip.start_frame == start_ms * 16
        assert len(clip.wav_bytes) == 44 + 2 * SECOND
    assert not refused
    with pytest.raises(ValueError, match="ends before the track ends"):
        recognition_excerpt.decode_recognition_excerpt(
            ffmpeg, song, start_ms=FILE_SECONDS * 1000 - 900, length_ms=1000
        )
