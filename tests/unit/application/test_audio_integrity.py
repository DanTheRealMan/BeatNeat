"""Read-only structural audio-integrity audit tests."""

from dataclasses import replace
from pathlib import Path

import pytest

import beatneat.application.audio_integrity as integrity
from beatneat.application.audio_integrity import (
    AudioIntegrityAuditService,
    AudioIntegrityBatchResult,
    AudioIntegrityFinding,
    inspect_audio_integrity,
)
from beatneat.audio.id3_reader import (
    EMPTY_ID3_METADATA,
    InspectionResult,
    TechnicalMetadata,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import InventoryRecord, InventoryRepository


class NeverCancelled:
    def is_cancelled(self) -> bool:
        return False


class ImmediatelyCancelled:
    def is_cancelled(self) -> bool:
        return True


def _frame() -> bytes:
    header = b"\xff\xfb\x90\x00"  # MPEG-1 Layer III, 128 kbps, 44.1 kHz
    return header + bytes(417 - len(header))


def _inspection(
    _path: Path,
    *,
    duration: float = 180.0,
    bitrate: int = 128_000,
    sample_rate: int = 44_100,
) -> InspectionResult:
    return InspectionResult(
        status="no_id3",
        metadata=EMPTY_ID3_METADATA,
        technical=TechnicalMetadata(duration, bitrate, sample_rate, 2),
    )


def _record(tmp_path: Path, payload: bytes) -> tuple[object, InventoryRecord]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    path = tmp_path / "audio.mp3"
    path.write_bytes(payload)
    identity = path.stat()
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        repository = InventoryRepository(session)
        record = repository.upsert_discovered_file(
            path=path,
            size_bytes=identity.st_size,
            modified_time_ns=identity.st_mtime_ns,
            status="ok",
        )
        session.commit()
    return session_factory, record


def test_structural_audit_passes_consecutive_complete_frames(tmp_path: Path) -> None:
    _session_factory, record = _record(tmp_path, _frame() * 4)

    result = inspect_audio_integrity(record, inspector=_inspection)

    assert result.state == "pass"
    assert result.structural_frames_confirmed >= 4
    assert not result.findings


def test_structural_audit_detects_a_truncated_final_frame(tmp_path: Path) -> None:
    _session_factory, record = _record(tmp_path, _frame() * 2 + _frame()[:100])

    result = inspect_audio_integrity(record, inspector=_inspection)

    assert result.state == "fail"
    assert "truncated_final_frame" in {finding.code for finding in result.findings}


def test_audit_combines_quality_and_fingerprint_duration_attention(tmp_path: Path) -> None:
    _session_factory, record = _record(tmp_path, _frame() * 4)
    record = replace(record, fingerprint_duration_seconds=240.0)

    result = inspect_audio_integrity(
        record,
        inspector=lambda path: _inspection(path, duration=180.0, bitrate=64_000),
    )

    assert result.state == "fail"
    codes = {finding.code for finding in result.findings}
    assert {"low_bitrate", "fingerprint_duration_mismatch"} <= codes


def test_batch_audit_persists_only_current_snapshot_evidence(tmp_path: Path) -> None:
    session_factory, record = _record(tmp_path, _frame() * 4)
    started: list[tuple[int, int, Path]] = []
    progress: list[tuple[int, int, Path]] = []

    result = AudioIntegrityAuditService(session_factory, inspector=_inspection).audit(
        (record,),
        NeverCancelled(),
        started=lambda *value: started.append(value),
        progress=lambda *value: progress.append(value),
    )

    assert result.passed == 1
    assert not result.cancelled
    assert started == [(1, 1, record.path)]
    assert progress == [(1, 1, record.path)]
    with session_factory() as session:
        persisted = InventoryRepository(session).get_by_path(record.path)
    assert persisted is not None
    assert persisted.audio_integrity_state == "pass"
    assert persisted.audio_integrity_version == integrity.AUDIT_VERSION
    assert persisted.audio_integrity_checked_at is not None


def test_audit_fails_closed_when_inventory_identity_is_stale(tmp_path: Path) -> None:
    _session_factory, record = _record(tmp_path, _frame() * 4)
    record.path.write_bytes(_frame() * 5)

    result = inspect_audio_integrity(record, inspector=_inspection)

    assert result.state == "fail"
    assert result.findings[0].code == "stale_inventory"


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"code": "", "severity": "fail", "summary": "x"}, "code"),
        ({"code": "bad-code", "severity": "fail", "summary": "x"}, "code"),
        ({"code": "valid", "severity": "warning", "summary": "x"}, "severity"),
        ({"code": "valid", "severity": "fail", "summary": ""}, "summary"),
        ({"code": "valid", "severity": "fail", "summary": "x" * 501}, "summary"),
    ],
)
def test_finding_rejects_ambiguous_persisted_values(kwargs: dict[str, str], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        AudioIntegrityFinding(**kwargs)  # type: ignore[arg-type]


def test_audit_selection_bounds_cancellation_and_stale_persistence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory, record = _record(tmp_path, _frame() * 4)
    service = AudioIntegrityAuditService(session_factory, inspector=_inspection)

    with pytest.raises(ValueError, match="at least one file"):
        service.audit((), NeverCancelled())
    with pytest.raises(ValueError, match="distinct"):
        service.audit((record, record), NeverCancelled())
    cancelled = service.audit((record,), ImmediatelyCancelled())
    assert cancelled.cancelled and not cancelled.results

    monkeypatch.setattr(
        InventoryRepository,
        "save_audio_integrity_if_current",
        lambda self, **kwargs: False,
    )
    stale = service.audit((record,), NeverCancelled())
    assert stale.stale_results == 1
    assert not stale.results


def test_audit_reports_unavailable_directory_empty_and_unreadable_sources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _factory, record = _record(tmp_path, _frame() * 4)

    missing = inspect_audio_integrity(replace(record, path=tmp_path / "missing.mp3"))
    assert missing.findings[0].code == "unavailable"

    directory = tmp_path / "folder"
    directory.mkdir()
    not_regular = inspect_audio_integrity(replace(record, path=directory))
    assert not_regular.findings[0].code == "not_regular"

    _factory, empty_record = _record(tmp_path / "empty-case", b"")
    empty = inspect_audio_integrity(empty_record)
    assert empty.findings[0].code == "zero_length"

    original_open = Path.open

    def fail_open(path: Path, *args: object, **kwargs: object):  # type: ignore[no-untyped-def]
        if path == record.path:
            raise OSError("read denied")
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", fail_open)
    unreadable = inspect_audio_integrity(record)
    assert unreadable.findings[0].code == "read_failed"


def test_audit_detects_source_change_after_bounded_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _factory, record = _record(tmp_path, _frame() * 4)
    original_lstat = Path.lstat
    calls = 0

    # os.stat_result cannot be dataclass-replaced; use a small identity proxy instead.
    class ChangedIdentity:
        def __init__(self, value: object) -> None:
            self.st_mode = value.st_mode  # type: ignore[attr-defined]
            self.st_size = value.st_size + 1  # type: ignore[attr-defined]
            self.st_mtime_ns = value.st_mtime_ns  # type: ignore[attr-defined]

    def changed_after_read(path: Path):  # type: ignore[no-untyped-def]
        nonlocal calls
        value = original_lstat(path)
        if path == record.path:
            calls += 1
            if calls > 1:
                return ChangedIdentity(value)
        return value

    monkeypatch.setattr(Path, "lstat", changed_after_read)
    result = inspect_audio_integrity(record, inspector=_inspection)
    assert result.findings[0].code == "changed_during_audit"


def test_parser_and_technical_failures_are_all_explained(tmp_path: Path) -> None:
    _factory, record = _record(tmp_path, _frame() * 4)

    result = inspect_audio_integrity(
        record,
        inspector=lambda _path: InspectionResult(
            status="error",
            metadata=EMPTY_ID3_METADATA,
            technical=TechnicalMetadata(None, None, 22_050, 0),
        ),
    )

    assert result.state == "fail"
    assert {
        "parser_failed",
        "duration_missing",
        "bitrate_missing",
        "unusual_sample_rate",
        "channels_invalid",
    } <= {finding.code for finding in result.findings}


def test_attention_findings_cover_short_audio_and_moderate_duration_mismatch(
    tmp_path: Path,
) -> None:
    _factory, record = _record(tmp_path, _frame() * 4)
    record = replace(record, fingerprint_duration_seconds=12.0)

    result = inspect_audio_integrity(
        record,
        inspector=lambda _path: _inspection(
            _path, duration=9.0, bitrate=128_000, sample_rate=44_100
        ),
    )

    assert result.state == "attention"
    assert "very_short_audio" in {finding.code for finding in result.findings}


@pytest.mark.parametrize(
    ("prefix", "file_size", "expected_code", "expected_start"),
    [
        (b"audio", 100, None, 0),
        (b"ID3", 100, "id3_header_truncated", None),
        (b"ID3\x04\x00\x00\x80\x00\x00\x00", 100, "id3_size_invalid", None),
        (b"ID3\x04\x00\x00\x00\x00\x00\x7f", 100, "id3_bounds_invalid", None),
        (b"ID3\x04\x00\x00\x00\x00\x01\x00", 1_000, None, 138),
    ],
)
def test_id3_audio_start_validation(
    prefix: bytes,
    file_size: int,
    expected_code: str | None,
    expected_start: int | None,
) -> None:
    findings: list[AudioIntegrityFinding] = []
    start = integrity._id3v2_audio_start(prefix, file_size, findings)
    assert start == expected_start
    assert ([item.code for item in findings] or [None])[0] == expected_code


@pytest.mark.parametrize(
    "header",
    [
        b"",
        b"nope",
        b"\xff\xeb\x90\x00",  # reserved MPEG version
        b"\xff\xfd\x90\x00",  # wrong layer
        b"\xff\xfb\x00\x00",  # free bitrate
        b"\xff\xfb\xf0\x00",  # invalid bitrate index
        b"\xff\xfb\x9c\x00",  # invalid sample-rate index
    ],
)
def test_invalid_mpeg_headers_are_rejected(header: bytes) -> None:
    assert integrity._mpeg_frame_length(header) is None


def test_tail_walk_reports_non_frame_bytes_after_confirmed_frames() -> None:
    payload = _frame() * 2 + b"junk"
    finding = integrity._walk_tail_frames(payload, 0, len(payload))
    assert finding is not None and finding.code == "trailing_audio_bytes"


def test_batch_counts_attention_and_failure_results(tmp_path: Path) -> None:
    _factory, record = _record(tmp_path, b"not-mpeg-audio")
    failed = inspect_audio_integrity(record, inspector=_inspection)
    attention = replace(failed, state="attention")
    batch = AudioIntegrityBatchResult((failed, attention), stale_results=0, cancelled=False)
    assert batch.failed == 1
    assert batch.attention == 1


def test_audit_rejects_indirect_source_and_disappearing_post_read_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _factory, record = _record(tmp_path, _frame() * 4)
    original_lstat = Path.lstat

    class IndirectIdentity:
        st_mode = 0o120777
        st_size = record.size_bytes
        st_mtime_ns = record.modified_time_ns

    monkeypatch.setattr(Path, "lstat", lambda _path: IndirectIdentity())
    indirect = inspect_audio_integrity(record, inspector=_inspection)
    assert indirect.findings[0].code == "indirect_path"

    calls = 0

    def disappears(path: Path):  # type: ignore[no-untyped-def]
        nonlocal calls
        calls += 1
        if calls > 1:
            raise OSError("disconnected")
        return original_lstat(path)

    monkeypatch.setattr(Path, "lstat", disappears)
    changed = inspect_audio_integrity(record, inspector=_inspection)
    assert changed.findings[0].code == "changed_during_audit"


def test_non_mpeg_payload_and_id3v1_tail_are_reported_without_unbounded_reads(
    tmp_path: Path,
) -> None:
    _factory, invalid_record = _record(tmp_path / "invalid", b"not audio" * 64)
    invalid = inspect_audio_integrity(invalid_record, inspector=_inspection)
    assert {"mpeg_header_missing", "tail_unconfirmed"} <= {
        finding.code for finding in invalid.findings
    }

    payload = _frame() * 3 + b"TAG" + bytes(125)
    _factory, tagged_record = _record(tmp_path / "tagged", payload)
    tagged = inspect_audio_integrity(tagged_record, inspector=_inspection)
    assert tagged.state == "pass"


def test_mpeg2_and_mpeg25_headers_compute_frame_lengths() -> None:
    assert integrity._mpeg_frame_length(b"\xff\xf3\x80\x00") is not None
    assert integrity._mpeg_frame_length(b"\xff\xe3\x80\x00") is not None


def _ape_item(key: bytes = b"ReplayGain", value: bytes = b"-3.0 dB", flags: int = 0) -> bytes:
    return len(value).to_bytes(4, "little") + flags.to_bytes(4, "little") + key + b"\0" + value


def _ape_tag(items: bytes | None = None, *, count: int = 1, header: bool = True) -> bytes:
    items = _ape_item() if items is None else items
    flags = (1 << 31) if header else 0
    fields = (2000).to_bytes(4, "little") + (len(items) + 32).to_bytes(4, "little")
    fields += count.to_bytes(4, "little")
    footer = b"APETAGEX" + fields + flags.to_bytes(4, "little") + bytes(8)
    head = b"APETAGEX" + fields + (flags | (1 << 29)).to_bytes(4, "little") + bytes(8)
    return (head if header else b"") + items + footer


@pytest.mark.parametrize("header", [False, True])
@pytest.mark.parametrize("id3v1", [False, True])
def test_bounded_audit_accepts_exact_apev2_trailer_without_modifying_bytes(
    tmp_path: Path, header: bool, id3v1: bool
) -> None:
    payload = _frame() * 4 + _ape_tag(header=header)
    if id3v1:
        payload += b"TAG" + bytes(125)
    _factory, record = _record(tmp_path, payload)

    result = inspect_audio_integrity(record, inspector=_inspection)

    assert result.state == "pass"
    assert not result.findings
    assert record.path.read_bytes() == payload


@pytest.mark.parametrize(
    "items,count",
    [
        (b"", 0),
        (_ape_item(value="One\0Deux é".encode()), 1),
        (_ape_item(b"Cover Art (Front)", b"cover.jpg\0" + _frame() * 3, 2), 1),
        (_ape_item(b"Link", b"https://example.invalid/never-fetch", 4), 1),
        (_ape_item(flags=1) + _ape_item(b"Album", b"Example"), 2),
    ],
    ids=[
        "empty",
        "unicode-list",
        "binary-frame-like-value",
        "locator-no-fetch",
        "readonly-multiple",
    ],
)
def test_complete_ape_items_are_bounded_metadata_not_audio(items: bytes, count: int) -> None:
    payload = _frame() * 3 + _ape_tag(items, count=count)
    assert integrity._walk_tail_frames(payload, 0, len(payload)) is None


@pytest.mark.parametrize(
    "items,count",
    [
        (_ape_item(), 0),
        (_ape_item(), 2),
        (_ape_item(), 0xFFFFFFFF),
        (_ape_item(b"A"), 1),
        (_ape_item(b"A" * 256), 1),
        (_ape_item(b"Bad\x1fKey"), 1),
        (_ape_item(b"ID3"), 1),
        (_ape_item(b"tag"), 1),
        (_ape_item() + _ape_item(b"replaygain"), 2),
        (_ape_item(flags=6), 1),
        (_ape_item(flags=8), 1),
        (_ape_item(value=b"\xff", flags=0), 1),
        (_ape_item(value=b"\xff", flags=4), 1),
        (_ape_item()[:-1], 1),
        (b"\xff\xff\xff\xff\0\0\0\0Key\0value", 1),
        (b"\0" * 8 + b"Key without a terminator", 1),
        (_ape_item() + b"\0", 1),
    ],
)
def test_malformed_ape_items_do_not_waive_tail_warning(items: bytes, count: int) -> None:
    payload = _frame() * 3 + _ape_tag(items, count=count)
    finding = integrity._walk_tail_frames(payload, 0, len(payload))
    assert finding is not None and finding.code == "trailing_audio_bytes"


@pytest.mark.parametrize(
    "offset,value",
    [(8, 1000), (12, 31), (12, 0xFFFFFFFF), (20, 1 << 30), (20, 1 << 29), (20, 8), (24, 1)],
)
def test_invalid_ape_footer_is_not_trusted(offset: int, value: int) -> None:
    tag = bytearray(_ape_tag())
    start = len(tag) - 32 + offset
    tag[start : start + 4] = value.to_bytes(4, "little")
    payload = _frame() * 3 + tag
    assert integrity._walk_tail_frames(payload, 0, len(payload)) is not None


@pytest.mark.parametrize("gap", [b"junk", bytes(2), _frame()[:100]])
def test_valid_ape_tag_cannot_hide_gap_or_truncated_frame(gap: bytes) -> None:
    payload = _frame() * 3 + gap + _ape_tag()
    finding = integrity._walk_tail_frames(payload, 0, len(payload))
    assert finding is not None
    assert finding.code == (
        "truncated_final_frame" if gap.startswith(b"\xff") else "trailing_audio_bytes"
    )


def test_ape_header_must_match_footer_and_start_at_audio_boundary() -> None:
    original = _ape_tag()
    for tag in (original[32:], b"junk" + original, original[:12] + b"\xff" * 4 + original[16:]):
        payload = _frame() * 3 + tag
        assert integrity._walk_tail_frames(payload, 0, len(payload)) is not None


def test_large_id3_audio_and_ape_tail_require_separate_valid_samples(tmp_path: Path) -> None:
    tag_size = integrity._PREFIX_LIMIT
    size = bytes((tag_size >> shift) & 127 for shift in (21, 14, 7, 0))
    payload = b"ID3\x04\0\0" + size + bytes(tag_size) + _frame() * 4 + _ape_tag()
    _factory, record = _record(tmp_path, payload)
    result = inspect_audio_integrity(record, inspector=_inspection)
    assert result.state == "pass"
    assert not result.findings
    assert result.structural_frames_confirmed >= 4
    assert record.path.read_bytes() == payload


def test_ape_beyond_bounded_suffix_never_produces_false_pass(tmp_path: Path) -> None:
    payload = _frame() * 4 + _ape_tag(_ape_item(b"Cover Art", bytes(integrity._SUFFIX_LIMIT), 2))
    _factory, record = _record(tmp_path, payload)
    result = inspect_audio_integrity(record, inspector=_inspection)
    assert result.state == "attention"
    assert "tail_unconfirmed" in {f.code for f in result.findings}


def test_large_valid_ape_payload_cannot_fill_a_truncated_audio_frame() -> None:
    tag = _ape_tag(_ape_item(b"Cover Art", bytes(1000), 2))
    payload = _frame() * 3 + _frame()[:100] + tag
    finding = integrity._walk_tail_frames(payload, 0, len(payload))
    assert finding is not None and finding.code == "truncated_final_frame"


def test_frame_sequence_inside_ape_binary_data_does_not_confirm_audio_tail() -> None:
    payload = _ape_tag(_ape_item(b"Cover Art", _frame() * 3, 2))
    fake_audio_start = payload.index(_frame()[:4])
    finding = integrity._walk_tail_frames(payload, fake_audio_start, len(payload))
    assert finding is not None


def _large_id3_payload(tag_size: int, *, footer: bool = False, audio: bytes | None = None) -> bytes:
    size = bytes((tag_size >> shift) & 127 for shift in (21, 14, 7, 0))
    header = b"ID3\x04\0" + bytes([0x10 if footer else 0]) + size
    return (
        header
        + bytes(tag_size)
        + (b"3DI" + header[3:] if footer else b"")
        + (_frame() * 4 if audio is None else audio)
    )


@pytest.mark.parametrize(
    "tag_size", [integrity._PREFIX_LIMIT - 20, integrity._PREFIX_LIMIT, 8 * integrity._PREFIX_LIMIT]
)
@pytest.mark.parametrize("footer", [False, True])
def test_audio_start_sample_skips_large_tag_with_fixed_read_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tag_size: int, footer: bool
) -> None:
    payload = _large_id3_payload(tag_size, footer=footer)
    _factory, record = _record(tmp_path, payload)
    original_open = Path.open
    actual_reads: list[int] = []

    class RecordingReader:
        def __init__(self, stream):  # type: ignore[no-untyped-def]
            self.stream = stream

        def __enter__(self):  # type: ignore[no-untyped-def]
            return self

        def __exit__(self, *args):  # type: ignore[no-untyped-def]
            return self.stream.__exit__(*args)

        def __getattr__(self, name):  # type: ignore[no-untyped-def]
            return getattr(self.stream, name)

        def read(self, size=-1):  # type: ignore[no-untyped-def]
            assert 0 <= size <= integrity._PREFIX_LIMIT
            value = self.stream.read(size)
            actual_reads.append(len(value))
            return value

    def counting_open(path: Path, *args, **kwargs):  # type: ignore[no-untyped-def]
        stream = original_open(path, *args, **kwargs)
        return RecordingReader(stream) if path == record.path else stream

    with monkeypatch.context() as patch:
        patch.setattr(Path, "open", counting_open)
        result = inspect_audio_integrity(record, inspector=_inspection)

    assert result.state == "pass"
    assert result.structural_frames_confirmed >= 4
    assert result.bytes_read == sum(actual_reads)
    assert result.bytes_read <= integrity._PREFIX_LIMIT + integrity._SUFFIX_LIMIT + 20
    assert record.path.read_bytes() == payload


