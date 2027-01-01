"""The real sound engine where it was a little wrong before: a sample too few, the first moment,
channels in unusual places, the highest tones and the peak at the very beginning."""

from __future__ import annotations

import math
from dataclasses import replace
from pathlib import Path

import pytest
from tests.sound_fixtures import loudness, tone, write_sound
from tests.unit.audio.test_sound_engine import FLAC, arrangement, level_db, made, planned

from beatneat.audio.ffmpeg_abilities import MOVIE_CLOCK, with_exact_clock
from beatneat.audio.fingerprint import ChromaprintAdapter
from beatneat.audio.format_conversion_codec import FormatConversionCodec, conversion_encoding
from beatneat.audio.lossless_codec import CompletedRun, FfmpegCodec
from beatneat.audio.sound_engine import FfmpegSoundEngine
from beatneat.domain.format_conversion import ConversionOptions, ConversionTarget
from beatneat.domain.sound_chain import ChannelsStep, LimiterStep, RangeStep
from beatneat.domain.sound_plan import SoundEngineError


@pytest.fixture(scope="module")
def codec() -> FfmpegCodec:
    found = FfmpegCodec()
    if not found.availability().available:
        pytest.skip("ffmpeg and ffprobe are required for the real sound engine")
    return found


@pytest.fixture(scope="module")
def engine(codec: FfmpegCodec) -> FfmpegSoundEngine:
    return FfmpegSoundEngine(codec=codec, fingerprints=ChromaprintAdapter())


@pytest.mark.parametrize("samples", [62_646, 63_937, 65_651])
def test_a_gain_leaves_the_length_of_an_ogg_file_alone(
    engine: FfmpegSoundEngine, codec: FfmpegCodec, tmp_path: Path, samples: int
) -> None:
    """The time of the last sample was cut off instead of counted, and the encoder believed it."""

    source = write_sound(tmp_path / "song.wav", [[0.1] * samples], rate=44_100)
    options = ConversionOptions(ConversionTarget.OGG_VORBIS)
    plan = planned(engine, source, options, loudness(), gain_db=-3)
    engine.render(source, tmp_path / "stage.ogg", plan)
    # What the file says. FFmpeg 4.4 plays its last packet to the end.
    said = codec.probe(tmp_path / "stage.ogg").duration_seconds
    assert said is not None and round(said * 44_100) == samples


