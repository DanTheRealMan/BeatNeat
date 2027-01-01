from __future__ import annotations

import hashlib
import math
import random
import struct
import subprocess
import wave
from array import array
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest
from tests.sound_fixtures import write_tone

from beatneat.audio.decoded_audio import decode_audio
from beatneat.audio.ffmpeg_abilities import with_exact_clock
from beatneat.audio.fingerprint import ChromaprintAdapter
from beatneat.audio.format_conversion_codec import (
    FormatConversionCodec,
    conversion_encoding,
    conversion_source_audio,
    verify_leveling_true_peak,
)
from beatneat.audio.format_conversion_verification import (
    ConversionVerificationError,
    verify_converted_audio,
)
from beatneat.audio.lossless_codec import (
    AudioStreamFacts,
    CompletedRun,
    FfmpegCodec,
    LosslessCodecError,
    run_streaming,
)
from beatneat.domain.chromaprint import decompress_fingerprint
from beatneat.domain.format_conversion import (
    ConversionOptions,
    ConversionPlanningError,
    ConversionSourceAudio,
    ConversionTarget,
    Mp3Preset,
)


@pytest.mark.parametrize(
    ("metadata", "peak", "failure"),
    [
        (b"lavfi.r128.sample_peak=0.100\nlavfi.r128.true_peak=0.200\n", 0.200, ""),
        (
            b"lavfi.r128.sample_peaks_ch0=0.099\nlavfi.r128.sample_peaks_ch1=0.490\n"
            b"lavfi.r128.true_peaks_ch0=0.100\nlavfi.r128.true_peaks_ch1=0.500\n"
            b"lavfi.r128.true_peaks_ch1=0.300\n",
            0.500,
            "",
        ),
        (
            b"lavfi.r128.sample_peak=0.100\nlavfi.r128.true_peak=0.200\n"
            b"lavfi.r128.true_peaks_ch1=0.950\n",
            None,
            "above -1 dBTP",
        ),
        (
            b"lavfi.r128.sample_peaks_ch0=0.100\nlavfi.r128.true_peaks_ch0=nan\n",
            None,
            "invalid true peak metadata",
        ),
        (b"lavfi.r128.sample_peaks_ch0=0.100\n", None, "did not report"),
        (b"", None, "did not report"),
    ],
)
def test_verifies_aggregate_or_per_channel_staged_peaks(
    tmp_path: Path, metadata: bytes, peak: float | None, failure: str
) -> None:
    stage = tmp_path / "stage.wav"
    stage.write_bytes(b"test")

    def runner(
        _command: Sequence[str],
        *,
        timeout: float,
        on_stdout: Callable[[bytes], None] | None,
        is_cancelled: Callable[[], bool] | None,
    ) -> CompletedRun:
        assert timeout > 0
        assert is_cancelled is None
        assert on_stdout is not None
        # A pipe can split a metadata field anywhere.
        on_stdout(metadata[:22])
        on_stdout(metadata[22:])
        return CompletedRun(0, "")

    if peak is None:
        with pytest.raises(ConversionVerificationError, match=failure):
            verify_leveling_true_peak(stage, ffmpeg="ffmpeg", runner=runner)
    else:
        measured = verify_leveling_true_peak(stage, ffmpeg="ffmpeg", runner=runner)
        assert measured == pytest.approx(20 * math.log10(peak + 0.0005))


def test_command_keeps_paths_as_values_and_blocks_non_media_demuxers(tmp_path: Path):
    source = tmp_path / "Before & after.wav"
    stage = tmp_path / ".encoded.mp3"
    recipe = conversion_encoding(
        source,
        stage,
        ConversionSourceAudio(48_000, 2, 16, True),
        ConversionOptions(ConversionTarget.MP3, mp3_preset=Mp3Preset.CBR_320),
    )
    args = recipe.arguments

    assert args[args.index("-i") + 1] == str(source)
    assert args[-1] == str(stage)
    assert "-n" in args and "-nostdin" in args and "-xerror" in args
    assert args[args.index("-protocol_whitelist") + 1] == "file"
    assert "hls" not in args[args.index("-format_whitelist") + 1].split(",")
    assert "concat" not in args[args.index("-format_whitelist") + 1].split(",")
    assert args[args.index("-b:a") + 1] == "320k"
    assert "pipe:1" not in args


