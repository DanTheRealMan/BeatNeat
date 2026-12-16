"""v0.7.21: ``low_bitrate`` judges the stream, not a bogus first frame.

Example: files with the v0.7.20 finding ``leading_frame_bitrate_mismatch`` (a 32 kbps
first MPEG frame in front of a normal ~180 kbps stream) also got the Attention finding
``low_bitrate`` ("Bitrate is 32 kbps"), because the header reports the first frame's bitrate. When
the leading-frame finding is present the bitrate is judged on the average of the frames after the
first one, the same average that finding computes.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from beatneat.application.audio_integrity import AudioIntegrityResult, inspect_audio_integrity
from beatneat.audio.id3_reader import EMPTY_ID3_METADATA, InspectionResult, TechnicalMetadata
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import InventoryRepository

# MPEG-1 Layer III, 44.1 kHz frame lengths by bitrate byte.
_LENGTHS = {0x10: 104, 0x50: 208, 0x70: 313, 0x90: 417, 0xB0: 626}


def _frame(bitrate_byte: int) -> bytes:
    """One frame: 0x10 = 32, 0x50 = 64, 0x70 = 96, 0x90 = 128, 0xB0 = 192 kbps."""

    header = bytes((0xFF, 0xFB, bitrate_byte, 0x00))
    return header + bytes(_LENGTHS[bitrate_byte] - len(header))


def _audit(tmp_path: Path, payload: bytes, *, header_kbps: int) -> AudioIntegrityResult:
    path = tmp_path / "audio.mp3"
    path.write_bytes(payload)
    identity = path.stat()
    session_factory = create_session_factory(create_database(tmp_path / "audit.sqlite3"))
    with session_factory() as session:
        record = InventoryRepository(session).upsert_discovered_file(
            path=path,
            size_bytes=identity.st_size,
            modified_time_ns=identity.st_mtime_ns,
            status="ok",
        )
        session.commit()
    return inspect_audio_integrity(
        replace(record, fingerprint_duration_seconds=None),
        inspector=lambda _path: InspectionResult(
            status="no_id3",
            metadata=EMPTY_ID3_METADATA,
            # Without a Xing/Info header the header bitrate is the first frame's.
            technical=TechnicalMetadata(180.0, header_kbps * 1000, 44_100, 2),
        ),
    )


def _findings(result: AudioIntegrityResult) -> dict[str, str]:
    return {finding.code: finding.summary for finding in result.findings}


@pytest.mark.parametrize("stream", [0xB0, 0x90, 0x70], ids=["192", "128", "96-boundary"])
def test_a_normal_stream_behind_a_bogus_first_frame_is_not_low_bitrate(
    tmp_path: Path, stream: int
) -> None:
    result = _audit(tmp_path, _frame(0x10) + _frame(stream) * 20, header_kbps=32)

    findings = _findings(result)
    assert "leading_frame_bitrate_mismatch" in findings
    assert "low_bitrate" not in findings
    assert result.state == "attention"


def test_a_low_stream_behind_a_bogus_first_frame_reports_the_stream_average(
    tmp_path: Path,
) -> None:
    result = _audit(tmp_path, _frame(0x10) + _frame(0x50) * 20, header_kbps=32)

    findings = _findings(result)
    assert "leading_frame_bitrate_mismatch" in findings
    assert findings["low_bitrate"].startswith("Bitrate is 64 kbps (the average of the frames")
    assert "32 kbps" not in findings["low_bitrate"]
    # The finding order is unchanged: the bitrate note comes before the leading-frame note.
    codes = [finding.code for finding in result.findings]
    assert codes.index("low_bitrate") < codes.index("leading_frame_bitrate_mismatch")


@pytest.mark.parametrize(
    ("payload", "header_kbps", "low"),
    [
        # No leading-frame finding: too few frames to judge the stream, so the header decides.
        (_frame(0x10) + _frame(0xB0) * 5, 32, True),
        # A steady low-bitrate stream without a bogus first frame.
        (_frame(0x50) * 20, 64, True),
        # A steady normal stream.
        (_frame(0xB0) * 20, 192, False),
    ],
    ids=["too-few-frames", "steady-64", "steady-192"],
)
def test_without_the_leading_frame_finding_the_header_bitrate_decides(
    tmp_path: Path, payload: bytes, header_kbps: int, low: bool
) -> None:
    findings = _findings(_audit(tmp_path, payload, header_kbps=header_kbps))

    assert "leading_frame_bitrate_mismatch" not in findings
    assert ("low_bitrate" in findings) is low
    if low:
        assert findings["low_bitrate"] == (f"Bitrate is {header_kbps} kbps; review audio quality.")
