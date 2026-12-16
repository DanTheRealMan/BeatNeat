"""0.8.37 part RP: the full-decode verification's verdicts (``domain/decode_verify``)."""

from __future__ import annotations

import pytest

from beatneat.domain.decode_verify import (
    DAMAGE_VERDICTS,
    SENSITIVITIES,
    THRESHOLDS,
    VERDICT_LABELS,
    VERDICTS,
    DecodeMeasurement,
    judgement_from_document,
    verdict,
)


def _decoded(**values: object) -> DecodeMeasurement:
    base: dict[str, object] = {
        "status": "decoded",
        "codec": "mp3",
        "header_seconds": 240.0,
        "decoded_seconds": 240.0,
    }
    base.update(values)
    return DecodeMeasurement(**base)  # type: ignore[arg-type]


def test_a_clean_decode_is_verified_under_every_sensitivity() -> None:
    for sensitivity in SENSITIVITIES:
        judged = verdict(_decoded(), sensitivity)
        assert judged.verdict == "verified" and judged.findings == ()
        assert judged.summary == "Verified"


@pytest.mark.parametrize(
    ("errors", "expected"),
    [
        (1, {"strict": "damaged", "standard": "attention", "lenient": "attention"}),
        (3, {"strict": "damaged", "standard": "attention", "lenient": "attention"}),
        (4, {"strict": "damaged", "standard": "damaged", "lenient": "attention"}),
        (400, {"strict": "damaged", "standard": "damaged", "lenient": "damaged"}),
    ],
)
def test_decoder_errors_are_damage_by_their_count_and_rate(
    errors: int, expected: dict[str, str]
) -> None:
    # A 4-minute track: 4 errors is one a minute (standard's line), 3 is below it.
    measurement = _decoded(decode_errors=errors)
    for sensitivity, wanted in expected.items():
        assert verdict(measurement, sensitivity).verdict == wanted, (errors, sensitivity)


def test_errors_a_minute_follow_the_decoded_length() -> None:
    short = _decoded(header_seconds=30.0, decoded_seconds=30.0, decode_errors=3)
    assert short.errors_per_minute == 6.0
    assert verdict(short, "standard").verdict == "damaged"
    long_set = _decoded(header_seconds=3_600.0, decoded_seconds=3_600.0, decode_errors=30)
    assert long_set.errors_per_minute == 0.5
    assert verdict(long_set, "standard").verdict == "attention"


def test_an_md5_mismatch_is_always_damage() -> None:
    measurement = _decoded(codec="flac", md5="mismatch")
    for sensitivity in SENSITIVITIES:
        judged = verdict(measurement, sensitivity)
        assert judged.verdict == "damaged"
        assert "MD5" in judged.findings[0].text


def test_a_short_decode_is_damage_unless_the_header_is_known_wrong() -> None:
    measurement = _decoded(header_seconds=240.0, decoded_seconds=180.0)
    assert measurement.short_seconds == 60.0
    assert verdict(measurement, "standard").verdict == "damaged"
    assert verdict(measurement, "lenient").verdict == "damaged"
    excused = verdict(measurement, "standard", header_wrong=True)
    assert excused.verdict == "attention"
    assert "Repair duration header" in excused.findings[0].text
    slightly = _decoded(header_seconds=240.0, decoded_seconds=238.5)
    assert verdict(slightly, "standard").verdict == "attention"
    assert verdict(slightly, "strict").verdict == "damaged"
    # A truncated final frame (8-26 ms) is far below a second: nothing to say.
    assert verdict(_decoded(decoded_seconds=239.98), "strict").verdict == "verified"


def test_zero_runs_and_dropouts() -> None:
    one_run = _decoded(zero_runs=1, longest_zero_run_ms=30)
    assert verdict(one_run, "strict").verdict == "damaged"
    assert verdict(one_run, "standard").verdict == "attention"
    many = _decoded(zero_runs=12, longest_zero_run_ms=260)
    assert verdict(many, "lenient").verdict == "damaged"
    assert "260 ms" in verdict(many, "lenient").findings[0].text
    dropouts = _decoded(dropouts=5)
    for sensitivity in SENSITIVITIES:
        assert verdict(dropouts, sensitivity).verdict == "attention"


def test_undecodable_and_decoder_missing() -> None:
    undecodable = DecodeMeasurement(status="undecodable", error="no audio decoded (exit 1)")
    judged = verdict(undecodable)
    assert judged.verdict == "undecodable" and judged.verdict in DAMAGE_VERDICTS
    assert "no audio decoded" in judged.findings[0].text
    missing = verdict(DecodeMeasurement(status="decoder_missing"))
    assert missing.verdict == "decoder_missing" and missing.verdict not in DAMAGE_VERDICTS


def test_measurements_and_judgements_round_trip_their_documents() -> None:
    measurement = _decoded(
        codec="flac",
        md5="mismatch",
        decode_errors=7,
        decode_warnings=2,
        error_messages=("flac: invalid residual",),
        zero_runs=2,
        longest_zero_run_ms=40,
        dropouts=1,
        sample_rate=44_100,
        channels=2,
        seconds=1.25,
    )
    assert DecodeMeasurement.from_document(measurement.document()) == measurement
    judged = verdict(measurement, "standard")
    stored = judgement_from_document(
        [finding.document() for finding in judged.findings], judged.verdict
    )
    assert stored == judged
    with pytest.raises(ValueError):
        DecodeMeasurement.from_document({"status": "nonsense"})


def test_every_verdict_has_a_label_and_every_sensitivity_thresholds() -> None:
    assert set(VERDICT_LABELS) == set(VERDICTS)
    assert set(THRESHOLDS) == set(SENSITIVITIES)
    assert (
        THRESHOLDS["strict"].damage_errors
        < THRESHOLDS["standard"].damage_errors
        < THRESHOLDS["lenient"].damage_errors
    )
