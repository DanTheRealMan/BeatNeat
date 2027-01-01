"""What one song needs of a chain, and the made-up engine that the other parts test with."""

from __future__ import annotations

import json
from dataclasses import replace
from itertools import pairwise
from pathlib import Path

import pytest
from tests.sound_fixtures import (
    RATE,
    FakeSoundEngine,
    loudness,
    read_sound,
    song_plan,
    tone,
    write_sound,
    write_tone,
)

from beatneat.audio.loudness import LoudnessMeasurement
from beatneat.domain.format_conversion import ConversionTarget
from beatneat.domain.sound_chain import (
    ChannelsStep,
    CutStep,
    LimiterStep,
    LoudnessStep,
    RangeStep,
    RumbleStep,
    SaveStep,
    SoundChain,
    SoundChainError,
    SoundMark,
    StepKind,
    ToneStep,
)
from beatneat.domain.sound_plan import (
    Context,
    LeftOut,
    Neighbour,
    RecipeNote,
    SampleRange,
    SoundAbilities,
    SoundCancelled,
    SoundEngine,
    SoundEngineError,
    SoundRecord,
    resampled_length,
)

MP3 = SaveStep(target=ConversionTarget.MP3)


@pytest.fixture
def engine() -> FakeSoundEngine:
    fake = FakeSoundEngine()
    # What the fake can do is what the real engine has to do.
    real: SoundEngine = fake
    assert real.abilities().missing(SoundChain(steps=(ToneStep(), MP3))) == ()
    return fake


@pytest.fixture
def song(tmp_path: Path) -> Path:
    return write_tone(tmp_path / "song.wav")


def test_a_new_length_is_rounded_the_same_way_everywhere() -> None:
    assert resampled_length(44_100, 44_100, 48_000) == 48_000
    assert resampled_length(1, 44_100, 22_050) == 1
    assert resampled_length(3, 44_100, 22_050) == 2
    assert resampled_length(1_000_001, 48_000, 44_100) == 918_751
    assert resampled_length(12_345_678, 44_100, 44_100) == 12_345_678


def test_a_range_holds_at_least_one_sample() -> None:
    assert SampleRange(2, 5).length == 3
    for start, end in ((3, 3), (-1, 4), (5, 2)):
        with pytest.raises(ValueError, match="at least one"):
            SampleRange(start, end)


def test_a_plan_that_contradicts_itself_is_refused(engine: FakeSoundEngine, song: Path) -> None:
    plan = song_plan(engine, song)
    with pytest.raises(ValueError, match="more than it has"):
        replace(plan, keep=SampleRange(0, RATE + 1))
    with pytest.raises(ValueError, match="cut exactly when"):
        replace(plan, keep=SampleRange(5, RATE))
    with pytest.raises(ValueError, match="cut exactly when"):
        replace(plan, steps=(CutStep(),))
    with pytest.raises(ValueError, match="Only the Loudness step"):
        replace(plan, gain_db=2)
    with pytest.raises(ValueError, match="only makes it quieter"):
        replace(plan, headroom_db=1)
    with pytest.raises(ValueError, match="order of the work"):
        replace(plan, steps=(MP3, ToneStep()))


def test_the_mark_of_a_song_is_what_was_done_to_it(engine: FakeSoundEngine, tmp_path: Path) -> None:
    fine = write_tone(tmp_path / "fine.flac", bits=24, rate=48_000, seconds=0.5)
    small = write_tone(tmp_path / "small.flac")
    lossy = write_tone(tmp_path / "lossy.mp3")
    capped = SaveStep(sample_bits_cap=16, sample_rate_cap_hz=44_100)
    assert song_plan(engine, small, SaveStep()).mark is SoundMark.KEEPS
    # The cap does something to one song and nothing to the other.
    assert song_plan(engine, fine, capped).mark is SoundMark.CHANGES
    assert song_plan(engine, small, capped).mark is SoundMark.KEEPS
    assert song_plan(engine, small, MP3).mark is SoundMark.CHANGES
    # A FLAC made from an MP3 file holds the same sound; that it was lossy is another fact.
    assert song_plan(engine, lossy, SaveStep()).mark is SoundMark.KEEPS
    assert song_plan(engine, lossy, SaveStep(sample_bits_cap=16)).mark is SoundMark.KEEPS
    assert song_plan(engine, small, SaveStep(), headroom_db=-0.5).mark is SoundMark.CHANGES
    assert song_plan(engine, small, loudness(), gain_db=1).mark is SoundMark.CHANGES
    cut = song_plan(engine, small, CutStep(), keep=SampleRange(100, 4_000))
    assert cut.mark is SoundMark.KEEPS


