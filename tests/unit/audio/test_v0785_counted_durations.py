"""0.7.85: the length of an MP3 whose header gives only an estimate is counted from its frames.

Example (an "Unknown Album" review): most of 135 MP3s are variable-bitrate files
without a Xing/VBRI frame count, so Mutagen's length (and fpcalc's) is the stream's bytes at the
first frame's bitrate: Cathy Dennis "Touch Me (All Night Long)" read 19:51 and decodes to 4:03,
Mariah Carey "I Don't Wanna Cry" 23:29 for 4:48, Uncle Kracker "Follow Me" 2:23 for 3:34. The
frame count of ``audio/mpeg_duration`` matched ffmpeg's decoded length on every one of the 87
files still at their path. Synthetic MPEG-1 Layer III streams (all-zero frame bodies); no network.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from mutagen import id3

from beatneat.application import audio_integrity as integrity
from beatneat.audio.media import inspect_media
from beatneat.audio.mpeg_duration import (
    count_frames,
    measure_mpeg_duration,
    parse_frame_header,
    read_vbr_header,
)
from beatneat.domain.duration import (
    counted_duration_differs,
    effective_local_duration,
    header_duration_note,
    review_duration_comparison,
)
from beatneat.domain.library import metadata_inspection_current
from beatneat.domain.source_damage import classify_source_integrity

_RATES = (32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)
_SAMPLES = 1152
_RATE = 44_100


def _frame(kbps: int, *, body: bytes = b"") -> bytes:
    header = bytes([0xFF, 0xFB, (_RATES.index(kbps) + 1) << 4, 0x04])
    length = 144 * kbps * 1000 // _RATE
    payload = (body + b"\x00" * length)[: length - 4]
    return header + payload


def _xing_frame(kbps: int, *, frames: int, byte_count: int) -> bytes:
    # MPEG-1 stereo: the Xing header follows 32 bytes of side information.
    body = b"\x00" * 32 + b"Xing" + (3).to_bytes(4, "big")
    body += frames.to_bytes(4, "big") + byte_count.to_bytes(4, "big")
    return _frame(kbps, body=body)


def _seconds(frames: int) -> float:
    return frames * _SAMPLES / _RATE


def _write(path: Path, audio: bytes, *, title: str = "Touch Me (All Night Long)") -> Path:
    path.write_bytes(audio)
    tag = cast(Any, id3.ID3)()
    tag.add(cast(Any, id3.TIT2)(encoding=3, text=[title]))
    tag.add(cast(Any, id3.TPE1)(encoding=3, text=["Cathy Dennis"]))
    tag.save(path, v2_version=3)
    return path


def _vbr(frames: int = 3_000) -> bytes:
    """A variable-bitrate stream without a frame count: 32 kbps first, then 128-192 kbps."""

    rates = (128, 160, 192, 160)
    return _frame(32) + b"".join(_frame(rates[index % 4]) for index in range(frames - 1))


def test_frame_headers_and_vbr_headers_are_read() -> None:
    header = parse_frame_header(_frame(128))
    assert header is not None and header.kbps == 128 and header.sample_rate == 44_100
    assert header.samples == 1152 and header.length == 417
    assert parse_frame_header(b"\xff\xfb\xf0\x04") is None  # bitrate index 15
    assert parse_frame_header(b"ID3\x03") is None
    xing = _xing_frame(128, frames=99, byte_count=12_345)
    first = parse_frame_header(xing)
    assert first is not None
    vbr = read_vbr_header(xing, first)
    assert vbr is not None and (vbr.kind, vbr.frames, vbr.bytes) == ("Xing", 99, 12_345)
    assert read_vbr_header(_frame(128), header) is None


def test_a_vbr_stream_without_a_frame_count_is_counted(tmp_path: Path) -> None:
    path = _write(tmp_path / "Cathy Dennis - Touch Me.mp3", _vbr(3_000))

    technical = inspect_media(path).technical

    # Mutagen's estimate: every byte at the first frame's 32 kbps (several times too long).
    assert technical.header_duration_seconds is not None
    assert technical.header_duration_seconds > 4 * _seconds(3_000)
    assert technical.duration_seconds == pytest.approx(_seconds(3_000), abs=0.05)
    assert technical.bitrate is not None and 128_000 < technical.bitrate < 192_000
    record = inspect_media(path).to_record()
    assert record["header_duration_seconds"] == technical.header_duration_seconds


def test_a_constant_bitrate_stream_keeps_its_header_length(tmp_path: Path) -> None:
    path = _write(tmp_path / "cbr.mp3", b"".join(_frame(128) for _ in range(2_000)))
    technical = inspect_media(path).technical
    assert technical.header_duration_seconds is None
    # The synthetic frames carry no padding, so the header's estimate is a hair short.
    assert technical.duration_seconds == pytest.approx(_seconds(2_000), abs=0.2)


def test_a_bogus_first_frame_in_front_of_a_constant_stream_is_counted(tmp_path: Path) -> None:
    """Example ("Danger"): a 32 kbps first frame in front of a constant 192 kbps stream."""

    audio = _frame(32) + b"".join(_frame(192) for _ in range(2_000))
    path = _write(tmp_path / "danger.mp3", audio)
    technical = inspect_media(path).technical
    assert technical.header_duration_seconds is not None
    assert technical.duration_seconds == pytest.approx(_seconds(2_001), abs=0.05)


def test_a_xing_header_is_trusted_unless_its_byte_count_is_not_the_streams(
    tmp_path: Path,
) -> None:
    frames = b"".join(_frame(160 if index % 2 else 128) for index in range(1_500))
    honest = _xing_frame(128, frames=1_500, byte_count=len(frames) + 417)
    path = _write(tmp_path / "xing.mp3", honest + frames)
    technical = inspect_media(path).technical
    assert technical.header_duration_seconds is None
    assert technical.duration_seconds == pytest.approx(_seconds(1_500), abs=0.1)
    # A file joined after encoding: the header names 1,500 frames, the stream holds 3,000.
    joined = _write(tmp_path / "joined.mp3", honest + frames + frames)
    technical = inspect_media(joined).technical
    assert technical.header_duration_seconds == pytest.approx(_seconds(1_500), abs=0.1)
    assert technical.duration_seconds == pytest.approx(_seconds(3_000), abs=0.1)


def test_junk_between_frames_is_skipped_and_a_variation_after_the_head_is_found(
    tmp_path: Path,
) -> None:
    # 200 KB of a constant 128 kbps head (beyond the 512 KB sample is the change), junk, then a
    # 64 kbps tail: the head alone looks constant.
    head = b"".join(_frame(128) for _ in range(1_400))
    junk = bytes(range(256)) * 8
    tail = b"".join(_frame(64) for _ in range(1_000))
    path = _write(tmp_path / "joined-parts.mp3", head + junk + tail)
    technical = inspect_media(path).technical
    assert technical.header_duration_seconds is not None
    assert technical.duration_seconds == pytest.approx(_seconds(2_400), abs=0.05)
    with path.open("rb") as stream:
        size = stream.seek(0, 2)
        counted = count_frames(stream, 0, size)
    assert counted is not None and counted.frames == 2_400
    assert counted.junk_bytes >= len(junk)


def test_measure_returns_nothing_for_an_unreadable_or_trusted_stream(tmp_path: Path) -> None:
    path = tmp_path / "missing.mp3"
    assert (
        measure_mpeg_duration(
            path, header_seconds=10.0, header_bitrate=128_000, frame_offset=0, has_vbr_header=False
        )
        is None
    )
    cbr = tmp_path / "cbr.mp3"
    cbr.write_bytes(b"".join(_frame(128) for _ in range(100)))
    assert (
        measure_mpeg_duration(
            cbr, header_seconds=2.6, header_bitrate=128_000, frame_offset=0, has_vbr_header=False
        )
        is None
    )


# ---- the length research, Review and Full Auto compare -------------------------------------------


def test_the_counted_length_is_compared_and_the_evidence_names_both() -> None:
    # Cathy Dennis: header estimate 1191.0 s, counted 242.7 s, fpcalc's estimate 1191.0 s.
    assert effective_local_duration(242.7, 1191.0, header_estimate=1191.0) == 242.7
    # Before 0.7.85 the fpcalc estimate would have been compared.
    assert effective_local_duration(1191.0, 1191.0) == 1191.0
    note = header_duration_note(242.7, 1191.0, header_estimate=1191.0)
    assert note is not None and "1191.0 s" in note and "242.7 s" in note
    assert header_duration_note(242.7, None, header_estimate=242.9) is None
    assert counted_duration_differs(242.7, 1191.0)
    assert not counted_duration_differs(242.7, 243.5)
    assert not counted_duration_differs(242.7, None)
    comparison = review_duration_comparison(
        evidence_summary="Local duration 1191.0 s; expected 250.0 s; difference 941.0 s.",
        header_seconds=242.7,
        decoded_seconds=1191.0,
        header_estimate=1191.0,
    )
    assert comparison is not None
    assert comparison.kind == "header" and comparison.local_seconds == 242.7
    assert comparison.header_seconds == 1191.0


def test_the_audit_does_not_call_fpcalcs_estimate_damage(tmp_path: Path) -> None:
    path = _write(tmp_path / "Cathy Dennis - Touch Me.mp3", _vbr(3_000))
    technical = inspect_media(path).technical
    stat = path.stat()
    record = SimpleNamespace(
        id=1,
        path=path,
        size_bytes=stat.st_size,
        modified_time_ns=stat.st_mtime_ns,
        # fpcalc's reported duration is the header's estimate.
        fingerprint_duration_seconds=technical.header_duration_seconds,
    )
    result = integrity.inspect_audio_integrity(record)  # type: ignore[arg-type]
    codes = {finding.code: finding.severity for finding in result.findings}
    # 0.8.x (part D, v8 audit): the wrong header is its own repairable finding, never damage
    # (before it was the attention note fingerprint_duration_estimate).
    assert codes.get("duration_header_wrong") == "fail"
    assert "fingerprint_duration_estimate" not in codes
    assert "fingerprint_duration_mismatch" not in codes
    assert "leading_frame_bitrate_mismatch" not in codes
    damage = classify_source_integrity(
        result.state, [{"code": item.code, "severity": item.severity} for item in result.findings]
    )
    assert damage.classification == "repairable" and not damage.damaged
    # A version-4 audit stays current unless the file's length was counted.
    assert integrity.audit_version_current("media-structural-v4", None)
    assert not integrity.audit_version_current("media-structural-v4", 1191.0)
    assert integrity.audit_version_current(integrity.AUDIT_VERSION, 1191.0)


def test_mpeg_rows_read_before_0785_are_read_again(tmp_path: Path) -> None:
    assert metadata_inspection_current(4, "a.mp3")
    assert not metadata_inspection_current(3, "a.mp3")
    assert not metadata_inspection_current(3, "a.MP2")
    assert metadata_inspection_current(3, "a.flac")
    assert not metadata_inspection_current(2, "a.flac")
    assert not metadata_inspection_current(None, "a.m4a")


def test_full_auto_does_not_hold_a_counted_length_for_its_header() -> None:
    from beatneat.automation import service as automation_module
    from beatneat.automation.service import AutomationService
    from beatneat.config import UserSettings

    gate = AutomationService._full_auto_evidence_gate
    candidate = SimpleNamespace(
        title="Touch Me (All Night Long)",
        artist="Cathy Dennis",
        query_summary="",
        provider="musicbrainz-deep-research",
    )
    estimate_only = SimpleNamespace(
        title="Touch Me (All Night Long)",
        duration_seconds=1191.0,
        fingerprint_duration_seconds=242.7,
    )
    with pytest.raises(automation_module._FullAutoExpectedOutcome):
        gate(estimate_only, candidate, UserSettings(), lock_album=False)
    counted = SimpleNamespace(
        title="Touch Me (All Night Long)",
        duration_seconds=242.7,
        header_duration_seconds=1191.0,
        # fpcalc's duration of such a file is the same estimate.
        fingerprint_duration_seconds=1191.0,
    )
    gate(counted, candidate, UserSettings(), lock_album=False)


def test_a_scan_stores_the_counted_length_and_reads_old_mp3_rows_again(tmp_path: Path) -> None:
    from sqlalchemy import select

    from beatneat.application.scan_service import ScanService
    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.db.models import InventoryRecordModel
    from beatneat.db.repositories import InventoryRepository
    from beatneat.domain.scope import OperationScope, ScanRoot

    library = tmp_path / "library"
    library.mkdir()
    vbr = _write(library / "Cathy Dennis - Touch Me.mp3", _vbr(3_000))
    flac = library / "a.flac"
    from beatneat.audio.synthetic_media import write_flac

    write_flac(flac)
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    scope = OperationScope(roots=(ScanRoot(library, recursive=False),))
    ScanService(session_factory, inspector=inspect_media).scan(scope)
    with session_factory() as session:
        record = InventoryRepository(session).get_by_path(vbr)
    assert record is not None and record.metadata_inspection_version == 5
    assert record.duration_seconds == pytest.approx(_seconds(3_000), abs=0.05)
    assert record.header_duration_seconds is not None
    assert record.header_duration_seconds > 4 * record.duration_seconds

    # A 0.7.84 inventory: version 3, the header's estimate stored. The MP3 is read again, the
    # FLAC (nothing changed for it) is not.
    with session_factory.begin() as session:
        for model in session.scalars(select(InventoryRecordModel)):
            model.metadata_inspection_version = 3
            if model.path == str(vbr):
                model.duration_seconds = model.header_duration_seconds
                model.header_duration_seconds = None
    calls: list[Path] = []

    def recording(path: Path) -> Any:
        calls.append(path)
        return inspect_media(path)

    ScanService(session_factory, inspector=recording).scan(scope)
    assert calls == [vbr]
    with session_factory() as session:
        record = InventoryRepository(session).get_by_path(vbr)
    assert record is not None
    assert record.duration_seconds == pytest.approx(_seconds(3_000), abs=0.05)


def test_resolver_34_repeats_only_research_of_a_counted_length() -> None:
    from beatneat.application.deep_research_service import (
        DEEP_RESEARCH_RESOLVER_VERSION,
        counted_duration_may_change,
        settled_deep_research_resolver_versions,
    )

    assert DEEP_RESEARCH_RESOLVER_VERSION == "42-identification-fixes"
    counted = SimpleNamespace(duration_seconds=242.7, header_duration_seconds=1191.0)
    close = SimpleNamespace(duration_seconds=242.7, header_duration_seconds=243.6)
    plain = SimpleNamespace(duration_seconds=242.7)
    assert counted_duration_may_change(counted)
    assert not counted_duration_may_change(close)
    assert not counted_duration_may_change(plain)
    assert not counted_duration_may_change(None)
    assert settled_deep_research_resolver_versions(242.7, 1191.0, (), counted) == (
        "42-identification-fixes",
        "41-recording-signals-0797",
        "40-owner-rulings-0796",
        "39-owner-rulings-0795",
        "38-owner-rulings-0794",
        "37-owner-rulings-0792",
        "36-owner-rulings-1031",
        "35-owner-rulings-1030",
        "34-counted-duration",
    )
    settled = settled_deep_research_resolver_versions(242.7, 242.7, (), plain)
    assert settled[:10] == (
        "42-identification-fixes",
        "41-recording-signals-0797",
        "40-owner-rulings-0796",
        "39-owner-rulings-0795",
        "38-owner-rulings-0794",
        "37-owner-rulings-0792",
        "36-owner-rulings-1031",
        "35-owner-rulings-1030",
        "34-counted-duration",
        "33-owner-rulings",
    )
