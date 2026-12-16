"""0.8.x (unreleased), part F (F6): the same-audio twins the duplicates audit would not remove.

Example: the twin copies of "Lash Out" and "I Will Wait" (.m4a, audio taken out
of YouTube 360p H.264+AAC downloads, "..._H264_AAC_360p") share their fingerprint; their tags
differ by 32 bytes. ``library.duplicates.audit`` grouped each pair (``copies``,
``same_fingerprint``) but refused it ``kept_copy_damaged``: the integrity audit called every
copy damaged, "mdat box declares 5,675,573 bytes but only 2,352,839 are present", while ffmpeg
decoded the whole AAC stream (196.07 s, 8,444 frames). The extractor kept the video download's
``mdat`` size. Audit v7 judges by the audio samples: all present is a note, not damage. Looking
into it also showed that an audit while the storage did not answer ("unreachable") counted as
damage.
"""

from __future__ import annotations

import json
import struct
from pathlib import Path

from beatneat.application.audio_integrity import (
    AUDIT_VERSION,
    audit_version_current,
    inspect_audio_integrity,
)
from beatneat.audio.id3_reader import EMPTY_ID3_METADATA, InspectionResult, TechnicalMetadata
from beatneat.audio.mp4_samples import mp4_audio_samples_within
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import InventoryRecord, InventoryRepository
from beatneat.domain.source_damage import classify_source_integrity


