"""The damaged-source rule (0.7.40): one definition for Library, Review and Full Auto."""

import json

import pytest

from beatneat.domain.source_damage import (
    DAMAGED_SOURCE_GUIDANCE,
    NON_DAMAGE_FAIL_CODES,
    SOURCE_INTEGRITY_LABELS,
    audit_findings,
    classify_source_integrity,
    damage_codes,
    damaged_source,
    plain_finding_text,
)


def _document(*findings: tuple[str, str, str]) -> str:
    return json.dumps(
        [
            {"code": code, "severity": severity, "summary": summary}
            for code, severity, summary in findings
        ],
        separators=(",", ":"),
        sort_keys=True,
    )


TRUNCATED = ("truncated_final_frame", "fail", "A final MPEG frame header declares bytes beyond.")
LOW = ("low_bitrate", "attention", "Bitrate is 32 kbps; review audio quality.")
SHORT = ("very_short_audio", "attention", "Audio duration is only 1.9 seconds.")
MP4 = (
    "mp4_structure_invalid",
    "fail",
    "The MP4 container or its media-data payload is structurally invalid.",
)


@pytest.mark.parametrize(
    ("findings", "expected"),
    [
        # Finding mixes seen among Various Artists failures.
        ((LOW, MP4), "damaged"),
        ((MP4,), "damaged"),
        ((("bitrate_missing", "fail", "Audio bitrate is unavailable."), MP4), "damaged"),
        (
            (
                ("mpeg_header_missing", "fail", "No consecutive MPEG Layer III audio frames."),
                ("tail_unconfirmed", "attention", "The bounded tail sample did not confirm."),
            ),
            "damaged",
        ),
        (
            (
                ("fingerprint_duration_mismatch", "fail", "differ by 1200.9 seconds (199.0%)."),
                LOW,
            ),
            "damaged",
        ),
        # A truncated final frame stays repairable whatever attention notes come with it.
        ((TRUNCATED,), "repairable"),
        ((TRUNCATED, SHORT), "repairable"),
        (
            (LOW, TRUNCATED, ("unusual_sample_rate", "attention", "Sample rate is 22.1 kHz.")),
            "repairable",
        ),
        (
            (
                ("leading_frame_bitrate_mismatch", "attention", "The first MPEG frame ..."),
                TRUNCATED,
            ),
            "repairable",
        ),
        # A truncated frame next to a real damage finding is damaged.
        ((TRUNCATED, ("fingerprint_duration_mismatch", "fail", "differ by 52.1 s")), "damaged"),
        # Findings that only say the audit could not judge the current bytes.
        ((("stale_inventory", "fail", "The file changed since inventory."),), "fail"),
        ((("unavailable", "fail", "The file is unavailable for audit."),), "fail"),
        ((("changed_during_audit", "fail", "The file changed while audited."),), "fail"),
        # An unknown future fail code counts as damage (fail closed).
        ((("future_damage", "fail", "Something new."),), "damaged"),
    ],
)
def test_failed_audits_are_damaged_repairable_or_incomplete(
    findings: tuple[tuple[str, str, str], ...], expected: str
) -> None:
    damage = classify_source_integrity("fail", _document(*findings))

    assert damage.classification == expected
    assert damage.damaged is (expected == "damaged")
    assert damaged_source("fail", _document(*findings)) is (expected == "damaged")
    assert damage.label == SOURCE_INTEGRITY_LABELS[expected]
    assert (damage.summary is not None) is (expected == "damaged")


def test_only_a_failed_audit_can_be_damaged() -> None:
    document = _document(MP4)

    assert classify_source_integrity("attention", _document(SHORT)).classification == "attention"
    assert classify_source_integrity("pass", "[]").classification == "pass"
    assert classify_source_integrity("not_checked", None).classification == "not_checked"
    assert classify_source_integrity(None, document).classification == "not_checked"
    # A fail state with nothing readable is not called damaged.
    assert classify_source_integrity("fail", "{not json").classification == "fail"
    assert classify_source_integrity("fail", json.dumps({"code": "x"})).classification == "fail"
    assert classify_source_integrity("fail", json.dumps(["x", 1])).classification == "fail"


def test_labels_distinguish_damaged_from_repairable() -> None:
    assert SOURCE_INTEGRITY_LABELS["damaged"] == "Damaged (manual review)"
    assert SOURCE_INTEGRITY_LABELS["repairable"] == "Repairable (lossless repair)"
    assert "truncated_final_frame" in NON_DAMAGE_FAIL_CODES
    assert "doesn't write to a damaged file automatically" in DAMAGED_SOURCE_GUIDANCE
    assert "Replace this file with a good copy" in DAMAGED_SOURCE_GUIDANCE


def test_plain_language_lists_damage_first_with_stored_numbers() -> None:
    damage = classify_source_integrity(
        "fail",
        _document(
            LOW,
            ("unusual_sample_rate", "attention", "Sample rate is 22.1 kHz."),
            ("mpeg_header_missing", "fail", "No consecutive MPEG Layer III audio frames."),
            ("tail_unconfirmed", "attention", "The bounded tail sample did not confirm."),
        ),
    )

    assert damage.findings == (
        "No MPEG audio header found near the start of the file.",
        "Bit rate 32 kb/s is below the 96 kb/s minimum.",
        "Unusual sample rate 22.1 kHz (expected 32, 44.1 or 48 kHz).",
        "The end of the audio could not be confirmed as MPEG audio.",
    )
    assert damage.summary == " ".join(damage.findings)


def test_plain_text_keeps_new_mp4_summaries_and_falls_back_safely() -> None:
    truncated = (
        "The MP4 container is truncated: its media-data ('mdat') box declares 9,692,164 bytes "
        "but only 3,521,104 are present (36%); the file is an incomplete copy or download."
    )
    video = "Not an audio-only file: an MP4 video track (H.264) was found."

    assert plain_finding_text("mp4_structure_invalid", truncated) == truncated
    assert plain_finding_text("mp4_structure_invalid", MP4[2]).startswith(
        "The MP4 container is damaged"
    )
    assert plain_finding_text("mp4_contains_video", video) == video
    assert plain_finding_text("mp4_contains_video", "").startswith("Not an audio-only file")
    assert plain_finding_text("very_short_audio", SHORT[2]) == "Only 1.9 seconds of audio."
    assert plain_finding_text("low_bitrate", "no number") == (
        "The bit rate is below the 96 kb/s minimum."
    )
    # 95.6 kb/s is stored rounded as "96 kbps".
    assert plain_finding_text("low_bitrate", "Bitrate is 96 kbps; review audio quality.") == (
        "The bit rate is below the 96 kb/s minimum."
    )
    assert plain_finding_text(
        "fingerprint_duration_mismatch",
        "Parsed and fingerprint durations differ by 1200.9 seconds (199.0%).",
    ) == (
        "The playing time the file claims differs from the audio actually decoded by "
        "1200.9 s (199.0%)."
    )
    assert plain_finding_text("brand_new_code", "  Stored   text. ") == "Stored text."
    assert plain_finding_text("brand_new_code") == "Audit finding brand new code."


def test_findings_parser_ignores_malformed_entries() -> None:
    decoded = [
        {"code": "bitrate_missing", "severity": "fail", "summary": "x"},
        {"code": 3, "severity": "fail"},
        "text",
        {"code": "low_bitrate", "severity": "attention"},
    ]

    assert audit_findings(decoded) == (
        ("bitrate_missing", "fail", "x"),
        ("low_bitrate", "attention", ""),
    )
    assert audit_findings(None) == ()
    assert damage_codes(audit_findings(decoded)) == ("bitrate_missing",)
