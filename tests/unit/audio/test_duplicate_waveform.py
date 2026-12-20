"""Waveform samples stay bounded, comparable and local."""

from pathlib import Path

from beatneat.audio.duplicate_waveform import Waveform, read_waveform
from beatneat.audio.lossless_codec import CompletedRun


def test_waveform_bins_use_a_shared_time_axis_and_keep_the_loudest_sample() -> None:
    def decode(command, *, timeout, on_stdout, is_cancelled=None):
        assert command[command.index("-protocol_whitelist") + 1] == "file"
        assert "-format_whitelist" in command
        assert command[command.index("-t") + 1] == "30"
        assert command[-1] == "pipe:1"
        assert timeout <= 30
        on_stdout(b"\x00\x80" + b"\x00\x00" * 3_999)
        on_stdout(b"\x00\x40" + b"\x00\x00" * 3_999)
        return CompletedRun(0, "")

    value = read_waveform(Path("Tone.mp3").absolute(), ffmpeg="ffmpeg", runner=decode)

    assert value == Waveform((1.0, 0.5), seconds=1.0)


def test_waveform_refuses_an_oversized_or_incomplete_stream() -> None:
    def oversized(_command, *, timeout, on_stdout, is_cancelled=None):
        on_stdout(b"\x00" * (30 * 8_000 * 2 + 1))
        return CompletedRun(0, "")

    def incomplete(_command, *, timeout, on_stdout, is_cancelled=None):
        on_stdout(b"\x00")
        return CompletedRun(0, "")

    path = Path("Tone.mp3").absolute()
    assert read_waveform(path, ffmpeg="ffmpeg", runner=oversized) is None
    assert read_waveform(path, ffmpeg="ffmpeg", runner=incomplete) is None
