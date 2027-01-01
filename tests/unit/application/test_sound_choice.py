"""Which steps each song needs, and with which numbers."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from beatneat.application.sound_choice import (
    AlbumPlace,
    PlannedSong,
    SongToPlan,
    contexts,
    early_steps,
    new_format,
    own_format,
    plan_songs,
)
from beatneat.domain.audio_leveling import LevelingMode, LevelingOptions
from beatneat.domain.format_conversion import (
    ConversionSourceAudio,
    ConversionTarget,
    Mp3Preset,
    plan_saved_audio,
)
from beatneat.domain.sound_chain import (
    ChannelsStep,
    CutStep,
    LimiterStep,
    LoudnessStep,
    RangeStep,
    RumbleStep,
    SaveStep,
    SoundChain,
    SoundStep,
    StepKind,
)
from beatneat.domain.sound_plan import SampleRange, SongPlan, SoundMeasure, SourceSound

RATE = 44_100


def sound(
    codec: str = "flac", *, lossless: bool = True, bits: int | None = 16, kbps: int | None = None
) -> SourceSound:
    return SourceSound(codec, ConversionSourceAudio(RATE, 2, bits, lossless), 60 * RATE, kbps)


MP3 = sound("mp3", lossless=False, bits=None, kbps=320)


def measure(lufs: float, peak_dbtp: float = -3) -> SoundMeasure:
    return SoundMeasure(((round(lufs * 1000), 600),), 10 ** (peak_dbtp / 20))


def loud(target: int = -18, *, album: bool = False) -> LoudnessStep:
    mode = LevelingMode.ALBUM if album else LevelingMode.TRACK
    return LoudnessStep.of(LevelingOptions(target_lufs=target, mode=mode))  # type: ignore[arg-type]


def song(
    key: str,
    measured: SoundMeasure | None,
    *early: SoundStep,
    source: SourceSound | None = None,
    save: SaveStep | None = None,
) -> SongToPlan:
    facts = source or sound()
    own = own_format(".mp3" if facts.codec == "mp3" else ".flac", facts)
    assert own is not None
    audio = plan_saved_audio(facts.audio, own if save is None else save.options())
    wanted = save is not None and new_format(facts, own.target, audio)
    return SongToPlan(key, facts, "0" * 64, audio, wanted, early, (), None, measured)


def chain(steps: tuple[SoundStep, ...]) -> SoundChain:
    return SoundChain(steps=steps)


def one(steps: SoundChain, item: SongToPlan) -> PlannedSong:
    return plan_songs(steps, [item])[item.key]


def reasons(planned: PlannedSong) -> dict[StepKind, str]:
    return {left.step: left.reason for left in planned.left_out}


def test_a_song_that_needs_nothing_has_no_plan() -> None:
    save = SaveStep()
    planned = one(chain((loud(), LimiterStep(), save)), song("a", measure(-18), save=save))
    assert planned.plan is None
    assert reasons(planned) == {
        StepKind.LOUDNESS: "It is at -18.0 LUFS already.",
        StepKind.LIMITER: "Its peaks are below the limit already.",
    }
    assert planned.loudness_lufs == pytest.approx(-18)


def test_a_gain_stops_below_the_highest_peak_unless_a_limiter_holds_it() -> None:
    quiet = song("a", measure(-24, -4))
    alone = one(chain((loud(-14),)), quiet)
    assert alone.plan is not None and alone.peak_limited
    assert alone.plan.gain_db == pytest.approx(2.98)
    assert alone.true_peak_dbtp == pytest.approx(-1.02)
    held = one(chain((loud(-14), LimiterStep())), quiet)
    assert held.plan is not None and not held.peak_limited
    assert held.plan.gain_db == pytest.approx(10)
    assert held.plan.does(StepKind.LIMITER) and held.true_peak_dbtp == -1


def test_no_room_and_silence_say_why_nothing_is_done() -> None:
    steps = chain((loud(-14),))
    full = one(steps, song("a", measure(-20, -1)))
    assert full.plan is None and full.peak_limited
    assert reasons(full)[StepKind.LOUDNESS] == "Its peaks leave no room to make it louder."
    silent = one(steps, song("b", SoundMeasure((), 0)))
    assert reasons(silent)[StepKind.LOUDNESS] == "It is too quiet to have a loudness."


def test_a_tenth_is_a_tenth() -> None:
    """Sums of readings are never exactly 0.1; the choice and the gain still are."""

    exact = LoudnessStep(off_by_lu=0)
    near = one(chain((LoudnessStep(off_by_lu=0.1),)), song("a", measure(-17.9, -12)))
    assert near.plan is None
    assert reasons(near)[StepKind.LOUDNESS] == "It is at -17.9 LUFS already."
    for lufs, gain in ((-17.9, -0.1), (-18.2, 0.2), (-18.1, 0.1), (-12.3, -5.7)):
        planned = one(chain((exact,)), song("a", measure(lufs, -12)))
        assert planned.plan is not None and planned.plan.gain_db == gain
    # Half of the readings are a tenth lower. That is no reason for a file, and it has room.
    halves = SoundMeasure(((-18_100, 300), (-18_000, 300)), 10 ** (-12 / 20))
    planned = one(chain((exact,)), song("a", halves))
    assert planned.plan is None and not planned.peak_limited
    assert reasons(planned)[StepKind.LOUDNESS].endswith("LUFS already.")


def test_an_album_gets_one_gain_and_one_limiter() -> None:
    songs = [song("a", measure(-24, -6)), song("b", measure(-20, -2)), song("c", measure(-30, -20))]
    planned = plan_songs(chain((loud(-14, album=True), LimiterStep())), songs, one_gain=True)
    plans = [planned[key].plan for key in "abc"]
    assert len({plan.gain_db for plan in plans if plan is not None}) == 1
    assert all(plan is not None and plan.does(StepKind.LIMITER) for plan in plans)
    without = plan_songs(chain((loud(-14, album=True),)), songs, one_gain=True)
    # The loudest peak of the album decides, so that no song of it clips.
    assert without["c"].plan is not None
    assert without["c"].plan.gain_db == pytest.approx(0.98) and without["c"].peak_limited


def test_a_plain_conversion_that_would_clip_is_made_quieter_once_per_album() -> None:
    save = SaveStep()
    songs = [
        song("hot", measure(-8, 1.5), source=MP3, save=save),
        song("mild", measure(-12, -3), source=MP3, save=save),
    ]
    planned = plan_songs(chain((save,)), songs)
    values = {key: found.plan.headroom_db for key, found in planned.items() if found.plan}
    assert values == {"hot": pytest.approx(-2.52, abs=0.02), "mild": pytest.approx(-2.52, abs=0.02)}
    calm = plan_songs(chain((save,)), songs[1:])["mild"]
    assert calm.plan is not None and calm.plan.headroom_db == 0
    # From lossless to lossless nothing can grow.
    exact = one(
        chain((SaveStep(target=ConversionTarget.ALAC),)),
        song("exact", measure(-8, 0.5), save=SaveStep(target=ConversionTarget.ALAC)),
    )
    assert exact.plan is not None and exact.plan.headroom_db == 0


def test_every_plan_knows_the_limit_of_its_file() -> None:
    mp3 = SaveStep(target=ConversionTarget.MP3)
    songs = [song("a", measure(-18, -8), save=mp3), song("b", measure(-24, -8), save=mp3)]

    def limits(*steps: SoundStep) -> list[float | None]:
        planned = plan_songs(chain((*steps, mp3)), songs)
        return [found.plan.peak_limit_dbtp for found in planned.values() if found.plan]

    # A plain conversion may come as near to clipping as the song is, and no nearer.
    assert limits() == [0, 0]
    assert limits(loud()) == [0, -1]
    assert limits(LimiterStep(ceiling_dbtp=-2)) == [-2, -2]
    assert limits(loud(), LimiterStep(ceiling_dbtp=-2)) == [-2, -2]
    same = SaveStep(target=ConversionTarget.ALAC)
    exact = one(chain((same,)), song("c", measure(-8, 0.5), save=same))
    assert exact.plan is not None and exact.plan.peak_limit_dbtp is None


def test_the_early_steps_of_a_song() -> None:
    work = chain((CutStep(), ChannelsStep(channels=2), RumbleStep(), RangeStep(over_lu=9)))
    steps, out = early_steps(work, sound(), range_lu=6)
    assert [step.step for step in steps] == [StepKind.RUMBLE]
    assert {left.step: left.reason for left in out} == {
        StepKind.CUT: "It has no long silence at its start or end.",
        StepKind.CHANNELS: "It is stereo already.",
        StepKind.RANGE: "Its loudness range is 6 LU, which is not over 9.",
    }
    keep = SampleRange(0, 50 * RATE)
    steps, out = early_steps(work, sound(), keep=keep, range_lu=14)
    assert [step.step for step in steps] == [StepKind.CUT, StepKind.RUMBLE, StepKind.RANGE]
    assert [left.step for left in out] == [StepKind.CHANNELS]


@pytest.mark.parametrize(
    ("suffix", "source", "target"),
    [
        (".flac", sound(), ConversionTarget.FLAC),
        (".m4a", sound("alac"), ConversionTarget.ALAC),
        (".m4a", sound("aac", lossless=False, bits=None, kbps=256), ConversionTarget.AAC),
        (".wav", sound("pcm_s24le", bits=24), ConversionTarget.WAV),
        (".mp3", MP3, ConversionTarget.MP3),
        (".ape", sound("ape"), None),
        (".wma", sound("wmav2", lossless=False, bits=None), None),
        (".ogg", sound("flac"), None),
    ],
)
def test_a_song_keeps_its_own_format(
    suffix: str, source: SourceSound, target: ConversionTarget | None
) -> None:
    options = own_format(suffix, source)
    assert (None if options is None else options.target) is target
    if options is not None:
        assert not new_format(source, target, plan_saved_audio(source.audio, options))


def test_another_quality_alone_is_no_new_format() -> None:
    low = SaveStep(target=ConversionTarget.MP3, mp3_preset=Mp3Preset.V0)
    audio = plan_saved_audio(MP3.audio, low.options())
    assert not new_format(MP3, ConversionTarget.MP3, audio)
    assert new_format(MP3, ConversionTarget.MP3, replace(audio, sample_rate_hz=48_000))
    bits = SaveStep(sample_bits_cap=16).options()
    deep = sound(bits=24)
    assert new_format(deep, ConversionTarget.FLAC, plan_saved_audio(deep.audio, bits))


def _plans(*gains: float) -> dict[str, SongPlan]:
    found = {}
    for number, gain in enumerate(gains, 1):
        item = song(str(number), measure(-20))
        found[str(number)] = SongPlan(
            item.sound, item.sha256, SampleRange(0, item.sound.samples), item.audio, (loud(),), gain
        )
    return found


def _place(number: int, joined: bool = True) -> AlbumPlace:
    return AlbumPlace(str(number), Path(f"C:/music/{number}.flac"), 1, number, joined)


def test_the_whole_chain_before_a_song_is_known() -> None:
    found = contexts([_place(number) for number in (3, 1, 2)], _plans(2, 2, 2))
    third = found["3"]
    assert third.after is None and third.before is not None
    assert third.before.path.name == "2.flac" and third.before.before is not None
    assert third.before.before.path.name == "1.flac" and third.before.before.before is None
    assert found["1"].before is None and found["1"].after is not None


def test_songs_that_don_t_go_on_or_get_another_gain_stand_alone() -> None:
    assert contexts([_place(1), _place(2), _place(3)], _plans(2, 2, 5)).keys() == {"1", "2"}
    assert contexts([_place(1, joined=False), _place(2)], _plans(2, 2)) == {}
    # Number 2 is missing: 3 doesn't follow 1.
    plans = _plans(2, 2, 2)
    del plans["2"]
    assert contexts([_place(1), _place(2), _place(3)], plans) == {}
