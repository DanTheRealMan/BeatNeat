"""v0.7.20 duration guards from a review of 1,000 library tracks.

1. A bogus low-bitrate first MPEG frame made the header (Mutagen) duration 4-8 times the real
   length; research compared it and reported +500-800 % anomalies. The decoded (fingerprint)
   length is compared instead, and the audit names the leading frame.
2. A material duration anomaly lowered recording confidence without Review saying why; queue
   rows now carry the local/expected lengths and the anomaly's kind.
3. A medley title on a materially longer file lost its second song to the proposed title.

Everything is synthetic; no provider, production database or music file is touched.
"""

import json
from contextlib import nullcontext
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import beatneat.application.library_processing as processing
from beatneat.application.audio_integrity import (
    AudioIntegrityAuditService,
    AudioIntegrityFinding,
    AudioIntegrityResult,
    inspect_audio_integrity,
)
from beatneat.application.deep_research_service import (
    DEEP_RESEARCH_RESOLVER_VERSION,
    settled_deep_research_resolver_versions,
)
from beatneat.application.identification_service import _recording_evidence
from beatneat.application.library_processing import LibraryProcessingService
from beatneat.application.proposal_quality import (
    medley_title_in_doubt,
    research_title_in_doubt,
    title_names_another_segment,
)
from beatneat.audio.id3_reader import EMPTY_ID3_METADATA, InspectionResult, TechnicalMetadata
from beatneat.automation.serialization import jsonable
from beatneat.automation.service import AutomationService, _full_auto_title_in_doubt
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRecord, InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.audit_currency import AUDIT_VERSION
from beatneat.domain.duration import (
    DurationComparison,
    audit_findings_report_damage,
    duration_anomaly_phrase,
    duration_summary_seconds,
    effective_local_duration,
    header_duration_is_unreliable,
    header_duration_note,
    review_duration_comparison,
)
from beatneat.domain.identification import CandidateProposal, EvidenceItem, ReviewQueueItem
from beatneat.domain.pipeline import IdentificationState, ReviewState
from beatneat.providers.musicbrainz import MusicBrainzRecording

_NOW = datetime(2026, 9, 29, tzinfo=UTC)


def _inventory(
    tmp_path: Path,
    *,
    header: float | None,
    decoded: float | None,
    name: str = "Cale, J.J. & Eric Clapton - Danger.mp3",
    title: str | None = "Danger",
    artist: str | None = "J.J. Cale & Eric Clapton",
    findings: list[dict[str, str]] | None = None,
) -> tuple[SessionFactory, InventoryRecord]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    path = tmp_path / name
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        repository = InventoryRepository(session)
        record = repository.upsert_discovered_file(
            path=path, size_bytes=1234, modified_time_ns=5678, status="ok"
        )
        repository.mark_inspected(
            path=path,
            status="ok",
            error_message=None,
            title=title,
            artist=artist,
            album=None,
            album_artist=None,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            year=None,
            date=None,
            genre=None,
            artwork_count=0,
            duration_seconds=header,
            bitrate=32000,
            sample_rate=44100,
            channels=2,
        )
        if decoded is not None:
            IdentificationWorkRepository(session).attach_fingerprint(
                inventory_record_id=record.id,
                fingerprint_payload="fingerprint",
                duration_seconds=decoded,
                generated_at=_NOW,
            )
        if findings is not None:
            model = session.get(InventoryRecordModel, record.id)
            assert model is not None
            model.audio_integrity_state = "fail"
            model.audio_integrity_findings = json.dumps(findings)
            model.audio_integrity_version = AUDIT_VERSION
        session.commit()
        current = repository.get_by_path(path)
    assert current is not None
    return session_factory, current


# ---- 1. the decoded length replaces a header length it refutes ---------------------------------


