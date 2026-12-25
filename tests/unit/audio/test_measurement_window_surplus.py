"""A healthy file can give a few samples too many after a seek; that is not a decoder failure."""

from __future__ import annotations

import functools
import subprocess
from array import array
from collections.abc import Callable
from pathlib import Path

import pytest
from tests.unit.audio.clicking_song import FILE_SECONDS, FORMATS, SOURCE_RATE, clicking_song
from tests.unit.audio.riff_fixtures import FFMPEG

from beatneat.audio import mood_signal, tempo_signal
from beatneat.audio.lossless_codec import MOST_SURPLUS_SAMPLES, CompletedRun, run_streaming
from beatneat.audio.measurement_windows import DecoderWindow, WindowSource

# Places close enough together that several of them meet the wrong clock of an Ogg Vorbis file.
STARTS = tuple(round(0.2 + index * 0.171, 3) for index in range(12))
MOOD_SAMPLES = mood_signal.SAMPLE_RATE * mood_signal.WINDOW_SECONDS
TEMPO_SAMPLES = tempo_signal.SAMPLE_RATE * tempo_signal.VOTE_WINDOW_SECONDS


@pytest.fixture(scope="module")
def songs(tmp_path_factory: pytest.TempPathFactory) -> Callable[[str], Path]:
    folder = tmp_path_factory.mktemp("songs")
    return functools.cache(lambda suffix: clicking_song(folder, suffix))


def _tempo(path: Path, start: float, runner=run_streaming) -> tuple[bytearray, DecoderWindow]:
    seconds = tempo_signal.VOTE_WINDOW_SECONDS
    return tempo_signal._decode_window(
        WindowSource(path),
        ffmpeg=FFMPEG or "synthetic-ffmpeg",
        runner=runner,
        is_cancelled=None,
        window=tempo_signal.TempoWindow(start, seconds, seconds),
        duration=FILE_SECONDS,
    )


@pytest.mark.parametrize("suffix", FORMATS)
def test_mood_reads_a_healthy_file_from_any_place(
    songs: Callable[[str], Path], suffix: str
) -> None:
    path = songs(suffix)
    assert FFMPEG is not None
    refused = []
    for start in STARTS:
        places: list[DecoderWindow] = []
        pcm = mood_signal.decode_window(path, ffmpeg=FFMPEG, start=start, evidence=places)
        assert places[0].received_samples <= MOOD_SAMPLES
        if pcm is None or places[0].interrupted or len(pcm) != 4 * MOOD_SAMPLES:
            refused.append(start)
    assert not refused, f"{len(refused)} of {len(STARTS)} places failed"


@pytest.mark.parametrize("suffix", FORMATS)
def test_tempo_and_key_read_a_healthy_file_from_any_place(
    songs: Callable[[str], Path], suffix: str
) -> None:
    path = songs(suffix)
    refused = []
    for start in STARTS:
        pcm, place = _tempo(path, start)
        assert len(pcm) == 2 * place.received_samples <= 2 * TEMPO_SAMPLES
        if not place.accepted or not place.key_accepted or place.interrupted:
            refused.append(start)
    assert not refused, f"{len(refused)} of {len(STARTS)} places failed"


def test_an_ogg_window_keeps_one_unbroken_stretch_of_the_song(
    songs: Callable[[str], Path],
) -> None:
    """Past the first few milliseconds, nothing is missing, repeated or far from its place."""
    path = songs(".ogg")
    assert FFMPEG is not None
    song = subprocess.run(
        [FFMPEG, "-nostdin", "-v", "error", "-i", str(path), "-f", "f32le", "pipe:1"],
        capture_output=True,
        check=True,
        timeout=60,
    ).stdout
    for start in STARTS:
        extra = 0

        def count(command, *, on_stdout, **kwargs):
            def pass_on(chunk: bytes) -> None:
                nonlocal extra
                extra += len(chunk) // 4
                on_stdout(chunk)

            return run_streaming(command, on_stdout=pass_on, **kwargs)

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(mood_signal, "run_streaming", count)
            pcm = mood_signal.decode_window(path, ffmpeg=FFMPEG, start=start)
        if extra <= MOOD_SAMPLES:
            continue
        assert pcm is not None
        settled = pcm[4 * MOST_SURPLUS_SAMPLES :]
        near = 4 * round(start * SOURCE_RATE)
        found = song.find(settled, near, near + 8 * MOST_SURPLUS_SAMPLES + len(settled))
        assert found >= 0 and found % 4 == 0, f"The window at {start} s has a jump"


