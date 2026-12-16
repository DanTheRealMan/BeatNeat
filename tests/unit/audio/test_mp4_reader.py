"""MP4/M4A inspection diagnostics."""

from pathlib import Path

from beatneat.audio.mp4_reader import inspect_mp4


def test_zero_filled_m4a_reports_corruption_instead_of_codec_failure(tmp_path: Path) -> None:
    source = tmp_path / "zero-filled.m4a"
    source.write_bytes(bytes(256_000))

    result = inspect_mp4(source)

    assert result.status == "error"
    assert result.error_message == (
        "The file is zero-filled and contains no recoverable MP4/M4A audio data."
    )
