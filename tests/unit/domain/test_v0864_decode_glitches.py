"""0.8.64: the Full decode check's warnings by kind, Plays with glitches, and which earlier results
are due again (``domain/decode_verify``; ``audio/quality_analysis.message_kind``).

Measured on the Library (2026-11-29): every warning the check counts is ffmpeg's overread note, an
old encoder's short Huffman part, spread evenly through each such file and never at damage; a file
that audibly skipped had the warnings of its intact copy and none of its own. Its frames were
missing in 351 places, which the stream check finds. Pure rules; no decoder.
"""

from __future__ import annotations

import pytest

from beatneat.audio.quality_analysis import WARNING_OVERREAD, message_kind
from beatneat.domain.decode_verify import (
    CURRENT_VERSIONS,
    EARLIER_VERSION,
    GLITCH_CODE,
    GLITCH_LABEL,
    MAX_BREAK_SECONDS,
    VERIFY_VERSION,
    DecodeMeasurement,
    clock,
    due_for_glitch_check,
    glitch_text,
    has_glitches,
    verdict,
)


def _decoded(**values: object) -> DecodeMeasurement:
    base: dict[str, object] = {
        "status": "decoded",
        "codec": "mp3",
        "header_seconds": 388.1,
        "decoded_seconds": 388.1,
    }
    base.update(values)
    return DecodeMeasurement(**base)  # type: ignore[arg-type]


def test_the_versions() -> None:
    assert VERIFY_VERSION == "decode-verify-v3" and EARLIER_VERSION == "decode-verify-v1"
    assert CURRENT_VERSIONS == (VERIFY_VERSION, "decode-verify-v2", EARLIER_VERSION)
    assert DecodeMeasurement(status="decoded").version == VERIFY_VERSION
    assert GLITCH_LABEL == "Plays with glitches"


def test_heavy_warnings_alone_are_no_finding() -> None:
    # The damaged Genesis copy and its intact copy: about 12 overreads a second each.
    measurement = _decoded(decode_warnings=4_726, warning_kinds={"overread": 4_726})
    for sensitivity in ("strict", "standard", "lenient"):
        assert verdict(measurement, sensitivity).verdict == "verified"


def test_many_stream_breaks_play_with_glitches_saying_where() -> None:
    breaks = (2.612, 4.023, 4.754, 6.008, 6.818)
    measurement = _decoded(stream_frames=14_858, stream_breaks=130, stream_break_seconds=breaks)
    assert measurement.glitches
    for sensitivity in ("strict", "standard", "lenient"):
        judged = verdict(measurement, sensitivity)
        assert judged.verdict == "attention" and has_glitches(judged)
        (finding,) = judged.findings
        assert finding.code == GLITCH_CODE and finding.severity == "attention"
        assert finding.text == (
            "plays with glitches (the music jumps at 130 places where MPEG frames are missing or "
            "damaged: 0:02, 0:04, 0:04 and 127 more)"
        )
    assert verdict(measurement).summary.startswith("Worth a look: plays with glitches")


def test_glitches_beside_damage_keep_the_damage_verdict() -> None:
    measurement = _decoded(decode_errors=40, stream_breaks=34, stream_break_seconds=(0.3,))
    judged = verdict(measurement)
    assert judged.verdict == "damaged" and has_glitches(judged)
    assert [finding.code for finding in judged.findings] == ["decoder_errors", GLITCH_CODE]


@pytest.mark.parametrize(
    ("breaks", "seconds", "glitches"),
    [
        (2, 120.0, False),  # below the count: an encoder join, a bad first frame
        (3, 120.0, True),
        (3, 3_600.0, False),  # three joins in an hour's mix: below the rate
        (34, 134.7, True),  # the sample's second damaged file
        (0, 120.0, False),
    ],
)
def test_the_threshold(breaks: int, seconds: float, glitches: bool) -> None:
    measurement = _decoded(header_seconds=seconds, decoded_seconds=seconds, stream_breaks=breaks)
    assert measurement.glitches is glitches
    assert has_glitches(verdict(measurement)) is glitches