@pytest.mark.parametrize(
    ("header", "decoded", "unreliable"),
    [
        (2692.9, 477.8, True),  # "Danger": 32 kbps first frame
        (827.7, 199.8, True),  # "12 If You Intend"
        (239.2, 240.0, False),  # ordinary rounding
        (30.0, 21.0, False),  # 43 % but only 9 s
        (200.0, 180.0, False),  # 20 s but only 11 %
        (100.0, 80.0, True),  # 20 s and 25 %
        (None, 180.0, False),
        (180.0, None, False),
    ],
)
def test_header_duration_is_unreliable_beyond_15_percent_and_10_seconds(
    header: float | None, decoded: float | None, unreliable: bool
) -> None:
    assert header_duration_is_unreliable(header, decoded) is unreliable
    expected_local = decoded if unreliable else (header or decoded)
    assert effective_local_duration(header, decoded) == expected_local
    assert (header_duration_note(header, decoded) is not None) is unreliable


def test_header_note_names_both_lengths() -> None:
    assert header_duration_note(2692.9, 477.8) == (
        "Header duration 2692.9 s disagrees with the decoded 477.8 s; "
        "the decoded length was compared."
    )


def _recording(duration_ms: int) -> MusicBrainzRecording:
    return MusicBrainzRecording(
        "12345678-1234-4234-9234-123456789abc",
        "Danger",
        "J.J. Cale & Eric Clapton",
        duration_ms,
        (),
        _NOW,
        False,
    )


def test_fingerprint_identification_compares_the_decoded_length(tmp_path: Path) -> None:
    _factory, record = _inventory(tmp_path, header=2692.9, decoded=477.8)

    score, evidence = _recording_evidence(record, 0.99, _recording(480_000))

    # Before 0.7.20 the 2692.9 s header conflicted materially and zeroed the score.
    assert score > 0.9
    assert all(item.kind != "duration_integrity" for item in evidence)


def test_a_real_anomaly_still_conflicts_and_notes_the_set_aside_header(tmp_path: Path) -> None:
    _factory, record = _inventory(tmp_path, header=2692.9, decoded=477.8)

    score, evidence = _recording_evidence(record, 0.99, _recording(336_000))

    duration = next(item for item in evidence if item.kind == "duration_integrity")
    assert score == 0.0
    assert "local audio is 477.8 s" in duration.summary
    assert "Header duration 2692.9 s disagrees with the decoded 477.8 s" in duration.summary


def test_a_reliable_header_keeps_the_previous_comparison(tmp_path: Path) -> None:
    _factory, record = _inventory(tmp_path, header=250.0, decoded=240.0)

    _score, evidence = _recording_evidence(record, 0.99, _recording(180_000))

    duration = next(item for item in evidence if item.kind == "duration_integrity")
    assert "local audio is 250.0 s" in duration.summary
    assert "Header duration" not in duration.summary


def test_resolver_bump_re_researches_only_sources_with_an_unreliable_header() -> None:
    # 0.7.22 (resolver 21) keeps resolver-20 runs settled, 0.7.23 (resolver 22) resolver-21
    # runs, 0.7.24 (resolver 23) resolver-22 runs, 0.7.25 (resolver 24) resolver-23 runs and
    # 0.7.26 (resolver 25) resolver-24 runs; resolver 19 still needs a reliable header
    # (test_v0722_later_album_guards.py, test_v0723_later_album_same_song.py,
    # test_v0724_standard_edition_bonus.py, test_v0725_album_before_single.py,
    # test_v0726_hits_collection.py).
    # 0.7.31 bumped it to 26 (test_v0731_same_year_albums.py).
    # 0.7.32 bumped it to 27 (test_v0732_official_first_release.py).
    # 0.7.33 bumped it to 28 (test_v0733_tagged_live_album.py).
    # 0.7.73 bumped it to 29 (test_v0773_album_choice_rules.py).
    assert DEEP_RESEARCH_RESOLVER_VERSION == "42-identification-fixes"
    assert settled_deep_research_resolver_versions(240.0, 239.2) == (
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
        "32-discogs-credit-proof",
        "31-accuracy-engine",
        "30-release-rules",
        "29-album-choice-rules",
        "28-tagged-live-album",
        "27-official-first-release",
        "26-same-year-albums",
        "25-hits-collection",
        "24-album-before-single",
        "23-standard-edition-bonus",
        "22-earlier-album-same-song",
        "21-later-album-guards",
        "20-decoded-duration",
        "19-duration-priority",
    )
    assert settled_deep_research_resolver_versions(None, 239.2) == (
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
        "32-discogs-credit-proof",
        "31-accuracy-engine",
        "30-release-rules",
        "29-album-choice-rules",
        "28-tagged-live-album",
        "27-official-first-release",
        "26-same-year-albums",
        "25-hits-collection",
        "24-album-before-single",
        "23-standard-edition-bonus",
        "22-earlier-album-same-song",
        "21-later-album-guards",
        "20-decoded-duration",
        "19-duration-priority",
    )
    assert settled_deep_research_resolver_versions(2692.9, 477.8) == (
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
        "32-discogs-credit-proof",
        "31-accuracy-engine",
        "30-release-rules",
        "29-album-choice-rules",
        "28-tagged-live-album",
        "27-official-first-release",
        "26-same-year-albums",
        "25-hits-collection",
        "24-album-before-single",
        "23-standard-edition-bonus",
        "22-earlier-album-same-song",
        "21-later-album-guards",
        "20-decoded-duration",
    )


