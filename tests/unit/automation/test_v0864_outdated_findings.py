"""0.8.64: Full Auto's repairs, the cover write's trim and the Full decode check never decide on
a saved audio finding from an older audit version.

0.8.63 (``domain/audit_currency``) made such a finding "outdated": unknown, never damage. Full
Auto's trim of a cut-short last MP3 frame, its rewrite of a wrong duration header, its
source-health gate, the cover write's trim and the Full decode check still read the saved
finding as it was. Now each one checks the file again first (today's audit, read-only and in
memory), or leaves the file out with a plain reason when it cannot.

Each case covers a current finding, an outdated one and no finding. Synthetic MPEG frames,
temporary folders and invented names only.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from sqlalchemy import update

import beatneat.automation.service as automation_module
from beatneat.application import audio_integrity
from beatneat.application.truncated_frame_repair import locate_truncated_final_frame
from beatneat.automation import decode_verify_runs
from beatneat.automation.decode_verify_runs import DecodeVerifyRuns
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.audio_repair_repository import AudioRepairRepository
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.audit_currency import AUDIT_VERSION, CURRENCY_FIELDS, V8_AUDIT_VERSION

# MPEG-1 Layer III, 128 kbps, 44.1 kHz, no padding: 417-byte frames.
_HEADER = bytes.fromhex("fffb9000")
_FRAME = _HEADER + bytes(413)
_ID3V1 = b"TAG" + bytes(125)
# A version today's audit does not stand behind: its findings are outdated.
OLDER = "media-structural-v3"
TRIM = [
    {
        "code": "truncated_final_frame",
        "severity": "fail",
        "summary": "A final MPEG frame header declares bytes beyond the available audio tail.",
    }
]
HEADER = [
    {
        "code": "duration_header_wrong",
        "severity": "fail",
        "summary": "The header gives players a wrong playing time.",
    }
]
DAMAGE = [{"code": "parser_failed", "severity": "fail", "summary": "The parser could not read it."}]
# Words a plain reason never holds (no finding codes).
CODES = ("truncated_final_frame", "duration_header_wrong", "parser_failed", "integrity_outdated")


def _mp3(*, partial: int) -> bytes:
    """400 whole frames, then (``partial`` > 0) a cut-short last frame, then an ID3v1 tag."""

    return _FRAME * 400 + (_FRAME[:partial] if partial else b"") + _ID3V1


def _service(tmp_path: Path, **settings: Any) -> AutomationService:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    service.update_settings(
        {
            "backup_directory": str(tmp_path / "backups"),
            "truncated_frame_handling": "repair",
            "duration_header_handling": "repair",
            **settings,
        }
    )
    return service


def _track(
    service: AutomationService,
    path: Path,
    data: bytes,
    *,
    findings: list[dict[str, str]],
    version: str,
    state: str = "fail",
) -> Path:
    """A Library file whose saved audit is ``state`` with ``findings``, by audit ``version``."""

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    stat_result = path.stat()
    with service.session_factory.begin() as session:
        repository = InventoryRepository(session)
        record = repository.upsert_discovered_file(
            path=path,
            size_bytes=stat_result.st_size,
            modified_time_ns=stat_result.st_mtime_ns,
            status="ok",
        )
        assert repository.save_audio_integrity_if_current(
            inventory_record_id=record.id,
            expected_size_bytes=stat_result.st_size,
            expected_modified_time_ns=stat_result.st_mtime_ns,
            state=state,
            summary=f"{state.title()} · {len(findings)} audit finding(s)",
            findings_document=json.dumps(findings),
            audit_version=version,
            checked_at=datetime(2026, 11, 1, tzinfo=UTC),
        )
    return path


def _receipts(service: AutomationService, path: Path) -> tuple[object, ...]:
    with service.session_factory() as session:
        return AudioRepairRepository(session).list_for_path(path)


@pytest.fixture
def judged(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[Path]]:
    """Records each file today's audit checks again in memory (``judge_in_memory``)."""

    calls: list[Path] = []
    original = audio_integrity.judge_in_memory

    def spy(record: Any, **kwargs: Any) -> Any:
        calls.append(Path(record.path))
        return original(record, **kwargs)

    monkeypatch.setattr(audio_integrity, "judge_in_memory", spy)
    yield calls