def test_a_file_never_stream_checked_has_no_glitch_finding() -> None:
    assert not _decoded(stream_breaks=None).glitches
    assert verdict(_decoded(codec="flac")).verdict == "verified"


def test_the_document_keeps_the_kinds_and_the_breaks() -> None:
    measurement = _decoded(
        decode_warnings=12,
        decode_errors=2,
        warning_kinds={"overread": 12},
        error_kinds={"crc_mismatch": 2},
        stream_frames=500,
        stream_breaks=4,
        stream_break_seconds=tuple(float(index) for index in range(30)),
    )
    document = measurement.document()
    assert document["warning_kinds"] == {"overread": 12}
    assert document["error_kinds"] == {"crc_mismatch": 2}
    assert document["stream_frames"] == 500 and document["stream_breaks"] == 4
    assert len(document["stream_break_seconds"]) == MAX_BREAK_SECONDS
    again = DecodeMeasurement.from_document(document)
    assert again.warning_kinds == {"overread": 12} and again.error_kinds == {"crc_mismatch": 2}
    assert again.stream_breaks == 4 and len(again.stream_break_seconds) == MAX_BREAK_SECONDS


def test_an_earlier_document_reads_as_never_stream_checked() -> None:
    earlier = {
        "channels": 2,
        "codec": "mp3",
        "decode_errors": 0,
        "decode_warnings": 4726,
        "decoded_seconds": 388.127,
        "dropouts": 0,
        "error": None,
        "error_messages": [],
        "errors_per_minute": 0.0,
        "header_seconds": 388.137,
        "longest_zero_run_ms": 0,
        "md5": "not_flac",
        "sample_rate": 44100,
        "seconds": 1.453,
        "short_seconds": 0.01,
        "status": "decoded",
        "version": "decode-verify-v1",
        "zero_runs": 0,
    }
    measurement = DecodeMeasurement.from_document(earlier)
    assert measurement.version == EARLIER_VERSION
    assert measurement.stream_breaks is None and measurement.warning_kinds == {}
    assert due_for_glitch_check(measurement.version, measurement)
    unversioned = {key: value for key, value in earlier.items() if key != "version"}
    assert DecodeMeasurement.from_document(unversioned).version == EARLIER_VERSION
    # Junk where the kinds and breaks go is no kind and no break.
    junk = {**earlier, "warning_kinds": ["overread"], "stream_breaks": True}
    measured = DecodeMeasurement.from_document(junk)
    assert measured.warning_kinds == {} and measured.stream_breaks is None


def test_which_results_are_due_again() -> None:
    warned = _decoded(decode_warnings=1)
    assert due_for_glitch_check(EARLIER_VERSION, warned)
    assert not due_for_glitch_check(VERIFY_VERSION, warned)  # already stream-checked
    assert not due_for_glitch_check(EARLIER_VERSION, _decoded(decode_warnings=0))
    assert not due_for_glitch_check(EARLIER_VERSION, _decoded(decode_warnings=9, codec="flac"))
    undecodable = DecodeMeasurement(status="undecodable", codec="mp3", decode_warnings=9)
    assert not due_for_glitch_check(EARLIER_VERSION, undecodable)


def test_positions_read_as_a_player_shows_them() -> None:
    assert clock(0.31) == "0:00" and clock(65.9) == "1:05" and clock(3_729.0) == "1:02:09"
    one = _decoded(stream_breaks=1, stream_break_seconds=(61.0,))
    assert glitch_text(one).endswith("at 1 place where MPEG frames are missing or damaged: 1:01)")