@pytest.mark.parametrize(
    ("header", "settled_versions", "settled"),
    [
        (239.2, {"19-duration-priority"}, True),  # unaffected: resolver 19 still settles it
        (1435.2, {"19-duration-priority"}, False),  # its evidence compared the bad header
        (1435.2, {"20-decoded-duration"}, True),
        (239.2, set(), False),
    ],
)
def test_library_processing_repeats_research_only_where_the_evidence_changed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    header: float,
    settled_versions: set[str],
    settled: bool,
) -> None:
    class Work:
        def __init__(self, _session: object) -> None:
            pass

        def current_run_is_settled_research(
            self, _record_id: int, *, resolver_version: str, scoring_policy_version: str
        ) -> bool:
            return resolver_version in settled_versions

    monkeypatch.setattr(processing, "IdentificationWorkRepository", Work)
    service = LibraryProcessingService(
        session_factory=lambda: nullcontext(object()),  # type: ignore[arg-type]
        fingerprint=object(),  # type: ignore[arg-type]
        identification_factory=lambda: None,  # type: ignore[arg-type,return-value]
        deep_research_factory=lambda: None,  # type: ignore[arg-type,return-value]
        deep_research_policy_version="deep-v12-earliest_album-primary_only-feat",
    )
    monkeypatch.setattr(service, "_provider_retry_is_due", lambda _record: True)
    record: Any = SimpleNamespace(
        id=1,
        path=tmp_path / "song.mp3",
        candidate_count=0,
        identification_state=IdentificationState.UNRESOLVED,
        review_state=ReviewState.NOT_READY,
        duration_seconds=header,
        fingerprint_duration_seconds=239.2,
    )

    assert service._research_is_settled(record) is settled
    if not settled:
        # An unsettled unresolved result is researched again.
        assert service._needs_deep_research(record) is True


# ---- 1b. the audit names a first frame whose bitrate differs from the stream's average ---------


def _frame(bitrate_byte: int, *, marker: bytes = b"") -> bytes:
    """One MPEG-1 Layer III 44.1 kHz frame: 0x10 = 32, 0x90 = 128, 0xA0 = 160, 0xB0 = 192 kbps."""

    length = {0x10: 104, 0x90: 417, 0xA0: 522, 0xB0: 626}[bitrate_byte]
    header = bytes((0xFF, 0xFB, bitrate_byte, 0x00))
    body = bytes(32) + marker
    return header + body + bytes(length - len(header) - len(body))


# A header-less variable-bitrate stream averaging 160 kbps.
_VBR_160 = (_frame(0x90) + _frame(0xB0)) * 10


def _audit_result(
    tmp_path: Path,
    payload: bytes,
    *,
    header_seconds: float = 180.0,
    decoded_seconds: float | None = None,
) -> AudioIntegrityResult:
    tmp_path.mkdir(parents=True, exist_ok=True)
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
        replace(record, fingerprint_duration_seconds=decoded_seconds),
        inspector=lambda _path: InspectionResult(
            status="no_id3",
            metadata=EMPTY_ID3_METADATA,
            technical=TechnicalMetadata(header_seconds, 32_000, 44_100, 2),
        ),
    )


