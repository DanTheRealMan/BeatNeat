"""A song beside its new file, with the real ffmpeg: aligned, equally loud, and silent where
nothing changed."""

from __future__ import annotations

import math
from pathlib import Path

import pytest
from tests.sound_fixtures import Sound, loudness, read_sound, song_plan, write_sound
from tests.unit.audio.test_sound_engine import arrangement

from beatneat.audio.fingerprint import ChromaprintAdapter
from beatneat.audio.lossless_codec import FfmpegCodec
from beatneat.audio.loudness import measure_loudness
from beatneat.audio.sound_comparison import FfmpegListeningEngine
from beatneat.domain.format_conversion import ConversionTarget
from beatneat.domain.sound_chain import ChannelsStep, CutStep, RangeStep, SaveStep, SoundStep
from beatneat.domain.sound_plan import (
    SampleRange,
    SongPlan,
    SoundCancelled,
    SoundEngineError,
)
from beatneat.domain.sound_sample import (
    GAP_SECONDS,
    SILENT_DB,
    Heard,
    ListeningEngine,
    SoundSample,
    sample_part,
    with_lead,
)

SECONDS = 4.0


@pytest.fixture(scope="module")
def engine() -> FfmpegListeningEngine:
    codec = FfmpegCodec()
    if not codec.availability().available:
        pytest.skip("ffmpeg and ffprobe are required to listen to a sample")
    real = FfmpegListeningEngine(codec=codec, fingerprints=ChromaprintAdapter())
    promised: ListeningEngine = real
    assert promised.abilities().steps
    return real


