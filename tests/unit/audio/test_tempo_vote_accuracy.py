"""Measure the one-window and multi-window estimators on labelled, generated audio."""

from __future__ import annotations

import json
import math
import subprocess
import sys
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from tests.unit.audio import duration_header_fixtures

from beatneat.application.measurement_decode import measurement_runner
from beatneat.application.source_revision import source_revision
from beatneat.audio import tempo_signal
from beatneat.audio.lossless_codec import CompletedRun, StreamingRunner, run_streaming
from beatneat.audio.mpeg_duration import parse_frame_header

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray

RATE = tempo_signal.SAMPLE_RATE
SECTION = 18
CHORDS = {
    "C major": (48, 60, 64, 67),
    "A minor": (45, 57, 60, 64),
    "F# major": (42, 54, 58, 61),
}


@dataclass(frozen=True)
class Section:
    bpm: float | None = None
    key: str | None = None
    kind: str = "music"


@dataclass(frozen=True)
class Song:
    name: str
    sections: tuple[Section, ...]
    expected_bpm: float | None
    expected_key: str | None


SONGS = (
    Song("steady C major", (Section(120, "C major"),) * 3, 120, "C major"),
    Song("steady A minor", (Section(93, "A minor"),) * 3, 93, "A minor"),
    Song("steady F# major", (Section(167, "F# major"),) * 3, 83.5, "F# major"),
    Song(
        "late tonal entry within each section",
        (Section(110, "C major", "drums_first"),) * 3,
        110,
        "C major",
    ),
    Song(
        "quiet opening",
        (Section(120, "C major", "quiet"), Section(120, "C major"), Section(120, "C major")),
        120,
        "C major",
    ),
    Song(
        "brief middle change",
        (Section(120, "C major"), Section(91, "A minor"), Section(120, "C major")),
        120,
        "C major",
    ),
    Song(
        "change persists after opening",
        (Section(120, "C major"), Section(91, "A minor"), Section(91, "A minor")),
        91,
        "A minor",
    ),
    Song(
        "three incompatible sections",
        (Section(86, "C major"), Section(111, "F# major"), Section(138, "A minor")),
        None,
        None,
    ),
    Song(
        "relative major and minor split",
        (Section(120, "C major"), Section(120, "A minor")),
        120,
        None,
    ),
    Song("speech-like formants", (Section(kind="speech"),) * 3, None, None),
    Song("silence", (Section(kind="silence"),) * 3, None, None),
    Song(
        "half-time accented opening",
        (Section(124, "C major", "alternate"), Section(124, "C major"), Section(124, "C major")),
        124,
        "C major",
    ),
    Song("short track", (Section(76, "A minor"),), 76, "A minor"),
    Song(
        "one clear middle",
        (Section(kind="silence"), Section(120, "C major"), Section(kind="silence")),
        120,
        None,
    ),
)


def _music(section: Section, *, seed: int) -> NDArray[np.float64]:
    import numpy as np

    count = SECTION * RATE
    t = np.arange(count) / RATE
    samples = np.zeros(count)
    if section.key is not None:
        notes = CHORDS[section.key]
        for note in notes:
            frequency = 440 * 2 ** ((note - 69) / 12)
            samples += 0.32 / len(notes) * np.sin(math.tau * frequency * t)
        if section.kind == "drums_first":
            samples[t < 10.75] = 0.0
    if section.bpm is not None:
        rng = np.random.default_rng(seed)
        click_count = round(0.04 * RATE)
        click = rng.uniform(-1, 1, click_count) * np.exp(-np.arange(click_count) / (0.008 * RATE))
        for index, position in enumerate(np.arange(0.3, SECTION - 0.05, 60 / section.bpm)):
            start = round(position * RATE)
            strength = 0.06 if section.kind == "alternate" and index % 2 else 0.63
            samples[start : start + click_count] += strength * click
    if section.kind == "quiet":
        samples *= 0.001
    return samples


def _formants(seed: int) -> NDArray[np.float64]:
    """Generate irregular voiced syllables with changing pitch and formants."""
    import numpy as np

    rng = np.random.default_rng(seed)
    samples = np.zeros(SECTION * RATE)
    position = 0
    while position < len(samples):
        position += round(rng.uniform(0.025, 0.22) * RATE)
        count = min(round(rng.uniform(0.11, 0.4) * RATE), len(samples) - position)
        if count < 1:
            break
        t = np.arange(count) / RATE
        pitch = rng.uniform(105, 220)
        glide = rng.uniform(-240, 240)
        harmonics = sum(
            np.sin(math.tau * harmonic * (pitch * t + glide * t**2 / 2)) / harmonic
            for harmonic in range(1, 8)
        )
        first, second = rng.uniform(320, 900), rng.uniform(1000, 2600)
        shape = np.sin(np.linspace(0, math.pi, count)) ** 2
        samples[position : position + count] = (
            0.27
            * shape
            * (
                harmonics
                + 0.17 * np.sin(math.tau * first * t)
                + 0.13 * np.sin(math.tau * second * t)
            )
        )
        position += count
    return samples