def _audit(tmp_path: Path, payload: bytes) -> set[str]:
    return {finding.code for finding in _audit_result(tmp_path, payload).findings}


@pytest.mark.parametrize(
    ("payload", "average", "factor"),
    [
        (_frame(0x10) + _frame(0xB0) * 20, "192 kbps", "6.0 times"),
        # A 32 kbps first frame in front of a header-less VBR stream: the likely shape of the
        # production files ("Danger" implies a ~180 kbps average, not a constant rate).
        (_frame(0x10) + _VBR_160, "160 kbps", "5.0 times"),
    ],
    ids=["steady-stream", "vbr-stream"],
)
def test_audit_reports_a_bogus_low_bitrate_first_frame(
    tmp_path: Path, payload: bytes, average: str, factor: str
) -> None:
    result = _audit_result(tmp_path, payload)

    # The header reports the first frame's 32 kbps; since 0.7.21 the low-bitrate note judges the
    # average of the frames after it, so a normal stream behind a bogus first frame has none.
    findings = {item.code: item for item in result.findings}
    assert set(findings) == {"leading_frame_bitrate_mismatch"}
    finding = findings["leading_frame_bitrate_mismatch"]
    assert finding.severity == "attention" and result.state == "attention"
    assert "32 kbps" in finding.summary and f"average {average}" in finding.summary
    assert f"{factor} the real length" in finding.summary


@pytest.mark.parametrize(
    "payload",
    [
        _frame(0xB0) * 20,  # a steady stream
        _frame(0x10, marker=b"Info") + _frame(0xB0) * 20,  # a LAME/Xing header frame
        _frame(0xA0) + _VBR_160,  # header-less VBR whose first frame is at its average
        _frame(0x90) + (_frame(0x90) + _frame(0xA0)) * 10,  # within the 15 % / 10 s tolerance
        _frame(0x10) + _frame(0xB0) * 5,  # too few frames to judge the stream
    ],
    ids=["steady", "info-header", "vbr-at-average", "within-tolerance", "too-few"],
)
def test_audit_leaves_ordinary_first_frames_alone(tmp_path: Path, payload: bytes) -> None:
    assert "leading_frame_bitrate_mismatch" not in _audit(tmp_path, payload)


# ---- 1c. a duration mismatch the leading frame explains is Attention, not Fail -----------------


def _mismatch(result: AudioIntegrityResult) -> AudioIntegrityFinding:
    return next(item for item in result.findings if item.code == "fingerprint_duration_mismatch")


@pytest.mark.parametrize(
    ("payload", "header", "decoded"),
    [
        # 2700 s x 32/192 = 450 s implied by the frames; fpcalc decoded 460 s.
        (_frame(0x10) + _frame(0xB0) * 20, 2700.0, 460.0),
        # "Danger"-like: 2692.9 s x 32/160 = 538.6 s implied; decoded 520 s (VBR sample).
        (_frame(0x10) + _VBR_160, 2692.9, 520.0),
    ],
    ids=["steady-stream", "vbr-stream"],
)
def test_a_mismatch_the_leading_frame_explains_is_attention(
    tmp_path: Path, payload: bytes, header: float, decoded: float
) -> None:
    result = _audit_result(tmp_path, payload, header_seconds=header, decoded_seconds=decoded)

    mismatch = _mismatch(result)
    assert mismatch.severity == "attention"
    assert "The first frame's bitrate explains it" in mismatch.summary
    assert result.state == "attention"
    assert {finding.code for finding in result.findings} == {
        "leading_frame_bitrate_mismatch",
        "fingerprint_duration_mismatch",
    }
    assert all(finding.severity == "attention" for finding in result.findings)