@pytest.fixture
def unjudgeable(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[Path]]:
    """Today's audit cannot judge the bytes (the file changed, or its storage did not answer)."""

    calls: list[Path] = []

    def cannot(record: Any, **_kwargs: Any) -> None:
        calls.append(Path(record.path))
        return None

    monkeypatch.setattr(audio_integrity, "judge_in_memory", cannot)
    yield calls


def _plain(message: str) -> None:
    assert "older version" in message
    assert "Check files again" in message
    assert not any(code in message for code in CODES)


# -- Full Auto's trim of a cut-short last frame -----------------------------------------------


def test_a_current_trim_finding_is_trimmed_before_the_write(
    tmp_path: Path, judged: list[Path]
) -> None:
    service = _service(tmp_path)
    try:
        song = _track(
            service,
            tmp_path / "music" / "Synthetic Act - Current.mp3",
            _mp3(partial=150),
            findings=TRIM,
            version=AUDIT_VERSION,
        )
        trimmed = service._full_auto_repair_truncated_frame_before_write(song)
        assert trimmed is not None
        assert song.read_bytes() == _FRAME * 400 + _ID3V1
        assert judged == []  # a current finding is read as it is
    finally:
        service.close()


def test_an_outdated_trim_finding_is_checked_again_before_any_trim(
    tmp_path: Path, judged: list[Path]
) -> None:
    service = _service(tmp_path)
    try:
        cut = _track(
            service,
            tmp_path / "music" / "Synthetic Act - Still Cut.mp3",
            _mp3(partial=150),
            findings=TRIM,
            version=OLDER,
        )
        whole = _track(
            service,
            tmp_path / "music" / "Synthetic Act - Whole Now.mp3",
            _mp3(partial=0),
            findings=TRIM,
            version=OLDER,
        )
        before = whole.read_bytes()

        # Today's audit still finds the cut-short frame: it is trimmed as before.
        assert service._full_auto_repair_truncated_frame_before_write(cut) is not None
        assert locate_truncated_final_frame(cut.read_bytes()) is None
        # Today's audit finds the file whole: nothing to trim, nothing refused.
        assert service._full_auto_repair_truncated_frame_before_write(whole) is None
        assert whole.read_bytes() == before
        assert _receipts(service, whole) == ()
        assert judged == [cut, whole]
    finally:
        service.close()


def test_an_outdated_trim_finding_that_cannot_be_checked_again_leaves_the_file_out(
    tmp_path: Path, unjudgeable: list[Path]
) -> None:
    service = _service(tmp_path)
    try:
        song = _track(
            service,
            tmp_path / "music" / "Synthetic Act - Unknown.mp3",
            _mp3(partial=150),
            findings=TRIM,
            version=OLDER,
        )
        before = song.read_bytes()
        with pytest.raises(automation_module._FullAutoExpectedOutcome) as stopped:
            service._full_auto_repair_truncated_frame_before_write(song)
        assert stopped.value.outcome == "source_recovery_required"
        assert stopped.value.classification is not None
        assert stopped.value.classification["status"] == "integrity_outdated"
        _plain(stopped.value.message)
        assert song.read_bytes() == before
        assert _receipts(service, song) == ()
        assert unjudgeable == [song]
    finally:
        service.close()


