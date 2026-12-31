from __future__ import annotations

from dataclasses import replace

import pytest

from beatneat.audio.decoded_audio import DecodedAudio
from beatneat.audio.format_conversion_verification import (
    ConversionVerificationError,
    verify_converted_audio,
)
from beatneat.audio.lossless_codec import AudioStreamFacts
from beatneat.domain.chromaprint import compress_fingerprint
from beatneat.domain.format_conversion import (
    ConversionOptions,
    ConversionSourceAudio,
    ConversionTarget,
    plan_conversion_audio,
)


def _pcm(*, frames: int = 480_000, rate: int = 48_000, sha: str = "a") -> DecodedAudio:
    return DecodedAudio(sha * 64, sha * 32, frames * 8, 2, 4, rate, 0, (), 0)


WAV = AudioStreamFacts("pcm_s16le", "s16", 48_000, 2, 16, 10, "wav")
MP3 = AudioStreamFacts("mp3", "fltp", 48_000, 2, None, 10, "mp3")
SOURCE = ConversionSourceAudio(48_000, 2, 16, True)


def test_lossless_requires_exact_sha256_and_sample_count_after_full_decode():
    plan = plan_conversion_audio(SOURCE, ConversionOptions(ConversionTarget.WAV))
    evidence = verify_converted_audio(plan, WAV, _pcm(), _pcm())
    assert evidence.method == "identical_pcm"
    assert evidence.source_frames == evidence.output_frames == 480_000
    with pytest.raises(ConversionVerificationError, match="PCM"):
        verify_converted_audio(plan, WAV, _pcm(), _pcm(sha="b"))
    with pytest.raises(ConversionVerificationError, match="PCM"):
        verify_converted_audio(plan, WAV, _pcm(), _pcm(frames=479_999))
    with pytest.raises(ConversionVerificationError, match="decode"):
        verify_converted_audio(plan, WAV, _pcm(), replace(_pcm(), error_lines=1))


def test_lossless_uses_the_exact_capped_reference_and_refuses_the_wrong_container_depth():
    plan = plan_conversion_audio(
        SOURCE,
        ConversionOptions(ConversionTarget.WAV, sample_rate_cap_hz=44_100, sample_bits_cap=8),
    )
    output = AudioStreamFacts("pcm_u8", "u8", 44_100, 2, 8, 10, "wav")
    capped = _pcm(frames=441_000, rate=44_100, sha="b")

    assert (
        verify_converted_audio(plan, output, capped, capped).method == "identical_transformed_pcm"
    )
    with pytest.raises(ConversionVerificationError, match="rate"):
        verify_converted_audio(plan, output, _pcm(), capped)
    with pytest.raises(ConversionVerificationError, match="depth"):
        verify_converted_audio(plan, replace(output, bits_per_sample=16), capped, capped)


def test_lossy_requires_both_decoded_duration_and_diverse_matching_fingerprints():
    plan = plan_conversion_audio(SOURCE, ConversionOptions(ConversionTarget.MP3))
    items = tuple(((index + 71) * 2_654_435_761) & 0xFFFFFFFF for index in range(65))
    source = compress_fingerprint(items)
    nearby = compress_fingerprint(tuple(item ^ 16 for item in items))
    unrelated = compress_fingerprint(tuple(item ^ 0xFFFFFFFF for item in items))

    result = verify_converted_audio(
        plan, MP3, _pcm(), _pcm(sha="b"), source_fingerprint=source, output_fingerprint=nearby
    )
    assert result.method == "duration_and_fingerprint"
    assert result.fingerprint_bit_error_rate == 0.0312
    with pytest.raises(ConversionVerificationError, match="too short or too steady"):
        verify_converted_audio(
            plan,
            MP3,
            _pcm(frames=48_000 * 310),
            _pcm(frames=48_000 * 310),
            source_fingerprint=source,
            output_fingerprint=nearby,
        )
    with pytest.raises(ConversionVerificationError, match="duration"):
        verify_converted_audio(
            plan,
            MP3,
            _pcm(),
            _pcm(frames=440_000),
            source_fingerprint=source,
            output_fingerprint=nearby,
        )
    with pytest.raises(ConversionVerificationError, match="fingerprint"):
        verify_converted_audio(
            plan, MP3, _pcm(), _pcm(), source_fingerprint=source, output_fingerprint=unrelated
        )
    quiet = compress_fingerprint((0,) * 65)
    with pytest.raises(ConversionVerificationError, match="too short or too steady"):
        verify_converted_audio(
            plan, MP3, _pcm(), _pcm(), source_fingerprint=quiet, output_fingerprint=quiet
        )