def test_a_song_is_measured_as_the_new_file_will_be(engine: FakeSoundEngine, song: Path) -> None:
    keep = SampleRange(10, RATE)
    lower, higher = SaveStep(sample_rate_cap_hz=6_000), SaveStep(raise_rate_to_hz=96_000)
    same = song_plan(engine, song, loudness(), MP3)
    assert (same.measured_after_steps, same.measure_rate_hz) == (False, RATE)
    assert song_plan(engine, song, CutStep(), loudness(), keep=keep).measured_after_steps
    for step in (ToneStep(), RumbleStep(), RangeStep(), ChannelsStep()):
        assert song_plan(engine, song, step, loudness()).measured_after_steps
    plan = song_plan(engine, song, lower)
    assert (plan.measured_after_steps, plan.measure_rate_hz) == (True, 6_000)
    # A higher rate holds the same sound.
    plan = song_plan(engine, song, higher)
    assert (plan.measured_after_steps, plan.measure_rate_hz) == (False, RATE)


def test_the_peak_limit_is_the_one_that_was_chosen(engine: FakeSoundEngine, song: Path) -> None:
    assert song_plan(engine, song, SaveStep()).peak_limit_dbtp is None
    assert song_plan(engine, song, loudness()).peak_limit_dbtp == -1
    assert song_plan(engine, song, LimiterStep()).peak_limit_dbtp == -1
    assert song_plan(engine, song, MP3, headroom_db=-2).peak_limit_dbtp == -1
    held = song_plan(engine, song, loudness(), LimiterStep(ceiling_dbtp=-2))
    assert held.peak_limit_dbtp == held.quieter().peak_limit_dbtp == -2
    # The song needs no limiter, and the limit still counts, also in its second try.
    below = replace(song_plan(engine, song, MP3), ceiling_dbtp=0.0)
    again = below.quieter(0.7)
    assert (again.headroom_db, again.peak_limit_dbtp) == (-1, 0)
    assert below.quieter(1.314).headroom_db == -1.42 and below.quieter(9).headroom_db == -3
    with pytest.raises(ValueError, match="at most 0 dBTP"):
        replace(below, ceiling_dbtp=0.5)


def test_a_plain_conversion_keeps_every_sample(engine: FakeSoundEngine, song: Path) -> None:
    stage = song.with_name("stage.flac")
    plan = song_plan(engine, song, SaveStep())
    rendered = engine.render(song, stage, plan)
    proof = engine.prove(song, stage, plan, rendered)
    engine.recheck(stage, proof)
    assert (rendered.samples, rendered.resampler, proof.method) == (RATE, None, "identical_pcm")
    assert read_sound(stage) == read_sound(song)
    assert [call for call, _name in engine.calls] == ["look", "render", "prove", "recheck"]


def test_cut_level_rate_and_channels_give_the_planned_length(
    engine: FakeSoundEngine, tmp_path: Path
) -> None:
    source = write_tone(tmp_path / "side.wav", channels=2, quiet_start=0.5, quiet_end=0.5)
    plan = song_plan(
        engine,
        source,
        CutStep(),
        ChannelsStep(channels=1),
        loudness(),
        SaveStep(sample_rate_cap_hz=6_001),
        keep=SampleRange(3_999, 12_346),
        gain_db=6,
    )
    stage = tmp_path / "stage.flac"
    rendered = engine.render(source, stage, plan)
    sound, rate, _bits = read_sound(stage)
    assert (len(sound), len(sound[0]), rate) == (1, plan.output_samples, 6_001)
    assert rendered.samples == plan.output_samples == 6_261
    assert rendered.resampler == "soxr"
    proof = engine.prove(source, stage, plan, rendered)
    assert proof.method == "identical_transformed_pcm"
    # -12 dB and 6 dB more.
    assert proof.measure.true_peak_dbtp == pytest.approx(-6, abs=0.1)