def test_no_finding_means_no_trim_and_no_read(tmp_path: Path, judged: list[Path]) -> None:
    service = _service(tmp_path)
    try:
        song = _track(
            service,
            tmp_path / "music" / "Synthetic Act - Clean.mp3",
            _mp3(partial=150),
            findings=[],
            version=AUDIT_VERSION,
            state="pass",
        )
        before = song.read_bytes()
        assert service._full_auto_repair_truncated_frame_before_write(song) is None
        assert song.read_bytes() == before
        assert judged == []
    finally:
        service.close()


# -- Full Auto's rewrite of a wrong duration header -------------------------------------------


class _Repairs:
    """The duration header repair, recorded instead of run (it needs ffmpeg)."""

    def __init__(self) -> None:
        self.calls: list[Path] = []

    def repair_duration_header_before_write(self, path: Path) -> dict[str, Any]:
        self.calls.append(path)
        return {
            "state": "REPAIRED",
            "repair_id": "repair-1",
            "before_sha256": "0" * 64,
            "before_size_bytes": 1,
            "after_sha256": "1" * 64,
            "after_size_bytes": 1,
        }


@pytest.fixture
def repairs(monkeypatch: pytest.MonkeyPatch) -> _Repairs:
    recorded = _Repairs()
    monkeypatch.setattr(AutomationService, "_audio_repairs", lambda _self: recorded)
    return recorded


def test_a_current_header_finding_is_rewritten_before_the_write(
    tmp_path: Path, repairs: _Repairs, judged: list[Path]
) -> None:
    service = _service(tmp_path)
    try:
        song = _track(
            service,
            tmp_path / "music" / "Synthetic Act - Header.mp3",
            _mp3(partial=0),
            findings=HEADER,
            version=AUDIT_VERSION,
        )
        done = service._full_auto_repair_duration_header_before_write(song)
        assert done is not None and done[0] == "repair-1"
        assert repairs.calls == [song]
        assert judged == []
    finally:
        service.close()


def test_an_outdated_header_finding_is_checked_again_before_any_rewrite(
    tmp_path: Path, repairs: _Repairs, judged: list[Path]
) -> None:
    service = _service(tmp_path)
    try:
        song = _track(
            service,
            tmp_path / "music" / "Synthetic Act - Header Fine Now.mp3",
            _mp3(partial=0),
            findings=HEADER,
            version=OLDER,
        )
        # Today's audit finds nothing wrong with the header: nothing is rewritten.
        assert service._full_auto_repair_duration_header_before_write(song) is None
        assert repairs.calls == []
        assert judged == [song]
    finally:
        service.close()


def test_an_outdated_header_finding_that_cannot_be_checked_again_leaves_the_file_out(
    tmp_path: Path, repairs: _Repairs, unjudgeable: list[Path]
) -> None:
    service = _service(tmp_path)
    try:
        song = _track(
            service,
            tmp_path / "music" / "Synthetic Act - Header Unknown.mp3",
            _mp3(partial=0),
            findings=HEADER,
            version=OLDER,
        )
        with pytest.raises(automation_module._FullAutoExpectedOutcome) as stopped:
            service._full_auto_repair_duration_header_before_write(song)
        assert stopped.value.outcome == "source_recovery_required"
        _plain(stopped.value.message)
        assert repairs.calls == []
        assert unjudgeable == [song]
    finally:
        service.close()


def test_no_header_finding_means_no_rewrite(
    tmp_path: Path, repairs: _Repairs, judged: list[Path]
) -> None:
    service = _service(tmp_path)
    try:
        song = _track(
            service,
            tmp_path / "music" / "Synthetic Act - Header Clean.mp3",
            _mp3(partial=0),
            findings=[],
            version=AUDIT_VERSION,
            state="pass",
        )
        assert service._full_auto_repair_duration_header_before_write(song) is None
        assert repairs.calls == [] and judged == []
    finally:
        service.close()


# -- Full Auto's source-health gate -----------------------------------------------------------