@pytest.mark.parametrize("ratio", [2, 3])
def test_a_song_that_begins_at_once_is_not_lifted_too_much(
    engine: FfmpegSoundEngine, tmp_path: Path, ratio: int
) -> None:
    """Silence before it must make no difference: the level is known from the first sample on."""

    rate = 8_000
    song = tone(2, hz=300, level_db=-9, rate=rate, first=40)[0]
    sounds = {}
    for name, silence in (("at once", 0), ("after silence", rate // 5)):
        source = write_sound(tmp_path / f"{name}.wav", [[0.0] * silence + song], rate=rate, bits=24)
        plan = planned(engine, source, FLAC, RangeStep(ratio=ratio))  # type: ignore[arg-type]
        sounds[name] = made(engine, source, tmp_path / f"{name}.flac", plan)[1][0][silence:]
    apart = [a - b for a, b in zip(sounds["at once"], sounds["after silence"], strict=True)]
    assert max(map(abs, apart)) <= 3.01 * 2.0**-23
    # The very beginning is as loud as what follows, but for a decibel.
    first, later = (sounds["at once"][part] for part in (slice(rate // 50), slice(rate, None)))
    assert abs(level_db(first) - level_db(later)) < 3


# The share of each channel on the left and on the right, before both are made to add up to one.
_LESS = 0.5**0.5


@pytest.mark.parametrize(
    ("speakers", "left", "right"),
    [
        pytest.param(0x107, (1, 0, _LESS, 0.5), (0, 1, _LESS, 0.5), id="FL FR FC BC"),
        pytest.param(0x33, (1, 0, _LESS, 0), (0, 1, 0, _LESS), id="FL FR BL BR"),
        pytest.param(0x0F, (1, 0, _LESS, 0), (0, 1, _LESS, 0), id="FL FR FC LFE"),
        pytest.param(0x0B, (1, 0, 0), (0, 1, 0), id="FL FR LFE"),
        pytest.param(
            0x707,
            (1, 0, _LESS, 0.5, _LESS, 0),
            (0, 1, _LESS, 0.5, 0, _LESS),
            id="FL FR FC BC SL SR",
        ),
    ],
)
def test_channels_are_mixed_by_their_loudspeakers_and_not_by_their_number(
    engine: FfmpegSoundEngine,
    tmp_path: Path,
    speakers: int,
    left: tuple[float, ...],
    right: tuple[float, ...],
) -> None:
    parts = [tone(0.5, hz=300 + 200 * place, level_db=0)[0] for place in range(len(left))]
    source = write_sound(tmp_path / "round.wav", parts, bits=24, speakers=speakers)
    for channels in (2, 1):
        plan = planned(engine, source, FLAC, ChannelsStep(channels=channels))  # type: ignore[arg-type]
        _proof, sound = made(engine, source, tmp_path / f"{channels}.flac", plan)
        both = [one + other for one, other in zip(left, right, strict=True)]
        for side, shares in zip(sound, [left, right] if channels == 2 else [both], strict=True):
            heard = [2 * math.sumprod(side, part) / len(part) for part in parts]
            assert heard == pytest.approx([share / sum(shares) for share in shares], abs=0.002)


def test_channels_without_a_name_are_not_guessed(engine: FfmpegSoundEngine, tmp_path: Path) -> None:
    parts = [tone(0.5, hz=300 + 200 * place)[0] for place in range(4)]
    source = write_sound(tmp_path / "round.wav", parts)
    plan = planned(engine, source, FLAC, ChannelsStep(channels=2))
    with pytest.raises(SoundEngineError, match="doesn't say which loudspeakers"):
        engine.render(source, tmp_path / "stage.flac", plan)
    # Two or one of them are ordinary stereo and mono, whether the file says it or not.
    stereo = write_sound(tmp_path / "stereo.wav", parts[:2])
    made(
        engine, stereo, tmp_path / "m.flac", planned(engine, stereo, FLAC, ChannelsStep(channels=1))
    )


@pytest.mark.parametrize(("speakers", "places"), [(0x30, ("BL", "BR")), (0x600, ("SL", "SR"))])
def test_two_channels_from_the_back_can_have_another_level_rate_or_bits(
    engine: FfmpegSoundEngine, tmp_path: Path, speakers: int, places: tuple[str, str]
) -> None:
    sound = [tone(1, hz=hz, rate=48_000)[0] for hz in (440, 660)]
    source = write_sound(tmp_path / "back.wav", sound, rate=48_000, bits=24, speakers=speakers)
    for name, options, gain in (
        ("level.flac", FLAC, -4.0),
        ("bits.wav", ConversionOptions(ConversionTarget.WAV, sample_bits_cap=16), 0.0),
        ("rate.flac", replace(FLAC, sample_rate_cap_hz=44_100, sample_bits_cap=16), 0.0),
    ):
        steps = (loudness(),) if gain else ()
        plan = planned(engine, source, options, *steps, gain_db=gain)
        _proof, new = made(engine, source, tmp_path / name, plan)
        assert engine.look(tmp_path / name).audio.speakers == places
        for side, song in zip(new, sound, strict=True):
            assert level_db(side) == pytest.approx(level_db(song) + gain, abs=0.01)


@pytest.mark.parametrize(
    "target",
    [ConversionTarget.ALAC, ConversionTarget.MP3, ConversionTarget.AAC, ConversionTarget.OPUS],
)
@pytest.mark.parametrize(
    ("speakers", "channels"), [(0x30, 2), (0x600, 2), (0x1, 1)], ids=["back", "side", "left"]
)
def test_one_or_two_channels_from_elsewhere_become_ordinary_where_a_format_has_no_name_for_them(
    engine: FfmpegSoundEngine,
    codec: FfmpegCodec,
    tmp_path: Path,
    target: ConversionTarget,
    speakers: int,
    channels: int,
) -> None:
    """The encoder refused them, or FFmpeg mixed them by their places."""

    if not target.lossless and not ChromaprintAdapter().availability().available:
        pytest.skip("fpcalc is required to compare a lossy file with its song")
    sound = [tone(1, hz=hz, rate=48_000)[0] for hz in (440, 660)[:channels]]
    source = write_sound(tmp_path / "song.wav", sound, rate=48_000, bits=24, speakers=speakers)
    options = ConversionOptions(target)
    for gain in (0.0, -4.0):
        steps = (loudness(),) if gain else ()
        plan = planned(engine, source, options, *steps, gain_db=gain)
        _proof, new = made(engine, source, tmp_path / f"workshop{gain}{target.suffix}", plan)
        converter = FormatConversionCodec(codec=codec, fingerprints=ChromaprintAdapter())
        stage = tmp_path / f".conversion{gain}{target.suffix}"
        recipe = conversion_encoding(
            source, stage, converter.probe(source), options, gain_db=gain or None
        )
        converter.encode(recipe, input_path=source)
        converter.verify(source, stage, recipe)
        assert len(new) == channels
        for side, song in zip(new, sound, strict=True):
            assert level_db(side) == pytest.approx(level_db(song) + gain, abs=0.3)


def test_the_limiter_leaves_the_highest_tones_of_a_song(
    engine: FfmpegSoundEngine, tmp_path: Path
) -> None:
    """Nothing here is too loud, so nothing may change that anybody could hear."""

    if engine.abilities().resampler != "soxr":
        pytest.skip("ffmpeg's own resampler keeps only the tones up to 21 kHz")
    song = tone(1, hz=21_500, level_db=-20, rate=44_100)[0]
    source = write_sound(tmp_path / "high.wav", [song], rate=44_100, bits=24)
    plan = planned(engine, source, FLAC, LimiterStep())
    _proof, sound = made(engine, source, tmp_path / "stage.flac", plan)
    inner = slice(4_410, -4_410)
    assert level_db(sound[0][inner]) == pytest.approx(level_db(song[inner]), abs=0.01)


def test_a_peak_before_the_first_sample_is_seen(engine: FfmpegSoundEngine, tmp_path: Path) -> None:
    """A sound that begins with a jump swings over it, half a sample before it begins."""

    jump = [0.89] * 24 + [0.89 * math.exp(-place / 300) for place in range(48_000)]
    at_once = write_sound(tmp_path / "at once.wav", [jump], rate=48_000, bits=24)
    later = write_sound(tmp_path / "later.wav", [[0.0] * 4_800 + jump], rate=48_000, bits=24)
    peak = engine.measure(at_once).true_peak_dbtp
    assert peak == pytest.approx(engine.measure(later).true_peak_dbtp, abs=0.05)
    assert peak > 0
    # What was added for it belongs to no reading of the loudness.
    song = arrangement(tmp_path / "song.wav", 5, rate=8_000)
    assert sum(count for _reading, count in engine.measure(song).blocks) == 47


def _said_length(path: Path) -> tuple[int, int, list[bytes]]:
    """What an M4A file says: the samples to play, the steps of its clock, and its parts."""

    data = path.read_bytes()
    clock = data.index(b"mvhd") + 16
    edit = data.index(b"elst") + 12
    parts, place = [], 0
    while place < len(data):
        parts.append(data[place + 4 : place + 8])
        place += int.from_bytes(data[place : place + 4], "big")
    return (
        int.from_bytes(data[edit : edit + 4], "big"),
        int.from_bytes(data[clock : clock + 4], "big"),
        [*parts, data[8:12]],
    )


@pytest.mark.parametrize(
    ("target", "rate"),
    [
        *((ConversionTarget.ALAC, rate) for rate in (44_100, 48_000, 96_000, 192_000)),
        *((ConversionTarget.AAC, rate) for rate in (44_100, 48_000, 96_000)),
    ],
)
def test_an_m4a_file_says_its_length_to_the_sample(
    engine: FfmpegSoundEngine,
    codec: FfmpegCodec,
    tmp_path: Path,
    target: ConversionTarget,
    rate: int,
) -> None:
    """In thousandths of a second, as before, up to 36 samples were lost or added in a player."""

    ffmpeg = codec.availability().ffmpeg or ""
    if MOVIE_CLOCK not in with_exact_clock(ffmpeg, [MOVIE_CLOCK, "1"]):
        pytest.skip("This ffmpeg has no finer clock for M4A files")
    samples = rate + 1_237
    source = write_sound(tmp_path / "song.wav", [[0.1] * samples], rate=rate, bits=24)
    options = ConversionOptions(target)
    engine.render(source, tmp_path / "workshop.m4a", planned(engine, source, options))
    converter = FormatConversionCodec(codec=codec, fingerprints=ChromaprintAdapter())
    stage = tmp_path / ".conversion.m4a"
    recipe = conversion_encoding(source, stage, converter.probe(source), options)
    converter.encode(recipe, input_path=source)
    for made_file in (tmp_path / "workshop.m4a", stage):
        # The same parts in the same order as always, for the players that were used to them.
        assert _said_length(made_file) == (
            samples,
            rate,
            [b"ftyp", b"free", b"mdat", b"moov", b"M4A "],
        )


def test_an_older_ffmpeg_writes_an_m4a_file_without_the_finer_clock() -> None:
    command = ["old-ffmpeg", "-i", "song", "-c:a", "aac", MOVIE_CLOCK, "44100", "-f", "ipod", "new"]
    helped = []

    def runner(asked, *, timeout, on_stdout, is_cancelled):
        helped.append(asked)
        on_stdout(b"  -movflags  <flags>  E.......... MOV muxer flags")
        return CompletedRun(0, "")

    for _twice in range(2):
        assert with_exact_clock("old-ffmpeg", command, runner=runner) == [
            *command[:5],
            *command[7:],
        ]
    assert len(helped) == 1
