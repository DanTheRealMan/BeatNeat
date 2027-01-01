"""What the Sound workshop says of a new file is what the file is: with the real ffmpeg.

Every song here is a short made-up tone."""

from __future__ import annotations

import subprocess
from dataclasses import replace
from pathlib import Path
from typing import Any, Final

import pytest
from tests.unit.application.test_sound_check import Shelf

from beatneat.application.format_conversion_preview import (
    ConversionLocation,
    ConversionPlacement,
)
from beatneat.application.sound_choice import lufs_of
from beatneat.application.sound_new_file import SongMaker
from beatneat.application.sound_readings import silence_reader
from beatneat.audio.fingerprint import ChromaprintAdapter
from beatneat.audio.lossless_codec import FfmpegCodec
from beatneat.audio.sound_engine import FfmpegSoundEngine
from beatneat.domain.audio_leveling import LevelingOptions
from beatneat.domain.format_conversion import ConversionTarget, Mp3Preset
from beatneat.domain.sound_chain import (
    ChannelsStep,
    CutStep,
    LimiterStep,
    LoudnessStep,
    SaveStep,
    ToneBand,
    ToneStep,
)
from beatneat.domain.sound_plan import SongPlan, SoundProof

CODEC: Final = FfmpegCodec()
pytestmark = pytest.mark.skipif(
    not CODEC.availability().available, reason="ffmpeg and ffprobe are required"
)
# Without its highest tone this sound has higher peaks: they were flattened by it.
FLATTENED: Final = "{level}*(sin(2*PI*6000*t)+sin(2*PI*18000*t)/6)"
RAMPS: Final = "afade=in:d=0.05,afade=out:st=1.95:d=0.05"
# A lossy file is compared by its fingerprint, which needs a few seconds.
LONG: Final = 6.0


def needs_fingerprints(*steps: object) -> None:
    """A lossy file is only taken when its fingerprint matches its song."""

    lossy = any(isinstance(step, SaveStep) and not step.target.lossless for step in steps)
    if lossy and not ChromaprintAdapter().availability().available:
        pytest.skip("fpcalc is required to compare a lossy file with its song")


class Songs(Shelf):
    """A small Library with real sound, checked and written by the real engine."""

    def __init__(self, folder: Path) -> None:
        super().__init__(folder)
        self.engine = FfmpegSoundEngine(  # type: ignore[assignment]
            codec=CODEC, fingerprints=ChromaprintAdapter()
        )
        self.replace = ConversionPlacement(ConversionLocation.REPLACE, recovery_root=self.recovery)
        self.tries = 0
        self.stages = folder / "stages"
        self.stages.mkdir()

    def made_of(
        self,
        name: str,
        sound: str,
        *filters: str,
        rate: int = 48_000,
        seconds: float = 2,
        codec: str = "pcm_s16le",
        number: int | None = None,
    ) -> Path:
        path = self.song(name, number=number)
        path.unlink()
        ran(
            *("-f", "lavfi", "-i", f"aevalsrc={sound}:s={rate}:d={seconds}"),
            *(("-af", ",".join(filters)) if filters else ()),
            *("-c:a", codec, "-y", str(path)),
        )
        return path

    def write(self, song: Path) -> tuple[SongPlan, SoundProof, Path]:
        """The new file of a song, made as the write makes it."""

        plan = self.work(song.name).plan
        assert plan is not None
        stage = self.stages / (song.stem + plan.audio.target.suffix)
        songs = self

        class Counting(SongMaker):
            def make(self, *asked: Any, **more: Any) -> SoundProof:
                songs.tries += 1
                return super().make(*asked, **more)

        proof = Counting(self.engine, -18).make_alone(song, stage, plan)
        self.engine.recheck(stage, proof)
        return plan, proof, stage


def ran(*arguments: str) -> bytes:
    found = CODEC.availability().ffmpeg
    assert found is not None
    return subprocess.run(
        [str(found), "-nostdin", "-v", "error", *arguments], check=True, stdout=subprocess.PIPE
    ).stdout


def samples(path: Path) -> memoryview:
    return memoryview(ran("-i", str(path), "-f", "s16le", "-")).cast("h")