def _audio(song: Song) -> bytes:
    import numpy as np

    sections = [
        np.zeros(SECTION * RATE)
        if section.kind == "silence"
        else _formants(index + 91)
        if section.kind == "speech"
        else _music(section, seed=index + 42)
        for index, section in enumerate(song.sections)
    ]
    pcm = np.clip(np.concatenate(sections), -0.99, 0.99) * 32_767
    return np.round(pcm).astype("<i2").tobytes()


def _runner(pcm: bytes, visited: list[tuple[float, float]]) -> StreamingRunner:
    def run(
        command: Sequence[str],
        *,
        timeout: float,
        on_stdout: Callable[[bytes], None] | None,
        is_cancelled: Callable[[], bool] | None,
    ) -> CompletedRun:
        assert timeout > 0
        start = float(command[command.index("-ss") + 1]) if "-ss" in command else 0.0
        seconds = float(command[command.index("-t") + 1])
        offset = round(start * RATE) * 2
        visited.append((start, seconds))
        assert on_stdout is not None
        on_stdout(pcm[offset : offset + round(seconds * RATE) * 2])
        return CompletedRun(0, "")

    return run


def _outcome(expected: float | str | None, actual: float | str | None) -> str:
    if actual is None:
        return "blank"
    if isinstance(expected, float | int) and isinstance(actual, float | int):
        return "correct" if abs(expected - actual) <= max(1.25, expected * 0.015) else "wrong"
    return "correct" if expected == actual else "wrong"


def measure_song(song: Song, *, use_vote: bool):
    pcm = _audio(song)
    visited: list[tuple[float, float]] = []
    runner = _runner(pcm, visited)
    path = Path("generated-fixture.wav")
    if use_vote:
        result = tempo_signal.analyse_file(
            path,
            ffmpeg="synthetic-ffmpeg",
            runner=runner,
            duration_seconds=SECTION * len(song.sections),
        )
    else:
        result = tempo_signal.analyse_file(path, ffmpeg="synthetic-ffmpeg", runner=runner)
    return result, visited


def corpus(use_vote: bool):
    results = []
    bpm = Counter()
    key = Counter()
    for song in SONGS:
        result, visited = measure_song(song, use_vote=use_vote)
        bpm_result = _outcome(song.expected_bpm, result.bpm)
        key_result = _outcome(song.expected_key, result.initial_key)
        bpm[bpm_result] += 1
        key[key_result] += 1
        results.append(
            {
                "fixture": song.name,
                "bpm": result.bpm,
                "key": result.initial_key,
                "bpm_result": bpm_result,
                "key_result": key_result,
                "windows": len(visited),
            }
        )
    return {"bpm": dict(bpm), "key": dict(key), "results": results}


@pytest.mark.parametrize("song", SONGS, ids=lambda song: song.name)
def test_generated_songs_keep_the_majority_and_abstain_when_needed(song: Song) -> None:
    pytest.importorskip("numpy")
    result, visited = measure_song(song, use_vote=True)
    all_plans = (
        (0.0, 18.0, 36.0)
        if len(song.sections) == 3
        else (0.0, 18.0)
        if len(song.sections) == 2
        else (0.0,)
    )
    assert tuple(start for start, _seconds in visited) == all_plans
    assert result.windows_read == len(visited) == len(result.pcm_sha256)
    if song.expected_bpm is None:
        assert result.bpm is None
        assert result.bpm_agreements == 0
        assert result.bpm_confidence is None
    else:
        assert result.bpm == pytest.approx(song.expected_bpm, abs=1.3)
        if song.name in {"one clear middle", "short track"}:
            assert result.bpm_agreements == 1
            assert result.bpm_confidence == "lower"
        else:
            assert result.bpm_agreements >= 2
            assert result.bpm_confidence == "supported"
    assert result.initial_key == song.expected_key
    if song.expected_key is None:
        assert result.key_agreements == 0
    else:
        assert result.key_agreements > len(visited) // 2


