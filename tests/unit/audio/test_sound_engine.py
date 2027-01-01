"""The real sound engine on invented tones: what it writes, and what it refuses."""

from __future__ import annotations

import hashlib
import math
import random
from array import array
from collections.abc import Callable, Sequence
from dataclasses import replace
from itertools import pairwise
from pathlib import Path
from typing import Literal

import pytest
from tests.sound_fixtures import RATE, loudness, read_sound, tone, write_sound, write_tone

from beatneat.audio.fingerprint import ChromaprintAdapter
from beatneat.audio.lossless_codec import CompletedRun, FfmpegCodec, run_streaming
from beatneat.audio.loudness import measure_loudness
from beatneat.audio.sound_engine import FfmpegSoundEngine
from beatneat.domain.format_conversion import (
    ConversionOptions,
    ConversionSourceAudio,
    ConversionTarget,
    Mp3Preset,
    plan_saved_audio,
)
from beatneat.domain.sound_chain import (
    TONES,
    ChannelsStep,
    CutStep,
    LimiterStep,
    RangeStep,
    RumbleStep,
    SaveStep,
    SoundStep,
    StepKind,
    ToneBand,
    ToneStep,
    in_order,
)
from beatneat.domain.sound_plan import (
    ALONE,
    Context,
    Neighbour,
    SampleRange,
    SongPlan,
    SoundCancelled,
    SoundEngine,
    SoundEngineError,
    SoundProof,
    resampled_length,
)

FLAC = ConversionOptions(ConversionTarget.FLAC)
LOSSY = [target for target in ConversionTarget if not target.lossless]
LOSSLESS = [target for target in ConversionTarget if target.lossless]


@pytest.fixture(scope="module")
def codec() -> FfmpegCodec:
    found = FfmpegCodec()
    if not found.availability().available:
        pytest.skip("ffmpeg and ffprobe are required for the real sound engine")
    return found


@pytest.fixture(scope="module")
def engine(codec: FfmpegCodec) -> FfmpegSoundEngine:
    real = FfmpegSoundEngine(codec=codec, fingerprints=ChromaprintAdapter())
    promised: SoundEngine = real
    assert promised.abilities().resampler in {"soxr", "ffmpeg"}
    return real


@pytest.fixture(scope="module")
def _fingerprints() -> None:
    if not ChromaprintAdapter().availability().available:
        pytest.skip("fpcalc is required to compare a lossy file with its song")