def test_large_tag_frame_like_bytes_cannot_substitute_for_missing_audio(tmp_path: Path) -> None:
    payload = bytearray(_large_id3_payload(integrity._PREFIX_LIMIT, audio=b"not audio"))
    payload[-2000 : -2000 + 3 * 417] = _frame() * 3
    _factory, record = _record(tmp_path, bytes(payload))
    result = inspect_audio_integrity(record, inspector=_inspection)
    assert result.state == "fail"
    assert "mpeg_header_missing" in {f.code for f in result.findings}


@pytest.mark.parametrize("mutation", ["missing", "wrong_marker", "wrong_size", "wrong_flags"])
def test_id3_footer_must_exactly_match_header_before_sampling_audio(
    tmp_path: Path, mutation: str
) -> None:
    payload = bytearray(_large_id3_payload(integrity._PREFIX_LIMIT, footer=True))
    footer_start = 10 + integrity._PREFIX_LIMIT
    if mutation == "missing":
        del payload[footer_start : footer_start + 10]
    else:
        offset = {"wrong_marker": 0, "wrong_size": 9, "wrong_flags": 5}[mutation]
        payload[footer_start + offset] ^= 1
    _factory, record = _record(tmp_path, bytes(payload))
    result = inspect_audio_integrity(record, inspector=_inspection)
    assert result.state == "fail"
    assert "id3_footer_invalid" in {f.code for f in result.findings}


