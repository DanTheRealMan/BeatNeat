"""0.9.12: a song whose one or two channels are marked as those behind or at the side takes every
step, has a sample to listen to, and its new file names the channels as the song did."""

from __future__ import annotations

import math
from dataclasses import replace
from pathlib import Path

import pytest
from tests.sound_fixtures import loudness, read_sound, song_plan, write_sound
from tests.unit.audio.test_sound_engine import arrangement, decoded, level_db, made, planned

from beatneat.audio.fingerprint import ChromaprintAdapter
from beatneat.audio.format_conversion_codec import FormatConversionCodec, conversion_encoding
from beatneat.audio.lossless_codec import FfmpegCodec
from beatneat.audio.sound_comparison import FfmpegListeningEngine
from beatneat.domain.format_conversion import ConversionOptions, ConversionTarget
from beatneat.domain.sound_chain import (
    ChannelsStep,
    CutStep,
    LimiterStep,
    RangeStep,
    SoundStep,
    ToneStep,
)
from beatneat.domain.sound_plan import SampleRange, SoundEngineError
from beatneat.domain.sound_sample import Heard, sample_part, with_lead

RATE = 44_100
TONE = ToneStep()
MARKS = {"back": 0x30, "side": 0x600, "left": 0x1, "middle back": 0x100}
PLACES = {
    "back": ("BL", "BR"),
    "side": ("SL", "SR"),
    "left": ("FL",),
    "middle back": ("BC",),
}
# The others know only ordinary mono and stereo.
NAMES = {ConversionTarget.FLAC, ConversionTarget.WAV}


@pytest.fixture(scope="module")
def engine() -> FfmpegListeningEngine:
    codec, tool = FfmpegCodec(), ChromaprintAdapter()
    if not (codec.availability().available and tool.availability().available):
        pytest.skip("ffmpeg, ffprobe and fpcalc are required")
    return FfmpegListeningEngine(codec=codec, fingerprints=tool)