def test_a_song_that_comes_out_too_loud_is_tried_once_more(
    engine: FakeSoundEngine, song: Path
) -> None:
    engine.overshoot_db = 0.6
    plan = song_plan(engine, song, loudness(), LimiterStep(), MP3, gain_db=20)
    first = song.with_name("first.mp3")
    proof = engine.prove(song, first, plan, engine.render(song, first, plan))
    assert proof.method == "duration_and_fingerprint"
    assert proof.measure.true_peak_dbtp == pytest.approx(-0.4, abs=0.01)
    assert proof.too_loud(plan)
    again, second = plan.quieter(), song.with_name("second.mp3")
    proof = engine.prove(song, second, again, engine.render(song, second, again))
    assert proof.measure.true_peak_dbtp == pytest.approx(-1.4, abs=0.01)
    assert not proof.too_loud(again)


def test_two_songs_without_a_gap_meet_as_one_long_song(
    engine: FakeSoundEngine, tmp_path: Path
) -> None:
    long = write_sound(tmp_path / "long.wav", tone(2, hz=60))
    first = write_sound(tmp_path / "first.wav", tone(1, hz=60))
    second = write_sound(tmp_path / "second.wav", tone(1, hz=60, first=RATE))
    steps = (RumbleStep(below_hz=35), ToneStep(), RangeStep(), LimiterStep())

    def made(source: Path, name: str, context: Context) -> list[float]:
        stage = tmp_path / name
        engine.render(source, stage, song_plan(engine, source, *steps), context=context)
        return read_sound(stage)[0][0]

    one = made(long, "one.flac", Context())
    whole = SampleRange(0, RATE)
    begin = made(first, "a.flac", Context(after=Neighbour(second, whole)))
    end = made(second, "b.flac", Context(before=Neighbour(first, whole)))
    assert begin + end == one
    # Without its neighbour the second song starts differently.
    assert made(second, "c.flac", Context()) != end


def test_a_very_short_song_lets_through_what_plays_before_it(
    engine: FakeSoundEngine, tmp_path: Path
) -> None:
    parts = (0, 7_600, 8_000, 16_000)  # The one in the middle lasts a twentieth of a second.
    write_sound(tmp_path / "long.wav", tone(2, hz=60))
    for place, (start, end) in enumerate(pairwise(parts)):
        sound = tone((end - start) / RATE, hz=60, first=start)
        write_sound(tmp_path / f"{place}.wav", sound)

    def made(name: str, stage: str, context: Context) -> list[float]:
        source = tmp_path / name
        plan = song_plan(engine, source, RumbleStep(below_hz=35), RangeStep())
        engine.render(source, tmp_path / stage, plan, context=context)
        return read_sound(tmp_path / stage)[0][0]

    first = Neighbour(tmp_path / "0.wav", SampleRange(0, 7_600))
    short = Neighbour(tmp_path / "1.wav", SampleRange(0, 400), first)
    one = made("long.wav", "one.flac", Context())
    assert made("2.wav", "a.flac", Context(before=short)) == one[8_000:]
    # Without the first song the short one alone isn't enough.
    unknown = replace(short, before=None)
    assert made("2.wav", "b.flac", Context(before=unknown)) != one[8_000:]


def test_an_excerpt_is_the_same_as_that_place_in_the_whole_song(
    engine: FakeSoundEngine, tmp_path: Path
) -> None:
    source = write_tone(tmp_path / "song.wav", 2)
    plan = song_plan(engine, source, ToneStep(), loudness(), gain_db=3)
    engine.render(source, tmp_path / "whole.flac", plan)
    part = SampleRange(9_000, 12_000)
    rendered = engine.render(source, tmp_path / "part.flac", plan, excerpt=part)
    whole, heard = read_sound(tmp_path / "whole.flac")[0], read_sound(tmp_path / "part.flac")[0]
    assert rendered.samples == 3_000
    assert heard[0] == whole[0][9_000:12_000]