@pytest.mark.parametrize(
    ("message", "warning", "kind"),
    [
        ("overread, skip -5 enddists: -2 -2", True, WARNING_OVERREAD),
        ("CRC mismatch 5A7E!", False, "crc_mismatch"),
        ("Header missing", False, "header_missing"),
        ("invalid new backstep -1", False, "invalid_backstep"),
        ("big_values too big", False, "big_values"),
        ("invalid block type", False, "invalid_block_type"),
        ("Error while decoding stream #0:0: Invalid data found", False, "decode_failed"),
        ("something new", False, "other"),
    ],
)
def test_message_kinds(message: str, warning: bool, kind: str) -> None:
    assert message_kind(message, warning=warning) == kind


def test_empty_checksums_do_not_count_as_decoder_errors() -> None:
    from beatneat.domain.decode_verify import CRC_PLACEHOLDER_SHARE

    # The Billboard copy: every one of 9,984 frames stores 0x0000; ffmpeg reports 9,986.
    empty = _decoded(
        decode_errors=9_986,
        error_kinds={"crc_mismatch": 9_986},
        crc_frames=9_984,
        crc_placeholders=9_984,
        stream_state="checked",
        stream_unwalked_headers=0,
    )
    assert empty.empty_checksums and empty.counted_errors == 0
    assert verdict(empty, "strict").verdict == "verified"
    # A bad last frame besides: one error, worth a look as for any file.
    tail = _decoded(
        decode_errors=7_041,
        error_kinds={"crc_mismatch": 7_040, "header_missing": 1},
        crc_frames=7_038,
        crc_placeholders=7_038,
        stream_state="checked",
        stream_unwalked_headers=0,
    )
    judged = verdict(tail)
    assert judged.verdict == "attention" and tail.counted_errors == 1
    assert judged.findings[0].text == (
        "1 decoder error (0.15 a minute) while decoding (not counting the checksums the encoder "
        "left empty)"
    )
    # Right checksums but in a few frames: a bit error the checksum caught is damage.
    hit = _decoded(
        decode_errors=27,
        error_kinds={"crc_mismatch": 17, "big_values": 4, "other": 6},
        crc_frames=7_508,
        crc_wrong=17,
        stream_state="checked",
        stream_unwalked_headers=0,
    )
    assert not hit.empty_checksums and verdict(hit).verdict == "damaged"
    # Not quite every frame empty: below the share, everything counts.
    frames = 1_000
    some = _decoded(
        decode_errors=900,
        error_kinds={"crc_mismatch": 900},
        crc_frames=frames,
        crc_placeholders=int(frames * CRC_PLACEHOLDER_SHARE) - 1,
        stream_state="checked",
        stream_unwalked_headers=0,
    )
    assert not some.empty_checksums and verdict(some).verdict == "damaged"
    # Too few protected frames to judge.
    few = _decoded(crc_frames=5, crc_placeholders=5, stream_state="checked")
    assert not few.empty_checksums


def test_results_never_studied_with_crc_errors_are_due_again() -> None:
    from beatneat.domain.decode_verify import due_again, due_for_crc_check

    earlier = DecodeMeasurement.from_document(
        {
            "status": "decoded",
            "codec": "mp3",
            "decode_errors": 9_986,
            "decode_warnings": 0,
            "error_messages": ["mp3float: CRC mismatch 3776!"],
            "version": EARLIER_VERSION,
        }
    )
    assert not earlier.crc_studied and due_for_crc_check(earlier)
    assert due_again(EARLIER_VERSION, earlier)
    # A current document without the study (a build before it) is due too, by its kinds.
    current = DecodeMeasurement.from_document(
        {"status": "decoded", "codec": "mp3", "error_kinds": {"crc_mismatch": 3}}
    )
    assert due_for_crc_check(current)
    studied = _decoded(error_kinds={"crc_mismatch": 3}, crc_frames=None)
    assert studied.crc_studied and not due_for_crc_check(studied)
    assert not due_for_crc_check(
        DecodeMeasurement.from_document({"status": "decoded", "codec": "mp3"})
    )
    again = DecodeMeasurement.from_document(studied.document())
    assert again.crc_studied and again.crc_frames is None