@pytest.mark.parametrize(
    "major,revision,flags", [(5, 0, 0), (4, 255, 0), (3, 0, 0x10), (4, 0, 1), (2, 0, 1)]
)
def test_unsupported_id3_header_cannot_authorize_a_skip(
    tmp_path: Path, major: int, revision: int, flags: int
) -> None:
    payload = bytearray(_large_id3_payload(128))
    payload[3:6] = bytes((major, revision, flags))
    _factory, record = _record(tmp_path, bytes(payload))
    result = inspect_audio_integrity(record, inspector=_inspection)
    assert result.state == "fail"
    assert "id3_header_invalid" in {f.code for f in result.findings}


def test_inspector_mutation_invalidates_completed_structural_sample(tmp_path: Path) -> None:
    _factory, record = _record(tmp_path, _frame() * 4)

    def mutating_inspector(path: Path) -> InspectionResult:
        path.write_bytes(_frame() * 5)
        return _inspection(path)

    result = inspect_audio_integrity(record, inspector=mutating_inspector)
    assert result.state == "fail"
    assert "changed_during_audit" in {f.code for f in result.findings}


@pytest.mark.parametrize("when", ["open", "parser"])
def test_same_size_mtime_path_replacement_invalidates_audit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, when: str
) -> None:
    import os

    _factory, record = _record(tmp_path, _frame() * 4)
    replacement = tmp_path / "replacement.mp3"
    replacement.write_bytes(_frame() * 4)
    os.utime(replacement, ns=(record.modified_time_ns, record.modified_time_ns))
    original_open = Path.open

    def replacing_open(path: Path, *args, **kwargs):  # type: ignore[no-untyped-def]
        if path == record.path and replacement.exists():
            replacement.replace(record.path)
        return original_open(path, *args, **kwargs)

    def replacing_inspector(path: Path) -> InspectionResult:
        replacement.replace(path)
        return _inspection(path)

    if when == "open":
        monkeypatch.setattr(Path, "open", replacing_open)
    result = inspect_audio_integrity(
        record, inspector=replacing_inspector if when == "parser" else _inspection
    )
    assert result.state == "fail"
    assert "changed_during_audit" in {f.code for f in result.findings}