@pytest.mark.parametrize("stage_name", ["output.mp3", ".output.wav", ".original.wav"])
def test_encoder_recipe_requires_a_distinct_hidden_stage_of_the_correct_format(
    tmp_path: Path, stage_name: str
):
    with pytest.raises(ConversionPlanningError, match="staging"):
        conversion_encoding(
            tmp_path / ".original.wav",
            tmp_path / stage_name,
            ConversionSourceAudio(48_000, 2, 16, True),
            ConversionOptions(ConversionTarget.MP3),
        )


def test_codec_and_integer_depth_come_from_the_audio_probe_not_the_container():
    cases = [
        (
            AudioStreamFacts("alac", "s32p", 44_100, 2, 24, 1.0, "mov,mp4,m4a"),
            ConversionSourceAudio(44_100, 2, 24, True),
        ),
        (
            AudioStreamFacts("aac", "fltp", 44_100, 2, 16, 1.0, "mov,mp4,m4a"),
            ConversionSourceAudio(44_100, 2, None, False),
        ),
        (
            AudioStreamFacts("shorten", "s16p", 44_100, 2, None, 1.0, "shn"),
            ConversionSourceAudio(44_100, 2, 16, True),
        ),
    ]
    for facts, expected in cases:
        assert conversion_source_audio(facts) == expected
    with pytest.raises(ConversionPlanningError, match="integer"):
        conversion_source_audio(AudioStreamFacts("pcm_f32le", "flt", 44_100, 2, 32, 1, "wav"))
    with pytest.raises(ConversionPlanningError, match="codec"):
        conversion_source_audio(AudioStreamFacts("unexpected", "s16", 44_100, 2, 16, 1, "wav"))


def test_seeded_dither_requires_an_exact_source_hash(tmp_path: Path):
    source = tmp_path / "source.wav"
    options = ConversionOptions(ConversionTarget.AIFF, sample_bits_cap=8)
    facts = ConversionSourceAudio(48_000, 2, 16, True)
    with pytest.raises(ConversionPlanningError, match="verified SHA-256"):
        conversion_encoding(source, tmp_path / ".staged.aiff", facts, options)


@pytest.fixture(scope="module")
def pcm_source(tmp_path_factory: pytest.TempPathFactory) -> Path:
    source = tmp_path_factory.mktemp("conversion") / "Synthetic source.wav"
    with wave.open(str(source), "wb") as audio:
        audio.setparams((2, 2, 48_000, 0, "NONE", "not compressed"))
        audio.writeframes(
            b"".join(
                struct.pack(
                    "<hh",
                    int(13_000 * math.sin(index / 27)),
                    int(7_000 * math.sin(index / 15)),
                )
                for index in range(48_000)
            )
        )
    return source


@pytest.fixture(scope="module")
def codec() -> FfmpegCodec:
    candidate = FfmpegCodec()
    if not candidate.availability().available:
        pytest.skip("ffmpeg and ffprobe are required for the synthetic encoder proof")
    return candidate


@pytest.mark.parametrize(
    ("target", "decoder"),
    [
        (ConversionTarget.FLAC, "flac"),
        (ConversionTarget.ALAC, "alac"),
        (ConversionTarget.WAV, "pcm_s16le"),
        (ConversionTarget.AIFF, "pcm_s16be"),
        (ConversionTarget.MP3, "mp3"),
        (ConversionTarget.AAC, "aac"),
        (ConversionTarget.OPUS, "opus"),
        (ConversionTarget.OGG_VORBIS, "vorbis"),
    ],
)
def test_each_target_encodes_and_fully_decodes_synthetic_audio(
    pcm_source: Path, codec: FfmpegCodec, tmp_path: Path, target, decoder
):
    ffmpeg = codec.availability().ffmpeg
    assert ffmpeg is not None
    stage = tmp_path / f".result{target.suffix}"
    recipe = conversion_encoding(
        pcm_source,
        stage,
        ConversionSourceAudio(48_000, 2, 16, True),
        ConversionOptions(target),
    )
    encoded = run_streaming(
        with_exact_clock(ffmpeg, [ffmpeg, *recipe.arguments]),
        timeout=20,
        on_stdout=None,
        is_cancelled=None,
    )

    assert encoded.returncode == 0 and not encoded.stderr, encoded.stderr
    facts = codec.probe(stage)
    assert (facts.codec_name, facts.sample_rate, facts.channels) == (decoder, 48_000, 2)
    decoded = decode_audio(
        stage, ffmpeg=ffmpeg, sample_format="s32le", channels=2, sample_rate=48_000
    )
    assert decoded.clean
    if target.lossless:
        expected = decode_audio(
            pcm_source, ffmpeg=ffmpeg, sample_format="s32le", channels=2, sample_rate=48_000
        )
        proof = verify_converted_audio(recipe.plan, facts, expected, decoded)
        assert proof.source_frames == proof.output_frames == 48_000