@pytest.fixture(scope="module")
def song(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return arrangement(tmp_path_factory.mktemp("song") / "Grey Harbour.wav", 10)


def heard(
    engine: FfmpegListeningEngine,
    song: Path,
    folder: Path,
    *steps: SoundStep,
    keep: SampleRange | None = None,
    gain_db: float = 0,
) -> tuple[SoundSample, SongPlan]:
    plan = song_plan(engine, song, *steps, keep=keep, gain_db=gain_db)  # type: ignore[arg-type]
    part = sample_part(plan, seconds=SECONDS)
    made, stage = with_lead(plan, part), folder / f"new{plan.audio.target.suffix}"
    engine.render(song, stage, plan, excerpt=made)
    return engine.compare(song, stage, plan, folder / "one.wav", part=part, made=made), plan


def stretch(sample: SoundSample, which: Heard, *, equally_loud: bool = True) -> Sound:
    sound, rate, _bits = read_sound(sample.path)
    start = round(sample.start_seconds(which, equally_loud=equally_loud) * rate)
    return [channel[start : start + round(sample.seconds * rate)] for channel in sound]


def shift(one: Sound, two: Sound, at: int) -> int:
    """By how many samples the second sound comes later."""

    wanted = one[0][at : at + 3_000]
    return max(
        range(-30, 31),
        key=lambda by: sum(
            a * b for a, b in zip(wanted, two[0][at + by : at + by + 3_000], strict=True)
        ),
    )


@pytest.mark.parametrize("target", [each for each in ConversionTarget if each.lossless])
def test_nothing_is_heard_of_a_song_that_only_changes_its_format(
    engine: FfmpegListeningEngine, song: Path, tmp_path: Path, target: ConversionTarget
) -> None:
    sample, _plan = heard(engine, song, tmp_path, SaveStep(target=target))

    assert sample.nothing_differs
    assert (sample.louder_by_lu, sample.turned_down) == (0, None)
    assert set(stretch(sample, Heard.DIFFERENCE)[0]) == {0.0}
    assert stretch(sample, Heard.BEFORE) == stretch(sample, Heard.AFTER)


def test_a_cut_song_is_compared_with_the_same_moment_of_the_whole_one(
    engine: FfmpegListeningEngine, song: Path, tmp_path: Path
) -> None:
    keep = SampleRange(10_007, 400_001)
    sample, plan = heard(engine, song, tmp_path, CutStep(), SaveStep(), keep=keep)

    assert sample.nothing_differs
    assert sample.part.start == keep.start + keep.length // 4
    assert sample_part(plan, seconds=60) == keep
    own, _rate, _bits = read_sound(song)
    assert stretch(sample, Heard.AFTER)[1][:500] == own[1][sample.part.start :][:500]


@pytest.mark.parametrize(
    "target", [each for each in ConversionTarget if not each.lossless], ids=lambda each: each.value
)
def test_a_smaller_format_is_aligned_to_the_sample(
    engine: FfmpegListeningEngine, song: Path, tmp_path: Path, target: ConversionTarget
) -> None:
    sample, _plan = heard(engine, song, tmp_path, SaveStep(target=target))
    before, after = stretch(sample, Heard.BEFORE), stretch(sample, Heard.AFTER)

    assert len(before[0]) == len(after[0])
    # The first moment, the middle and the last one.
    for at in (0, len(before[0]) // 2, len(before[0]) - 3_100):
        assert shift(before, after, max(at, 30)) == 0
    # What the encoder leaves out is far below the music, also where the part begins.
    assert SILENT_DB < sample.difference_peak_db < max(sample.before_levels) - 20


def test_another_sample_rate_is_aligned_too(
    engine: FfmpegListeningEngine, song: Path, tmp_path: Path
) -> None:
    fast = arrangement(tmp_path / "Fast.wav", 8, rate=96_000)
    sample, _plan = heard(engine, fast, tmp_path, SaveStep(sample_rate_cap_hz=44_100))

    # Nothing is played faster than people hear.
    assert read_sound(sample.path)[1] == 48_000
    assert len(sample.before_levels) == 50 * SECONDS
    assert sample.difference_peak_db < -60


@pytest.mark.parametrize(
    ("steps", "gain_db"),
    [
        ((loudness(), SaveStep()), -7.3),
        ((loudness(), SaveStep()), 4.1),
        ((RangeStep(ratio=3), SaveStep()), 0),
        ((ChannelsStep(channels=1), SaveStep()), 0),
    ],
    ids=["quieter", "louder", "range", "mono"],
)
def test_before_and_after_play_equally_loud(
    engine: FfmpegListeningEngine,
    song: Path,
    tmp_path: Path,
    steps: tuple[SoundStep, ...],
    gain_db: float,
) -> None:
    sample, _plan = heard(engine, song, tmp_path, *steps, gain_db=gain_db)
    assert sample.louder_by_lu is not None and sample.turned_down is not None
    if gain_db:
        assert sample.louder_by_lu == pytest.approx(gain_db, abs=0.02)
    # The louder one is turned down; nothing is ever turned up.
    down = Heard.AFTER if sample.louder_by_lu > 0 else Heard.BEFORE
    assert sample.turned_down is down
    assert sample.gain_db(down, equally_loud=True) == -abs(sample.louder_by_lu)

    levels, ffmpeg = {}, FfmpegCodec().availability().ffmpeg
    assert ffmpeg is not None
    for which in (Heard.BEFORE, Heard.AFTER):
        for equal in (True, False):
            piece = tmp_path / f"{which}{equal}.wav"
            write_sound(piece, stretch(sample, which, equally_loud=equal), rate=44_100, bits=24)
            levels[which, equal] = measure_loudness(
                piece, ffmpeg=ffmpeg, true_peak=False
            ).integrated_lufs
    assert levels[Heard.BEFORE, True] == pytest.approx(levels[Heard.AFTER, True], abs=0.1)
    assert levels[Heard.AFTER, False] - levels[Heard.BEFORE, False] == pytest.approx(
        sample.louder_by_lu, abs=0.1
    )
    if len(steps) == 2 and gain_db:
        # Only the level changed: equally loud, nothing of it is left to hear.
        assert sample.difference_peak_db < -75


def test_the_file_holds_each_stretch_with_silence_after_it(
    engine: FfmpegListeningEngine, song: Path, tmp_path: Path
) -> None:
    sample, _plan = heard(engine, song, tmp_path, loudness(), SaveStep(), gain_db=-3)
    sound, rate, bits = read_sound(sample.path)

    assert (rate, bits, len(sound)) == (44_100, 24, 2)
    assert len(sound[0]) == round(4 * (SECONDS + GAP_SECONDS) * rate)
    for place in range(4):
        until = round((place + 1) * (SECONDS + GAP_SECONDS) * rate)
        assert not any(sound[0][until - round(GAP_SECONDS * rate) : until])
    assert sample.start_seconds(Heard.BEFORE) == 2 * (SECONDS + GAP_SECONDS)
    assert sample.start_seconds(Heard.BEFORE, equally_loud=False) == 0
    assert sample.start_seconds(Heard.AFTER) == SECONDS + GAP_SECONDS
    assert sample.start_seconds(Heard.DIFFERENCE) == 3 * (SECONDS + GAP_SECONDS)
    peak = max(abs(value) for channel in stretch(sample, Heard.AFTER) for value in channel)
    assert max(sample.after_levels) == pytest.approx(20 * math.log10(peak), abs=0.001)


def test_silence_has_no_loudness_to_make_equal(
    engine: FfmpegListeningEngine, tmp_path: Path
) -> None:
    silent = write_sound(tmp_path / "Silent.wav", [[0.0] * 200_000] * 2, rate=44_100)
    sample, _plan = heard(engine, silent, tmp_path, SaveStep())

    assert not sample.can_be_equal and sample.nothing_differs
    assert sample.quiet_parts_lu is None


def test_another_file_and_a_stop_are_refused(
    engine: FfmpegListeningEngine, song: Path, tmp_path: Path
) -> None:
    plan = song_plan(engine, song, SaveStep())  # type: ignore[arg-type]
    part = sample_part(plan, seconds=1)
    made, stage, target = with_lead(plan, part), tmp_path / "new.flac", tmp_path / "one.wav"
    engine.render(song, stage, plan, excerpt=part)
    with pytest.raises(SoundEngineError, match="isn't the one"):
        engine.compare(song, stage, plan, target, part=part, made=made)
    with pytest.raises(SoundEngineError, match="isn't the one"):
        engine.compare(song, stage, plan, target, part=made, made=part)
    with pytest.raises(SoundCancelled):
        engine.compare(song, stage, plan, target, part=part, made=part, is_cancelled=lambda: True)
    assert not target.exists()
