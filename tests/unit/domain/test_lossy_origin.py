from dataclasses import replace

import pytest

from beatneat.domain.audio_quality import DecodedFacts, HeaderFacts, QualityProfile
from beatneat.domain.lossy_origin import assess_origin

_HEADER = HeaderFacts(codec="flac", lossless=True, sample_rate=44_100, bits_per_sample=24)
_SIGNAL = DecodedFacts(
    seconds=45.0,
    cutoff_hz=21_200,
    cutoff_sharpness_db=30,
    effective_bits=24,
    rms_dbfs=-18.0,
)


@pytest.mark.parametrize(
    ("header", "signal", "verdict"),
    [
        (_HEADER, _SIGNAL, "genuine_lossless"),
        (_HEADER, replace(_SIGNAL, cutoff_hz=16_000), "probably_lossy_origin"),
        (replace(_HEADER, sample_rate=96_000), _SIGNAL, "upsampled"),
        (_HEADER, replace(_SIGNAL, effective_bits=16), "padded_bit_depth"),
        (_HEADER, replace(_SIGNAL, cutoff_hz=16_000, cutoff_sharpness_db=1), "uncertain"),
        (_HEADER, replace(_SIGNAL, decode_errors=2), "uncertain"),
    ],
)
def test_origin_verdicts_follow_measured_evidence(
    header: HeaderFacts, signal: DecodedFacts, verdict: str
) -> None:
    result = assess_origin(QualityProfile(header, signal, status="analysed"), "balanced")
    assert result.verdict == verdict
    assert result.cutoff_hz == signal.cutoff_hz


def test_soft_or_brief_signals_and_disabled_transcode_check_do_not_claim_origin() -> None:
    signal = replace(_SIGNAL, cutoff_hz=17_000)
    profile = QualityProfile(_HEADER, signal, status="analysed")
    assert assess_origin(profile, "off").verdict == "uncertain"
    assert (
        assess_origin(replace(profile, decoded=replace(signal, seconds=0.5)), "balanced").verdict
        == "uncertain"
    )