@pytest.mark.parametrize(
    "target",
    [
        ConversionTarget.MP3,
        ConversionTarget.AAC,
        ConversionTarget.OPUS,
        ConversionTarget.OGG_VORBIS,
    ],
)
def test_a_cd_song_keeps_its_treble_in_every_lossy_format(
    codec: FfmpegCodec, tmp_path: Path, target
):
    """0.9.9: Opus has no 44.1 kHz and took 24 kHz, which cut off everything above 12 kHz."""

    ffmpeg = codec.availability().ffmpeg
    assert ffmpeg is not None
    source, tone_hz, level = tmp_path / "cd.wav", 15_000, 8_000
    with wave.open(str(source), "wb") as audio:
        audio.setparams((1, 2, 44_100, 0, "NONE", "not compressed"))
        audio.writeframes(
            b"".join(
                struct.pack("<h", int(level * math.sin(2 * math.pi * tone_hz * n / 44_100)))
                for n in range(2 * 44_100)
            )
        )
    stage = tmp_path / f".result{target.suffix}"
    recipe = conversion_encoding(
        source, stage, ConversionSourceAudio(44_100, 1, 16, True), ConversionOptions(target)
    )
    encoded = run_streaming(
        with_exact_clock(ffmpeg, [ffmpeg, *recipe.arguments]),
        timeout=20,
        on_stdout=None,
        is_cancelled=None,
    )
    assert encoded.returncode == 0 and not encoded.stderr, encoded.stderr
    decoded = subprocess.run(
        [ffmpeg, "-v", "error", "-i", str(stage), "-ar", "48000", "-ac", "1", "-f", "s16le", "-"],
        capture_output=True,
        check=True,
        timeout=20,
    ).stdout
    middle = [sample for (sample,) in struct.iter_unpack("<h", decoded[2 * 24_000 : 2 * 72_000])]
    turn = 2 * math.pi * tone_hz / 48_000
    cosine = sum(sample * math.cos(turn * n) for n, sample in enumerate(middle))
    sine = sum(sample * math.sin(turn * n) for n, sample in enumerate(middle))
    heard = 2 * math.hypot(cosine, sine) / len(middle)
    assert 20 * math.log10(max(heard, 1) / level) > -3


def test_rate_and_depth_cap_is_deterministic_and_matches_the_independent_pcm_reference(
    pcm_source: Path, codec: FfmpegCodec, tmp_path: Path
):
    ffmpeg = codec.availability().ffmpeg
    assert ffmpeg is not None
    source_sha256 = hashlib.sha256(pcm_source.read_bytes()).hexdigest()
    stage = tmp_path / ".result.wav"
    recipe = conversion_encoding(
        pcm_source,
        stage,
        ConversionSourceAudio(48_000, 2, 16, True),
        ConversionOptions(ConversionTarget.WAV, sample_rate_cap_hz=44_100, sample_bits_cap=8),
        source_sha256=source_sha256,
    )
    encoded = run_streaming(
        with_exact_clock(ffmpeg, [ffmpeg, *recipe.arguments]),
        timeout=20,
        on_stdout=None,
        is_cancelled=None,
    )

    assert encoded.returncode == 0 and not encoded.stderr, encoded.stderr
    facts = codec.probe(stage)
    assert (facts.sample_rate, facts.channels, facts.bits_per_sample) == (44_100, 2, 8)
    expected = hashlib.sha256()
    assert recipe.reference_arguments is not None
    reference = run_streaming(
        [ffmpeg, *recipe.reference_arguments],
        timeout=20,
        on_stdout=expected.update,
        is_cancelled=None,
    )
    assert reference.returncode == 0 and not reference.stderr, reference.stderr
    decoded = decode_audio(
        stage, ffmpeg=ffmpeg, sample_format="s32le", channels=2, sample_rate=44_100
    )
    assert decoded.clean
    assert decoded.sha256 == expected.hexdigest()
    assert decoded.sample_frames == 44_100


