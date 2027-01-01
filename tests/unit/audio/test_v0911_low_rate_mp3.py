"""An MP3 below 32 kHz begins with 529 silent samples when FFmpeg 9.1 wrote it. The song behind
them is whole, so such a file is no fault. A real gap, another start or another length still is.

The sounds are made up, and the files are really made and checked. Where the installed FFmpeg
writes no such silence, the tests put it in themselves, so every version proves the same.
"""

from __future__ import annotations

import random
from array import array
from pathlib import Path

import pytest
from tests.sound_fixtures import read_sound, song_plan, write_sound
from tests.unit.audio.test_sound_comparison import SECONDS, heard, shift, stretch
from tests.unit.audio.test_sound_engine import arrangement
from tests.unit.audio.test_v0910_conversion_proof import _convert

from beatneat.audio.channel_proof import MP3_LEAD_SAMPLES
from beatneat.audio.fingerprint import ChromaprintAdapter
from beatneat.audio.format_conversion_verification import has_length_of, run_in_of, run_ins
from beatneat.audio.lossless_codec import FfmpegCodec, run_streaming
from beatneat.audio.sound_comparison import FfmpegListeningEngine
from beatneat.audio.sound_likeness import SoundPicks
from beatneat.domain.format_conversion import ConversionOptions, ConversionTarget
from beatneat.domain.sound_chain import CutStep, LimiterStep, RangeStep, SaveStep, SoundStep
from beatneat.domain.sound_plan import SampleRange, SongPlan, SoundEngineError
from beatneat.domain.sound_sample import SILENT_DB, Heard, sample_part, with_lead

LOW = (8_000, 11_025, 16_000, 22_050, 24_000)
MP3 = SaveStep(target=ConversionTarget.MP3)


@pytest.fixture(scope="module")
def engine() -> FfmpegListeningEngine:
    codec, fingerprints = FfmpegCodec(), ChromaprintAdapter()
    if not (codec.availability().available and fingerprints.availability().available):
        pytest.skip("ffmpeg, ffprobe and fpcalc are required to prove a lossy file")
    return FfmpegListeningEngine(codec=codec, fingerprints=fingerprints)


@pytest.fixture(scope="module")
def songs(tmp_path_factory: pytest.TempPathFactory) -> dict[int, Path]:
    folder = tmp_path_factory.mktemp("songs")
    return {rate: arrangement(folder / f"{rate}.wav", 10, rate=rate) for rate in (*LOW, 32_000)}


def _planned(
    engine: FfmpegListeningEngine, song: Path, *steps: SoundStep, keep: SampleRange | None = None
) -> SongPlan:
    return song_plan(engine, song, *steps, keep=keep)  # type: ignore[arg-type]


@pytest.mark.parametrize("rate", [*LOW, 32_000])
def test_a_good_song_of_a_low_rate_becomes_an_mp3(
    engine: FfmpegListeningEngine, songs: dict[int, Path], tmp_path: Path, rate: int
) -> None:
    keep = SampleRange(1_003, 9 * rate)
    stage = tmp_path / "stage.mp3"
    plan = _planned(engine, songs[rate], CutStep(), RangeStep(), LimiterStep(), MP3, keep=keep)
    rendered = engine.render(songs[rate], stage, plan)
    engine.recheck(stage, engine.prove(songs[rate], stage, plan, rendered))


@pytest.fixture(scope="module")
def missing(engine: FfmpegListeningEngine, songs: dict[int, Path]) -> str:
    """The filter that makes up the silence, when the installed FFmpeg doesn't write it."""

    song = songs[22_050]
    whole = song.with_name("whole.mp3")
    _encoded(song, whole)
    written = engine.look(whole).samples - engine.look(song).samples
    assert written < 48 or MP3_LEAD_SAMPLES <= written < MP3_LEAD_SAMPLES + 48
    return "" if written >= MP3_LEAD_SAMPLES else f"adelay={MP3_LEAD_SAMPLES}S:all=1"


def _encoded(song: Path, stage: Path, filters: str = "") -> None:
    command = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", str(song)]
    command += [*(["-af", filters] if filters else []), "-c:a", "libmp3lame", "-q:a", "0"]
    run = run_streaming([*command, str(stage)], timeout=60, on_stdout=None, is_cancelled=None)
    assert run.returncode == 0, run.stderr


@pytest.mark.parametrize("rate", LOW)
def test_the_silence_is_no_fault_with_any_ffmpeg(
    engine: FfmpegListeningEngine, songs: dict[int, Path], tmp_path: Path, rate: int, missing: str
) -> None:
    song, stage = songs[rate], tmp_path / "stage.mp3"
    plan = _planned(engine, song, LimiterStep(), MP3)
    rendered = engine.render(song, stage, plan)
    _encoded(song, stage, missing)
    assert MP3_LEAD_SAMPLES <= engine.look(stage).samples - engine.look(song).samples < 600
    engine.recheck(stage, engine.prove(song, stage, plan, rendered))

    options = ConversionOptions(ConversionTarget.MP3)
    proof = _convert(song, tmp_path / ".stage.mp3", options, fault=missing)
    assert proof.output_frames - proof.source_frames >= MP3_LEAD_SAMPLES