def test_the_gate_holds_a_current_failure_as_before(tmp_path: Path, judged: list[Path]) -> None:
    service = _service(tmp_path)
    try:
        song = _track(
            service,
            tmp_path / "music" / "Synthetic Act - Broken.mp3",
            _mp3(partial=0),
            findings=DAMAGE,
            version=AUDIT_VERSION,
        )
        held = service._full_auto_source_health_outcome(song)
        assert held is not None and held["outcome"] == "source_recovery_required"
        assert held["classification"]["status"] == "external_known_good_source_required"
        assert held["classification"]["damaged_source"] is True
        assert judged == []
    finally:
        service.close()


def test_the_gate_checks_an_outdated_failure_again_instead_of_holding_it(
    tmp_path: Path, judged: list[Path]
) -> None:
    service = _service(tmp_path)
    try:
        damaged_then = _track(
            service,
            tmp_path / "music" / "Synthetic Act - Fine Today.mp3",
            _mp3(partial=0),
            findings=DAMAGE,
            version=OLDER,
        )
        trimmed_since = _track(
            service,
            tmp_path / "music" / "Synthetic Act - Trimmed Since.mp3",
            _mp3(partial=0),
            findings=TRIM,
            version=OLDER,
        )
        # Today's audit passes both: neither is held on what the older audit said.
        assert service._full_auto_source_health_outcome(damaged_then) is None
        assert service._full_auto_source_health_outcome(trimmed_since) is None
        assert judged == [damaged_then, trimmed_since]
    finally:
        service.close()


def test_the_gate_leaves_out_an_outdated_failure_it_cannot_check_again(
    tmp_path: Path, unjudgeable: list[Path]
) -> None:
    service = _service(tmp_path)
    try:
        song = _track(
            service,
            tmp_path / "music" / "Synthetic Act - Not Checked.mp3",
            _mp3(partial=0),
            findings=DAMAGE,
            version=OLDER,
        )
        held = service._full_auto_source_health_outcome(song)
        assert held is not None and held["outcome"] == "source_recovery_required"
        classification = held["classification"]
        assert classification["status"] == "integrity_outdated"
        assert classification["damaged_source"] is False
        assert classification["signals"] == ["checked by an older version"]
        _plain(held["message"])
        # The read-only review names it and its next step apart from damage.
        review = service.source_recovery_review([song])
        (item,) = review["items"]
        assert item["status"] == "integrity_outdated"
        assert item["recommended_action"] == "check_again"
        assert review["counts"]["integrity_outdated"] == 1
        assert review["counts"]["external_known_good_source_required"] == 0
        assert review["mutated_media"] is False
    finally:
        service.close()


def test_full_autos_first_gate_leaves_an_outdated_failure_to_the_preparations_audit(
    tmp_path: Path, judged: list[Path]
) -> None:
    service = _service(tmp_path)
    try:
        song = _track(
            service,
            tmp_path / "music" / "Synthetic Act - Later.mp3",
            _mp3(partial=0),
            findings=DAMAGE,
            version=OLDER,
        )
        # Before the preparation, an outdated verdict is unknown and no file is read: the
        # preparation's integrity audit checks the file again before the next gate.
        assert service._full_auto_source_health_outcome(song, judge_outdated=False) is None
        assert judged == []
    finally:
        service.close()


def test_no_finding_passes_the_gate(tmp_path: Path, judged: list[Path]) -> None:
    service = _service(tmp_path)
    try:
        song = _track(
            service,
            tmp_path / "music" / "Synthetic Act - Passed.mp3",
            _mp3(partial=0),
            findings=[],
            version=AUDIT_VERSION,
            state="pass",
        )
        assert service._full_auto_source_health_outcome(song) is None
        assert judged == []
    finally:
        service.close()


# -- the cover write's trim -------------------------------------------------------------------


def _photo(path: Path) -> Path:
    buffer = BytesIO()
    Image.new("RGB", (400, 400), "teal").save(buffer, format="PNG")
    path.write_bytes(buffer.getvalue())
    return path