@pytest.fixture(scope="module")
def fingerprint_source(tmp_path_factory: pytest.TempPathFactory) -> Path:
    source = tmp_path_factory.mktemp("fingerprint-audio") / "Synthetic arrangement.wav"
    sample_rate = 48_000
    rng = random.Random(20844)
    samples = array("h")
    for _ in range(48):
        low = rng.randrange(180, 400)
        high = rng.randrange(570, 1250)
        gain = rng.randrange(4000, 10000)
        for time in range(sample_rate // 4):
            phase = time / sample_rate * math.tau
            envelope = min(time, sample_rate // 4 - time, 1200) / 1200
            samples.extend(
                (
                    int(gain * envelope * (math.sin(low * phase) + 0.3 * math.sin(high * phase))),
                    int(gain * envelope * (math.sin(high * phase) + 0.3 * math.sin(low * phase))),
                )
            )
    with wave.open(str(source), "wb") as audio:
        audio.setparams((2, 2, sample_rate, 0, "NONE", "not compressed"))
        audio.writeframes(samples.tobytes())
    return source


@pytest.mark.parametrize(
    "target",
    [
        ConversionTarget.MP3,
        ConversionTarget.AAC,
        ConversionTarget.OPUS,
        ConversionTarget.OGG_VORBIS,
    ],
)
def test_lossy_stage_passes_a_real_full_decode_and_fingerprint_comparison(
    fingerprint_source: Path, codec: FfmpegCodec, tmp_path: Path, target
):
    fingerprints = ChromaprintAdapter()
    if not fingerprints.availability().available:
        pytest.skip("fpcalc is required for the synthetic lossy parity proof")
    ffmpeg = codec.availability().ffmpeg
    assert ffmpeg is not None
    stage = tmp_path / f".lossy{target.suffix}"
    recipe = conversion_encoding(
        fingerprint_source,
        stage,
        ConversionSourceAudio(48_000, 2, 16, True),
        ConversionOptions(target),
    )
    encoded = run_streaming(
        with_exact_clock(ffmpeg, [ffmpeg, *recipe.arguments]),
        timeout=20,
        on_stdout=None,
        is_cancelled=None,
    )
    assert encoded.returncode == 0 and not encoded.stderr, encoded.stderr
    facts = codec.probe(stage, local_audio_only=True)
    source_pcm = decode_audio(
        fingerprint_source, ffmpeg=ffmpeg, sample_format="s32le", channels=2, sample_rate=48_000
    )
    result_pcm = decode_audio(
        stage,
        ffmpeg=ffmpeg,
        sample_format="s32le",
        channels=facts.channels,
        sample_rate=facts.sample_rate,
    )
    proof = verify_converted_audio(
        recipe.plan,
        facts,
        source_pcm,
        result_pcm,
        source_fingerprint=fingerprints.fingerprint(
            fingerprint_source, full_track=True
        ).fingerprint,
        output_fingerprint=fingerprints.fingerprint(stage, full_track=True).fingerprint,
    )

    assert proof.method == "duration_and_fingerprint"
    assert proof.fingerprint_bit_error_rate is not None


def test_real_full_track_fingerprint_includes_audio_beyond_the_default_limit(
    fingerprint_source: Path, tmp_path: Path
):
    fingerprints = ChromaprintAdapter()
    if not fingerprints.availability().available:
        pytest.skip("fpcalc is required to measure fingerprint coverage")
    long_source = tmp_path / "Extended synthetic arrangement.wav"
    with wave.open(str(fingerprint_source), "rb") as original:
        frames = original.readframes(original.getnframes())
        with wave.open(str(long_source), "wb") as audio:
            audio.setparams(original.getparams())
            for _ in range(11):
                audio.writeframesraw(frames)

    prefix = decompress_fingerprint(fingerprints.fingerprint(long_source).fingerprint)
    complete = decompress_fingerprint(
        fingerprints.fingerprint(long_source, full_track=True).fingerprint
    )
    assert prefix is not None and complete is not None
    assert len(complete.items) > len(prefix.items) + 75


@pytest.mark.parametrize("target", list(ConversionTarget))
def test_conversion_codec_proves_the_written_stage(
    fingerprint_source: Path, codec: FfmpegCodec, tmp_path: Path, target: ConversionTarget
) -> None:
    fingerprints = ChromaprintAdapter()
    if not target.lossless and not fingerprints.availability().available:
        pytest.skip("fpcalc is required for the synthetic lossy parity proof")
    converter = FormatConversionCodec(codec=codec, fingerprints=fingerprints)
    source_sha256 = hashlib.sha256(fingerprint_source.read_bytes()).hexdigest()
    stage = tmp_path / f".track{target.suffix}"
    options = ConversionOptions(target, sample_rate_cap_hz=44_100 if target.lossless else None)
    recipe = conversion_encoding(
        fingerprint_source,
        stage,
        ConversionSourceAudio(48_000, 2, 16, True),
        options,
        source_sha256=source_sha256,
    )
    converter.encode(recipe, input_path=fingerprint_source)
    proof = converter.verify(fingerprint_source, stage, recipe)

    if target.lossless:
        assert proof.method == "identical_transformed_pcm"
        assert (proof.source_frames, proof.output_frames) == (48_000 * 12, 44_100 * 12)
    else:
        assert proof.method == "duration_and_fingerprint"
        assert proof.fingerprint_bit_error_rate is not None


@pytest.mark.parametrize("gain_db", [None, 3.0])
@pytest.mark.parametrize("target", [target for target in ConversionTarget if target.lossless])
def test_a_fine_song_is_proven_in_24_bits_at_another_rate_also_where_it_clips(
    codec: FfmpegCodec, tmp_path: Path, target: ConversionTarget, gain_db: float | None
) -> None:
    source = write_tone(tmp_path / "fine.wav", 1, rate=96_000, bits=24, channels=2, level_db=0)
    converter = FormatConversionCodec(codec=codec, fingerprints=ChromaprintAdapter())
    stage = tmp_path / f".fine{target.suffix}"
    recipe = conversion_encoding(
        source,
        stage,
        converter.probe(source),
        ConversionOptions(target, sample_rate_cap_hz=48_000),
        source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
        gain_db=gain_db,
    )
    assert recipe.with_soxr is not None and "soxr" in "".join(recipe.with_soxr.arguments)
    converter.encode(recipe, input_path=source)
    if gain_db is None:
        proof = converter.verify(source, stage, recipe)
        assert (proof.method, proof.output_frames) == ("identical_transformed_pcm", 48_000)
    else:
        with pytest.raises(ConversionVerificationError, match="true peak"):
            converter.verify(source, stage, recipe)


def test_conversion_codec_refuses_an_occupied_stage(
    pcm_source: Path, codec: FfmpegCodec, tmp_path: Path
) -> None:
    stage = tmp_path / ".occupied.flac"
    stage.write_bytes(b"other file")
    recipe = conversion_encoding(
        pcm_source,
        stage,
        ConversionSourceAudio(48_000, 2, 16, True),
        ConversionOptions(ConversionTarget.FLAC),
    )
    with pytest.raises(LosslessCodecError):
        FormatConversionCodec(codec=codec, fingerprints=ChromaprintAdapter()).encode(
            recipe, input_path=pcm_source
        )
    assert stage.read_bytes() == b"other file"


@pytest.mark.parametrize("gain_db", [float("nan"), float("inf"), -120.001, 120.001, True])
def test_reencoding_rejects_gain_outside_the_finite_range(tmp_path: Path, gain_db: float) -> None:
    with pytest.raises(ConversionPlanningError, match="gain"):
        conversion_encoding(
            tmp_path / "source.wav",
            tmp_path / ".stage.flac",
            ConversionSourceAudio(48_000, 2, 16, True),
            ConversionOptions(ConversionTarget.FLAC),
            gain_db=gain_db,
        )


@pytest.mark.parametrize("target", [target for target in ConversionTarget if target.lossless])
def test_gain_is_quantized_once_and_matches_the_lossless_reference(
    pcm_source: Path, codec: FfmpegCodec, tmp_path: Path, target: ConversionTarget
) -> None:
    converter = FormatConversionCodec(codec=codec, fingerprints=ChromaprintAdapter())
    source = converter.probe(pcm_source)
    staged = tmp_path / f".gained{target.suffix}"
    options = ConversionOptions(target)
    recipe = conversion_encoding(pcm_source, staged, source, options, gain_db=6)
    assert recipe.plan.verification == "identical_transformed_pcm"
    assert recipe.reference_arguments is not None
    converter.encode(recipe, input_path=pcm_source)
    proof = converter.verify(pcm_source, staged, recipe)

    ffmpeg = codec.availability().ffmpeg
    assert ffmpeg is not None
    original = decode_audio(
        pcm_source, ffmpeg=ffmpeg, sample_format="s32le", channels=2, sample_rate=48_000
    )
    assert proof.output_pcm_sha256 != original.sha256
    assert proof.output_frames == proof.source_frames == 48_000
    # The loudest source channel peaks near 13000/32768 and 6 dB approximately doubles it.
    assert proof.output_true_peak_dbtp == pytest.approx(-2.03, abs=0.07)


def test_verified_gain_refuses_a_stage_if_the_encoder_skipped_the_adjustment(
    pcm_source: Path, codec: FfmpegCodec, tmp_path: Path
) -> None:
    converter = FormatConversionCodec(codec=codec, fingerprints=ChromaprintAdapter())
    source = converter.probe(pcm_source)
    staged = tmp_path / ".mismatch.flac"
    options = ConversionOptions(ConversionTarget.FLAC)
    converter.encode(
        conversion_encoding(pcm_source, staged, source, options), input_path=pcm_source
    )

    recipe = conversion_encoding(pcm_source, staged, source, options, gain_db=-6)
    with pytest.raises(ConversionVerificationError, match="PCM"):
        converter.verify(pcm_source, staged, recipe)


def test_lossy_reencode_with_gain_keeps_the_full_decode_and_fingerprint_proof(
    fingerprint_source: Path, codec: FfmpegCodec, tmp_path: Path
) -> None:
    fingerprints = ChromaprintAdapter()
    if not fingerprints.availability().available:
        pytest.skip("fpcalc is required for the synthetic lossy parity proof")
    converter = FormatConversionCodec(codec=codec, fingerprints=fingerprints)
    options = ConversionOptions(ConversionTarget.MP3)
    original = tmp_path / ".original.mp3"
    base = conversion_encoding(
        fingerprint_source, original, converter.probe(fingerprint_source), options
    )
    converter.encode(base, input_path=fingerprint_source)
    staged = tmp_path / ".gain.mp3"
    recipe = conversion_encoding(original, staged, converter.probe(original), options, gain_db=-3)
    converter.encode(recipe, input_path=original)
    proof = converter.verify(original, staged, recipe)

    assert proof.method == "duration_and_fingerprint"
    assert proof.fingerprint_bit_error_rate is not None
    assert proof.output_true_peak_dbtp is not None and proof.output_true_peak_dbtp < -1


def test_gain_proof_refuses_intersample_peaks_in_the_last_partial_meter_window(
    codec: FfmpegCodec, tmp_path: Path
) -> None:
    source = tmp_path / "Tail.wav"
    with wave.open(str(source), "wb") as audio:
        audio.setparams((1, 2, 48_000, 0, "NONE", "not compressed"))
        audio.writeframes(
            bytes(2 * 4_800) + struct.pack("<hhhh", 24_000, 24_000, -24_000, -24_000) * 64
        )

    converter = FormatConversionCodec(codec=codec, fingerprints=ChromaprintAdapter())
    staged = tmp_path / ".tail.wav"
    recipe = conversion_encoding(
        source,
        staged,
        converter.probe(source),
        ConversionOptions(ConversionTarget.WAV),
        gain_db=-0.25,
    )
    converter.encode(recipe, input_path=source)

    with pytest.raises(ConversionVerificationError, match="true peak"):
        converter.verify(source, staged, recipe)