@pytest.fixture
def songs(tmp_path: Path) -> Songs:
    return Songs(tmp_path)


def test_a_lower_sample_rate_never_clips(songs: Songs) -> None:
    hot = songs.made_of("hot.wav", FLATTENED.format(level=1.11), RAMPS)
    row = songs.check(SaveStep(sample_rate_cap_hz=24_000), placement=songs.replace)["hot.wav"]
    # The song itself is below 0 dBTP; without its highest tone it would be above.
    assert songs.engine.measure(hot).true_peak_dbtp < 0
    plan, proof, stage = songs.write(hot)
    assert plan.headroom_db == row["headroom_db"] < -1
    assert proof.measure.true_peak_dbtp <= -1
    assert proof.measure.true_peak_dbtp == pytest.approx(row["after"]["true_peak_dbtp"], abs=0.1)
    assert max(abs(one) for one in samples(stage)) < 32_000
    assert "quieter, so that the new file doesn't clip" in row["notes"][0]


def test_an_album_keeps_one_value_when_one_of_its_songs_would_clip(songs: Songs) -> None:
    songs.made_of("a/1.wav", FLATTENED.format(level=1.11), RAMPS, number=1)
    songs.made_of("a/2.wav", FLATTENED.format(level=0.3), RAMPS, number=2)
    rows = songs.check(SaveStep(sample_rate_cap_hz=24_000), placement=songs.replace)
    assert rows["1.wav"]["headroom_db"] == rows["2.wav"]["headroom_db"] < -1


def test_the_chosen_peak_limit_holds_at_the_new_sample_rate(songs: Songs) -> None:
    song = songs.made_of("held.wav", FLATTENED.format(level=0.88), RAMPS)
    steps = LimiterStep(ceiling_dbtp=-2), SaveStep(sample_rate_cap_hz=24_000)
    row = songs.check(*steps, placement=songs.replace)["held.wav"]
    assert songs.engine.measure(song).true_peak_dbtp < -2
    assert [step["step"] for step in row["steps"]] == ["limiter", "save"]
    plan, proof, _stage = songs.write(song)
    assert plan.peak_limit_dbtp == -2 and proof.measure.true_peak_dbtp <= -2


def test_the_chosen_peak_limit_counts_for_a_song_that_is_below_it(songs: Songs) -> None:
    needs_fingerprints(SaveStep(target=ConversionTarget.MP3))
    calm = songs.made_of("calm.wav", "0.5*sin(2*PI*(400+90*t)*t)", seconds=LONG)
    steps = LimiterStep(ceiling_dbtp=-2), SaveStep(target=ConversionTarget.MP3)
    row = songs.check(*steps, placement=songs.replace)["calm.wav"]
    assert [left["step"] for left in row["left_out"]] == ["limiter"]
    plan = songs.work("calm.wav").plan
    assert plan is not None and plan.peak_limit_dbtp == plan.quieter().peak_limit_dbtp == -2
    # What comes out of the encoder above the limit is made once more, and then it holds.
    _plan, proof, stage = songs.write(calm)
    louder = replace(proof, measure=replace(proof.measure, true_peak=10 ** (-1.5 / 20)))
    assert louder.too_loud(plan) and louder.over_db(plan) == pytest.approx(0.5)
    assert stage.is_file() and not proof.too_loud(plan)


def test_a_lossy_file_that_would_clip_is_made_once_more(songs: Songs) -> None:
    needs_fingerprints(SaveStep(target=ConversionTarget.MP3))
    # MP3 V2 discards the 21 kHz harmonic that flattened the peaks of the 7 kHz tone.
    # Unlike random noise this reliably pushes the first encode over full scale.
    song = songs.made_of(
        "peaks.wav",
        "1.07*(sin(2*PI*7000*t)+sin(2*PI*21000*t)/6)",
        "afade=in:d=0.05,afade=out:st=5.95:d=0.05",
        seconds=LONG,
    )
    save = SaveStep(target=ConversionTarget.MP3, mp3_preset=Mp3Preset.V2)
    row = songs.check(save, placement=songs.replace)["peaks.wav"]
    plan, proof, _stage = songs.write(song)
    assert row["after"]["true_peak_dbtp"] < 0 and songs.tries == 2
    assert plan.peak_limit_dbtp is not None and row["status"] == "ready"
    assert proof.attenuation_db > 0
    assert proof.measure.true_peak_dbtp <= plan.peak_limit_dbtp