@pytest.mark.parametrize(
    ("version", "findings", "partial", "trims"),
    [
        (AUDIT_VERSION, TRIM, 150, True),  # current: trimmed with the cover
        (OLDER, TRIM, 150, True),  # outdated, still cut short today: trimmed
        (OLDER, TRIM, 0, False),  # outdated, whole today: no trim planned
        (AUDIT_VERSION, [], 150, False),  # no finding: no trim
    ],
)
def test_the_cover_writes_trim_follows_todays_verdict(
    tmp_path: Path, version: str, findings: list[dict[str, str]], partial: int, trims: bool
) -> None:
    service = _service(tmp_path, embed_artwork=True)
    try:
        song = _track(
            service,
            tmp_path / "music" / "Synthetic Act - Cover.mp3",
            _mp3(partial=partial),
            findings=findings,
            version=version,
            state="fail" if findings else "pass",
        )
        photo = _photo(tmp_path / "cover.png")
        preview = service.preview_cover_only(song, image_path=str(photo))
        # A preview without a trim leaves the list out.
        assert (preview.get("source_trim_paths") or []) == ([str(song)] if trims else [])
    finally:
        service.close()


def test_the_cover_write_refuses_an_outdated_trim_it_cannot_check_again(
    tmp_path: Path, unjudgeable: list[Path]
) -> None:
    service = _service(tmp_path, embed_artwork=True)
    try:
        song = _track(
            service,
            tmp_path / "music" / "Synthetic Act - Cover Unknown.mp3",
            _mp3(partial=150),
            findings=TRIM,
            version=OLDER,
        )
        photo = _photo(tmp_path / "cover.png")
        before = song.read_bytes()
        with pytest.raises(ValueError) as refused:
            service.preview_cover_only(song, image_path=str(photo))
        _plain(str(refused.value))
        assert song.name in str(refused.value)
        assert song.read_bytes() == before
    finally:
        service.close()


def test_a_cover_write_without_repairs_refuses_only_a_trim_today_needs(
    tmp_path: Path, unjudgeable: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _service(tmp_path)
    try:
        current = _track(
            service,
            tmp_path / "music" / "Synthetic Act - Needs Trim.mp3",
            _mp3(partial=150),
            findings=TRIM,
            version=AUDIT_VERSION,
        )
        outdated = _track(
            service,
            tmp_path / "music" / "Synthetic Act - Trim Unknown.mp3",
            _mp3(partial=150),
            findings=TRIM,
            version=OLDER,
        )
        clean = _track(
            service,
            tmp_path / "music" / "Synthetic Act - No Trim.mp3",
            _mp3(partial=0),
            findings=[],
            version=AUDIT_VERSION,
            state="pass",
        )
        with pytest.raises(ValueError, match="Repair the truncated final frame"):
            service._refuse_artwork_source_repair(current)
        with pytest.raises(ValueError) as refused:
            service._refuse_artwork_source_repair(outdated)
        _plain(str(refused.value))
        service._refuse_artwork_source_repair(clean)
        assert unjudgeable == [outdated]
        # An outdated finding that today's audit no longer makes is no refusal.
        monkeypatch.undo()
        whole = _track(
            service,
            tmp_path / "music" / "Synthetic Act - Whole Again.mp3",
            _mp3(partial=0),
            findings=TRIM,
            version=OLDER,
        )
        service._refuse_artwork_source_repair(whole)
    finally:
        service.close()


def _remark(service: AutomationService, source: Path, **values: Any) -> None:
    with service.session_factory.begin() as session:
        session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.path == str(source))
            .values(**values)
        )