@pytest.mark.parametrize(
    ("payload", "header", "decoded"),
    [
        # The frames imply 450 s, but fpcalc decoded only 300 s: something else is wrong.
        (_frame(0x10) + _frame(0xB0) * 20, 2700.0, 300.0),
        # The header is shorter than the decoded audio although the first frame would inflate it.
        (_frame(0x10) + _frame(0xB0) * 20, 2700.0, 4000.0),
        # No leading-frame finding: a steady stream whose header disagrees with the decode.
        (_frame(0xB0) * 20, 2700.0, 460.0),
    ],
    ids=["decoded-too-short", "wrong-direction", "no-leading-frame"],
)
def test_a_mismatch_the_leading_frame_does_not_explain_stays_fail(
    tmp_path: Path, payload: bytes, header: float, decoded: float
) -> None:
    result = _audit_result(tmp_path, payload, header_seconds=header, decoded_seconds=decoded)

    mismatch = _mismatch(result)
    assert mismatch.severity == "fail"
    assert "explains" not in mismatch.summary
    assert result.state == "fail"


def test_an_explained_mismatch_does_not_hide_other_damage(tmp_path: Path) -> None:
    payload = _frame(0x10) + _frame(0xB0) * 20 + _frame(0xB0)[:100]  # truncated final frame

    result = _audit_result(tmp_path, payload, header_seconds=2700.0, decoded_seconds=460.0)

    assert _mismatch(result).severity == "attention"
    assert result.state == "fail"
    assert "truncated_final_frame" in {finding.code for finding in result.findings}


@pytest.mark.parametrize(
    ("decoded", "recovery"),
    [(460.0, False), (300.0, True)],
    ids=["explained", "unexplained"],
)
def test_full_auto_source_health_follows_the_explained_mismatch(
    tmp_path: Path, decoded: float, recovery: bool
) -> None:
    """Before 0.7.20 a bogus-first-frame file failed the audit and Full Auto sent it to source
    recovery (the audio plays normally); an unexplained mismatch still does."""

    path = tmp_path / "audio.mp3"
    path.write_bytes(_frame(0x10) + _frame(0xB0) * 20)
    identity = path.stat()
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        record = InventoryRepository(session).upsert_discovered_file(
            path=path,
            size_bytes=identity.st_size,
            modified_time_ns=identity.st_mtime_ns,
            status="ok",
        )
        session.commit()
    AudioIntegrityAuditService(
        session_factory,
        inspector=lambda _path: InspectionResult(
            status="no_id3",
            metadata=EMPTY_ID3_METADATA,
            technical=TechnicalMetadata(2700.0, 32_000, 44_100, 2),
        ),
    ).audit((replace(record, fingerprint_duration_seconds=decoded),), _NeverCancelled())
    with session_factory() as session:
        audited = InventoryRepository(session).get_by_path(path)
    assert audited is not None
    service: Any = SimpleNamespace(
        _known_good_application_backup=lambda *_args, **_kwargs: None,
        _full_auto_manually_approved_without_fingerprint=lambda _inventory: False,
        # 0.8.37 (part RP): no full-decode result for the file.
        _full_auto_decode_damage=lambda _source, _inventory: None,
    )

    outcome = AutomationService._full_auto_source_health_outcome(service, path, inventory=audited)

    assert audited.audio_integrity_state == ("fail" if recovery else "attention")
    if recovery:
        assert outcome is not None and outcome["outcome"] == "source_recovery_required"
        assert outcome["classification"]["signals"] == ["audio integrity failed"]
    else:
        assert outcome is None


class _NeverCancelled:
    def is_cancelled(self) -> bool:
        return False


# ---- 2. Review names the duration anomaly ------------------------------------------------------


def _material(local: float, expected: float) -> str:
    delta = local - expected
    return (
        f"Material duration anomaly: Local duration {local:.1f} s; expected {expected:.1f} s; "
        f"difference {delta:+.1f} s. A different edit, truncated file, or extended recording "
        "remains possible."
    )


def test_both_stored_summary_forms_are_read() -> None:
    assert duration_summary_seconds(_material(377.0, 259.0)) == (377.0, 259.0)
    assert duration_summary_seconds(
        "Strong duration anomaly: local audio is 120.0 s, 60.0 s (33.3%) shorter than the "
        "180.0 s reference. Possible truncated or extended audio."
    ) == (120.0, 180.0)
    assert duration_summary_seconds(
        "No material anomaly: Local duration 239.2 s; reference 240.0 s; difference -0.8 s is "
        "within the 19.2 s tolerance."
    ) == (239.2, 240.0)
    assert duration_summary_seconds("No provider duration was available.") is None
    assert duration_summary_seconds(None) is None