def test_the_gain_counts_what_is_kept_and_not_what_is_cut_away(songs: Songs) -> None:
    # The first and the last moment of the tone are louder, and silence lies around it.
    sound = "0.12*sin(2*PI*400*t)*(0.08+lt(t\\,0.15)+gt(t\\,5.85))"
    song = songs.made_of(
        "edges.wav", sound, "adelay=2000:all=1", "apad=pad_len=88200", rate=44_100, seconds=6
    )
    songs.silence["edges.wav"] = silence_reader(str(CODEC.availability().ffmpeg))(song)
    whole = LoudnessStep.of(LevelingOptions(target_lufs=-23), off_by_lu=0)
    steps = CutStep(least_seconds=1, keep_seconds=0), whole
    for save in (SaveStep(), SaveStep(sample_rate_cap_hz=32_000)):
        row = songs.check(*steps, save, placement=songs.replace)["edges.wav"]
        plan, proof, stage = songs.write(song)
        assert plan.keep.length == pytest.approx(6 * 44_100, abs=2)
        loudness = lufs_of(proof.measure)
        assert loudness == pytest.approx(-23, abs=0.1)
        assert row["after"]["loudness_lufs"] == pytest.approx(loudness, abs=0.1)
        stage.unlink()


@pytest.mark.parametrize(
    "bands",
    [
        (ToneBand(hz=1_000, gain_db=0),),
        (ToneBand(hz=1_000, gain_db=6), ToneBand(hz=1_000, gain_db=-6)),
        (ToneBand(hz=12_000, gain_db=3),),  # above the highest tone of the song
    ],
)
def test_a_tone_curve_that_changes_nothing_makes_no_file(
    songs: Songs, bands: tuple[ToneBand, ...]
) -> None:
    songs.made_of("flat.wav", "0.35*sin(2*PI*440*t)", rate=16_000)
    row = songs.check(ToneStep(bands=bands), placement=songs.replace)["flat.wav"]
    assert (row["status"], row["steps"]) == ("unneeded", [])
    assert row["reason"] == "This tone curve changes nothing in it."


def test_beside_the_song_a_name_is_only_taken_when_there_is_work(songs: Songs) -> None:
    songs.made_of("mono.wav", "0.2*sin(2*PI*420*t)")
    songs.made_of("loud.wav", "0.98*sin(2*PI*420*t)", RAMPS)
    steps = ChannelsStep(channels=2), LimiterStep(), SaveStep(target=ConversionTarget.WAV)
    rows = songs.check(*steps)
    assert (rows["mono.wav"]["status"], rows["loud.wav"]["status"]) == ("unneeded", "refused")
    assert "the name of the song itself" in rows["loud.wav"]["reason"]


# Bursts of two tones, and in each channel a noise of its own, a little like music.
MUSIC: Final = (
    "0.2*sin(2*PI*(220+40*sin(t))*t)*(0.4+0.6*lt(mod(t\\,0.8)\\,0.5))+0.03*(2*random(0)-1)"
    "|0.2*sin(2*PI*(330+30*sin(2*t))*t)+0.03*sin(9999*random(0))"
)