def test_measuring_works_through_the_steps_before_the_loudness(
    engine: FakeSoundEngine, song: Path
) -> None:
    plain = engine.measure(song)
    plan = song_plan(engine, song, ToneStep(), loudness(), LimiterStep(), gain_db=9)
    after = engine.measure(song, plan)
    assert after.true_peak < plain.true_peak
    assert plain == engine.measure(song, song_plan(engine, song, loudness(), gain_db=9))
    # The readings add up to an album the way Audio leveling adds them up.
    lufs = LoudnessMeasurement(plain.blocks, plain.true_peak).integrated_lufs
    assert lufs == pytest.approx(-0.691 - 12 - 3.01, abs=0.01)


def test_the_engine_can_refuse_stop_and_find_a_changed_file(
    engine: FakeSoundEngine, song: Path
) -> None:
    plan, stage = song_plan(engine, song), song.with_name("stage.flac")
    with pytest.raises(SoundCancelled):
        engine.render(song, stage, plan, is_cancelled=lambda: True)
    engine.fail = {"measure": ("song.wav",)}
    with pytest.raises(SoundEngineError, match=r"song\.wav"):
        engine.measure(song)
    rendered = engine.render(song, stage, plan)
    proof = engine.prove(song, stage, plan, rendered)
    stage.unlink()
    write_tone(stage, hz=300)
    with pytest.raises(SoundEngineError, match="The tags changed the sound"):
        engine.recheck(stage, proof)
    with pytest.raises(SoundEngineError, match="doesn't hold"):
        engine.prove(song, stage, plan, rendered)
    song.write_bytes(b"no sound")
    with pytest.raises(SoundEngineError, match="can't be read"):
        engine.look(song)


def test_a_step_this_computer_cannot_do_is_named() -> None:
    can = SoundAbilities(
        frozenset(StepKind) - {StepKind.LIMITER},
        frozenset(ConversionTarget) - {ConversionTarget.OPUS},
        "ffmpeg",
    )
    opus = SaveStep(target=ConversionTarget.OPUS)
    chain = SoundChain(steps=(ToneStep(), LimiterStep(), opus))
    assert can.missing(chain) == (StepKind.LIMITER, StepKind.SAVE)
    assert can.missing(chain.without(StepKind.LIMITER).adding(MP3)) == ()


def test_the_journal_keeps_what_was_done(engine: FakeSoundEngine, tmp_path: Path) -> None:
    source = write_tone(tmp_path / "song.mp3")
    plan = song_plan(
        engine, source, ToneStep(), LoudnessStep(), SaveStep(sample_rate_cap_hz=6_000), gain_db=2
    )
    plan = replace(plan, left_out=(LeftOut(StepKind.LIMITER, "No peak goes over -1 dB."),))
    recipe = RecipeNote("a1", "For the car", 3)
    record = SoundRecord.of(plan, recipe=recipe, resampler="soxr")
    document = json.loads(json.dumps(record.document()))
    assert {name: document[name] for name in document if name != "steps"} == {
        "mark": "changes",
        "source_codec": "mp3",
        "source_lossless": False,
        "source_bitrate_kbps": 128,
        "recipe": {"id": "a1", "name": "For the car", "version": 3},
        "resampler": "soxr",
    }
    assert SoundRecord.from_started({"sound": document}) == record
    assert record.step_names == ("Tone", "Same loudness", "Save as")
    # Nothing was resampled here, so no resampler is named.
    same_rate = song_plan(engine, source, ToneStep())
    assert SoundRecord.of(same_rate, resampler="soxr").resampler is None


def test_old_and_newer_journal_entries_are_read() -> None:
    assert SoundRecord.from_started({"target": "D:\\Song.flac", "retire_source": False}) is None
    newer = {"steps": [{"step": "highs", "amount": 2}], "mark": "rebuilds", "source_codec": "mp3"}
    record = SoundRecord.from_started({"sound": newer})
    assert record is not None
    # A mark this BeatNeat doesn't know counts as the strongest one.
    assert (record.mark, record.step_names) == (SoundMark.ADDS, ("highs",))
    with pytest.raises(SoundChainError, match="can't be read"):
        SoundRecord.from_started({"sound": "loud"})