@pytest.mark.parametrize(
    ("local", "expected", "names_more", "damage", "kind", "percent"),
    [
        (377.0, 259.0, False, False, "extended", 45.6),  # Shaggy "It Wasn't Me"
        (170.0, 211.0, False, False, "edit", -19.4),  # Toby Keith "Beer for My Horses"
        (241.0, 171.0, True, False, "medley", 40.9),  # Graham Nash "Chicago ..."
        (241.0, 171.0, False, False, "extended", 40.9),
        (120.0, 240.0, False, True, "truncated", -50.0),
        (120.0, 240.0, False, False, "edit", -50.0),  # much shorter, but no audit finding
        (200.0, 240.0, False, True, "edit", -16.7),  # an audit finding, but not much shorter
        (236.0, 240.0, True, True, None, -1.7),  # within tolerance: no anomaly
    ],
)
def test_review_classifies_material_anomalies(
    local: float,
    expected: float,
    names_more: bool,
    damage: bool,
    kind: str | None,
    percent: float,
) -> None:
    comparison = review_duration_comparison(
        evidence_summary=_material(local, expected),
        header_seconds=local,
        decoded_seconds=local,
        title_names_more=names_more,
        integrity_damage=damage,
    )

    assert comparison == DurationComparison(local, expected, percent, kind)  # type: ignore[arg-type]


def test_review_replaces_a_stale_header_comparison_with_the_decoded_length() -> None:
    """Research before 0.7.20 stored "Local duration 2692.9 s; expected 336.0 s" for "Danger"."""

    comparison = review_duration_comparison(
        evidence_summary=_material(2692.9, 336.0),
        header_seconds=2692.9,
        decoded_seconds=477.8,
    )

    assert comparison == DurationComparison(477.8, 336.0, 42.2, "extended", 2692.9)
    assert duration_anomaly_phrase(comparison) == (
        "Duration anomaly (extended): local 478 s vs expected 336 s (+42%); "
        "the file header claims 2693 s."
    )


def test_review_names_an_unreliable_header_without_an_anomaly() -> None:
    agreeing = review_duration_comparison(
        evidence_summary=_material(1435.2, 240.0),
        header_seconds=1435.2,
        decoded_seconds=239.2,
    )
    without_reference = review_duration_comparison(
        evidence_summary=None, header_seconds=827.7, decoded_seconds=199.8
    )

    assert agreeing == DurationComparison(239.2, 240.0, -0.3, "header", 1435.2)
    assert duration_anomaly_phrase(agreeing) == (
        "Duration note (unreliable file header): the header claims 1435 s, the audio decodes "
        "to 239 s, matching the expected 240 s."
    )
    assert without_reference == DurationComparison(199.8, None, None, "header", 827.7)
    # Nothing to say without a reference length or a header problem.
    assert (
        review_duration_comparison(evidence_summary=None, header_seconds=180.0, decoded_seconds=180)
        is None
    )
    assert duration_anomaly_phrase(None) is None


def _seed_queue(
    tmp_path: Path,
    *,
    local: float,
    expected: float,
    current_title: str = "It Wasn't Me",
    proposed_title: str = "It Wasn't Me",
    name: str = "Shaggy - It Wasn't Me.mp3",
    findings: list[dict[str, str]] | None = None,
) -> ReviewQueueItem:
    session_factory, record = _inventory(
        tmp_path,
        header=local,
        decoded=local,
        name=name,
        title=current_title,
        artist="Shaggy",
        findings=findings,
    )
    proposal = CandidateProposal(
        provider="musicbrainz-deep-research",
        provider_recording_id="recording-1",
        provider_release_id=None,
        title=proposed_title,
        artist="Shaggy",
        album="Hot Shot",
        release_group_id=None,
        release_date="2000-08-08",
        original_release_date="2000-08-08",
        edition=None,
        source_url=None,
        confidence_score=0.624,
        rank=1,
        query_summary="Deep Research used canonical recording data.",
        retrieved_at=_NOW,
        evidence=(
            EvidenceItem(
                source="MusicBrainz",
                kind="duration_integrity",
                supports=False,
                weight=0.3,
                summary=_material(local, expected),
                source_url=None,
                retrieved_at=_NOW,
            ),
        ),
    )
    with session_factory() as session:
        IdentificationReviewRepository(session).replace_candidates(record.path, (proposal,))
        session.commit()
    with session_factory() as session:
        item = IdentificationReviewRepository(session).get_queue_item(record.path)
    assert item is not None
    return item