@pytest.mark.parametrize(
    ("codec", "rate", "save", "facts"),
    [
        ("pcm_u8", 44_100, SaveStep(), ("FLAC", 16, 44_100)),
        ("pcm_s24le", 96_000, SaveStep(sample_rate_cap_hz=48_000), ("FLAC", 24, 48_000)),
        ("pcm_s16le", 8_000, SaveStep(target=ConversionTarget.OPUS), ("Opus", None, 48_000)),
        (
            "pcm_s16le",
            44_100,
            SaveStep(target=ConversionTarget.OPUS, bitrate_kbps=320),
            ("Opus", None, 48_000),
        ),
        ("pcm_s16le", 44_100, SaveStep(target=ConversionTarget.MP3), ("MP3", None, 44_100)),
        (
            "pcm_s24le",
            48_000,
            SaveStep(target=ConversionTarget.WAV, raise_rate_to_hz=192_000),
            ("WAV", 24, 192_000),
        ),
    ],
)
def test_the_row_says_what_the_file_will_be(
    songs: Songs, codec: str, rate: int, save: SaveStep, facts: tuple[str, int | None, int]
) -> None:
    needs_fingerprints(save)
    song = songs.made_of("song.wav", MUSIC, rate=rate, codec=codec, seconds=LONG)
    row = songs.check(save, placement=songs.replace)["song.wav"]
    after = row["after"]
    assert (after["format"], after["bits"], after["sample_rate_hz"]) == facts
    detail = row["steps"][-1]["detail"]
    assert f"{facts[2] / 1000:g} kHz" in detail
    assert ("bit" in detail) is (facts[1] is not None)
    _plan, _proof, stage = songs.write(song)
    made = songs.engine.look(stage)
    held = made.audio.sample_bits if made.audio.lossless else None
    assert (held, made.audio.sample_rate_hz) == facts[1:]


@pytest.mark.parametrize(
    ("name", "rate", "codec", "steps"),
    [
        (
            "up.wav",
            48_000,
            ("pcm_s24le",),
            (SaveStep(target=ConversionTarget.WAV, raise_rate_to_hz=192_000),),
        ),
        ("same.flac", 44_100, ("flac",), (SaveStep(target=ConversionTarget.ALAC),)),
        ("up.flac", 44_100, ("flac",), (SaveStep(raise_rate_to_hz=96_000),)),
        ("bits.flac", 48_000, ("flac", 24), (SaveStep(sample_bits_cap=16),)),
        (
            "down.flac",
            96_000,
            ("flac", 24),
            (SaveStep(sample_bits_cap=16, sample_rate_cap_hz=48_000),),
        ),
        ("quieter.flac", 44_100, ("flac",), (LoudnessStep(target_lufs=-23),)),
        ("small.wav", 48_000, ("pcm_s16le",), (SaveStep(target=ConversionTarget.OPUS),)),
    ],
)
def test_the_size_is_near_the_truth(
    songs: Songs, name: str, rate: int, codec: tuple[str, ...], steps: tuple[Any, ...]
) -> None:
    needs_fingerprints(*steps)
    form = ["aformat=sample_fmts=s32"] if len(codec) > 1 else []
    song = songs.made_of(name, MUSIC, *form, rate=rate, codec=codec[0], seconds=LONG)
    row = songs.check(*steps, placement=songs.replace)[name]
    size = songs.write(song)[2].stat().st_size
    assert row["after"]["size_bytes"] == pytest.approx(size, rel=0.1)


@pytest.mark.parametrize(
    ("rate", "most", "note"),
    [
        (48_000, 44_100, "Opus has no 44.1 kHz; it takes 24 kHz, and plays at 48 kHz."),
        (48_000, 22_050, "Opus has no 22.05 kHz; it takes 16 kHz, and plays at 48 kHz."),
        (48_000, 24_000, "Opus keeps the tones of 24 kHz and plays at 48 kHz."),
        (44_100, None, None),
        (96_000, 48_000, None),
    ],
)
def test_the_row_says_when_opus_takes_another_rate_than_the_chosen_one(
    songs: Songs, rate: int, most: int | None, note: str | None
) -> None:
    songs.made_of("cap.wav", "0.3*sin(2*PI*400*t)", rate=rate)
    save = SaveStep(target=ConversionTarget.OPUS, sample_rate_cap_hz=most)
    row = songs.check(save, placement=songs.replace)["cap.wav"]
    assert row["after"]["sample_rate_hz"] == 48_000
    plan = songs.work("cap.wav").plan
    assert plan is not None and (most is None or plan.audio.sample_rate_hz <= most)
    assert [one for one in row["notes"] if one.startswith("Opus")] == ([note] if note else [])
