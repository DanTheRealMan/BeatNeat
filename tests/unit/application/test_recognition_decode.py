from __future__ import annotations

import io
import shutil
import wave
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest

from beatneat.audio import recognition_excerpt
from beatneat.audio.lossless_codec import CompletedRun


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


@pytest.mark.parametrize("frame_count", [15999, 16000, 16017])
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