@pytest.mark.parametrize(
    ("before", "after", "words"),
    [
        # The trim the preview showed is unknown now.
        ((TRIM, AUDIT_VERSION, "fail"), (TRIM, OLDER, "fail"), "older version"),
        # Today's audit no longer names it.
        ((TRIM, AUDIT_VERSION, "fail"), ([], AUDIT_VERSION, "pass"), "fresh cover preview"),
        # A trim the preview did not show is needed now.
        (([], AUDIT_VERSION, "pass"), (TRIM, AUDIT_VERSION, "fail"), "fresh cover preview"),
        # ... or is unknown now.
        (([], AUDIT_VERSION, "pass"), (TRIM, OLDER, "fail"), "older version"),
    ],
)
def test_a_held_cover_preview_is_refused_when_its_trim_decision_changed(
    tmp_path: Path,
    unjudgeable: list[Path],
    before: tuple[Any, str, str],
    after: tuple[Any, str, str],
    words: str,
) -> None:
    """T1010: the confirmation binds the bytes, not the verdict that authorized the trim."""

    service = _service(tmp_path, embed_artwork=True)
    try:
        song = _track(
            service,
            tmp_path / "music" / "Synthetic Act - Held Cover.mp3",
            _mp3(partial=150),
            findings=before[0],
            version=before[1],
            state=before[2],
        )
        original = song.read_bytes()
        preview = service.preview_cover_only(song, image_path=str(_photo(tmp_path / "c.png")))
        assert bool(preview.get("source_trim_paths")) is bool(before[0])
        _remark(
            service,
            song,
            audio_integrity_findings=json.dumps(after[0]),
            audio_integrity_version=after[1],
            audio_integrity_state=after[2],
        )
        with pytest.raises(ValueError, match=words):
            service.execute_cover_only(
                song, confirmation_id=str(preview["confirmation_id"]), synchronize_plex=False
            )
        assert song.read_bytes() == original
        assert _receipts(service, song) == ()
    finally:
        service.close()


@pytest.mark.parametrize(
    ("version", "words"), [(OLDER, "older version"), (AUDIT_VERSION, "Repair the truncated")]
)
def test_a_no_repair_cover_preview_checks_every_file_it_would_write(
    tmp_path: Path, unjudgeable: list[Path], version: str, words: str
) -> None:
    from tests.unit.automation.test_v0770_cover_only_writes import _add_track
    from tests.unit.automation.test_v0861_repair_on_apply import _seeded

    seeded, service = _seeded(
        tmp_path, "review-outdated-sibling", truncated_frame_handling="repair"
    )
    try:
        track, sibling = (
            _add_track(
                seeded,
                f"{title}.mp3",
                album="Fixture Album",
                album_artist="Fixture Act",
                title=title,
            )
            for title in ("Anchor", "Sibling")
        )
        photo = _photo(tmp_path / "fixture-cover.png")

        def preview() -> dict[str, Any]:
            return service.preview_cover_only(
                track,
                image_path=photo,
                scope="cohort",
                paths=(track, sibling),
                allow_source_repair=False,
            )

        # No finding: both files are in the preview.
        assert str(sibling) in preview()["cohort_paths"]
        _remark(
            service,
            sibling,
            audio_integrity_state="fail",
            audio_integrity_findings=json.dumps(TRIM),
            audio_integrity_version=version,
        )
        # The file that prevents the write is named before anything is confirmed.
        with pytest.raises(ValueError, match=words) as refused:
            preview()
        assert sibling.name in str(refused.value)
    finally:
        service.close()


# -- the fingerprint exception, and the recovery review's words -----------------------------------


@pytest.mark.parametrize("approved", [True, False])
def test_a_manual_fingerprint_exception_keeps_an_unknown_audit_to_a_recheck(
    tmp_path: Path, unjudgeable: list[Path], monkeypatch: pytest.MonkeyPatch, approved: bool
) -> None:
    service = _service(tmp_path)
    try:
        song = _track(
            service,
            tmp_path / "music" / "Synthetic Act - No Fingerprint.mp3",
            _mp3(partial=0),
            findings=DAMAGE,
            version=OLDER,
        )
        _remark(service, song, fingerprint_state="failed")
        monkeypatch.setattr(
            service, "_full_auto_manually_approved_without_fingerprint", lambda _record: approved
        )
        (item,) = service.source_recovery_review([song])["items"]
        # Held either way; without the approval the failed fingerprint still counts.
        if approved:
            assert (item["status"], item["recommended_action"], item["signals"]) == (
                "integrity_outdated",
                "check_again",
                ["checked by an older version"],
            )
        else:
            assert item["status"] == "external_known_good_source_required"
            assert item["signals"] == ["fingerprint failed", "checked by an older version"]
    finally:
        service.close()


