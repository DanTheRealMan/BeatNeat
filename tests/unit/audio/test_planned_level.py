"""A new file has to be as loud as planned at every moment, whatever FFmpeg's filters did.

The faults are put into the filters themselves, so the file and what BeatNeat compares it with
have the same fault."""

from __future__ import annotations

import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import pytest
from tests.sound_fixtures import loudness, tone, write_sound
from tests.unit.audio.test_sound_engine import FLAC, arrangement, loud_noise, made, planned

from beatneat.audio import sound_engine
from beatneat.audio.fingerprint import (
    ChromaprintAdapter,
    FingerprintResult,
    FingerprintToolMissing,
)
from beatneat.audio.format_conversion_verification import loses_its_fingerprint
from beatneat.audio.lossless_codec import FfmpegCodec
from beatneat.audio.planned_level import _bend_db
from beatneat.audio.sound_engine import FfmpegSoundEngine
from beatneat.audio.sound_filters import SoundGraph
from beatneat.domain.format_conversion import ConversionOptions, ConversionTarget
from beatneat.domain.sound_chain import (
    ChannelsStep,
    CutStep,
    LimiterStep,
    RangeStep,
    RumbleStep,
    SoundStep,
    ToneBand,
    ToneStep,
)
from beatneat.domain.sound_plan import Context, Neighbour, SampleRange, SoundEngineError

SECONDS = 8
MP3 = ConversionOptions(ConversionTarget.MP3)
WAV_16 = ConversionOptions(ConversionTarget.WAV, sample_bits_cap=16)
OPUS = ConversionOptions(ConversionTarget.OPUS)
STRONG = ToneStep(
    bands=(
        ToneBand(shape="low_shelf", hz=120, gain_db=9),
        ToneBand(hz=900, gain_db=-8, width=2),
        ToneBand(shape="high_shelf", hz=6_000, gain_db=6),
    )
)


class NoTool(ChromaprintAdapter):
    """A computer without fpcalc."""

    def fingerprint(self, *_song: object, **_how: object) -> FingerprintResult:
        raise FingerprintToolMissing("no fpcalc here")


@pytest.fixture(scope="module")
def codec() -> FfmpegCodec:
    found = FfmpegCodec()
    if not found.availability().available:
        pytest.skip("ffmpeg and ffprobe are required for the real sound engine")
    return found


@pytest.fixture(scope="module")
def engine(codec: FfmpegCodec) -> FfmpegSoundEngine:
    return FfmpegSoundEngine(codec=codec, fingerprints=NoTool())