def test_review_queue_row_carries_the_duration_fields_and_reason(tmp_path: Path) -> None:
    item = _seed_queue(tmp_path, local=377.0, expected=259.0)

    assert item.duration_local_seconds == 377.0
    assert item.duration_expected_seconds == 259.0
    assert item.duration_delta_percent == 45.6
    assert item.duration_kind == "extended"
    assert item.duration_header_seconds is None
    assert item.reason == (
        "Deep Research used canonical recording data. "
        "Duration anomaly (extended): local 377 s vs expected 259 s (+46%)."
    )
    # review.list (API, MCP, CLI) serializes the same fields.
    document = jsonable(item)
    assert isinstance(document, dict)
    assert document["duration_kind"] == "extended"
    assert document["duration_delta_percent"] == 45.6


def test_review_queue_row_without_an_anomaly_names_no_kind(tmp_path: Path) -> None:
    item = _seed_queue(tmp_path, local=258.0, expected=259.0)

    assert (item.duration_local_seconds, item.duration_expected_seconds) == (258.0, 259.0)
    assert item.duration_kind is None
    assert item.reason == "Deep Research used canonical recording data."


def test_review_queue_row_names_a_medley(tmp_path: Path) -> None:
    item = _seed_queue(
        tmp_path,
        local=241.0,
        expected=171.0,
        current_title="Chicago We Can Change The World",
        proposed_title="Chicago",
        name="Graham Nash - Chicago.mp3",
    )

    assert item.duration_kind == "medley"
    assert "Duration anomaly (medley): local 241 s vs expected 171 s (+41%)." in item.reason


def test_review_queue_row_names_a_truncated_file_from_the_audit(tmp_path: Path) -> None:
    damaged = [{"code": "truncated_final_frame", "severity": "fail", "summary": "Truncated."}]
    quality_only = [{"code": "low_bitrate", "severity": "attention", "summary": "64 kbps."}]

    assert (
        _seed_queue(tmp_path / "a", local=120.0, expected=240.0, findings=damaged).duration_kind
        == "truncated"
    )
    assert (
        _seed_queue(tmp_path / "b", local=120.0, expected=240.0, findings=quality_only)
    ).duration_kind == "edit"


def test_a_mismatch_the_leading_frame_explains_is_not_damage() -> None:
    mismatch_fail = ("fingerprint_duration_mismatch", "fail")
    mismatch_attention = ("fingerprint_duration_mismatch", "attention")
    leading = ("leading_frame_bitrate_mismatch", "attention")

    assert audit_findings_report_damage({mismatch_fail})
    assert audit_findings_report_damage({mismatch_attention})
    assert audit_findings_report_damage({("truncated_final_frame", "fail"), leading})
    # The audit downgrades a mismatch the first frame explains to Attention: not damage.
    assert not audit_findings_report_damage({mismatch_attention, leading})
    # A mismatch it left at Fail beside the leading frame is not explained: still damage.
    assert audit_findings_report_damage({mismatch_fail, leading})
    assert not audit_findings_report_damage(
        {("low_bitrate", "attention"), ("unusual_sample_rate", "attention")}
    )