CLEAN = CompletedRun(0, "")


def _answer(pcm: bytes, result: CompletedRun = CLEAN) -> Callable[..., CompletedRun]:
    def run(command, *, on_stdout, **kwargs):
        for offset in range(0, len(pcm), 65_536):
            on_stdout(pcm[offset : offset + 65_536])
        return result

    return run


def _numbered(count: int, width: int) -> bytes:
    return b"".join(index.to_bytes(width, "little") for index in range(count))


@pytest.mark.parametrize("extra", [1, 488, MOST_SURPLUS_SAMPLES])
def test_the_samples_too_many_are_cut_off_the_front(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, extra: int
) -> None:
    pcm = _numbered(MOOD_SAMPLES + extra, 4)
    monkeypatch.setattr(mood_signal, "run_streaming", _answer(pcm))
    places: list[DecoderWindow] = []
    read = mood_signal.decode_window(
        tmp_path / "song.ogg", ffmpeg="synthetic-ffmpeg", start=3.0, evidence=places
    )
    assert read == pcm[4 * extra :]
    assert places[0].accepted and not places[0].interrupted
    assert places[0].received_samples == places[0].requested_samples == MOOD_SAMPLES

    # 16-bit samples: every value once before it repeats is enough to see a shift.
    pcm = bytes(array("H", (index % 65_536 for index in range(TEMPO_SAMPLES + extra))))
    kept, place = _tempo(tmp_path / "song.ogg", 3.0, _answer(pcm))
    assert kept == pcm[2 * extra :]
    assert place.accepted and place.key_accepted and place.received_samples == TEMPO_SAMPLES


@pytest.mark.parametrize(
    ("extra", "tail", "result"),
    [
        (MOST_SURPLUS_SAMPLES + 1, b"", CLEAN),
        (488, b"x", CLEAN),
        (488, b"", CompletedRun(1, "one bad spot\nanother bad spot")),
        (488, b"", CompletedRun(1, "", timed_out=True)),
    ],
    ids=["much-longer", "half-a-sample", "decoder-errors", "timed-out"],
)
def test_a_real_decoder_failure_stays_a_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    extra: int,
    tail: bytes,
    result: CompletedRun,
) -> None:
    track = tmp_path / "song.ogg"
    monkeypatch.setattr(
        mood_signal, "run_streaming", _answer(bytes(4 * (MOOD_SAMPLES + extra)) + tail, result)
    )
    assert mood_signal.decode_window(track, ffmpeg="synthetic-ffmpeg", start=3.0) is None
    pcm = bytes(2 * (TEMPO_SAMPLES + extra)) + tail
    kept, place = _tempo(track, 3.0, _answer(pcm, result))
    assert not place.accepted and not place.key_accepted
    assert place.received_samples <= TEMPO_SAMPLES and len(kept) <= 2 * TEMPO_SAMPLES + 1


def test_too_few_samples_stay_a_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    track = tmp_path / "song.ogg"
    monkeypatch.setattr(mood_signal, "run_streaming", _answer(bytes(4 * (MOOD_SAMPLES * 8 // 9))))
    assert mood_signal.decode_window(track, ffmpeg="synthetic-ffmpeg", start=3.0) is None
    place = _tempo(track, 3.0, _answer(bytes(2 * (TEMPO_SAMPLES * 8 // 9))))[1]
    assert not place.accepted and not place.key_accepted and not place.interrupted