@pytest.fixture(scope="module")
def song(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return arrangement(tmp_path_factory.mktemp("songs") / "Invented song.wav", SECONDS)


@contextmanager
def broken(monkeypatch: pytest.MonkeyPatch, fault: str) -> Iterator[None]:
    """Every graph that makes a new file gets one more filter at its end."""

    right = sound_engine.filter_graph

    def wrong(*song: object, **how: object) -> SoundGraph:
        graph = right(*song, **how)  # type: ignore[arg-type]
        *chains, last = graph.chains
        return replace(
            graph, chains=(*chains, last.replace("[out]", "[right]"), f"[right]{fault}[out]")
        )

    with monkeypatch.context() as patched:
        patched.setattr(sound_engine, "filter_graph", wrong)
        yield


# The last one: in a lossless file these samples lie between its whole numbers.
REFUSED = r"too quiet|too loud|has a gap|almost silent|the samples that were written"
FAULTS = {
    "silence": "volume=0",
    "half silent": "volume=0:enable='gt(t,4)'",
    "silent end": "volume=0:enable='gt(t,7)'",
    "a gap": "volume=0:enable='between(t,3,3.3)'",
    "34 dB too quiet": "volume=0.02",
    "6 dB too loud": "volume=2",
    "one channel silent": "aeval='val(0)|0*val(1)'",
}
PLANS: dict[str, tuple[ConversionOptions, tuple[SoundStep, ...], float]] = {
    "same loudness": (FLAC, (loudness(), LimiterStep()), -4.0),
    "copies": (MP3, (loudness(),), -4.0),
    "another format": (OPUS, (), 0.0),
    "fewer bits": (WAV_16, (loudness(),), -4.0),
}


@pytest.mark.parametrize("fault", FAULTS)
@pytest.mark.parametrize("way", PLANS)
def test_a_new_file_that_is_not_as_loud_as_planned_is_refused(
    engine: FfmpegSoundEngine,
    song: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    way: str,
    fault: str,
) -> None:
    options, steps, gain_db = PLANS[way]
    plan = planned(engine, song, options, *steps, gain_db=gain_db)
    stage = tmp_path / f"song{options.target.suffix}"
    with (
        broken(monkeypatch, FAULTS[fault]),
        pytest.raises(SoundEngineError, match=REFUSED),
    ):
        engine.prove(song, stage, plan, engine.render(song, stage, plan))


@pytest.fixture(scope="module")
def too_high(codec: FfmpegCodec, song: Path) -> Path:
    """The song 15 dB louder, in a lossy file, which can go above the limit."""

    path = song.with_name("Too high.ogg")
    subprocess.run(
        [
            *(str(codec.availability().ffmpeg), "-nostdin", "-v", "error", "-i", str(song)),
            *("-af", "volume=15dB", "-c:a", "libvorbis", "-q:a", "8", "-y", str(path)),
        ],
        check=True,
    )
    return path


def test_a_song_above_the_limit_is_made_quieter(
    engine: FfmpegSoundEngine, too_high: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Read in whole numbers it loses the tops of its waves, and the new file has them all."""

    assert engine.measure(too_high).true_peak_dbtp > 6
    plan = planned(engine, too_high, FLAC, loudness(), gain_db=-19)
    proof, _sound = made(engine, too_high, tmp_path / "right.flac", plan)
    assert proof.measure.true_peak_dbtp < 0
    for number, fault in enumerate(["silence", "a gap", "6 dB too loud", "34 dB too quiet"]):
        stage = tmp_path / f"{number}.flac"
        with (
            broken(monkeypatch, FAULTS[fault]),
            pytest.raises(SoundEngineError, match=REFUSED),
        ):
            engine.prove(too_high, stage, plan, engine.render(too_high, stage, plan))


@pytest.mark.parametrize("fault", ["silence", "half silent", "silent end", "34 dB too quiet"])
def test_silence_is_found_behind_every_step(
    engine: FfmpegSoundEngine,
    song: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fault: str,
) -> None:
    steps = (ChannelsStep(channels=1), RumbleStep(), STRONG, RangeStep(), loudness(), LimiterStep())
    plan = planned(engine, song, FLAC, *steps, gain_db=3)
    stage = tmp_path / "song.flac"
    with broken(monkeypatch, FAULTS[fault]), pytest.raises(SoundEngineError, match="The new file"):
        engine.prove(song, stage, plan, engine.render(song, stage, plan))


def test_a_cut_song_is_compared_with_the_kept_part_itself(
    engine: FfmpegSoundEngine, song: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its samples are the song's own. The same broken filters made both sides before."""

    keep = SampleRange(44_100, 6 * 44_100)
    plan = planned(engine, song, FLAC, CutStep(), keep=keep)
    proof, _sound = made(engine, song, tmp_path / "right.flac", plan)
    assert proof.method == "identical_pcm"
    with (
        broken(monkeypatch, "volume=0"),
        pytest.raises(SoundEngineError, match="the song's own samples"),
    ):
        made(engine, song, tmp_path / "wrong.flac", plan)


# -- good files ----------------------------------------------------------------------------------


def quiet_and_silent(rate: int) -> dict[str, list[list[float]]]:
    sound, soft = (tone(2, hz=440, level_db=level, rate=rate)[0] for level in (-12, -75))
    none, clicks = [0.0] * (2 * rate), [0.0] * (6 * rate)
    clicks[:: rate // 5] = [0.9] * len(clicks[:: rate // 5])
    return {
        "silence": [none * 3] * 2,
        "nearly silent": [soft * 3] * 2,
        "a silent middle": [sound + none + sound] * 2,
        "a silent end": [sound + soft + none] * 2,
        "one channel silent": [sound * 3, none * 3],
        "clicks": [clicks] * 2,
        "both channels against each other": [sound * 3, [-value for value in sound * 3]],
    }


GOOD: dict[str, tuple[ConversionOptions, tuple[SoundStep, ...], float]] = {
    "same loudness": (FLAC, (loudness(), LimiterStep()), 9.0),
    "every step": (
        FLAC,
        (ChannelsStep(channels=1), RumbleStep(), STRONG, RangeStep(), loudness(), LimiterStep()),
        3.0,
    ),
    "a few bits": (replace(WAV_16, sample_bits_cap=8), (loudness(),), -9.0),
    "another format": (OPUS, (), 0.0),
}


@pytest.mark.parametrize("way", GOOD)
@pytest.mark.parametrize("kind", quiet_and_silent(8_000))
def test_quiet_and_silent_songs_pass_unless_mixing_cancels_the_sound(
    engine: FfmpegSoundEngine, codec: FfmpegCodec, tmp_path: Path, kind: str, way: str
) -> None:
    source = write_sound(
        tmp_path / "song.wav", quiet_and_silent(44_100)[kind], rate=44_100, bits=24
    )
    options, steps, gain_db = GOOD[way]
    if options is OPUS:
        tool = ChromaprintAdapter()
        if not tool.availability().available:
            pytest.skip("A lossy file needs fpcalc")
        engine = FfmpegSoundEngine(codec=codec, fingerprints=tool)
    plan = planned(engine, source, options, *steps, gain_db=gain_db)
    if kind == "both channels against each other" and plan.audio.channels == 1:
        with pytest.raises(SoundEngineError, match=r"Mixing the channels.*almost silent"):
            made(engine, source, tmp_path / "cancelled.flac", plan)
        return
    made(engine, source, tmp_path / f"new{options.target.suffix}", plan)


def test_limiter_intersample_peaks_do_not_excuse_an_extra_gain_reduction(
    engine: FfmpegSoundEngine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = loud_noise(tmp_path / "loud.wav", 192_000)
    plan = planned(engine, source, FLAC, loudness(), LimiterStep(), gain_db=6)
    made(engine, source, tmp_path / "right.flac", plan)
    with (
        broken(monkeypatch, "volume=0.7"),
        pytest.raises(SoundEngineError, match=r"too quiet|quieter than planned"),
    ):
        made(engine, source, tmp_path / "wrong.flac", plan)


def test_a_quiet_song_after_a_loud_one_passes(engine: FfmpegSoundEngine, tmp_path: Path) -> None:
    """On an album without gaps, Range is still turned down for the loud song when it begins."""

    songs = [
        write_sound(
            tmp_path / f"{level}.wav", tone(3, hz=440, level_db=level, rate=44_100), rate=44_100
        )
        for level in (-1, -75)
    ]
    whole = SampleRange(0, 3 * 44_100)
    plan = planned(engine, songs[1], FLAC, RangeStep(ratio=3))
    context = Context(before=Neighbour(songs[0], whole))
    made(engine, songs[1], tmp_path / "new.flac", plan, context)
    # The same for a quiet place in a song, when a person listens to it.
    both = [[*tone(3, level_db=-1, rate=44_100)[0], *tone(3, level_db=-75, rate=44_100)[0]]]
    source = write_sound(tmp_path / "both.wav", both, rate=44_100)
    plan = planned(engine, source, FLAC, RangeStep(ratio=3))
    place, stage = SampleRange(3 * 44_100, 5 * 44_100), tmp_path / "place.flac"
    engine.prove(
        source, stage, plan, engine.render(source, stage, plan, excerpt=place), excerpt=place
    )


def test_the_course_of_a_tone_step_is_ffmpegs_own(
    engine: FfmpegSoundEngine, tmp_path: Path
) -> None:
    for number, band in enumerate(STRONG.bands):
        for hz in (100, 900, 9_000):
            source = write_sound(
                tmp_path / f"{number} {hz}.wav",
                tone(2, hz=hz, level_db=-20, rate=44_100),
                rate=44_100,
            )
            plan = planned(engine, source, FLAC, ToneStep(bands=(band,)))
            _proof, new = made(engine, source, tmp_path / f"{number} {hz}.flac", plan)
            loudest = max(new[0][44_100:66_150])
            wanted = 0.1 * 10 ** (_bend_db(band, 44_100, 6.283185307 * hz / 44_100) / 20)
            assert loudest == pytest.approx(wanted, rel=0.02)


# -- the tops of the waves -----------------------------------------------------------------------


def test_waves_cut_off_at_the_limit_count_as_too_loud(
    engine: FfmpegSoundEngine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The peak between flat samples can look like a harmless one."""

    source = write_sound(
        tmp_path / "song.wav", tone(4, hz=50, level_db=-0.2, rate=44_100), rate=44_100
    )
    plan = planned(engine, source, FLAC, headroom_db=-0.01)
    proof, _sound = made(engine, source, tmp_path / "right.flac", plan)
    assert not proof.measure.true_peak > 1
    # FFmpeg 4.4 finds no layout behind "same" when nothing else names one.
    cut_off = "aeval='round(clip(val(0)*1.05,-1,1)*32767)/32768':c=mono"
    with broken(monkeypatch, cut_off):
        proof, _sound = made(engine, source, tmp_path / "wrong.flac", plan)
    assert proof.measure.true_peak > 1 and proof.too_loud(plan)
    # A song whose own tops are flat keeps them.
    flat = [
        [min(1 - 2**-15, max(-1.0, value * 1.5)) for value in channel]
        for channel in tone(4, hz=50, level_db=-0.2, rate=44_100)
    ]
    source = write_sound(tmp_path / "flat.wav", flat, rate=44_100)
    plan = planned(engine, source, FLAC, ToneStep(bands=(ToneBand(hz=9_000, gain_db=0.5),)))
    proof, _sound = made(engine, source, tmp_path / "flat.flac", plan)
    assert proof.measure.true_peak != 1.01


# -- fingerprints --------------------------------------------------------------------------------


def test_a_song_with_a_fingerprint_gives_one_to_its_new_file(
    codec: FfmpegCodec, song: Path, tmp_path: Path
) -> None:
    tool = ChromaprintAdapter()
    if not tool.availability().available:
        pytest.skip("fpcalc is required")
    silent = write_sound(tmp_path / "silent.wav", [[0.0] * 44_100 * SECONDS] * 2, rate=44_100)
    own, none = (tool.fingerprint(path, full_track=True).fingerprint for path in (song, silent))
    assert loses_its_fingerprint(own, none) and loses_its_fingerprint(own, None)
    assert not loses_its_fingerprint(own, own) and not loses_its_fingerprint(none, own)

    class OfSilence(ChromaprintAdapter):
        def fingerprint(self, path: Path, **how: bool) -> FingerprintResult:
            return super().fingerprint(silent if path.name == "new.flac" else path, **how)

    engine = FfmpegSoundEngine(codec=codec, fingerprints=OfSilence())
    with pytest.raises(SoundEngineError, match="none that is usable"):
        made(
            engine, song, tmp_path / "new.flac", planned(engine, song, FLAC, loudness(), gain_db=-4)
        )