@pytest.fixture(scope="module")
def steady_mp3() -> bytes:
    pytest.importorskip("numpy")
    if not duration_header_fixtures.has_lame():
        pytest.skip("FFmpeg with libmp3lame is absent")
    assert duration_header_fixtures.FFMPEG is not None
    return subprocess.run(
        [
            duration_header_fixtures.FFMPEG,
            "-v",
            "error",
            "-f",
            "s16le",
            "-ar",
            str(RATE),
            "-ac",
            "1",
            "-i",
            "pipe:0",
            "-ar",
            "44100",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "128k",
            "-write_xing",
            "0",
            "-id3v2_version",
            "0",
            "-f",
            "mp3",
            "pipe:1",
        ],
        input=_audio(SONGS[0]),
        capture_output=True,
        check=True,
        timeout=30,
    ).stdout


@pytest.mark.parametrize("extension", ["mp3", "flac"])
def test_guarded_windows_are_bit_identical_from_one_start_or_three(
    tmp_path: Path, steady_mp3: bytes, monkeypatch: pytest.MonkeyPatch, extension: str
) -> None:
    import sys

    from beatneat.application import measurement_decode

    if sys.platform != "win32":
        pytest.skip("The independent read handles use ReOpenFile on Windows.")
    ffmpeg = duration_header_fixtures.FFMPEG
    assert ffmpeg is not None
    if not measurement_decode._supports_seekable_fd(ffmpeg):
        pytest.skip("This FFmpeg cannot read file descriptors.")
    path = tmp_path / f"three seeks ü.{extension}"
    if extension == "mp3":
        path.write_bytes(steady_mp3)
    else:
        subprocess.run(
            [
                ffmpeg,
                "-nostdin",
                "-v",
                "error",
                "-f",
                "mp3",
                "-i",
                "pipe:0",
                "-ac",
                "2",
                "-c:a",
                "flac",
                "-n",
                str(path),
            ],
            input=steady_mp3,
            check=True,
            timeout=30,
        )
    original = path.read_bytes()
    revision = source_revision(path)
    with measurement_runner(path, ffmpeg=ffmpeg, expected=revision) as runner:
        separate = tempo_signal.analyse_file(
            path, ffmpeg=ffmpeg, runner=lambda *a, **kw: runner(*a, **kw), duration_seconds=53.973
        )

        def no_fallback(*_args, **_kwargs):
            pytest.fail("A clean song should need just one FFmpeg start")

        monkeypatch.setattr(measurement_decode, "run_streaming", no_fallback)
        grouped = tempo_signal.analyse_file(
            path, ffmpeg=ffmpeg, runner=runner, duration_seconds=53.973
        )
    assert grouped == separate
    assert len(grouped.pcm_sha256) == 3
    assert path.read_bytes() == original and source_revision(path) == revision


@pytest.mark.parametrize("reason", ["cancelled", "timed_out"])
def test_an_active_three_input_process_stops_without_changing_the_source(
    tmp_path: Path, steady_mp3: bytes, reason: str
) -> None:
    import sys
    from contextlib import ExitStack

    from beatneat.application import measurement_decode

    if sys.platform != "win32":
        pytest.skip("The independent read handles use ReOpenFile on Windows.")
    from beatneat.application import windows_measurement

    ffmpeg = duration_header_fixtures.FFMPEG
    assert ffmpeg is not None
    if not measurement_decode._supports_seekable_fd(ffmpeg):
        pytest.skip("This FFmpeg cannot read file descriptors.")
    path = tmp_path / "slow.mp3"
    path.write_bytes(steady_mp3)
    command = measurement_decode._three_inputs(ffmpeg, (0.0, 18.0, 36.0))
    command.insert(command.index("-i"), "-re")  # Read 15 seconds at normal playback speed.
    with path.open("rb") as source, ExitStack() as files:
        inputs = tuple(
            files.enter_context(windows_measurement.reopened(source.fileno())) for _ in range(3)
        )
        result = windows_measurement.run_three_inputs(
            command,
            inputs,
            timeout=0.1 if reason == "timed_out" else 5.0,
            is_cancelled=lambda: reason == "cancelled",
            on_stdout=lambda _: None,
        )
        assert result.cancelled == (reason == "cancelled")
        assert result.timed_out == (reason == "timed_out")
        assert result.returncode != 0
    assert path.read_bytes() == steady_mp3


def _damage_frame(stream: bytearray, second: int) -> None:
    offset = samples = 0
    while (frame := parse_frame_header(stream, offset)) is not None:
        if samples >= second * frame.sample_rate:
            assert frame.layer == 3 and frame.version_bits == 3 and frame.channel_mode == 3
            assert stream[offset + 1] & 1  # no CRC between the header and side information
            # The frame retains its header and length, but its mono side information is invalid.
            stream[offset + 4 : offset + 21] = b"\xff" * 17
            return
        samples += frame.samples
        offset += frame.length
    pytest.fail(f"Missing the fixture frame at {second}s")