@pytest.fixture(scope="module")
def songs(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    folder = tmp_path_factory.mktemp("songs")
    left, right = read_sound(arrangement(folder / "plain.wav", 10))[0]
    right = [value * 0.5 for value in right]  # so that nobody can mix them up
    return {
        name: write_sound(
            folder / f"{name}.wav",
            [left, right][: len(PLACES[name])],
            rate=RATE,
            bits=24,
            speakers=marks,
        )
        for name, marks in MARKS.items()
    }


@pytest.mark.parametrize("name", MARKS)
def test_a_step_changes_the_sound_and_leaves_the_names(
    engine: FfmpegListeningEngine, songs: dict[str, Path], tmp_path: Path, name: str
) -> None:
    song = songs[name]
    assert engine.look(song).audio.speakers == PLACES[name]
    levels = [level_db(side) for side in read_sound_of(engine, song)]
    chains: dict[str, tuple[SoundStep, ...]] = {
        "tone": (TONE,),
        "tone and loudness": (TONE, loudness()),
        "range": (RangeStep(ratio=2),),
        "limiter": (LimiterStep(),),
    }
    for title, steps in chains.items():
        stage = tmp_path / f"{title}.flac"
        options = ConversionOptions(ConversionTarget.FLAC)
        plan = planned(engine, song, options, *steps, gain_db=-1 if len(steps) > 1 else 0)
        proof, sound = made(engine, song, stage, plan)
        assert engine.look(stage).audio.speakers == PLACES[name], title
        # The fingerprint is one of the proofs, as for every other song.
        difference = proof.fingerprint_bit_error_rate
        assert difference is not None and difference < 0.1, title
        if len(levels) == 2:
            apart = level_db(sound[0]) - level_db(sound[1])
            assert apart == pytest.approx(levels[0] - levels[1], abs=0.5 if title != "range" else 6)


def read_sound_of(engine: FfmpegListeningEngine, song: Path) -> list[list[float]]:
    return decoded(engine, song)


@pytest.mark.parametrize("target", list(ConversionTarget))
@pytest.mark.parametrize("name", ["back", "side", "left"])
def test_every_format_takes_such_a_song(
    engine: FfmpegListeningEngine,
    songs: dict[str, Path],
    tmp_path: Path,
    name: str,
    target: ConversionTarget,
) -> None:
    song, options = songs[name], ConversionOptions(target)
    before = [level_db(side) for side in read_sound_of(engine, song)]
    wanted = PLACES[name] if target in NAMES else ()
    keep = SampleRange(RATE, 9 * RATE)
    for title, steps, part in (("as it is", (), None), ("tone", (TONE,), None), ("cut", (), keep)):
        cut: tuple[SoundStep, ...] = (CutStep(),) if part else ()
        stage = tmp_path / f"{title}{target.suffix}"
        plan = planned(engine, song, options, *steps, *cut, keep=part)
        _proof, sound = made(engine, song, stage, plan)
        assert engine.look(stage).audio.speakers == wanted, title
        if len(before) == 2:
            apart = level_db(sound[0]) - level_db(sound[1])
            assert apart == pytest.approx(before[0] - before[1], abs=0.7), title
    # The same without the workshop.
    converter = FormatConversionCodec(codec=FfmpegCodec(), fingerprints=ChromaprintAdapter())
    stage = tmp_path / f".plain{target.suffix}"
    recipe = conversion_encoding(song, stage, converter.probe(song), options)
    converter.encode(recipe, input_path=song)
    converter.verify(song, stage, recipe)
    assert engine.look(stage).audio.speakers == wanted


@pytest.mark.parametrize("name", MARKS)
@pytest.mark.parametrize("target", [ConversionTarget.FLAC, ConversionTarget.MP3])
def test_such_a_song_can_be_heard_before_and_after(
    engine: FfmpegListeningEngine,
    songs: dict[str, Path],
    tmp_path: Path,
    name: str,
    target: ConversionTarget,
) -> None:
    song = songs[name]
    plan = song_plan(engine, song, TONE, gain_db=0)  # type: ignore[arg-type]
    plan = replace(plan, audio=planned(engine, song, ConversionOptions(target), TONE).audio)
    part = sample_part(plan, seconds=4)
    lead, stage = with_lead(plan, part), tmp_path / f"new{target.suffix}"
    engine.render(song, stage, plan, excerpt=lead)
    sample = engine.compare(song, stage, plan, tmp_path / "one.wav", part=part, made=lead)
    sound, rate, _bits = read_sound(sample.path)
    start = round(sample.start_seconds(Heard.BEFORE) * rate)
    heard = [side[start : start + round(sample.seconds * rate)] for side in sound]
    own = [side[part.start : part.end] for side in read_sound_of(engine, song)]
    assert len(heard) == len(own)
    for side, was in zip(heard, own, strict=True):
        gain = level_db(side) - level_db(was)
        factor = 10 ** (gain / 20)
        rest = [a - b * factor for a, b in zip(side, was, strict=True)]
        assert level_db(rest) < level_db(side) - 60  # the song itself, left and right in place


@pytest.mark.parametrize("name", ["back", "left"])
def test_another_song_is_still_refused(
    engine: FfmpegListeningEngine, songs: dict[str, Path], tmp_path: Path, name: str
) -> None:
    song = songs[name]
    other = write_sound(
        tmp_path / "other.wav",
        [
            [0.3 * math.sin(0.0004 * place * (1 + place / 2e5)) for place in range(10 * RATE)]
            for _place in PLACES[name]
        ],
        rate=RATE,
        bits=24,
        speakers=MARKS[name],
    )
    for target in (ConversionTarget.FLAC, ConversionTarget.MP3):
        plan = planned(engine, song, ConversionOptions(target), TONE)
        theirs = planned(engine, other, ConversionOptions(target), TONE)
        stage, wrong = tmp_path / f"new{target.suffix}", tmp_path / f"wrong{target.suffix}"
        rendered = engine.render(song, stage, plan)
        engine.render(other, wrong, theirs)
        with pytest.raises(SoundEngineError):
            engine.prove(song, wrong, plan, rendered)


def test_two_channels_from_the_back_come_to_mono(
    engine: FfmpegListeningEngine, songs: dict[str, Path], tmp_path: Path
) -> None:
    plan = planned(
        engine, songs["back"], ConversionOptions(ConversionTarget.FLAC), ChannelsStep(channels=1)
    )
    _proof, sound = made(engine, songs["back"], tmp_path / "one.flac", plan)
    left, right = read_sound_of(engine, songs["back"])
    both = [(one + other) / 2 for one, other in zip(left, right, strict=True)]
    rest = [one - other for one, other in zip(sound[0], both, strict=True)]
    assert level_db(rest) < -100