def _box(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I4s", 8 + len(payload), kind) + payload


def _m4a(
    *, samples: int = 8, size: int = 12, declared_extra: int = 0, offset_shift: int = 0
) -> bytes:
    """A minimal M4A: one ``soun`` track whose sample table places ``samples`` samples of
    ``size`` bytes in one chunk at the start of the ``mdat`` payload; ``declared_extra`` makes
    ``mdat`` declare more than is present (a video download's size), ``offset_shift`` moves the
    chunk (past the end: a truncated copy)."""

    payload = b"\x21" * (samples * size)
    stsz = _box(
        b"stsz",
        bytes(4) + struct.pack(">II", 0, samples) + struct.pack(f">{samples}I", *[size] * samples),
    )
    stsc = _box(b"stsc", bytes(4) + struct.pack(">I", 1) + struct.pack(">III", 1, samples, 1))
    stsd = _box(b"stsd", bytes(4) + struct.pack(">I", 1) + _box(b"mp4a", bytes(8)))

    def build(chunk_offset: int) -> bytes:
        stco = _box(b"stco", bytes(4) + struct.pack(">II", 1, chunk_offset))
        stbl = _box(b"stbl", stsd + stsz + stsc + stco)
        hdlr = _box(b"hdlr", bytes(4) + bytes(4) + b"soun" + bytes(12) + b"\0")
        mdia = _box(b"mdia", _box(b"mdhd", bytes(24)) + hdlr + _box(b"minf", stbl))
        trak = _box(b"trak", _box(b"tkhd", bytes(84)) + mdia)
        moov = _box(b"moov", _box(b"mvhd", bytes(100)) + trak)
        ftyp = _box(b"ftyp", b"M4A " + bytes(4) + b"M4A mp42isom")
        head = ftyp + moov
        mdat = struct.pack(">I4s", 8 + len(payload) + declared_extra, b"mdat") + payload
        return head + mdat

    # The chunk starts right after the mdat header (the moov's size does not depend on it).
    probe = build(0)
    start = len(probe) - len(payload)
    return build(start + offset_shift)


def _inspection(_path: Path) -> InspectionResult:
    return InspectionResult(
        status="no_id3",
        metadata=EMPTY_ID3_METADATA,
        technical=TechnicalMetadata(196.0, 96_000, 44_100, 2),
    )


def _record(tmp_path: Path, payload: bytes, name: str) -> InventoryRecord:
    path = tmp_path / name
    path.write_bytes(payload)
    identity = path.stat()
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with factory() as session:
        record = InventoryRepository(session).upsert_discovered_file(
            path=path,
            size_bytes=identity.st_size,
            modified_time_ns=identity.st_mtime_ns,
            status="ok",
        )
        session.commit()
    return record


def _classified(result: object) -> str:
    findings = [
        {"code": f.code, "severity": f.severity, "summary": f.summary}
        for f in result.findings  # type: ignore[attr-defined]
    ]
    return classify_source_integrity(result.state, findings).classification  # type: ignore[attr-defined]


def test_a_stale_mdat_size_with_every_sample_present_is_a_note(tmp_path: Path) -> None:
    payload = _m4a(declared_extra=3_322_734)
    path = tmp_path / "Alice Merton - Lash Out (Audio)_H264_AAC_360p.m4a"
    path.write_bytes(payload)
    assert mp4_audio_samples_within(path) is True

    result = inspect_audio_integrity(_record(tmp_path, payload, "twin.m4a"), inspector=_inspection)

    assert [(f.code, f.severity) for f in result.findings] == [
        ("mp4_media_size_stale", "attention")
    ]
    assert "every audio sample lies within the file" in result.findings[0].summary
    assert result.state == "attention"
    assert _classified(result) == "attention"


def test_a_sample_past_the_end_is_still_a_truncated_copy(tmp_path: Path) -> None:
    payload = _m4a(declared_extra=400, offset_shift=50)
    path = tmp_path / "truncated.m4a"
    path.write_bytes(payload)
    assert mp4_audio_samples_within(path) is False

    result = inspect_audio_integrity(_record(tmp_path, payload, "cut.m4a"), inspector=_inspection)

    assert [(f.code, f.severity) for f in result.findings] == [("mp4_structure_invalid", "fail")]
    assert _classified(result) == "damaged"


def test_a_complete_file_has_no_finding(tmp_path: Path) -> None:
    payload = _m4a()
    path = tmp_path / "whole.m4a"
    path.write_bytes(payload)
    assert mp4_audio_samples_within(path) is True
    result = inspect_audio_integrity(
        _record(tmp_path, payload, "whole2.m4a"), inspector=_inspection
    )
    assert result.findings == ()


def test_a_fragmented_or_tableless_file_is_not_counted(tmp_path: Path) -> None:
    path = tmp_path / "no-table.m4a"
    path.write_bytes(_box(b"ftyp", b"M4A " + bytes(8)) + _box(b"mdat", b"\x00" * 16))
    assert mp4_audio_samples_within(path) is None


def test_stored_invalid_mp4_verdicts_are_audited_again() -> None:
    invalid = json.dumps([{"code": "mp4_structure_invalid", "severity": "fail", "summary": "x"}])
    assert AUDIT_VERSION == "media-structural-v9"
    assert not audit_version_current("media-structural-v6", None, findings=invalid)
    assert audit_version_current("media-structural-v6", None, findings="[]")
    assert audit_version_current(AUDIT_VERSION, None, findings=invalid)


def test_storage_that_did_not_answer_is_not_damage() -> None:
    findings = [{"code": "unreachable", "severity": "fail", "summary": "no answer"}]
    damage = classify_source_integrity("fail", findings)
    assert damage.classification == "fail"
    assert not damage.damaged


def _two_track_m4a(*, second_cut_off: bool) -> bytes:
    """``_m4a`` with a second ``soun`` track whose one chunk follows the first track's; with
    ``second_cut_off`` the file ends before it (the second audio track is cut off), while the
    first track is whole and ``mdat`` declares more than is present either way."""

    size, samples = 12, 8
    payload = b"\x21" * (samples * size)
    present = payload + (b"" if second_cut_off else payload)

    def track(chunk_offset: int) -> bytes:
        stsz = _box(
            b"stsz",
            bytes(4) + struct.pack(">II", 0, samples) + struct.pack(f">{samples}I", *[size] * 8),
        )
        stsc = _box(b"stsc", bytes(4) + struct.pack(">I", 1) + struct.pack(">III", 1, samples, 1))
        stsd = _box(b"stsd", bytes(4) + struct.pack(">I", 1) + _box(b"mp4a", bytes(8)))
        stco = _box(b"stco", bytes(4) + struct.pack(">II", 1, chunk_offset))
        hdlr = _box(b"hdlr", bytes(4) + bytes(4) + b"soun" + bytes(12) + b"\0")
        stbl = _box(b"stbl", stsd + stsz + stsc + stco)
        mdia = _box(b"mdia", _box(b"mdhd", bytes(24)) + hdlr + _box(b"minf", stbl))
        return _box(b"trak", _box(b"tkhd", bytes(84)) + mdia)

    def build(first: int) -> bytes:
        moov = _box(b"moov", _box(b"mvhd", bytes(100)) + track(first) + track(first + len(payload)))
        head = _box(b"ftyp", b"M4A " + bytes(4) + b"M4A mp42isom") + moov
        declared = 8 + 2 * len(payload) + 3_322_734
        return head + struct.pack(">I4s", declared, b"mdat") + present

    probe = build(0)
    return build(len(probe) - len(present))


def test_a_stale_size_hiding_a_cut_off_second_audio_track_stays_damaged(tmp_path: Path) -> None:
    """0.8.63: the stale-size note needs every sample of the one audio track inside the media
    data present; an intact first track no longer hides a second one cut off."""

    payload = _two_track_m4a(second_cut_off=True)
    path = tmp_path / "two-tracks.m4a"
    path.write_bytes(payload)
    assert mp4_audio_samples_within(path) is True  # the first track alone is whole

    result = inspect_audio_integrity(_record(tmp_path, payload, "cut2.m4a"), inspector=_inspection)

    assert [(f.code, f.severity) for f in result.findings] == [("mp4_structure_invalid", "fail")]
    assert _classified(result) == "damaged"
