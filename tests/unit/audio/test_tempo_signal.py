from __future__ import annotations

import math
import random
import shutil
import subprocess
import sys
import wave
from array import array
from collections.abc import Callable, Sequence
from hashlib import sha256
from itertools import pairwise
from pathlib import Path

import pytest

from beatneat.audio import tempo_signal
from beatneat.audio.lossless_codec import MOST_SURPLUS_SAMPLES, CompletedRun, StreamingRunner
from beatneat.audio.mood_signal import MoodNoAudioStream, decode_window
from beatneat.audio.tempo_signal import MAX_DECODE_SECONDS, SAMPLE_RATE, analyse_file

_TRACK_SECONDS = 18
_CLEAN_DECODE = CompletedRun(0, "")


def _pcm(samples: array[int]) -> bytes:
    if sys.byteorder == "big":
        samples.byteswap()
    return samples.tobytes()


def _clicks(positions: Sequence[float]) -> bytes:
    values = array("h", [0]) * (_TRACK_SECONDS * SAMPLE_RATE)
    noise = random.Random(41)
    click = tuple(
        round(noise.uniform(-16_000, 16_000) * math.exp(-index / (0.008 * SAMPLE_RATE)))
        for index in range(round(0.030 * SAMPLE_RATE))
    )
    for position in positions:
        start = round(position * SAMPLE_RATE)
        values[start : start + len(click)] = array("h", click)
    return _pcm(values)


def _chord(notes: Sequence[int], seconds: int) -> bytes:
    steps = tuple(math.tau * 440 * 2 ** ((note - 69) / 12) / SAMPLE_RATE for note in notes)
    return _pcm(
        array(
            "h",
            (
                round(14_000 / len(steps) * sum(math.sin(step * index) for step in steps))
                for index in range(seconds * SAMPLE_RATE)
            ),
        )
    )


def _decoder(pcm: bytes, outcome: CompletedRun = _CLEAN_DECODE) -> StreamingRunner:
    def run(
        command: Sequence[str],
        *,
        timeout: float,
        on_stdout: Callable[[bytes], None] | None,
        is_cancelled: Callable[[], bool] | None,
    ) -> CompletedRun:
        assert command[0] == "synthetic-ffmpeg"
        assert command[command.index("-protocol_whitelist") + 1] == "file"
        assert "concat" not in command[command.index("-format_whitelist") + 1]
        assert command[command.index("-ac") + 1] == "1"
        assert command[command.index("-ar") + 1] == str(SAMPLE_RATE)
        assert int(command[command.index("-t") + 1]) <= 60
        assert Path(command[command.index("-i") + 1]).is_absolute()
        assert 0 < timeout <= 60 and command[-1] == "pipe:1"
        assert on_stdout is not None
        on_stdout(pcm[:3])  # A pipe read can split a 16-bit sample.
        on_stdout(pcm[3:])
        return outcome

    return run


def _windowed_decoder(
    windows: Sequence[tuple[bytes, CompletedRun]], commands: list[tuple[str, ...]]
) -> StreamingRunner:
    decoders = iter(_decoder(pcm, outcome) for pcm, outcome in windows)

    def run(
        command: Sequence[str],
        *,
        timeout: float,
        on_stdout: Callable[[bytes], None] | None,
        is_cancelled: Callable[[], bool] | None,
    ) -> CompletedRun:
        commands.append(tuple(command))
        decoder = next(decoders, None)
        assert decoder is not None, "Unexpected extra audio window."
        return decoder(command, timeout=timeout, on_stdout=on_stdout, is_cancelled=is_cancelled)

    return run