def test_the_sample_leaves_the_silence_out_with_any_ffmpeg(
    engine: FfmpegListeningEngine, songs: dict[int, Path], tmp_path: Path, missing: str
) -> None:
    song, stage = songs[22_050], tmp_path / "new.mp3"
    plan = _planned(engine, song, MP3)
    part = sample_part(plan, seconds=60)
    made = with_lead(plan, part)
    assert made == part == plan.keep
    _encoded(song, stage, missing)
    sample = engine.compare(song, stage, plan, tmp_path / "one.wav", part=part, made=made)
    before, after = stretch(sample, Heard.BEFORE), stretch(sample, Heard.AFTER)
    for at in (30, len(before[0]) // 2):
        assert shift(before, after, at) == 0


@pytest.mark.parametrize("rate", [16_000, 22_050])
@pytest.mark.parametrize(
    "fault",
    [
        "volume=enable='lt(t,0.3)':volume=0",
        "volume=enable='gt(t,9.6)':volume=0",
        "adelay=120:all=1,atrim=end=10",
        "apad=pad_dur=0.05",
        "atrim=end=9.95",
    ],
)
def test_a_gap_another_start_or_another_length_is_still_refused(
    engine: FfmpegListeningEngine,
    songs: dict[int, Path],
    tmp_path: Path,
    rate: int,
    fault: str,
    missing: str,
) -> None:
    song, stage = songs[rate], tmp_path / "stage.mp3"
    plan = _planned(engine, song, LimiterStep(), MP3)
    rendered = engine.render(song, stage, plan)
    _encoded(song, stage, ",".join(filter(None, (fault, missing))))
    with pytest.raises(SoundEngineError):
        engine.prove(song, stage, plan, rendered)


@pytest.mark.parametrize("rate", LOW)
def test_the_sample_to_listen_to_plays_both_at_the_same_moment(
    engine: FfmpegListeningEngine, songs: dict[int, Path], tmp_path: Path, rate: int
) -> None:
    sample, _plan = heard(engine, songs[rate], tmp_path, MP3)
    before, after = stretch(sample, Heard.BEFORE), stretch(sample, Heard.AFTER)

    assert len(before[0]) == len(after[0]) == round(SECONDS * read_sound(sample.path)[1])
    for at in (30, len(before[0]) // 2, len(before[0]) - 3_100):
        assert shift(before, after, at) == 0
    assert SILENT_DB < sample.difference_peak_db < max(sample.before_levels) - 20


def test_only_an_mp3_below_32_khz_can_begin_with_that_silence(
    engine: FfmpegListeningEngine, songs: dict[int, Path], tmp_path: Path
) -> None:
    usual = write_sound(tmp_path / "usual.wav", [[0.1] * 44_100], rate=44_100)
    for song, step in ((usual, MP3), (songs[32_000], MP3), (songs[22_050], SaveStep())):
        audio = _planned(engine, song, step).audio
        assert run_ins(audio) == (0,)
        assert run_in_of(audio, 40_000, 40_000 + MP3_LEAD_SAMPLES) == 0
        rate = audio.decoded_sample_rate_hz
        assert not has_length_of(audio, 40_000, rate, 40_000 + MP3_LEAD_SAMPLES)


def test_the_length_of_the_song_stays_as_strict_as_it_was(
    engine: FfmpegListeningEngine, songs: dict[int, Path]
) -> None:
    audio = _planned(engine, songs[22_050], MP3).audio
    for more in (0, 47, MP3_LEAD_SAMPLES, MP3_LEAD_SAMPLES + 47):
        assert has_length_of(audio, 40_000, 22_050, 40_000 + more)
    for more in (-1, 48, MP3_LEAD_SAMPLES - 2, MP3_LEAD_SAMPLES + 48, 2 * MP3_LEAD_SAMPLES):
        assert not has_length_of(audio, 40_000, 22_050, 40_000 + more)


@pytest.mark.parametrize("piece", [7, 4_096, 1_000_000])
def test_what_is_not_the_songs_is_left_out_of_the_comparison(piece: int) -> None:
    """However the samples arrive, the picks are those of the song alone."""

    made = random.Random(5)
    song = array("i", (made.randrange(-(2**30), 2**30) for _ in range(2 * 40_000)))
    sent = SoundPicks(2, 22_050, 2)
    sent.feed(song.tobytes())
    new = sent.of_the_new_file(1, run_in=MP3_LEAD_SAMPLES)
    data = bytes(8 * MP3_LEAD_SAMPLES) + song.tobytes()
    for start in range(0, len(data), piece):
        new.feed(data[start : start + piece])

    assert sent.windows > 9
    assert (new.windows, new.spread, new.close) == (sent.windows, sent.spread, sent.close)
    assert new.peaks == sent.peaks