def test_a_manual_fingerprint_exception_never_covers_a_current_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _service(tmp_path)
    try:
        song = _track(
            service,
            tmp_path / "music" / "Synthetic Act - Broken And Unprinted.mp3",
            _mp3(partial=0),
            findings=DAMAGE,
            version=AUDIT_VERSION,
        )
        _remark(service, song, fingerprint_state="failed")
        monkeypatch.setattr(
            service, "_full_auto_manually_approved_without_fingerprint", lambda _record: True
        )
        held = service._full_auto_source_health_outcome(song)
        assert held is not None
        assert held["classification"]["status"] == "external_known_good_source_required"
        assert held["classification"]["signals"] == ["fingerprint failed", "audio integrity failed"]
    finally:
        service.close()


def test_source_recovery_reviews_next_step_follows_its_rows(
    tmp_path: Path, unjudgeable: list[Path]
) -> None:
    service = _service(tmp_path)
    try:
        unknown, damaged, healthy = (
            _track(
                service,
                tmp_path / "music" / f"Synthetic Act - {name}.mp3",
                _mp3(partial=0),
                findings=findings,
                version=version,
                state="fail" if findings else "pass",
            )
            for name, findings, version in (
                ("Unknown", DAMAGE, OLDER),
                ("Damaged", DAMAGE, AUDIT_VERSION),
                ("Healthy", [], AUDIT_VERSION),
            )
        )
        only_unknown = service.source_recovery_review([unknown, healthy])["next_step"]
        assert "Check files again" in only_unknown
        assert "known-good source" not in only_unknown and "backup" not in only_unknown
        only_damaged = service.source_recovery_review([damaged])["next_step"]
        assert "known-good source" in only_damaged and "Check files again" not in only_damaged
        both = service.source_recovery_review([unknown, damaged])["next_step"]
        assert "known-good source" in both and "Check files again" in both
        assert service.source_recovery_review([healthy])["next_step"] == "No action is needed."
    finally:
        service.close()


# -- the Full decode check's hint -------------------------------------------------------------


def test_the_full_decode_check_takes_only_a_current_header_finding_as_its_hint(
    tmp_path: Path,
) -> None:
    service = _service(tmp_path)
    try:
        current = _track(
            service,
            tmp_path / "music" / "Synthetic Act - Header Today.mp3",
            _mp3(partial=0),
            findings=HEADER,
            version=AUDIT_VERSION,
        )
        older = _track(
            service,
            tmp_path / "music" / "Synthetic Act - Header Then.mp3",
            _mp3(partial=0),
            findings=HEADER,
            version=V8_AUDIT_VERSION,
        )
        clean = _track(
            service,
            tmp_path / "music" / "Synthetic Act - Header None.mp3",
            _mp3(partial=0),
            findings=[],
            version=AUDIT_VERSION,
            state="pass",
        )
        # The v8 audit judged a header whose length disagrees with the file's (today's audit
        # judges such files again): its finding is outdated.
        with service.session_factory.begin() as session:
            session.execute(
                update(InventoryRecordModel)
                .where(InventoryRecordModel.path == str(older))
                .values(header_duration_seconds=300.0, duration_seconds=10.4)
            )
        # The check reads every column the currency rule reads.
        assert {*decode_verify_runs._CURRENCY, "audio_integrity_findings"} == set(CURRENCY_FIELDS)
        files, unknown, unavailable = DecodeVerifyRuns(service)._inventory(
            paths=[current, older, clean], roots=None
        )
        assert unknown == 0
        assert unavailable == 0
        hints = {Path(file.path).name: file.header_wrong for file in files}
        assert hints == {current.name: True, older.name: False, clean.name: False}
    finally:
        service.close()