# ---- 3. a medley title is kept ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("witness", "names_more"),
    [
        ("Chicago We Can Change The World", True),
        ("Chicago / We Can Change the World", True),
        ("Chicago (We Can Change the World)", True),
        ("Intro / Chicago", True),  # a separated one-word segment
        ("Chicago Blues", False),  # run-on text needs two content words
        ("Chicago (Radio Edit)", False),
        ("Chicago (Album Version)", False),
        ("Chicago (Remastered 2009)", False),
        ("Chicago - 2009 Remaster", False),
        ("Chicago (Live)", False),
        ("Chicago feat. David Crosby", False),
        ("Chicago Part 2", False),
        ("Chicago", False),
        ("Songs for Beginners", False),
        (None, False),
    ],
)
def test_title_names_another_segment(witness: str | None, names_more: bool) -> None:
    assert title_names_another_segment(witness, "Chicago") is names_more


def test_medley_needs_a_materially_longer_file() -> None:
    def medley(local: float | None, expected: float | None) -> bool:
        return medley_title_in_doubt(
            "Chicago We Can Change The World",
            "Chicago",
            filename_title=None,
            local_seconds=local,
            expected_seconds=expected,
        )

    assert medley(241.0, 171.0)
    assert not medley(180.0, 171.0)  # within the shared tolerance
    assert not medley(120.0, 171.0)  # shorter: an edit, not a medley
    assert not medley(None, 171.0)
    assert not medley(241.0, None)


def test_the_filename_can_witness_a_medley() -> None:
    assert medley_title_in_doubt(
        "Chicago",
        "Chicago",
        filename_title="Chicago - We Can Change the World",
        local_seconds=241.0,
        expected_seconds=171.0,
    )


def test_a_medley_title_is_kept_although_the_filename_spells_the_proposal() -> None:
    """Graham Nash: the filename's "Chicago" used to confirm the truncation (0.7.19 rule)."""

    def in_doubt(**durations: float) -> bool:
        return research_title_in_doubt(
            "Chicago We Can Change The World",
            "Chicago",
            "Songs for Beginners",
            filename_title="Chicago",
            **durations,
        )

    assert in_doubt() is False  # without durations: the 0.7.19 decision, unchanged
    assert in_doubt(local_seconds=241.0, expected_seconds=171.0) is True
    assert in_doubt(local_seconds=175.0, expected_seconds=171.0) is False


@pytest.mark.parametrize(
    ("current", "proposed", "in_doubt"),
    [
        # Default-cut labels are still dropped and written, even on a longer file.
        ("It's Goin' Down (Explicit Version)", "It's Goin' Down", False),
        ("Chicago (Album Version)", "Chicago", False),
        # Version labels were already kept; they stay kept for their own reason.
        ("Chicago (Radio Edit)", "Chicago", True),
        ("Chicago (Remastered 2009)", "Chicago", True),
    ],
)
def test_version_labels_keep_their_existing_decisions(
    current: str, proposed: str, in_doubt: bool
) -> None:
    for durations in ({}, {"local_seconds": 300.0, "expected_seconds": 200.0}):
        assert research_title_in_doubt(current, proposed, None, **durations) is in_doubt


def test_full_auto_uses_the_rows_durations_only_for_its_top_candidate(tmp_path: Path) -> None:
    item: Any = SimpleNamespace(
        top_candidate_id="top", duration_local_seconds=241.0, duration_expected_seconds=171.0
    )
    path = tmp_path / "Graham Nash - Chicago.mp3"

    def in_doubt(candidate_id: str | None) -> bool:
        return _full_auto_title_in_doubt(
            "Chicago We Can Change The World",
            "Chicago",
            None,
            path,
            item=item,
            candidate_id=candidate_id,
        )

    assert in_doubt(None) and in_doubt("top")
    assert not in_doubt("another")


def test_review_checks_title_segments_only_for_a_longer_file() -> None:
    checked: list[str] = []

    def title_matches() -> bool:
        checked.append("title")
        return False

    ordinary = review_duration_comparison(
        evidence_summary=_material(239.0, 240.0),
        header_seconds=239.0,
        decoded_seconds=239.0,
        title_names_more=title_matches,
    )
    assert ordinary is not None and ordinary.kind is None
    assert checked == []

    longer = review_duration_comparison(
        evidence_summary=_material(361.0, 240.0),
        header_seconds=361.0,
        decoded_seconds=361.0,
        title_names_more=title_matches,
    )
    assert longer is not None and longer.kind == "extended"
    assert checked == ["title"]