def test_short_read_cannot_be_counted_as_a_valid_bounded_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _factory, record = _record(tmp_path, _large_id3_payload(integrity._PREFIX_LIMIT))
    original_open = Path.open

    class ShortReader:
        def __init__(self, stream):  # type: ignore[no-untyped-def]
            self.stream = stream

        def __enter__(self):  # type: ignore[no-untyped-def]
            return self

        def __exit__(self, *args):  # type: ignore[no-untyped-def]
            return self.stream.__exit__(*args)

        def __getattr__(self, name):  # type: ignore[no-untyped-def]
            return getattr(self.stream, name)

        def read(self, count):  # type: ignore[no-untyped-def]
            value = self.stream.read(count)
            return value[:-1] if count > 10 else value

    def short_open(path: Path, *args, **kwargs):  # type: ignore[no-untyped-def]
        stream = original_open(path, *args, **kwargs)
        return ShortReader(stream) if path == record.path else stream

    monkeypatch.setattr(Path, "open", short_open)
    result = inspect_audio_integrity(record, inspector=_inspection)
    assert result.state == "fail"
    assert result.findings[0].code == "read_failed"


@pytest.mark.parametrize("footer", [False, True])
def test_large_tag_does_not_hide_a_truncated_final_audio_frame(
    tmp_path: Path, footer: bool
) -> None:
    payload = _large_id3_payload(
        integrity._PREFIX_LIMIT, footer=footer, audio=_frame() * 3 + _frame()[:100]
    )
    _factory, record = _record(tmp_path, payload)
    result = inspect_audio_integrity(record, inspector=_inspection)
    assert result.state == "fail"
    assert "truncated_final_frame" in {f.code for f in result.findings}


@pytest.mark.parametrize("version", [3, 4])
def test_real_id3_parser_accepts_large_padding_and_preserves_synthetic_bytes(
    tmp_path: Path, version: int
) -> None:
    from mutagen.id3 import ID3, TIT2

    _factory, record = _record(tmp_path, _frame() * 1000)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Synthetic large tag"]))
    tags.save(record.path, v2_version=version, padding=lambda _info: integrity._PREFIX_LIMIT * 2)
    identity = record.path.stat()
    record = replace(record, size_bytes=identity.st_size, modified_time_ns=identity.st_mtime_ns)
    payload = record.path.read_bytes()
    result = inspect_audio_integrity(record)
    assert result.state == "pass"
    assert result.bytes_read <= integrity._PREFIX_LIMIT + integrity._SUFFIX_LIMIT + 20
    assert record.path.read_bytes() == payload