@pytest.mark.parametrize(("bpm", "counted"), [(73, 146), (97, 97), (123, 123), (181, 90.5)])
def test_even_clicks_reveal_tempo_without_guessing_a_key(
    tmp_path: Path, bpm: int, counted: float
) -> None:
    pytest.importorskip("numpy")
    pcm = _clicks(tuple(0.3 + index * 60 / bpm for index in range(1, bpm // 4)))
    result = analyse_file(tmp_path / "fixture.wav", ffmpeg="synthetic-ffmpeg", runner=_decoder(pcm))

    assert result.status == "measured"
    assert result.bpm == pytest.approx(counted, abs=1.5)  # as people count it
    assert result.initial_key is None
    assert result.analysed_seconds == _TRACK_SECONDS
    assert result.pcm_sha256 == (sha256(pcm).hexdigest(),)


@pytest.mark.parametrize(
    ("notes", "initial_key"),
    [((48, 60, 64, 67), "C major"), ((45, 57, 60, 64), "A minor"), ((42, 54, 58, 61), "F# major")],
)
def test_sustained_tonal_intro_reveals_key_without_guessing_a_beat(
    tmp_path: Path, notes: tuple[int, ...], initial_key: str
) -> None:
    pytest.importorskip("numpy")
    pcm = _chord(notes, 10)
    result = analyse_file(tmp_path / "fixture.wav", ffmpeg="synthetic-ffmpeg", runner=_decoder(pcm))

    assert result.status == "measured"
    assert result.initial_key == initial_key
    assert result.bpm is None


def test_initial_key_comes_from_the_audible_opening(tmp_path: Path) -> None:
    pytest.importorskip("numpy")
    pcm = bytes(2 * SAMPLE_RATE * 3) + _chord((48, 60, 64, 67), 12) + _chord((45, 57, 60, 64), 16)
    result = analyse_file(tmp_path / "fixture.wav", ffmpeg="synthetic-ffmpeg", runner=_decoder(pcm))

    assert result.initial_key == "C major"


@pytest.mark.parametrize(
    "fixture", ["silence", "irregular", "chromatic", "outside_pitch_band", "too_short"]
)
def test_weak_or_ambiguous_signal_stays_unmeasured(tmp_path: Path, fixture: str) -> None:
    pytest.importorskip("numpy")
    rng = random.Random(91)
    pcm = {
        "silence": lambda: bytes(2 * SAMPLE_RATE * 10),
        "irregular": lambda: _clicks(sorted(rng.uniform(0.1, 17) for _ in range(17))),
        "chromatic": lambda: _chord(tuple(range(60, 72)), 8),
        "outside_pitch_band": lambda: _chord((96, 100, 103), 8),
        "too_short": lambda: _chord((48, 60, 64, 67), 1),
    }[fixture]()
    result = analyse_file(tmp_path / "fixture.wav", ffmpeg="synthetic-ffmpeg", runner=_decoder(pcm))

    assert result.status == "insufficient_signal"
    assert result.pcm_sha256 == (sha256(pcm).hexdigest(),)
    assert result.bpm is None
    assert result.initial_key is None


@pytest.mark.parametrize(
    ("pcm", "outcome", "expected"),
    [
        pytest.param(b"", _CLEAN_DECODE, "decode_failed", id="empty"),
        pytest.param(b"\x01", _CLEAN_DECODE, "decode_failed", id="truncated_sample"),
        pytest.param(
            bytes(2), CompletedRun(1, "untrusted decoder error"), "decode_failed", id="nonzero"
        ),
        pytest.param(
            bytes(2), CompletedRun(0, "untrusted decoder error"), "decode_failed", id="diagnostics"
        ),
        pytest.param(bytes(2), CompletedRun(0, "", timed_out=True), "decode_failed", id="timeout"),
        pytest.param(bytes(2), CompletedRun(1, "", cancelled=True), "cancelled", id="cancelled"),
        pytest.param(
            bytes(2 * (SAMPLE_RATE * MAX_DECODE_SECONDS + MOST_SURPLUS_SAMPLES + 1)),
            _CLEAN_DECODE,
            "decode_failed",
            id="exceeds_limit",
        ),
    ],
)
def test_failed_or_invalid_decodes_cannot_supply_a_measurement(
    tmp_path: Path, pcm: bytes, outcome: CompletedRun, expected: str
) -> None:
    pytest.importorskip("numpy")
    result = analyse_file(
        tmp_path / "fixture.wav", ffmpeg="synthetic-ffmpeg", runner=_decoder(pcm, outcome)
    )

    assert result.status == expected
    assert result.bpm is None and result.initial_key is None
    assert result.analysed_seconds == 0
    assert "untrusted" not in repr(result)
    assert result.pcm_sha256 == ()


@pytest.mark.parametrize(
    ("pcm", "stderr", "kind"),
    [
        (b"", "Stream map '0:a:0' matches no streams.", "no_audio"),
        (b"", "[out#0/s16le @ 0x1] Stream map '0:a:0' matches no streams.", "no_audio"),
        (b"\x00\x00", "Stream map '0:a:0' matches no streams.", None),
        (b"", "Error opening input: Invalid data found when processing input", None),
        (b"", "  title: Stream map '0:a:0' matches no streams.", None),
    ],
)
def test_only_an_explicit_stream_finding_reports_no_audio(
    tmp_path: Path, pcm: bytes, stderr: str, kind: str | None
) -> None:
    pytest.importorskip("numpy")
    result = analyse_file(
        tmp_path / "fixture.wav",
        ffmpeg="synthetic-ffmpeg",
        runner=_decoder(pcm, CompletedRun(1, stderr)),
    )

    assert result.status == "decode_failed"
    assert result.failure_kind == kind


def test_missing_numpy_and_pre_cancelled_work_never_start_decoder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def never_run(*_args: object, **_kwargs: object) -> CompletedRun:
        pytest.fail("Decoder should not start.")

    path = tmp_path / "fixture.wav"
    assert (
        analyse_file(path, ffmpeg="ffmpeg", is_cancelled=lambda: True, runner=never_run).status
        == "cancelled"
    )
    monkeypatch.setitem(sys.modules, "numpy", None)
    assert analyse_file(path, ffmpeg="ffmpeg", runner=never_run).status == "unavailable"


def test_missing_ffmpeg_is_unavailable(tmp_path: Path) -> None:
    pytest.importorskip("numpy")

    def missing(*_args: object, **_kwargs: object) -> CompletedRun:
        raise FileNotFoundError("synthetic missing decoder")

    result = analyse_file(tmp_path / "fixture.wav", ffmpeg="synthetic-ffmpeg", runner=missing)
    assert result.status == "unavailable"


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg is absent")
def test_real_decoder_reads_only_the_bounded_prefix(tmp_path: Path) -> None:
    pytest.importorskip("numpy")
    path = tmp_path / "synthetic key.wav"
    with wave.open(str(path), "wb") as stream:
        stream.setparams((1, 2, SAMPLE_RATE, 0, "NONE", ""))
        stream.writeframes(_chord((48, 60, 64, 67), 14) + bytes(2 * SAMPLE_RATE * 48))
    original = path.read_bytes()

    result = analyse_file(path, ffmpeg="ffmpeg")

    assert result.status == "measured"
    assert result.initial_key == "C major"
    assert result.analysed_seconds == MAX_DECODE_SECONDS
    assert path.read_bytes() == original
    assert tuple(tmp_path.iterdir()) == (path,)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg is absent")
def test_real_video_only_file_reports_the_absent_audio_stream(tmp_path: Path) -> None:
    pytest.importorskip("numpy")
    path = tmp_path / "video only.m4a"
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=s=16x16:d=1",
            "-an",
            "-c:v",
            "mpeg4",
            "-f",
            "mp4",
            str(path),
        ],
        check=True,
        timeout=30,
    )
    original = path.read_bytes()

    result = analyse_file(path, ffmpeg="ffmpeg")
    assert (result.status, result.failure_kind) == ("decode_failed", "no_audio")
    with pytest.raises(MoodNoAudioStream):
        decode_window(path, ffmpeg="ffmpeg", start=0, raise_for_no_audio=True)
    assert decode_window(path, ffmpeg="ffmpeg", start=0) is None
    assert path.read_bytes() == original


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg is absent")
def test_media_suffix_cannot_authorize_an_indirect_decode(tmp_path: Path) -> None:
    pytest.importorskip("numpy")
    with wave.open(str(tmp_path / "other.wav"), "wb") as stream:
        stream.setparams((1, 2, SAMPLE_RATE, 0, "NONE", ""))
        stream.writeframes(_chord((48, 60, 64, 67), 6))
    playlist = tmp_path / "synthetic.mp3"
    playlist.write_text("ffconcat version 1.0\nfile other.wav\n", encoding="ascii")
    assert analyse_file(playlist, ffmpeg="ffmpeg").status == "decode_failed"


def test_complete_opening_is_checked_again_at_both_later_positions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("numpy")
    commands: list[tuple[str, ...]] = []
    opening = _chord((48, 60, 64, 67), 15)
    monkeypatch.setattr(
        tempo_signal, "_estimate_bpm", lambda _samples: tempo_signal._Pulse(120.0, 0.8)
    )

    result = analyse_file(
        tmp_path / "fixture.wav",
        ffmpeg="synthetic-ffmpeg",
        duration_seconds=180.0,
        runner=_windowed_decoder([(opening, _CLEAN_DECODE)] * 3, commands),
    )

    assert result.bpm == 120.0
    assert result.initial_key == "C major"
    assert result.windows_read == result.bpm_agreements == result.key_agreements == 3
    assert result.bpm_confidence == "supported"
    assert result.analysed_seconds == 45.0
    assert result.pcm_sha256 == (sha256(opening).hexdigest(),) * 3
    assert len(commands) == 3 and "-ss" not in commands[0]
    for command, start in zip(commands[1:], (60, 120), strict=True):
        seek_index = command.index("-ss")
        assert seek_index < command.index("-i")
        assert float(command[seek_index + 1]) == start


@pytest.mark.parametrize(
    ("duration", "starts"),
    [
        (10.0, (0.0,)),
        (29.999, (0.0,)),
        (30.0, (0.0, 15.0)),
        (44.999, (0.0, 22.5)),
        (45.0, (0.0, 15.0, 30.0)),
        (150.0, (0.0, 50.0, 100.0)),
    ],
)
def test_known_duration_windows_do_not_overlap(duration: float, starts: tuple[float, ...]) -> None:
    windows = tempo_signal.tempo_windows(duration)
    assert tuple(window.start_seconds for window in windows) == starts
    assert all(
        first.start_seconds + first.seconds <= second.start_seconds
        for first, second in pairwise(windows)
    )


@pytest.mark.parametrize(
    ("estimates", "winner", "count"),
    [
        ((61.0, 120.4, 121.0), 121.0, 3),
        ((90.0, 180.0), 90.0, 2),
        ((180.0, 90.0), 180.0, 2),
        ((100.0, 102.8, 105.5), None, 0),
        ((86.0, 111.0, 138.0), None, 0),
    ],
)
def test_tempo_vote_supports_equivalent_octaves_without_chaining(
    estimates: tuple[float, ...], winner: float | None, count: int
) -> None:
    votes = [tempo_signal._Pulse(bpm, 0.8) for bpm in estimates]
    assert tempo_signal._vote_bpm(votes) == (winner, count)


def test_one_tempo_window_requires_a_clear_pulse() -> None:
    assert tempo_signal._vote_bpm([tempo_signal._Pulse(120, 0.49)]) == (None, 0)
    assert tempo_signal._vote_bpm([tempo_signal._Pulse(120, 0.51)]) == (120, 1)


@pytest.mark.parametrize(
    ("votes", "winner"),
    [
        ((("C major", 0.31), ("C major", 0.30), ("A minor", 0.60)), (None, 0)),
        ((("C major", 0.34), ("C major", 0.35), ("A minor", 0.44)), ("C major", 2)),
        ((("C major", 0.22), ("C major", 0.21), ("A minor", 0.55)), (None, 0)),
        ((("C major", 0.22), ("C major", 0.21), ("F# major", 0.415)), ("C major", 2)),
        ((("A minor", 0.99),), (None, 0)),
    ],
)
def test_key_vote_requires_both_a_weighted_majority_and_exact_agreement(
    votes: tuple[tuple[str, float], ...], winner: tuple[str | None, int]
) -> None:
    assert tempo_signal._vote_key([tempo_signal._Key(*vote) for vote in votes], 3) == winner


@pytest.mark.parametrize("duration", [None, 0.0, -1.0, math.inf, math.nan])
def test_second_window_requires_a_known_positive_duration(
    tmp_path: Path, duration: float | None
) -> None:
    pytest.importorskip("numpy")
    commands: list[tuple[str, ...]] = []
    opening = bytes(2 * SAMPLE_RATE * 10)

    result = analyse_file(
        tmp_path / "fixture.wav",
        ffmpeg="synthetic-ffmpeg",
        duration_seconds=duration,
        runner=_windowed_decoder([(opening, _CLEAN_DECODE)], commands),
    )

    assert result.status == "insufficient_signal"
    assert len(commands) == 1


def test_silence_in_all_three_windows_counts_the_reads_without_a_vote(tmp_path: Path) -> None:
    pytest.importorskip("numpy")
    commands: list[tuple[str, ...]] = []
    silence = bytes(2 * SAMPLE_RATE * 15)

    result = analyse_file(
        tmp_path / "fixture.wav",
        ffmpeg="synthetic-ffmpeg",
        duration_seconds=180.0,
        runner=_windowed_decoder([(silence, _CLEAN_DECODE)] * 3, commands),
    )

    assert result.status == "insufficient_signal"
    assert result.pcm_sha256 == (sha256(silence).hexdigest(),) * 3
    assert result.bpm_agreements == result.key_agreements == 0
    assert result.windows_read == len(commands) == 3


def test_opening_with_no_audio_stream_never_starts_a_second_decode(tmp_path: Path) -> None:
    pytest.importorskip("numpy")
    commands: list[tuple[str, ...]] = []
    failure = CompletedRun(1, "Stream map '0:a:0' matches no streams.")

    result = analyse_file(
        tmp_path / "fixture.wav",
        ffmpeg="synthetic-ffmpeg",
        duration_seconds=180.0,
        runner=_windowed_decoder([(b"", failure)], commands),
    )

    assert result.status == "decode_failed"
    assert result.failure_kind == "no_audio"
    assert result.pcm_sha256 == ()
    assert len(commands) == 1


def test_a_timed_out_window_cannot_discard_two_clean_votes(tmp_path: Path) -> None:
    pytest.importorskip("numpy")
    commands: list[tuple[str, ...]] = []
    opening = _chord((48, 60, 64, 67), 15)
    failed = CompletedRun(0, "", timed_out=True)

    result = analyse_file(
        tmp_path / "fixture.wav",
        ffmpeg="synthetic-ffmpeg",
        duration_seconds=180.0,
        runner=_windowed_decoder(
            [(opening, _CLEAN_DECODE), (b"", failed), (opening, _CLEAN_DECODE)], commands
        ),
    )

    assert result.status == "measured"
    assert result.bpm is None and result.initial_key == "C major"
    assert result.pcm_sha256 == (sha256(opening).hexdigest(),) * 2
    assert result.windows_read == result.key_agreements == 2
    assert result.windows_failed == 1
    assert len(commands) == 3


def test_cancelled_second_window_does_not_publish_an_opening_estimate(tmp_path: Path) -> None:
    pytest.importorskip("numpy")
    commands: list[tuple[str, ...]] = []
    opening = _chord((48, 60, 64, 67), 15)
    cancelled = CompletedRun(1, "", cancelled=True)

    result = analyse_file(
        tmp_path / "fixture.wav",
        ffmpeg="synthetic-ffmpeg",
        duration_seconds=180.0,
        runner=_windowed_decoder([(opening, _CLEAN_DECODE), (b"", cancelled)], commands),
    )

    assert result.status == "cancelled"
    assert result.pcm_sha256 == ()
    assert result.initial_key is None
    assert len(commands) == 2


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg is absent")
def test_real_decoder_seeks_to_two_tonal_windows_after_a_silent_opening(tmp_path: Path) -> None:
    pytest.importorskip("numpy")
    path = tmp_path / "synthetic second window.wav"
    with wave.open(str(path), "wb") as stream:
        stream.setparams((1, 2, SAMPLE_RATE, 0, "NONE", ""))
        stream.writeframes(bytes(2 * SAMPLE_RATE * 30) + _chord((48, 60, 64, 67), 60))
    original = path.read_bytes()

    result = analyse_file(path, ffmpeg="ffmpeg", duration_seconds=90.0)

    assert result.status == "measured"
    assert result.initial_key == "C major"
    assert len(result.pcm_sha256) == result.windows_read == 3
    assert result.key_agreements == 2
    assert result.analysed_seconds == 3 * tempo_signal.VOTE_WINDOW_SECONDS
    assert path.read_bytes() == original
    assert tuple(tmp_path.iterdir()) == (path,)