@pytest.mark.parametrize("damage_at", [(2,), (26,), (49,), (2, 26, 49)])
def test_votes_skip_real_mp3_frame_errors(
    tmp_path: Path, steady_mp3: bytes, damage_at: tuple[int, ...]
) -> None:
    fixture = bytearray(steady_mp3)
    for second in damage_at:
        _damage_frame(fixture, second)
    path = tmp_path / "damaged fixture.mp3"
    path.write_bytes(fixture)
    errors = []

    def observe(
        command: Sequence[str],
        *,
        timeout: float,
        on_stdout: Callable[[bytes], None] | None,
        is_cancelled: Callable[[], bool] | None,
    ) -> CompletedRun:
        assert "-xerror" not in command
        completed = read_window(
            command, timeout=timeout, on_stdout=on_stdout, is_cancelled=is_cancelled
        )
        if completed.stderr:
            errors.append(float(command[command.index("-ss") + 1]) if "-ss" in command else 0)
        return completed

    assert duration_header_fixtures.FFMPEG is not None
    ffmpeg = duration_header_fixtures.FFMPEG
    with measurement_runner(path, ffmpeg=ffmpeg, expected=source_revision(path)) as read_window:
        result = tempo_signal.analyse_file(path, ffmpeg=ffmpeg, runner=observe, duration_seconds=54)

    assert path.read_bytes() == fixture
    starts_by_damage = {2: 0, 26: 18, 49: 36}
    assert errors == [starts_by_damage[second] for second in damage_at]
    counts = [place.error_lines for place in result.decoder_windows]
    assert len(counts) == 3 and sum(bool(count) for count in counts) == len(damage_at)
    usable = sum(
        place.error_lines <= 1 and place.sample_share >= 0.9 for place in result.decoder_windows
    )
    assert result.windows_read == len(result.pcm_sha256) == (usable if sum(counts) <= 3 else 0)
    if result.windows_read:
        assert result.status == "measured"
        assert result.bpm == pytest.approx(120, abs=1.3)
        assert result.initial_key == "C major"
        assert result.bpm_agreements == result.key_agreements == usable
    else:
        assert result.status == "decode_failed"
        assert result.bpm is None and result.initial_key is None


@pytest.mark.parametrize(
    "layout", ["leading-junk", "id3-riff", "id3-riff-retry", "cut-frame", "mostly-missing"]
)
def test_damaged_or_wrapped_pcm_never_rewrites_the_measured_song(
    tmp_path: Path, steady_mp3: bytes, layout: str
) -> None:
    from tests.unit.audio import riff_fixtures

    path = tmp_path / "a generated song.mp3"
    if layout.startswith("id3-riff"):
        riff_fixtures.write_riff_mp3(path, steady_mp3, leading_tag=True)
    elif layout == "leading-junk":
        path.write_bytes(b"prefix\x00" * 35 + steady_mp3)
    elif layout == "cut-frame":
        position = len(steady_mp3) // 2
        path.write_bytes(steady_mp3[:position] + steady_mp3[position + 175 :])
    else:
        path.write_bytes(steady_mp3[: 2 * len(steady_mp3) // 5])
    before = path.read_bytes()

    def decode(command, **kwargs):
        # Some FFmpeg builds read this wrapper directly. Also exercise the real forced
        # MP3 decoder on every build by simulating an empty first response.
        if layout == "id3-riff-retry" and "-skip_initial_bytes" not in command:
            return CompletedRun(1, "Invalid data found when processing input")
        return run_streaming(command, **kwargs)

    assert duration_header_fixtures.FFMPEG is not None
    result = tempo_signal.analyse_file(
        path, ffmpeg=duration_header_fixtures.FFMPEG, duration_seconds=54, runner=decode
    )
    assert path.read_bytes() == before
    places = result.decoder_windows
    assert len(places) == 3
    if layout == "mostly-missing":
        # A single strong BPM can survive under T1049, but this song has no key majority.
        assert result.windows_read == 1 and result.initial_key is None
        assert places[1].sample_share < 0.9 and places[2].received_samples == 0
    else:
        assert result.windows_read >= 2
        assert result.bpm == pytest.approx(120, abs=1.3)
        assert result.initial_key == "C major"
    if layout == "id3-riff-retry" or (layout == "id3-riff" and places[0].forced_mp3):
        assert all(place.forced_mp3 for place in places)
        assert places[0].first_error_lines > 0
        assert result.decoder_note
    elif layout == "id3-riff":
        assert all(
            place.received_samples == place.requested_samples
            and place.accepted
            and not place.skipped
            and not place.first_error_lines
            for place in places
        )
        assert not result.decoder_note
    else:
        assert not any(place.forced_mp3 for place in places)


if __name__ == "__main__":
    print(json.dumps(corpus(sys.argv[1] == "vote"), indent=2))
