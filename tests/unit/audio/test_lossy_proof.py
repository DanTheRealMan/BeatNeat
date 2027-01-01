"""What proves a lossy file: its length, its sound beside the song's, and its fingerprint.

The wrong files are made by FFmpeg from an invented song, so every one is a clean file."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from tests.sound_fixtures import loudness, tone, write_sound
from tests.unit.audio.test_sound_engine import (
    FLAC,
    arrangement,
    decoded,
    level_db,
    made,
    planned,
)

from beatneat.audio.fingerprint import ChromaprintAdapter, FingerprintResult
from beatneat.audio.format_conversion_codec import FormatConversionCodec, conversion_encoding
from beatneat.audio.format_conversion_verification import (
    ConversionVerificationError,
    has_length_of,
    refuse_too_large,
)
from beatneat.audio.lossless_codec import FfmpegCodec, LosslessCodecError, run_streaming
from beatneat.audio.odd_mp3 import look_at_mp3
from beatneat.audio.sound_engine import FfmpegSoundEngine
from beatneat.audio.speaker_layouts import elsewhere
from beatneat.domain.format_conversion import (
    ConversionOptions,
    ConversionPlanningError,
    ConversionSourceAudio,
    ConversionTarget,
    plan_conversion_audio,
)
from beatneat.domain.sound_chain import ChannelsStep
from beatneat.domain.sound_plan import SoundEngineError

MP3 = ConversionOptions(ConversionTarget.MP3)
OPUS = ConversionOptions(ConversionTarget.OPUS)
LOSSY = [target for target in ConversionTarget if not target.lossless]


@pytest.fixture(scope="module")
def codec() -> FfmpegCodec:
    found = FfmpegCodec()
    if not found.availability().available or not ChromaprintAdapter().availability().available:
        pytest.skip("ffmpeg, ffprobe and fpcalc are required for the real sound engine")
    return found


@pytest.fixture(scope="module")
def engine(codec: FfmpegCodec) -> FfmpegSoundEngine:
    return FfmpegSoundEngine(codec=codec, fingerprints=ChromaprintAdapter())


@pytest.fixture(scope="module")
def converter(codec: FfmpegCodec) -> FormatConversionCodec:
    return FormatConversionCodec(codec=codec, fingerprints=ChromaprintAdapter())


@pytest.fixture(scope="module")
def song(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return arrangement(tmp_path_factory.mktemp("songs") / "Invented song.wav", 8)


def ffmpeg(*arguments: str) -> None:
    command = ["ffmpeg", "-v", "error", "-nostdin", *arguments]
    run = run_streaming(command, timeout=60, on_stdout=None, is_cancelled=None)
    assert not run.returncode and not run.stderr


def converted(
    converter: FormatConversionCodec, source: Path, stage: Path, options: ConversionOptions
):
    recipe = conversion_encoding(source, stage, converter.probe(source), options)
    converter.encode(recipe, input_path=source)
    return recipe, converter.verify(source, stage, recipe)


# -- wrong files ---------------------------------------------------------------------------------

WRONG = {
    "right channel silent": "pan=stereo|c0=c0|c1=0*c1",
    "left and right swapped": "pan=stereo|c0=c1|c1=c0",
    "one channel upside down": "pan=stereo|c0=c0|c1=-1*c1",
    "6 dB louder": "volume=6dB",
    "20 dB quieter": "volume=-20dB",
    "12 dB quieter from the middle on": "volume=-12dB:enable='gt(t,4)'",
    "10 ms late": "adelay=10:all=1,atrim=end=8",
    "100 ms late": "adelay=100:all=1,atrim=end=8",
    "a click": "aeval='if(between(n,226000,226040),0.95,val(0))|val(1)'",
    "300 ms of silence inside": "volume=0:enable='between(t,3,3.3)'",
    "1 s of silence inside": "volume=0:enable='between(t,3,4)'",
    "clipped": "volume=20dB,aformat=s16,volume=-10dB",
    "nothing above 2 kHz": "lowpass=2000,lowpass=2000,lowpass=2000,lowpass=2000",
    "an offset": "aeval='val(0)+0.2|val(1)+0.2'",
    "the last half second silent": "volume=0:enable='gt(t,7.5)'",
}


@pytest.mark.parametrize("options", [MP3, OPUS], ids=["mp3", "opus"])
@pytest.mark.parametrize("wrong", WRONG)
def test_a_lossy_file_with_another_sound_is_refused(
    converter: FormatConversionCodec,
    song: Path,
    tmp_path: Path,
    wrong: str,
    options: ConversionOptions,
) -> None:
    """The length and the fingerprint let all of them pass, but for the late ones."""

    if wrong == "an offset" and options is OPUS:
        pytest.skip("Opus takes an offset away")
    other = tmp_path / "other.wav"
    ffmpeg("-i", str(song), "-af", WRONG[wrong], "-c:a", "pcm_s24le", str(other))
    stage = tmp_path / f".stage{options.target.suffix}"
    audio = converter.probe(song)
    converter.encode(conversion_encoding(other, stage, audio, options), input_path=other)
    with pytest.raises(ConversionVerificationError, match="The new file "):
        converter.verify(song, stage, conversion_encoding(song, stage, audio, options))


@pytest.mark.parametrize("target", LOSSY)
def test_the_workshop_compares_with_what_it_sent_to_the_encoder(
    engine: FfmpegSoundEngine, song: Path, tmp_path: Path, target: ConversionTarget
) -> None:
    options = ConversionOptions(target)
    plan = planned(engine, song, options, loudness(), gain_db=-4)
    right, wrong = (tmp_path / f"{name}{target.suffix}" for name in ("right", "wrong"))
    rendered = engine.render(song, right, plan)
    assert engine.prove(song, right, plan, rendered).fingerprint_bit_error_rate is not None
    # The song as it was, without the gain, is another sound.
    engine.render(song, wrong, planned(engine, song, options))
    with pytest.raises(SoundEngineError, match="too loud"):
        engine.prove(song, wrong, plan, rendered)
    with pytest.raises(SoundEngineError, match="right after"):
        engine.prove(song, right, plan, replace(rendered, noted=None))


# -- good files ----------------------------------------------------------------------------------


@pytest.mark.parametrize("target", LOSSY)
@pytest.mark.parametrize("seconds", [0.1, 1, 3])
@pytest.mark.parametrize("level_db", [-12, -300], ids=["tones", "silence"])
def test_a_song_too_short_for_a_fingerprint_is_proven_by_its_sound(
    engine: FfmpegSoundEngine,
    converter: FormatConversionCodec,
    tmp_path: Path,
    target: ConversionTarget,
    seconds: float,
    level_db: float,
) -> None:
    sound = [tone(seconds, hz=hz, level_db=level_db, rate=44_100)[0] for hz in (440, 660)]
    source = write_sound(tmp_path / "song.wav", sound, rate=44_100)
    options = ConversionOptions(target)
    _recipe, checked = converted(converter, source, tmp_path / f".a{target.suffix}", options)
    assert checked.fingerprint_bit_error_rate is None
    proof, _new = made(
        engine, source, tmp_path / f"b{target.suffix}", planned(engine, source, options)
    )
    assert proof.fingerprint_bit_error_rate is None


def test_a_short_low_rate_tone_needs_per_channel_proof_without_a_fingerprint(
    engine: FfmpegSoundEngine, converter: FormatConversionCodec, tmp_path: Path
) -> None:
    source = write_sound(tmp_path / "song.wav", tone(1, hz=440, rate=48_000), rate=48_000)
    options, stage = replace(OPUS, bitrate_kbps=16), tmp_path / ".a.opus"
    _recipe, proof = converted(converter, source, stage, options)
    assert proof.fingerprint_bit_error_rate is None
    other = write_sound(tmp_path / "other.wav", tone(1, hz=660, rate=48_000), rate=48_000)
    with pytest.raises(ConversionVerificationError):
        converter.verify(
            other, stage, conversion_encoding(other, stage, converter.probe(other), options)
        )
    # The workshop uses picks from the encoder input, not the full per-speaker comparison.
    with pytest.raises(SoundEngineError, match="too short or too even"):
        made(engine, source, tmp_path / "b.opus", planned(engine, source, options))


def test_a_short_song_at_a_very_low_bitrate_is_refused_in_plain_words(
    engine: FfmpegSoundEngine, converter: FormatConversionCodec, tmp_path: Path
) -> None:
    # A bass tone can still be proven speaker by speaker at 16 kbps. This tone is
    # beyond the encoder's bandwidth, and the short file has no fingerprint either.
    source = write_sound(tmp_path / "song.wav", tone(1, hz=12_000, rate=48_000), rate=48_000)
    options = replace(OPUS, bitrate_kbps=16)
    with pytest.raises(ConversionVerificationError, match="too short or too steady"):
        converted(converter, source, tmp_path / ".a.opus", options)
    with pytest.raises(SoundEngineError, match="too short or too even"):
        made(engine, source, tmp_path / "b.opus", planned(engine, source, options))


def test_a_fingerprint_of_another_song_still_refuses(
    codec: FfmpegCodec, song: Path, tmp_path: Path
) -> None:
    other = tmp_path / "other.wav"
    ffmpeg("-i", str(song), "-af", "asetrate=36000", "-ar", "44100", "-t", "8", str(other))

    class Mistaken(ChromaprintAdapter):
        def fingerprint(self, path: Path, **options: bool) -> FingerprintResult:
            return super().fingerprint(path if path == song else other, **options)

    with pytest.raises(ConversionVerificationError, match="fingerprint"):
        converted(
            FormatConversionCodec(codec=codec, fingerprints=Mistaken()),
            song,
            tmp_path / ".stage.mp3",
            MP3,
        )


@pytest.mark.parametrize(
    ("samples", "rate", "options"),
    [
        pytest.param(46_116, 48_000, MP3, id="an MP3 whose last frame is full"),
        pytest.param(96_624, 48_000, replace(OPUS, bitrate_kbps=6), id="Opus for speech"),
    ],
)
def test_a_few_samples_that_a_format_keeps_or_adds_at_the_end_are_no_fault(
    engine: FfmpegSoundEngine,
    tmp_path: Path,
    samples: int,
    rate: int,
    options: ConversionOptions,
) -> None:
    source = write_sound(tmp_path / "song.wav", [[0.1] * samples], rate=rate)
    plan = planned(engine, source, options)
    stage = tmp_path / f"stage{options.target.suffix}"
    engine.render(source, stage, plan)
    found = engine.look(stage).samples
    if found == samples:
        pytest.skip("This ffmpeg plays the song's own length")
    assert has_length_of(plan.audio, samples, rate, found)
    assert not has_length_of(plan.audio, samples + 100, rate, found)
    assert not has_length_of(plan.audio, samples - 100, rate, found)


@pytest.mark.parametrize("target", [ConversionTarget.AAC, ConversionTarget.OPUS])
def test_a_song_in_surround_passes_and_its_front_and_back_swapped_do_not(
    converter: FormatConversionCodec, tmp_path: Path, target: ConversionTarget
) -> None:
    """Give the bass speaker a bass tone: the short clip needs proof on every speaker."""

    parts = [tone(3, hz=hz, rate=48_000)[0] for hz in (300, 470, 640, 80, 980, 1_150)]
    source = write_sound(tmp_path / "round.wav", parts, rate=48_000, speakers=0x3F)
    mixed = [*parts[4:], *parts[2:4], *parts[:2]]
    other = write_sound(tmp_path / "other.wav", mixed, rate=48_000, speakers=0x3F)
    options, stage = ConversionOptions(target), tmp_path / f".stage{target.suffix}"
    converted(converter, source, stage, options)
    wrong = conversion_encoding(other, stage, converter.probe(other), options)
    with pytest.raises(ConversionVerificationError):
        converter.verify(other, stage, wrong)


def test_an_older_ffmpeg_plays_an_ogg_file_to_the_end_of_its_last_packet() -> None:
    """FFmpeg 4.4 wrote the right length into the file, and did not keep to it."""

    song = ConversionSourceAudio(96_000, 2, 16, lossless=True)
    ogg = plan_conversion_audio(song, ConversionOptions(ConversionTarget.OGG_VORBIS))
    samples = 300_001
    assert has_length_of(ogg, samples, 96_000, samples + 1_019, samples / 96_000)
    # The file has to say the song's own length, to the sample.
    assert not has_length_of(ogg, samples, 96_000, samples + 1_019, (samples + 1) / 96_000)
    assert not has_length_of(ogg, samples, 96_000, samples + 1_019)
    assert not has_length_of(ogg, samples, 96_000, samples - 1, samples / 96_000)
    # An M4A file of that FFmpeg counts in thousandths of a second.
    aac = plan_conversion_audio(song, ConversionOptions(ConversionTarget.AAC))
    assert has_length_of(aac, samples, 96_000, samples - 12, 3.126)
    assert not has_length_of(aac, samples, 96_000, samples - 12, samples / 96_000)
    assert not has_length_of(aac, samples, 96_000, samples - 12, 3.125)
    assert not has_length_of(aac, samples, 96_000, samples - 100, 3.126)


def test_channels_that_come_out_of_other_loudspeakers_are_refused(
    converter: FormatConversionCodec, tmp_path: Path
) -> None:
    """Force a swap: not every FFmpeg mixes up the five channels of Opus on its own."""

    parts = [
        tone(3, hz=300 + 170 * place, rate=48_000, level_db=-9 - 2 * place)[0] for place in range(5)
    ]
    source = write_sound(tmp_path / "round.wav", parts, rate=48_000, speakers=0x37)
    other = write_sound(
        tmp_path / "swapped.wav", [parts[1], parts[0], *parts[2:]], rate=48_000, speakers=0x37
    )
    stage, options = tmp_path / ".stage.opus", replace(OPUS, bitrate_kbps=320)
    recipe = conversion_encoding(source, stage, converter.probe(source), options)
    converter.encode(
        conversion_encoding(other, stage, converter.probe(other), options), input_path=other
    )
    with pytest.raises(ConversionVerificationError):
        converter.verify(source, stage, recipe)


def test_two_channels_may_be_called_behind_or_at_the_side_but_not_be_swapped() -> None:
    front = ("FL", "FR", "FC")
    assert not elsewhere((*front, "SL", "SR"), (*front, "BL", "BR"))
    assert not elsewhere((), front)
    assert elsewhere((*front, "BC"), ("FL", "FR", "BL", "BR"))
    assert elsewhere(
        (*front, "LFE", "BL", "BR", "SL", "SR"), (*front, "LFE", "SL", "SR", "BL", "BR")
    )


# -- odd MP3 files -------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def two_parts(song: Path) -> Path:
    """An MP3 that goes on in mono after eight seconds."""

    parts = []
    for name, more in (("stereo", ()), ("mono", ("-ac", "1"))):
        parts.append(song.with_name(f"{name}.mp3"))
        plain = ("-b:a", "192k", "-write_xing", "0", "-id3v2_version", "0", "-map_metadata", "-1")
        ffmpeg("-i", str(song), *more, *plain, str(parts[-1]))
    both = song.with_name("two parts.mp3")
    both.write_bytes(b"".join(part.read_bytes() for part in parts))
    return both


def test_an_mp3_that_changes_to_mono_loses_nothing_there(
    engine: FfmpegSoundEngine,
    converter: FormatConversionCodec,
    two_parts: Path,
    tmp_path: Path,
) -> None:
    """FFmpeg starts its filters again there. What they held back was lost, up to 27 ms."""

    assert look_at_mp3(two_parts).changes_channels
    samples = engine.look(two_parts).samples
    options = ConversionOptions(ConversionTarget.WAV, sample_rate_cap_hz=32_000)
    audio = converter.probe(two_parts)
    stage = tmp_path / ".song.wav"
    recipe = conversion_encoding(two_parts, stage, audio, options, source_sha256="ab" * 32)
    converter.encode(recipe, input_path=two_parts)
    assert converter.verify(two_parts, stage, recipe).output_frames == round(
        samples * 32_000 / 44_100
    )
    plan = planned(engine, two_parts, replace(FLAC, sample_rate_cap_hz=32_000))
    _proof, sound = made(engine, two_parts, tmp_path / "song.flac", plan)
    assert len(sound[0]) == round(samples * 32_000 / 44_100)


def test_an_mp3_with_too_few_frames_in_its_header_is_refused(
    engine: FfmpegSoundEngine, converter: FormatConversionCodec, song: Path, tmp_path: Path
) -> None:
    """FFmpeg takes the encoder's padding away where the header ends, inside of the song."""

    source = tmp_path / "song.mp3"
    ffmpeg("-i", str(song), "-q:a", "2", str(source))
    assert look_at_mp3(source) == (False, False)
    data = bytearray(source.read_bytes())
    place = max(data.find(b"Xing"), data.find(b"Info")) + 8
    frames = int.from_bytes(data[place : place + 4], "big")
    data[place : place + 4] = (frames // 2).to_bytes(4, "big")
    source.write_bytes(data)
    recipe = conversion_encoding(
        source, tmp_path / ".stage.flac", converter.probe(source), FLAC, source_sha256="ab" * 32
    )
    with pytest.raises(LosslessCodecError, match="Repair the length header first"):
        converter.encode(recipe, input_path=source)
    with pytest.raises(SoundEngineError, match="Repair the length header first"):
        engine.render(source, tmp_path / "stage.flac", planned(engine, source, FLAC))
    assert {path.name for path in tmp_path.iterdir()} == {"song.mp3"}


def test_a_quiet_song_in_24_bits_is_not_taken_for_an_mp3(
    engine: FfmpegSoundEngine, tmp_path: Path
) -> None:
    """Its samples can look like MP3 headers. A song in surround was then mixed to stereo twice."""

    sound = [tone(3, hz=hz, level_db=-62, rate=44_100)[0] for hz in (300, 400, 500, 600, 700, 800)]
    source = write_sound(tmp_path / "song.wav", sound, rate=44_100, bits=24)
    data = bytearray(source.read_bytes())
    # Two frames of 128 kbps, one in stereo and one in mono, where both samples are quiet ones.
    first = 44 + 1_200
    for place, header in (
        (0, b"\xff\xfb\x90\x00"),
        (417, b"\xff\xfb\x90\xc0"),
        (834, b"\xff\xfb\x90\xc0"),
    ):
        data[first + place : first + place + 4] = header
    source.write_bytes(data)
    assert look_at_mp3(source) == (False, False)


def test_a_quiet_song_in_surround_is_mixed_once(engine: FfmpegSoundEngine, tmp_path: Path) -> None:
    source = arrangement(tmp_path / "stereo.wav", 5, bits=24)
    quiet = tmp_path / "quiet.wav"
    mix = "volume=-52dB,pan=5.1|c0=c0|c1=c1|c2=c0|c3=c1|c4=c0|c5=c1"
    ffmpeg("-i", str(source), "-af", mix, "-c:a", "pcm_s24le", str(quiet))
    assert not look_at_mp3(quiet).changes_channels
    plan = planned(engine, quiet, FLAC, ChannelsStep(channels=2))
    _proof, new = made(engine, quiet, tmp_path / "new.flac", plan)
    # All of its loudspeakers play the same on each side, so the mix is as loud as each of them.
    assert level_db(new[0]) == pytest.approx(level_db(decoded(engine, quiet)[0]), abs=0.1)


# -- very large files ----------------------------------------------------------------------------


@pytest.mark.parametrize("target", [ConversionTarget.WAV, ConversionTarget.AIFF])
def test_a_song_that_its_new_file_cannot_hold_is_refused_before_it_is_written(
    engine: FfmpegSoundEngine, tmp_path: Path, target: ConversionTarget
) -> None:
    plan = plan_conversion_audio(
        ConversionSourceAudio(192_000, 6, 24, True), ConversionOptions(target)
    )
    hour = 192_000 * 3_600
    assert 0.3 * hour * 18 < 2**32 < 0.4 * hour * 18
    refuse_too_large(plan, 0.3 * hour)
    with pytest.raises(ConversionPlanningError, match=r"larger than 4 GB.*Choose FLAC"):
        refuse_too_large(plan, 0.4 * hour)
    refuse_too_large(replace(plan, target=ConversionTarget.FLAC), 0.4 * hour)
    # Both ways of writing ask before the first sample.
    source = write_sound(tmp_path / "song.wav", tone(0.1, rate=48_000), rate=48_000, bits=24)
    long = 48_000 * 3_600 * 9
    options = ConversionOptions(target)
    small = planned(engine, source, options)
    huge = replace(
        small,
        source=replace(small.source, samples=long),
        keep=replace(small.keep, end=long),
    )

    class LongSongs(FfmpegCodec):
        def probe(self, path: Path, **how: bool):
            return replace(super().probe(path, **how), duration_seconds=long / 48_000)

    codec = LongSongs()
    patient = FfmpegSoundEngine(codec=codec, fingerprints=ChromaprintAdapter())
    patient._length = lambda *_song: long  # type: ignore[method-assign]
    with pytest.raises(SoundEngineError, match="larger than 4 GB"):
        patient.render(source, tmp_path / f"a{target.suffix}", huge)
    recipe = conversion_encoding(
        source, tmp_path / f".b{target.suffix}", small.source.audio, options
    )
    with pytest.raises(ConversionPlanningError, match="larger than 4 GB"):
        FormatConversionCodec(codec=codec, fingerprints=ChromaprintAdapter()).encode(
            recipe, input_path=source
        )
    assert {path.name for path in tmp_path.iterdir()} == {"song.wav"}