def arrangement(path: Path, seconds: int = 12, *, rate: int = 44_100, bits: int = 16) -> Path:
    """An invented song with enough in it for a fingerprint."""

    made = random.Random(20_911)
    left: list[float] = []
    right: list[float] = []
    for _ in range(seconds * 4):
        low, high = made.randrange(180, 400), made.randrange(570, 1250)
        level = made.uniform(0.12, 0.3)
        for place in range(rate // 4):
            phase = place / rate * math.tau
            gain = level * min(place, rate // 4 - place, rate // 40) / (rate // 40)
            one, two = math.sin(low * phase), math.sin(high * phase)
            left.append(gain * (one + 0.3 * two))
            right.append(gain * (two + 0.3 * one))
    return write_sound(path, [left, right], rate=rate, bits=bits)


@pytest.fixture(scope="module")
def song(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return arrangement(tmp_path_factory.mktemp("songs") / "Invented song.wav")


@pytest.fixture(scope="module")
def lossy_song(song: Path, codec: FfmpegCodec) -> Path:
    path = song.with_name("Invented song.mp3")
    ffmpeg = str(codec.availability().ffmpeg)
    command = [ffmpeg, "-v", "error", "-nostdin", "-i", str(song), "-b:a", "128k", str(path)]
    run = run_streaming(command, timeout=60, on_stdout=None, is_cancelled=None)
    assert run.returncode == 0, run.stderr
    return path


def planned(
    engine: FfmpegSoundEngine,
    source: Path,
    options: ConversionOptions = FLAC,
    *steps: SoundStep,
    keep: SampleRange | None = None,
    gain_db: float = 0,
    headroom_db: float = 0,
    raise_rate_to_hz: int | None = None,
) -> SongPlan:
    facts = engine.look(source)
    down = next((step.channels for step in steps if isinstance(step, ChannelsStep)), None)
    audio = plan_saved_audio(
        facts.audio,
        options,
        channels=down,
        lossy_source_bits=24,
        raise_rate_to_hz=raise_rate_to_hz,
    )
    return SongPlan(
        facts,
        hashlib.sha256(source.read_bytes()).hexdigest(),
        keep or SampleRange(0, facts.samples),
        audio,
        in_order((*steps, SaveStep.of(options))),
        gain_db,
        headroom_db,
    )


def made(
    engine: FfmpegSoundEngine,
    source: Path,
    stage: Path,
    plan: SongPlan,
    context: Context = ALONE,
) -> tuple[SoundProof, list[list[float]]]:
    """Write and prove a new file. Its samples, too."""

    rendered = engine.render(source, stage, plan, context=context)
    assert (rendered.samples, rendered.sample_rate_hz) == (
        plan.output_samples,
        plan.audio.sample_rate_hz,
    )
    proof = engine.prove(source, stage, plan, rendered)
    engine.recheck(stage, proof)
    return proof, decoded(engine, stage)


def decoded(engine: FfmpegSoundEngine, path: Path) -> list[list[float]]:
    channels, samples = engine.look(path).audio.channels, array("i")
    run_streaming(
        ["ffmpeg", "-v", "error", "-i", str(path), "-f", "s32le", "-c:a", "pcm_s32le", "pipe:1"],
        timeout=60,
        on_stdout=samples.frombytes,
        is_cancelled=None,
    )
    return [[value / 2**31 for value in samples[channel::channels]] for channel in range(channels)]


def level_db(sound: Sequence[float]) -> float:
    return 10 * math.log10(math.sumprod(sound, sound) / len(sound) + 1e-30)


# -- read ----------------------------------------------------------------------------------------


def test_the_facts_of_a_song(engine: FfmpegSoundEngine, song: Path, lossy_song: Path) -> None:
    facts = engine.look(song)
    assert facts.audio == ConversionSourceAudio(44_100, 2, 16, True)
    assert (facts.codec, facts.samples, facts.bitrate_kbps) == ("pcm_s16le", 12 * 44_100, None)
    lossy = engine.look(lossy_song)
    assert lossy.audio == ConversionSourceAudio(44_100, 2, None, False, channel_layout="stereo")
    # Without what the encoder added at both ends.
    assert (lossy.codec, lossy.samples, lossy.bitrate_kbps) == ("mp3", 12 * 44_100, 128)


def test_a_file_that_is_no_song_is_refused(engine: FfmpegSoundEngine, tmp_path: Path) -> None:
    broken = tmp_path / "broken.flac"
    broken.write_bytes(b"no sound")
    with pytest.raises(SoundEngineError):
        engine.look(broken)
    with pytest.raises(SoundEngineError):
        engine.look(tmp_path / "missing.wav")
    with pytest.raises(SoundEngineError, match="whole path"):
        engine.look(Path("song.wav"))


# -- save ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("target", LOSSLESS)
def test_a_lossless_song_keeps_every_sample_in_every_lossless_format(
    engine: FfmpegSoundEngine, song: Path, tmp_path: Path, target: ConversionTarget
) -> None:
    plan = planned(engine, song, ConversionOptions(target))
    proof, sound = made(engine, song, tmp_path / f"stage{target.suffix}", plan)
    assert proof.method == "identical_pcm"
    assert sound == read_sound(song)[0]


@pytest.mark.usefixtures("_fingerprints")
@pytest.mark.parametrize("target", LOSSY)
def test_a_lossy_file_has_the_exact_length_and_the_same_recording(
    engine: FfmpegSoundEngine, song: Path, tmp_path: Path, target: ConversionTarget
) -> None:
    plan = planned(engine, song, ConversionOptions(target))
    proof, sound = made(engine, song, tmp_path / f"stage{target.suffix}", plan)
    assert proof.method == "duration_and_fingerprint"
    assert proof.fingerprint_bit_error_rate is not None
    audio = plan.audio
    exact = resampled_length(
        plan.output_samples, audio.sample_rate_hz, audio.decoded_sample_rate_hz
    )
    # FFmpeg 4.4 plays an Ogg file to the end of its last packet, although it says its length.
    old = target is ConversionTarget.OGG_VORBIS and not engine.abilities().meters_every_rate
    packet = 1_024 if target is ConversionTarget.AAC or old else 0
    assert exact <= proof.samples <= exact + packet
    # A raw AAC decode includes the padding of the final packet. The proof and meter
    # use the playable frames, which end at the sample specified in the container.
    if packet:
        assert proof.samples == exact
        assert exact <= len(sound[0]) <= exact + packet
        if target is ConversionTarget.AAC:
            assert len(sound[0]) in {exact, math.ceil(exact / 1_024) * 1_024}
    else:
        assert len(sound[0]) == proof.samples
    # The peak is that of the finished file, as a player decodes it.
    assert proof.measure == engine.measure(tmp_path / f"stage{target.suffix}")
    assert proof.measure.true_peak_dbtp == pytest.approx(engine.measure(song).true_peak_dbtp, abs=1)


@pytest.mark.usefixtures("_fingerprints")
@pytest.mark.parametrize("bits", [16, 24])
def test_a_flac_from_a_lossy_song_is_proven_sample_by_sample(
    engine: FfmpegSoundEngine, lossy_song: Path, tmp_path: Path, bits: int
) -> None:
    stage = tmp_path / "stage.flac"
    plan = planned(engine, lossy_song, replace(FLAC, sample_bits_cap=bits))
    rendered = engine.render(lossy_song, stage, plan)
    assert rendered.dithered
    proof = engine.prove(lossy_song, stage, plan, rendered)
    assert proof.method == "identical_transformed_pcm"
    assert proof.fingerprint_bit_error_rate is not None
    new, old = decoded(engine, stage), decoded(engine, lossy_song)
    step = 2.0 ** (1 - bits)
    assert all((value / step).is_integer() for value in new[0][:5_000])
    assert max(abs(a - b) for a, b in zip(new[0], old[0], strict=True)) <= 1.5 * step


# -- rate, bits and dither -----------------------------------------------------------------------


def test_another_sample_rate_gives_the_exact_length_and_keeps_what_is_heard(
    engine: FfmpegSoundEngine, tmp_path: Path
) -> None:
    source = write_tone(tmp_path / "fine.wav", 1.00001, rate=96_000, hz=18_000, bits=24)
    lower = replace(FLAC, sample_rate_cap_hz=44_100)
    plan = planned(engine, source, lower)
    proof, sound = made(engine, source, tmp_path / "stage.flac", plan)
    assert proof.samples == plan.output_samples == 44_100
    assert level_db(sound[0][4_000:40_000]) == pytest.approx(-15.01, abs=0.02)
    # What the new rate can't hold is gone and does not come back as another tone.
    high = write_tone(tmp_path / "high.wav", 1, rate=96_000, hz=25_000, bits=24)
    _proof, sound = made(engine, high, tmp_path / "high.flac", planned(engine, high, lower))
    assert level_db(sound[0][4_000:40_000]) < -110


def test_dither_is_repeatable_and_belongs_to_the_song(
    engine: FfmpegSoundEngine, tmp_path: Path
) -> None:
    source = write_tone(tmp_path / "fine.wav", 1, rate=44_100, bits=24, channels=2, level_db=-20)
    plan = planned(engine, source, replace(FLAC, sample_bits_cap=16))
    engine.render(source, tmp_path / "a.flac", plan)
    engine.render(source, tmp_path / "b.flac", plan)
    engine.render(source, tmp_path / "c.flac", replace(plan, source_sha256="0" * 64))
    first, again, other = ((tmp_path / f"{name}.flac").read_bytes() for name in "abc")
    assert first == again != other


@pytest.mark.parametrize("channels", [1, 2, 3])
def test_dither_leaves_no_trace_of_the_tone_in_the_rounding(
    engine: FfmpegSoundEngine, tmp_path: Path, channels: int
) -> None:
    """Only rounded, a tone this quiet would turn into steps that sound along with it."""

    source = write_tone(
        tmp_path / "quiet.wav", 2, rate=48_000, bits=24, channels=channels, level_db=-80, hz=750
    )
    plan = planned(engine, source, ConversionOptions(ConversionTarget.WAV, sample_bits_cap=16))
    proof, sound = made(engine, source, tmp_path / "stage.wav", plan)
    assert proof.method == "identical_transformed_pcm"
    before, step = read_sound(source)[0], 2.0**-15
    errors = [
        [(new - old) / step for new, old in zip(sound[place], before[place], strict=True)]
        for place in range(channels)
    ]
    for error in errors:
        # The noise of one step up and down, and the rounding: a quarter of a step squared.
        assert max(map(abs, error)) <= 1.5
        assert sum(error) / len(error) == pytest.approx(0, abs=0.01)
        assert math.sumprod(error, error) / len(error) == pytest.approx(0.25, abs=0.01)
        third = [math.sin(math.tau * 3 * 750 * place / 48_000) for place in range(len(error))]
        assert 2 * math.sumprod(error, third) / len(error) == pytest.approx(0, abs=0.01)
    if channels > 1:
        assert math.sumprod(errors[0], errors[1]) / len(errors[0]) == pytest.approx(0, abs=0.01)


# -- the steps -----------------------------------------------------------------------------------


@pytest.mark.usefixtures("_fingerprints")
def test_a_cut_leaves_exactly_the_kept_samples(
    engine: FfmpegSoundEngine, song: Path, lossy_song: Path, tmp_path: Path
) -> None:
    keep = SampleRange(50_001, 500_002)
    plan = planned(engine, song, FLAC, CutStep(), keep=keep)
    proof, sound = made(engine, song, tmp_path / "stage.flac", plan)
    assert (proof.method, proof.samples) == ("identical_pcm", keep.length)
    assert sound == [channel[keep.start : keep.end] for channel in read_sound(song)[0]]
    # A lossy song goes through a new file, compared with the part that stays.
    mp3 = ConversionOptions(ConversionTarget.MP3, mp3_preset=Mp3Preset.V0)
    plan = planned(engine, lossy_song, mp3, CutStep(), keep=keep)
    proof, _sound = made(engine, lossy_song, tmp_path / "stage.mp3", plan)
    assert (proof.method, proof.samples) == ("duration_and_fingerprint", keep.length)
    with pytest.raises(SoundEngineError, match=r"fingerprint|too quiet|too loud"):
        engine.prove(
            lossy_song,
            tmp_path / "stage.mp3",
            planned(engine, lossy_song, mp3, CutStep(), keep=SampleRange(0, keep.length)),
            engine.render(lossy_song, tmp_path / "again.mp3", plan),
        )


def test_stereo_becomes_mono_without_clipping(
    engine: FfmpegSoundEngine, song: Path, tmp_path: Path
) -> None:
    plan = planned(engine, song, replace(FLAC, sample_bits_cap=24), ChannelsStep(channels=1))
    rendered = engine.render(song, tmp_path / "stage.flac", plan)
    assert rendered.dithered
    engine.prove(song, tmp_path / "stage.flac", plan, rendered)
    new, (left, right) = decoded(engine, tmp_path / "stage.flac"), read_sound(song)[0]
    assert len(new) == 1
    middle = [(one + two) / 2 for one, two in zip(left, right, strict=True)]
    assert max(abs(a - b) for a, b in zip(new[0], middle, strict=True)) <= 1.5 * 2.0**-15


def test_surround_is_mixed_down_to_stereo_without_the_channel_for_low_effects(
    engine: FfmpegSoundEngine, tmp_path: Path
) -> None:
    parts = [tone(0.5, hz=hz, level_db=0, rate=48_000)[0] for hz in (300, 500, 700, 50, 900, 1_100)]
    source = write_sound(tmp_path / "round.wav", parts, rate=48_000, bits=24, speakers=0x3F)
    plan = planned(engine, source, FLAC, ChannelsStep(channels=2))
    _proof, sound = made(engine, source, tmp_path / "stage.flac", plan)
    share = 1 / (1 + 2 * 0.5**0.5)
    for place, side in ((0, sound[0]), (1, sound[1])):
        heard = [2 * math.sumprod(side, part) / len(part) for part in parts]
        middle, back = share * 0.5**0.5, share * 0.5**0.5
        expected = [0, 0, middle, 0, 0, 0]
        expected[place], expected[4 + place] = share, back
        assert heard == pytest.approx(expected, abs=0.002)
    # What is planned for more or other channels than the song has is refused.
    with pytest.raises(SoundEngineError, match="mono or stereo"):
        engine.render(
            source,
            tmp_path / "wrong.flac",
            replace(plan, steps=(SaveStep.of(FLAC),)),
        )


def test_the_gain_goes_into_the_new_file(
    engine: FfmpegSoundEngine, song: Path, tmp_path: Path
) -> None:
    plan = planned(engine, song, FLAC, loudness(), gain_db=-4.5)
    proof, sound = made(engine, song, tmp_path / "stage.flac", plan)
    assert proof.method == "identical_transformed_pcm"
    if ChromaprintAdapter().availability().available:
        assert proof.fingerprint_bit_error_rate == pytest.approx(0, abs=0.01)
    before = engine.measure(song)
    assert proof.measure.true_peak_dbtp == pytest.approx(before.true_peak_dbtp - 4.5, abs=0.02)
    assert level_db(sound[0]) == pytest.approx(level_db(read_sound(song)[0][0]) - 4.5, abs=0.001)
    # The second try of a song that came out too loud.
    assert not proof.too_loud(plan)
    second, _sound = made(engine, song, tmp_path / "second.flac", plan.quieter())
    assert second.measure.true_peak_dbtp == pytest.approx(before.true_peak_dbtp - 5.5, abs=0.02)


def response_db(
    engine: FfmpegSoundEngine, tmp_path: Path, *steps: SoundStep, hz: Sequence[float]
) -> list[float]:
    """How much louder each tone is after the steps, once they have settled."""

    found = []
    for pitch in hz:
        source = tmp_path / f"{pitch}.wav"
        if not source.exists():
            write_tone(source, 2, rate=48_000, bits=24, hz=pitch, level_db=-20)
        stage = tmp_path / f"{pitch}-{len(list(tmp_path.iterdir()))}.flac"
        _proof, sound = made(engine, source, stage, planned(engine, source, FLAC, *steps))
        found.append(level_db(sound[0][48_000:]) + 23.01)
    return found


@pytest.mark.parametrize("below_hz", [20, 35])
def test_rumble_goes_and_the_music_stays(
    engine: FfmpegSoundEngine, tmp_path: Path, below_hz: Literal[20, 35]
) -> None:
    step = RumbleStep(below_hz=below_hz)
    pitches = (below_hz / 4, below_hz / 2, below_hz, 2.5 * below_hz, 1_000)
    found = response_db(engine, tmp_path, step, hz=pitches)
    assert found == pytest.approx([-48.2, -24.1, -3, 0, 0], abs=0.15)
    offset = [[0.1 + value for value in channel] for channel in tone(2, rate=48_000)]
    source = write_sound(tmp_path / "offset.wav", offset, rate=48_000)
    _proof, sound = made(
        engine, source, tmp_path / "offset.flac", planned(engine, source, FLAC, step)
    )
    assert sum(sound[0][48_000:]) / 48_000 == pytest.approx(0, abs=1e-5)


def test_the_tone_bends_where_it_should(engine: FfmpegSoundEngine, tmp_path: Path) -> None:
    """The expected numbers are worked out from the textbook formulas, without ffmpeg."""

    pitches = (30, 90, 1_000, 5_000, 15_000)
    warmer = response_db(engine, tmp_path, ToneStep(), hz=(100, 3_000, 15_000))
    assert warmer == pytest.approx([0, -1.5, -0.05], abs=0.02)
    less_bass = ToneStep(bands=TONES["less_bass"])
    found = response_db(engine, tmp_path, less_bass, hz=pitches)
    assert found == pytest.approx([-2.96, -1.5, 0, 0, 0], abs=0.02)
    curve = ToneStep(
        bands=(
            ToneBand(shape="low_shelf", hz=200, gain_db=6),
            ToneBand(hz=1_000, gain_db=-4, width=3),
            ToneBand(shape="high_shelf", hz=9_000, gain_db=-12),
        )
    )
    found = response_db(engine, tmp_path, curve, hz=pitches)
    assert found == pytest.approx([5.99, 5.72, -3.99, -1.02, -11.36], abs=0.02)


def test_a_bend_above_the_songs_highest_tone_does_nothing(
    engine: FfmpegSoundEngine, tmp_path: Path
) -> None:
    source = write_tone(tmp_path / "old.wav", 1, rate=16_000, hz=1_000, bits=24)
    step = ToneStep(bands=(ToneBand(shape="high_shelf", hz=12_000, gain_db=-12),))
    _proof, sound = made(engine, source, tmp_path / "old.flac", planned(engine, source, FLAC, step))
    assert level_db(sound[0]) == pytest.approx(-15.01, abs=0.01)


@pytest.mark.usefixtures("_fingerprints")
def test_the_strongest_curve_is_still_the_same_recording(
    engine: FfmpegSoundEngine, song: Path, tmp_path: Path
) -> None:
    """A lossy file is compared with the song as it should sound, not as it was."""

    curve = ToneStep(
        bands=tuple(
            ToneBand(hz=hz, gain_db=gain, width=2)
            for hz, gain in (
                (250, -12),
                (350, 12),
                (600, 12),
                (800, -12),
                (1_000, 12),
                (1_200, -12),
            )
        )
    )
    mp3 = ConversionOptions(ConversionTarget.MP3)
    plan = planned(engine, song, mp3, RumbleStep(below_hz=35), curve, headroom_db=-12)
    proof, _sound = made(engine, song, tmp_path / "stage.mp3", plan)
    assert (proof.fingerprint_bit_error_rate or 0) < 0.05


@pytest.mark.parametrize("ratio", [2, 3])
def test_quiet_and_loud_come_closer_without_a_jump(
    engine: FfmpegSoundEngine, tmp_path: Path, ratio: Literal[2, 3]
) -> None:
    rate, part = 16_000, 8 * 16_000
    levels = (-40, -16, -40)
    sound = [[value for level in levels for value in tone(8, rate=rate, level_db=level)[0]]]
    sound.append([value / 10 for value in sound[0]])
    source = write_sound(tmp_path / "song.wav", sound, rate=rate, bits=24)
    plan = planned(engine, source, FLAC, RangeStep(ratio=ratio))
    proof, (left, right) = made(engine, source, tmp_path / "stage.flac", plan)
    settled = [
        level_db(left[place * part + part // 2 : (place + 1) * part - rate]) for place in (0, 1)
    ]
    # 24 dB lie between them. A half or a third is left.
    assert settled[1] - settled[0] == pytest.approx(24 / ratio, abs=0.1)
    # The loud part doesn't begin louder than it goes on, and nothing pumps for long.
    assert level_db(left[part : part + rate // 20]) - settled[1] < 1.5
    assert level_db(left[3 * part - rate :]) == pytest.approx(settled[0], abs=1)
    # Both sides get the same gain, or the music would move from one side to the other.
    assert level_db(left) - level_db(right) == pytest.approx(20, abs=0.01)
    before, after = engine.measure(source).range_lu, proof.measure.range_lu
    assert before is not None and after is not None and after < before / 1.7


@pytest.mark.parametrize("speakers", [0x3F, 0x60F, 0], ids=["back", "side", "not said"])
def test_quiet_and_loud_come_closer_in_surround_or_the_engine_says_why_not(
    engine: FfmpegSoundEngine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, speakers: int
) -> None:
    rate = 48_000
    sound = [
        tone(1, rate=rate, level_db=-40 + place)[0] + tone(1, rate=rate, level_db=-16 + place)[0]
        for place in range(6)
    ]
    source = write_sound(tmp_path / "round.wav", sound, rate=rate, bits=24, speakers=speakers)
    plan = planned(engine, source, FLAC, RangeStep(ratio=2))
    can = engine.abilities()
    # ffmpeg 4.4 needs to know the loudspeakers. A song that names them passes there, too.
    if not speakers:
        plan = replace(
            plan, source=replace(plan.source, audio=replace(plan.source.audio, speakers=()))
        )
        with monkeypatch.context() as older:
            older.setattr(engine, "abilities", lambda: replace(can, range_in_surround=False))
            held = replace(plan, steps=(LimiterStep(), plan.steps[-1]))
            for work in (
                lambda: engine.measure(source, plan),
                lambda: engine.render(source, tmp_path / "stage.flac", plan),
                lambda: engine.render(source, tmp_path / "stage.flac", held),
            ):
                with pytest.raises(SoundEngineError, match="which loudspeakers"):
                    work()
        assert not (tmp_path / "stage.flac").exists()
        if not can.range_in_surround:
            return
    _proof, closer = made(engine, source, tmp_path / "stage.flac", plan)
    levels = [level_db(channel[-rate // 4 :]) for channel in closer]
    # One gain for all of them, each in its own place.
    assert [level - levels[0] for level in levels] == pytest.approx(list(range(6)), abs=0.01)


def loud_noise(path: Path, rate: int, seconds: float = 2) -> Path:
    """Clipped noise, whose highest points lie far above its samples, and a quiet tone after it."""

    made = random.Random(7)
    noise = [max(-0.9, min(0.9, made.gauss(0, 0.7))) for _ in range(int(rate * seconds))]
    return write_sound(path, [noise + tone(1, rate=rate, level_db=-30)[0]], rate=rate, bits=24)


@pytest.mark.parametrize(
    ("rate", "new_rate", "ceiling"),
    [
        (44_100, 44_100, -1),
        (48_000, 44_100, -2),
        (96_000, 48_000, -1),
        (96_000, 96_000, -1),
        (192_000, 192_000, -1),
    ],
)
def test_the_limiter_holds_every_peak_below_its_ceiling(
    engine: FfmpegSoundEngine,
    tmp_path: Path,
    rate: int,
    new_rate: int,
    ceiling: Literal[-1, -2],
) -> None:
    source = loud_noise(tmp_path / "loud.wav", rate)
    options = replace(FLAC, sample_rate_cap_hz=new_rate)
    steps = (loudness(), LimiterStep(ceiling_dbtp=ceiling))
    plan = planned(engine, source, options, *steps, gain_db=6)
    proof, sound = made(engine, source, tmp_path / "stage.flac", plan)
    assert ceiling - 1 < proof.measure.true_peak_dbtp <= ceiling
    assert engine.measure(source).true_peak_dbtp + 6 > ceiling + 5
    # The quiet tone after it is only louder, and not late.
    quiet = tone(1, rate=new_rate, level_db=-30 + 6)[0]
    inner = slice(new_rate // 2, new_rate - new_rate // 10)
    found = sound[0][-new_rate:][inner]
    assert max(abs(a - b) for a, b in zip(found, quiet[inner], strict=True)) < 1e-6


@pytest.mark.usefixtures("_fingerprints")
@pytest.mark.parametrize("target", [ConversionTarget.FLAC, ConversionTarget.OPUS])
@pytest.mark.parametrize(("rate", "speakers"), [(44_100, 0), (96_000, 0), (48_000, 0x3F)])
def test_the_limiter_works_in_every_format_and_with_surround(
    engine: FfmpegSoundEngine, tmp_path: Path, target: ConversionTarget, rate: int, speakers: int
) -> None:
    """ffmpeg 4.4 found no layout between the limiter and the sample rates around it."""

    channels = 6 if speakers else 2
    sound = [tone(2, rate=rate, hz=300 + 100 * place, level_db=-3)[0] for place in range(channels)]
    source = write_sound(tmp_path / "song.wav", sound, rate=rate, speakers=speakers)
    options = ConversionOptions(target)
    plan = planned(engine, source, options, loudness(), LimiterStep(), gain_db=3)
    proof, _sound = made(engine, source, tmp_path / f"stage{target.suffix}", plan)
    # An encoder may raise a peak a little. That is what the second try is for.
    assert -4 < proof.measure.true_peak_dbtp < (0 if target.lossless else 1)


@pytest.mark.parametrize("rate", [96_000, 192_000])
def test_the_peak_of_a_fine_song_is_its_own(
    engine: FfmpegSoundEngine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, rate: int
) -> None:
    """ffmpeg 4.4 turns a song into 48 kHz before its meter: a peak too high for that is lost."""

    high = tone(1, rate=rate, level_db=-9, hz=30_000)[0]
    low = tone(1, rate=rate, level_db=-20)[0]
    both = [one + other for one, other in zip(high, low, strict=True)]
    source = write_sound(tmp_path / "fine.wav", [both], rate=rate, bits=24)
    can = engine.abilities()
    for own in {can.meters_every_rate, False}:
        monkeypatch.setattr(
            engine, "abilities", lambda own=own: replace(can, meters_every_rate=own)
        )
        measured = engine.measure(source)
        assert measured.true_peak_dbtp == pytest.approx(20 * math.log10(max(both)), abs=0.1)
    silence = write_sound(tmp_path / "silence.wav", [[0.0] * rate], rate=rate, bits=24)
    assert engine.measure(silence).true_peak == 0


@pytest.mark.parametrize(("channels", "speakers"), [(1, 0), (2, 0), (2, 0x30), (6, 0), (6, 0x3F)])
def test_a_song_is_measured_at_a_new_sample_rate(
    engine: FfmpegSoundEngine, tmp_path: Path, channels: int, speakers: int
) -> None:
    """ffmpeg 4.4 forgot the layout behind two changes of the sample rate, and refused."""

    sound = [tone(1, rate=48_000, hz=300 + 100 * place)[0] for place in range(channels)]
    source = write_sound(tmp_path / "song.wav", sound, rate=48_000, speakers=speakers)
    plan = planned(engine, source, replace(FLAC, sample_rate_cap_hz=44_100))
    before = engine.measure(source, plan)
    proof, _sound = made(engine, source, tmp_path / "stage.flac", plan)
    for measured in (before, proof.measure):
        assert measured.true_peak_dbtp == pytest.approx(-12, abs=0.1)


@pytest.mark.parametrize("rate", [44_100, 96_000])
def test_a_song_brought_closer_is_measured_as_it_will_be_written(
    engine: FfmpegSoundEngine, tmp_path: Path, rate: int
) -> None:
    """ffmpeg 4.4 brought the song to the meter's 48 kHz before the steps instead of after them."""

    sides = [tone(3, rate=rate, hz=hz, level_db=-9)[0] for hz in (300, rate * 0.32)]
    both = [
        (one + other) * (0.3 + place / rate / 5)
        for place, (one, other) in enumerate(zip(*sides, strict=True))
    ]
    source = write_sound(tmp_path / "song.wav", [both], rate=rate, bits=24)
    plan = planned(engine, source, replace(FLAC, sample_bits_cap=24), RangeStep())
    before = engine.measure(source, plan)
    proof, _sound = made(engine, source, tmp_path / "stage.flac", plan)
    assert proof.measure.true_peak_dbtp == pytest.approx(before.true_peak_dbtp, abs=0.01)
    assert proof.measure.blocks == before.blocks


def test_the_song_to_compare_with_is_whole(engine: FfmpegSoundEngine, tmp_path: Path) -> None:
    """ffmpeg 4.4 changed the sample rate before the last steps, and those cut at wrong places."""

    source = write_sound(tmp_path / "fine.wav", tone(4, rate=96_000, hz=300), rate=96_000)
    plan = planned(engine, source, FLAC, RangeStep())
    with engine._comparable(source, plan, None, None) as copy:
        assert engine.look(copy).samples == 4 * 11_025


# -- songs without a gap, and excerpts -----------------------------------------------------------


EVERYTHING = (
    RumbleStep(below_hz=35),
    ToneStep(),
    RangeStep(),
    loudness(),
    LimiterStep(),
)


@pytest.mark.parametrize("rates", [(44_100, 44_100), (48_000, 44_100), (44_100, 48_000)])
def test_two_songs_without_a_gap_meet_as_one_long_song(
    engine: FfmpegSoundEngine, tmp_path: Path, rates: tuple[int, int]
) -> None:
    rate, new_rate = rates
    long = arrangement(tmp_path / "long.wav", 13, rate=rate, bits=24)
    channels, step = read_sound(long)[0], 2.0**-23
    # Both sample rates have a sample here, as at the end of every song of a CD (588 samples to
    # the frame, 147 of them are 160 at 48 kHz).
    seam = 17 * math.lcm(588, 160)
    first = write_sound(
        tmp_path / "first.wav", [side[:seam] for side in channels], rate=rate, bits=24
    )
    # The second one still has a little of the first, which is cut.
    second = write_sound(
        tmp_path / "second.wav", [side[seam - 1_000 :] for side in channels], rate=rate, bits=24
    )
    options = replace(FLAC, sample_rate_cap_hz=new_rate)
    higher = new_rate if new_rate > rate else None

    def done(source: Path, name: str, context: Context, keep: SampleRange) -> list[list[float]]:
        steps = EVERYTHING if keep.start == 0 else (CutStep(), *EVERYTHING)
        plan = planned(
            engine, source, options, *steps, keep=keep, gain_db=9, raise_rate_to_hz=higher
        )
        return made(engine, source, tmp_path / name, plan, context)[1]

    all_of_first = SampleRange(0, seam)
    rest = SampleRange(1_000, 1_000 + 13 * rate - seam)
    whole = done(long, "long.flac", ALONE, SampleRange(0, 13 * rate))
    begin = done(first, "a.flac", Context(after=Neighbour(second, rest)), all_of_first)
    end = done(second, "b.flac", Context(before=Neighbour(first, all_of_first)), rest)
    alone = done(second, "c.flac", ALONE, rest)
    for side in range(2):
        apart = [
            (one - other) / step
            for one, other in zip(whole[side], begin[side] + end[side], strict=True)
        ]
        # Each file has its own dither. Nothing but the two of them lies between the files.
        assert max(map(abs, apart)) <= 3.01
        assert math.sumprod(apart, apart) / len(apart) == pytest.approx(0.5, abs=0.02)
    # Without its neighbour the second song starts differently.
    start = len(begin[0])
    assert max(abs(a - b) for a, b in zip(alone[0], whole[0][start:], strict=True)) > 1_000 * step


def test_very_short_songs_meet_as_one_long_song(engine: FfmpegSoundEngine, tmp_path: Path) -> None:
    """A loud song, an interlude of half a second and a quiet song, on one album."""

    parts = (0, 9 * RATE, 9 * RATE + RATE // 2, 15 * RATE)
    long = [
        value * (1 if place < parts[1] else 0.02)
        for place, value in enumerate(tone(15, hz=60, level_db=-6)[0])
    ]
    songs: list[Neighbour] = []
    for place, (start, end) in enumerate(pairwise(parts)):
        path = write_sound(tmp_path / f"{place}.wav", [long[start:end]], bits=24)
        songs.append(Neighbour(path, SampleRange(0, end - start), songs[-1] if songs else None))
    steps = (*EVERYTHING[:3], LimiterStep())

    def done(source: Path, name: str, context: Context) -> list[float]:
        plan = planned(engine, source, FLAC, *steps)
        return made(engine, source, tmp_path / name, plan, context)[1][0]

    one = done(write_sound(tmp_path / "long.wav", [long], bits=24), "long.flac", ALONE)
    joined = []
    for place, song in enumerate(songs):
        after = songs[place + 1] if place < 2 else None
        joined += done(song.path, f"{place}.flac", Context(song.before, after))
    assert max(abs(a - b) for a, b in zip(joined, one, strict=True)) <= 3.01 * 2.0**-23
    # The interlude alone doesn't tell how loud it was before: the quiet song would jump.
    unknown = Context(before=replace(songs[1], before=None))
    jumped = done(songs[2].path, "jumped.flac", unknown)[:RATE]
    assert level_db(jumped) - level_db(one[parts[2] :][:RATE]) > 3


def test_what_played_long_before_an_excerpt_is_not_needed_for_it(
    engine: FfmpegSoundEngine, tmp_path: Path
) -> None:
    """The engine reads only some seconds before an excerpt or a neighbouring song."""

    rate = 8_000
    source = arrangement(tmp_path / "song.wav", 40, rate=rate, bits=24)
    part = SampleRange(33 * rate + 7, 36 * rate)
    for name, steps, gain_db in (("most", EVERYTHING[:-1], -9), ("all", EVERYTHING, 9)):
        plan = planned(engine, source, FLAC, *steps, gain_db=gain_db)
        whole = made(engine, source, tmp_path / f"{name}.flac", plan)[1]
        engine.render(source, tmp_path / f"{name} part.flac", plan, excerpt=part)
        heard = decoded(engine, tmp_path / f"{name} part.flac")
        there = [side[part.start : part.end] for side in whole]
        assert heard == there or (name == "all" and same_in_24_bits(heard, there))


def same_in_24_bits(sound: list[list[float]], other: list[list[float]]) -> bool:
    """Whether at most one sample in a thousand was rounded the other way, by one step.

    A resampler works on blocks, and where they begin changes its result by less than a
    thousandth of a step. That tips a sample that lies in the middle between two steps."""

    apart = [
        abs(a - b) * 2**23
        for one, two in zip(sound, other, strict=True)
        for a, b in zip(one, two, strict=True)
    ]
    return max(apart) <= 1 and sum(map(bool, apart)) <= len(apart) / 1_000


def test_songs_that_do_not_fit_together_are_refused(
    engine: FfmpegSoundEngine, song: Path, tmp_path: Path
) -> None:
    plan, stage = planned(engine, song, FLAC, RumbleStep()), tmp_path / "stage.flac"
    other = write_tone(tmp_path / "other.wav", 1, rate=48_000, channels=2)
    mono = write_tone(tmp_path / "mono.wav", 1, rate=44_100)
    short = write_tone(tmp_path / "short.wav", 1, rate=44_100, channels=2)
    second = SampleRange(0, 44_100)
    for neighbour in (Neighbour(other, second), Neighbour(mono, second)):
        with pytest.raises(SoundEngineError, match="another sample rate or other channels"):
            engine.render(song, stage, plan, context=Context(before=neighbour))
        with pytest.raises(SoundEngineError, match="another sample rate or other channels"):
            engine.measure(song, plan, context=Context(after=neighbour))
    longer = Neighbour(short, SampleRange(0, 44_101))
    with pytest.raises(SoundEngineError, match="shorter than planned"):
        engine.render(song, stage, plan, context=Context(before=longer))
    further = Neighbour(short, second, before=Neighbour(other, second))
    with pytest.raises(SoundEngineError, match="another sample rate or other channels"):
        engine.render(song, stage, plan, context=Context(before=further))
    changed = replace(
        plan, source=replace(plan.source, samples=600_000), keep=SampleRange(0, 600_000)
    )
    with pytest.raises(SoundEngineError, match="another length than when it was checked"):
        engine.render(song, stage, changed)
    assert not stage.exists()


@pytest.mark.usefixtures("_fingerprints")
@pytest.mark.parametrize(("rate", "new_rate"), [(44_100, 44_100), (96_000, 44_100)])
def test_an_excerpt_is_the_same_as_that_place_in_the_whole_song(
    engine: FfmpegSoundEngine, tmp_path: Path, rate: int, new_rate: int
) -> None:
    source = arrangement(tmp_path / "song.wav", 14, rate=rate, bits=24)
    options = replace(FLAC, sample_rate_cap_hz=new_rate)
    plan = planned(engine, source, options, *EVERYTHING, gain_db=9)
    whole = made(engine, source, tmp_path / "whole.flac", plan)[1]
    # It begins between two samples of the new rate.
    part = SampleRange(3 * rate + 1, 11 * rate + 12)
    stage = tmp_path / "part.flac"
    rendered = engine.render(source, stage, plan, excerpt=part)
    proof = engine.prove(source, stage, plan, rendered, excerpt=part)
    assert rendered.samples == resampled_length(part.length, rate, new_rate)
    assert (proof.fingerprint_bit_error_rate or 0) < 0.05
    first = resampled_length(part.start, rate, new_rate)
    heard = decoded(engine, stage)
    assert same_in_24_bits(heard, [side[first : first + rendered.samples] for side in whole])
    with pytest.raises(SoundEngineError, match="outside of the song"):
        engine.render(source, tmp_path / "x.flac", plan, excerpt=SampleRange(0, plan.keep.end + 1))


# -- measure and prove ---------------------------------------------------------------------------


def test_a_song_reads_as_loud_as_in_audio_leveling(
    engine: FfmpegSoundEngine, codec: FfmpegCodec, song: Path
) -> None:
    leveling = measure_loudness(song, ffmpeg=str(codec.availability().ffmpeg), true_peak=True)
    found = engine.measure(song)
    assert found.blocks == leveling.blocks
    assert found.true_peak == pytest.approx(leveling.peak, abs=0.001)
    assert found.range_lu is not None and 0 <= found.range_lu < 20
    assert engine.measure(song, planned(engine, song)) == found


def test_quiet_songs_and_the_very_end_have_an_exact_peak(
    engine: FfmpegSoundEngine, tmp_path: Path
) -> None:
    quiet = write_tone(tmp_path / "quiet.wav", 1, rate=48_000, bits=24, level_db=-66)
    assert engine.measure(quiet).true_peak_dbtp == pytest.approx(-66, abs=0.05)
    silent = write_tone(tmp_path / "silent.wav", 1, rate=48_000, quiet_start=1, level_db=-200)
    found = engine.measure(silent)
    assert (found.blocks, found.true_peak, found.range_lu) == ((), 0, None)
    # A click in the last hundredth of a second, after the last whole reading.
    late = tone(1.05, rate=48_000, level_db=-40)
    late[0][-200] = 0.9
    write_sound(tmp_path / "late.wav", late, rate=48_000)
    assert engine.measure(tmp_path / "late.wav").true_peak >= 0.89


def test_a_changed_or_foreign_stage_is_refused(
    engine: FfmpegSoundEngine, song: Path, tmp_path: Path
) -> None:
    plan, stage = planned(engine, song), tmp_path / "stage.flac"
    rendered = engine.render(song, stage, plan)
    proof = engine.prove(song, stage, plan, rendered)
    with pytest.raises(SoundEngineError):  # The stage is never written over.
        engine.render(song, stage, plan)
    with pytest.raises(SoundEngineError, match="another length"):
        engine.prove(song, stage, plan, replace(rendered, samples=rendered.samples - 1))
    with pytest.raises(SoundEngineError, match="doesn't hold the samples"):
        engine.prove(song, stage, plan, replace(rendered, pcm_sha256="0" * 64))
    halved = [[value / 2 for value in channel] for channel in read_sound(song)[0]]
    quieter = write_sound(tmp_path / "quieter.wav", halved, rate=44_100)
    with pytest.raises(SoundEngineError, match="own samples"):
        engine.prove(quieter, stage, plan, rendered)
    other = arrangement(tmp_path / "other.wav", 4)
    foreign = tmp_path / "foreign.flac"
    engine.render(other, foreign, planned(engine, other))
    with pytest.raises(SoundEngineError, match="another length"):
        engine.prove(song, foreign, plan, rendered)
    with pytest.raises(SoundEngineError, match="tags changed the sound"):
        engine.recheck(foreign, proof)


@pytest.mark.usefixtures("_fingerprints")
def test_another_recording_of_the_same_length_is_refused(
    engine: FfmpegSoundEngine, song: Path, tmp_path: Path
) -> None:
    sound = [list(reversed(channel)) for channel in read_sound(song)[0]]
    backwards = write_sound(tmp_path / "backwards.wav", sound, rate=44_100)
    options = ConversionOptions(ConversionTarget.MP3)
    stage = tmp_path / "stage.mp3"
    rendered = engine.render(backwards, stage, planned(engine, backwards, options))
    with pytest.raises(SoundEngineError, match=r"fingerprint|too quiet|too loud"):
        engine.prove(song, stage, planned(engine, song, options), rendered)


def test_the_work_stops_when_the_person_says_so(
    engine: FfmpegSoundEngine, song: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = planned(engine, song)
    with pytest.raises(SoundCancelled):
        engine.measure(song, is_cancelled=lambda: True)
    with pytest.raises(SoundCancelled):
        engine.render(song, tmp_path / "stage.flac", plan, is_cancelled=lambda: True)
    # In the middle of the encoder's work. It reads the song no faster than it plays: a quick
    # computer is done with this short one before the first question.
    at_work: list[bool] = []

    def as_it_plays(command: Sequence[str], **how: object) -> CompletedRun:
        at_work.append("aac" in command)
        if at_work[-1]:
            place = command.index("-i")
            command = [*command[:place], "-re", *command[place:]]
        return run_streaming(command, **how)  # type: ignore[arg-type]

    slow = planned(engine, song, ConversionOptions(ConversionTarget.AAC))
    engine.abilities()
    monkeypatch.setattr(engine, "_runner", as_it_plays)
    with pytest.raises(SoundCancelled):
        engine.render(song, tmp_path / "stage.m4a", slow, is_cancelled=lambda: any(at_work))
    assert at_work[-1]


# -- another ffmpeg ------------------------------------------------------------------------------


def without(refused: str) -> Callable[..., CompletedRun]:
    """An ffmpeg that doesn't know ``refused``, as it answers when it is asked for that."""

    def run(command: Sequence[str], **how: object) -> CompletedRun:
        if any(refused in part for part in command):
            return CompletedRun(1, f"Error applying option '{refused}' to filter.")
        return run_streaming(command, **how)  # type: ignore[arg-type]

    return run


def test_an_ffmpeg_without_soxr_uses_its_own_longer_filter(
    codec: FfmpegCodec, tmp_path: Path
) -> None:
    engine = FfmpegSoundEngine(
        codec=codec, fingerprints=ChromaprintAdapter(), runner=without("resampler=soxr")
    )
    assert engine.abilities().resampler == "ffmpeg"
    source = write_tone(tmp_path / "fine.wav", 1, rate=96_000, hz=19_000, bits=24)
    plan = planned(engine, source, replace(FLAC, sample_rate_cap_hz=44_100))
    stage = tmp_path / "stage.flac"
    rendered = engine.render(source, stage, plan)
    assert (rendered.resampler, rendered.samples) == ("ffmpeg", 44_100)
    engine.prove(source, stage, plan, rendered)
    sound = decoded(engine, stage)
    assert level_db(sound[0][4_000:40_000]) == pytest.approx(-15.01, abs=0.05)


def test_a_step_is_offered_only_when_this_ffmpeg_does_it_right(
    codec: FfmpegCodec, song: Path, tmp_path: Path
) -> None:
    def made_up(runner: Callable[..., CompletedRun]) -> FfmpegSoundEngine:
        return FfmpegSoundEngine(codec=codec, fingerprints=ChromaprintAdapter(), runner=runner)

    # The limiter works out its own delay and needs no ffmpeg that makes up for it.
    assert made_up(without("latency=")).abilities().steps == frozenset(StepKind)
    old = made_up(without("sidechaincompress"))
    assert old.abilities().steps == frozenset(StepKind) - {StepKind.RANGE}
    plan = planned(old, song, FLAC, RangeStep())
    with pytest.raises(SoundEngineError, match="can't do one of the chosen steps"):
        old.render(song, tmp_path / "stage.flac", plan)
    with pytest.raises(SoundEngineError, match="can't do one of the chosen steps"):
        old.measure(song, plan)

    def other_delay(command: Sequence[str], **how: object) -> CompletedRun:
        shifted = [part.replace("alimiter=", "adelay=2:all=1,alimiter=") for part in command]
        return run_streaming(shifted, **how)  # type: ignore[arg-type]

    assert made_up(other_delay).abilities().steps == frozenset(StepKind) - {StepKind.LIMITER}


def test_an_ffmpeg_without_an_encoder_does_not_offer_that_format(
    codec: FfmpegCodec, song: Path, tmp_path: Path
) -> None:
    def run(
        command: Sequence[str], *, on_stdout: Callable[[bytes], None] | None, **how: object
    ) -> CompletedRun:
        if "-encoders" in command and on_stdout is not None:
            on_stdout(b"Encoders:\n A..... = Audio\n ------\n A....D flac  FLAC\n")
            return CompletedRun(0, "")
        return run_streaming(command, on_stdout=on_stdout, **how)  # type: ignore[arg-type]

    engine = FfmpegSoundEngine(codec=codec, fingerprints=ChromaprintAdapter(), runner=run)
    can = engine.abilities()
    assert can.targets == {ConversionTarget.FLAC}
    assert StepKind.SAVE in can.steps
    plan = planned(engine, song, ConversionOptions(ConversionTarget.MP3, mp3_preset=Mp3Preset.V0))
    with pytest.raises(SoundEngineError, match="can't write"):
        engine.render(song, tmp_path / "stage.mp3", plan)