# -- a Full Auto run --------------------------------------------------------------------------


def _outdated_tracks(service: AutomationService, seeded: Any, *, partial: int) -> Path:
    """The researched seeded source, its audio replaced by 400 frames and (``partial`` > 0) a
    cut-short last frame, and an older audit's "last frame cut short" saved for it."""

    from tests.unit.automation.test_v0718_repair_after_decision import _FRAME as FRAME

    from beatneat.db.identification_repository import IdentificationWorkRepository

    written = seeded.source_path
    prior = written.stat()
    tagged = written.read_bytes()
    size = (tagged[6] << 21) | (tagged[7] << 14) | (tagged[8] << 7) | tagged[9]
    tag_end = 10 + size + (10 if tagged[5] & 0x10 else 0)
    written.write_bytes(tagged[:tag_end] + FRAME * 400 + (FRAME[:partial] if partial else b""))
    current = written.stat()
    with service.session_factory.begin() as session:
        repository = InventoryRepository(session)
        record = repository.get_by_path(written)
        assert record is not None
        repository.project_artwork_source_identity(
            path=written,
            size_bytes=current.st_size,
            modified_time_ns=current.st_mtime_ns,
            status="ok",
        )
        IdentificationWorkRepository(session).rebind_runs_to_source_snapshot(
            inventory_record_id=record.id,
            previous_size_bytes=prior.st_size,
            previous_modified_time_ns=prior.st_mtime_ns,
            size_bytes=current.st_size,
            modified_time_ns=current.st_mtime_ns,
        )
        record = repository.get_by_path(written)
        assert record is not None
        assert repository.save_audio_integrity_if_current(
            inventory_record_id=record.id,
            expected_size_bytes=record.size_bytes,
            expected_modified_time_ns=record.modified_time_ns,
            state="fail",
            summary="Fail · 1 audit finding(s)",
            findings_document=json.dumps(TRIM),
            audit_version=OLDER,
            checked_at=datetime(2026, 11, 1, tzinfo=UTC),
        )
    return written


@pytest.mark.parametrize(("partial", "trimmed"), [(150, True), (0, False)])
def test_full_auto_writes_on_todays_verdict_of_an_outdated_trim_finding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, partial: int, trimmed: bool
) -> None:
    """Before 0.8.64 the first gate held a whole file as damaged on the older finding alone (it
    found no frame to trim), and a still-cut file was trimmed on that finding. Now the first gate
    leaves it unknown, and the gate and the trim before the write decide on today's audit."""

    from tests.unit.automation.test_v0718_repair_after_decision import (
        _run_full_auto,
    )
    from tests.unit.automation.test_v0718_repair_after_decision import (
        _service as full_auto_service,
    )

    from beatneat.application.uat_seed import seed_synthetic_uat

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-0864-outdated-trim")
    service = full_auto_service(seeded, monkeypatch)
    try:
        written = _outdated_tracks(service, seeded, partial=partial)
        result = _run_full_auto(service, seeded, [written], monkeypatch)
        (item,) = result["items"]
        assert result["failed_count"] == 0, item.get("error")
        assert item["outcome"] == "applied", item.get("outcome_reason")
        target = Path(item["target_path"])
        assert locate_truncated_final_frame(target.read_bytes()) is None
        receipts = _receipts(service, written)
        if trimmed:
            (receipt,) = receipts
            assert item["truncated_frame_repair_operation_id"] == receipt.operation_id
        else:
            assert receipts == ()
            assert "truncated_frame_repair_operation_id" not in item
    finally:
        service.close()
