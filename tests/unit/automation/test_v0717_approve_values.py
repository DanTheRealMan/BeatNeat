"""Review approvals of explicit reviewer-supplied values (0.7.17, review.approve_values)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

import beatneat.automation.service as automation_module
from beatneat.application.identification_service import IdentificationOutcome
from beatneat.application.library_processing import LibraryProcessingService
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.id3_reader import inspect_mp3
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import MANUAL_VALUES_NOTE_KIND, MANUAL_VALUES_PROVIDER
from beatneat.domain.pipeline import ReviewState

NOTE = "Discogs r123456: the 1985 soundtrack single is the song's first release."


def _approve_soundtrack(service: AutomationService, path: Path, **extra: Any) -> dict[str, Any]:
    return service.approve_values(
        path,
        album="The Breakfast Club (Original Motion Picture Soundtrack)",
        album_artist="Various Artists",
        date="1985-02-19",
        evidence_note=NOTE,
        **extra,
    )


def test_approve_values_records_a_durable_manual_candidate_and_decision(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-approve-values")
    original = seeded.source_path.read_bytes()
    service = AutomationService.open(seeded.app_paths)
    try:
        result = _approve_soundtrack(service, seeded.source_path)

        assert result["approved"] is True
        assert result["media_changed"] is False
        assert result["provider"] == MANUAL_VALUES_PROVIDER
        assert result["origin"] == "manual"
        assert result["supplied_fields"] == ["album", "album_artist", "date"]
        values = result["values"]
        # Fields that were not supplied keep the current file values.
        assert values["title"] == "Synthetic Source"
        assert values["artist"] == "MP3 Cleaner UAT"
        assert values["genre"] == "Synthetic"
        assert values["album"] == "The Breakfast Club (Original Motion Picture Soundtrack)"
        assert values["album_artist"] == "Various Artists"
        assert values["date"] == "1985-02-19"
        assert seeded.source_path.read_bytes() == original

        candidate_id = result["candidate_id"]
        assert candidate_id != seeded.candidate_id
        candidates = service.list_candidates(seeded.source_path)["items"]
        assert [item["id"] for item in candidates] == [candidate_id]
        candidate = candidates[0]
        assert candidate["provider"] == MANUAL_VALUES_PROVIDER
        assert candidate["status"] == "selected"
        assert candidate["rank"] == 1
        assert candidate["album_artist"] == "Various Artists"
        assert candidate["original_release_date"] == "1985-02-19"
        assert NOTE in candidate["query_summary"]

        dossier = service.get_dossier(candidate_id)
        notes = [item for item in dossier["evidence"] if item["kind"] == MANUAL_VALUES_NOTE_KIND]
        assert [item["summary"] for item in notes] == [NOTE]

        queue = service.list_review()["items"]
        assert len(queue) == 1
        assert queue[0]["review_state"] == "approved"
        assert queue[0]["top_candidate_id"] == candidate_id
        assert queue[0]["proposed_album"] == values["album"]
        assert queue[0]["proposed_date"] == "1985-02-19"
        assert queue[0]["effective_change_state"] == "metadata_changes"

        decision = service.history(limit=10)["decisions"][0]
        assert decision["decision"] == "approved"
        assert decision["origin"] == "manual"
        assert decision["provider"] == MANUAL_VALUES_PROVIDER
        assert decision["candidate_id"] == candidate_id
        assert decision["reason"] == NOTE
        assert decision["id"] == result["decision_id"]

        with service.session_factory() as session:
            research = session.get(IdentificationCandidateModel, seeded.candidate_id)
            manual = session.get(IdentificationCandidateModel, candidate_id)
            inventory = InventoryRepository(session).get_by_path(seeded.source_path)
            latest = IdentificationReviewRepository(session).get_latest_decision(seeded.source_path)
            assert research is not None and research.status == "rejected"
            assert manual is not None
            assert manual.identification_run_id == seeded.identification_run_id
            assert inventory is not None
            assert inventory.review_state is ReviewState.APPROVED
            assert inventory.candidate_count == 2
            assert latest is not None
            assert latest.origin == "manual" and latest.reason == NOTE
    finally:
        service.close()


def test_approve_values_apply_writes_the_supplied_values_and_keeps_the_rest(
    tmp_path: Path,
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-approve-values-apply")
    service = AutomationService.open(seeded.app_paths)
    try:
        approved = _approve_soundtrack(
            service, seeded.source_path, composer="Keith Forsey", track_number=3, track_total=10
        )
        candidate_id = approved["candidate_id"]

        preview = service.preview_review_apply(seeded.source_path, candidate_id)
        managed = preview["manifest"]["managed_values"]
        assert managed["title"] == "Synthetic Source"
        assert managed["artist"] == "MP3 Cleaner UAT"
        assert managed["album"] == "The Breakfast Club (Original Motion Picture Soundtrack)"
        assert managed["album_artist"] == "Various Artists"
        assert managed["date"] == "1985-02-19"
        assert managed["genre"] == "Synthetic"
        assert managed["composer"] == "Keith Forsey"
        assert (managed["track_number"], managed["track_total"]) == (3, 10)

        receipt = service.execute_review_apply(
            seeded.source_path,
            candidate_id,
            confirmation_id=str(preview["confirmation_id"]),
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
        )
        target = Path(str(receipt.get("target_path") or seeded.source_path))
        written = inspect_mp3(target).metadata
        assert written.title == "Synthetic Source"
        assert written.album == "The Breakfast Club (Original Motion Picture Soundtrack)"
        assert written.album_artist == "Various Artists"
        assert written.date == "1985-02-19"
        assert written.composer == "Keith Forsey"
        assert written.track_number == 3
        assert written.genre == "Synthetic"
    finally:
        service.close()


def test_approve_values_validates_note_values_formats_and_locks(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-approve-values-validation")
    service = AutomationService.open(seeded.app_paths)
    path = seeded.source_path
    try:
        with pytest.raises(ValueError, match="evidence note"):
            service.approve_values(path, album="Album", evidence_note="   ")
        with pytest.raises(ValueError, match="evidence note"):
            service.approve_values(path, album="Album", evidence_note="x" * 501)
        with pytest.raises(ValueError, match="at least one value"):
            service.approve_values(path, evidence_note=NOTE)
        with pytest.raises(ValueError, match="album must be non-empty"):
            service.approve_values(path, album="  ", evidence_note=NOTE)
        for bad_date in ("1985-13", "85", "1985-02-30", "1985/02/19"):
            with pytest.raises(ValueError, match="date"):
                service.approve_values(path, album="Album", date=bad_date, evidence_note=NOTE)
        with pytest.raises(ValueError, match="both supplied and kept"):
            service.approve_values(path, album="Album", lock_album=True, evidence_note=NOTE)
        # 0.7.90 (part B): numbers on a kept album are approved (tests/unit/automation/
        # test_v0790b_reviewer_positions.py), no longer refused.
        with pytest.raises(ValueError, match="track"):
            service.approve_values(
                path, album="Album", track_number=4, track_total=2, evidence_note=NOTE
            )
        with pytest.raises(ValueError, match="Unknown inventory path"):
            service.approve_values(path.with_name("missing.mp3"), album="A", evidence_note=NOTE)
        with pytest.raises(ValueError, match="must be text"):
            service.approve_values(path, album=7, evidence_note=NOTE)  # type: ignore[arg-type]

        # Nothing was recorded by any refused call.
        assert service.list_review()["items"][0]["review_state"] == "required"
        assert service.history(limit=10)["decisions"] == []
    finally:
        service.close()


def test_approve_values_refuses_a_source_changed_since_its_scan(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-approve-values-snapshot")
    service = AutomationService.open(seeded.app_paths)
    try:
        stat = seeded.source_path.stat()
        os.utime(seeded.source_path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
        with pytest.raises(ValueError, match="changed since it was last scanned"):
            _approve_soundtrack(service, seeded.source_path)
        assert service.history(limit=10)["decisions"] == []
    finally:
        service.close()


def test_approve_values_refuses_a_track_without_a_finished_identification_run(
    tmp_path: Path,
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-approve-values-run")
    service = AutomationService.open(seeded.app_paths)
    try:
        with service.session_factory.begin() as session:
            inventory = session.query(InventoryRecordModel).one()
            inventory.current_identification_run_id = None
        # 0.7.55: refused only with approve_values_without_research off (default on records a
        # minimal manual run; see test_v0755_approve_values_without_research.py).
        service.update_settings({"approve_values_without_research": False})
        with pytest.raises(ValueError, match="Identify or research this track first"):
            _approve_soundtrack(service, seeded.source_path)
    finally:
        service.close()


def test_approve_values_resolves_a_held_track_and_can_be_replaced(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-approve-values-held")
    service = AutomationService.open(seeded.app_paths)
    try:
        service.reject(
            seeded.source_path, seeded.candidate_id, reason="Research never offered the single."
        )
        first = _approve_soundtrack(service, seeded.source_path)
        second = service.approve_values(
            seeded.source_path,
            album="Don't You (Forget About Me)",
            date="1985",
            evidence_note="The 7-inch single, A&M AM-2703.",
        )

        assert second["candidate_id"] != first["candidate_id"]
        queue = service.list_review()["items"]
        assert [item["top_candidate_id"] for item in queue] == [second["candidate_id"]]
        assert queue[0]["proposed_album"] == "Don't You (Forget About Me)"
        # A replaced album is not treated as kept, so its album artist follows the artist.
        assert second["values"]["album_artist"] == "MP3 Cleaner UAT"
        decisions = service.history(limit=10)["decisions"]
        assert [item["decision"] for item in decisions] == [
            "approved",
            "approved",
            "kept_unresolved",
        ]
        assert decisions[0]["reason"] == "The 7-inch single, A&M AM-2703."
        assert decisions[1]["reason"] == NOTE
        with service.session_factory() as session:
            replaced = session.get(IdentificationCandidateModel, first["candidate_id"])
            assert replaced is not None and replaced.status == "rejected"
    finally:
        service.close()


def test_approve_values_is_reachable_through_invoke_and_the_cli(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-approve-values-cli")
    service = AutomationService.open(seeded.app_paths)
    try:
        operations = {item["name"]: item for item in service.capabilities()["operations"]}
        capability = operations["review.approve_values"]
        assert capability["group"] == "review"
        assert capability["mutates_database"] is True
        assert capability["mutates_media"] is False
        assert capability["uses_network"] is False
        with pytest.raises(ValueError, match="evidence_note"):
            service.invoke("review.approve_values", {"path": str(seeded.source_path)})
        with pytest.raises(ValueError, match="title must be a non-empty string"):
            service.invoke(
                "review.approve_values",
                {"path": str(seeded.source_path), "title": "", "evidence_note": NOTE},
            )
        with pytest.raises(ValueError, match='"track_number" must be a whole number'):
            service.invoke(
                "review.approve_values",
                {
                    "path": str(seeded.source_path),
                    "album": "Album",
                    "track_number": "3",
                    "evidence_note": NOTE,
                },
            )
    finally:
        service.close()

    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: seeded.app_paths))
    request = tmp_path / "approve-values.json"
    request.write_text(
        json.dumps(
            {
                "path": str(seeded.source_path),
                "title": "Don't You (Forget About Me)",
                "artist": "Simple Minds",
                "evidence_note": NOTE,
                "lock_filename": True,
            }
        ),
        encoding="utf-8",
    )
    assert main(["automation", "call", "review.approve_values", "--input-file", str(request)]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["approved"] is True
    assert payload["keep_current_filename"] is True
    assert payload["values"]["title"] == "Don't You (Forget About Me)"
    assert payload["values"]["album"] == "Synthetic Source Album"


def test_manual_values_approval_is_authoritative_for_full_auto_and_processing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-approve-values-full-auto")
    service = AutomationService.open(seeded.app_paths)
    try:
        approved = service.approve_values(
            seeded.source_path,
            album="Once Upon a Time",
            date="1985-10-21",
            evidence_note="The studio album the single first appeared on.",
        )
        # Processing never schedules new research for this explicit manual approval: the
        # latest decision is a manual approval of the current selected candidate.
        processing = LibraryProcessingService(
            session_factory=service.session_factory,
            fingerprint=object(),  # type: ignore[arg-type]
            identification_factory=lambda: None,  # type: ignore[arg-type,return-value]
            deep_research_factory=lambda: None,  # type: ignore[arg-type,return-value]
        )
        monkeypatch.setattr(processing, "_provider_retry_is_due", lambda _record: True)
        with service.session_factory() as session:
            record = InventoryRepository(session).get_by_path(seeded.source_path)
            latest = IdentificationReviewRepository(session).get_latest_decision(seeded.source_path)
        assert record is not None and record.review_state is ReviewState.APPROVED
        assert latest is not None and latest.origin == "manual"
        assert processing._needs_deep_research(record) is False

        # The queue-wide original-album recheck leaves the manual values alone.
        researched: list[Path] = []

        class Processor:
            def identify(self, path: Path) -> IdentificationOutcome:
                researched.append(path)
                return IdentificationOutcome("review_required", 1, "run", "Rechecked.")

        monkeypatch.setattr(
            automation_module, "create_deep_research_service", lambda *_a, **_k: Processor()
        )
        assert service.recheck_original_albums()["requested"] == 0
        assert researched == []

        # Full Auto takes the manual approval as it stands and writes it.
        selected, release_preserved = service._full_auto_review_selection(seeded.source_path)
        assert selected is not None and release_preserved is False
        assert selected.top_candidate_id == approved["candidate_id"]
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(seeded.backup_directory),
            }
        )
        monkeypatch.setattr(service, "process_library", lambda _paths, **_kwargs: {})
        monkeypatch.setattr(
            service,
            "approve",
            lambda *_a, **_k: pytest.fail("Full Auto must not re-approve a manual approval."),
        )
        monkeypatch.setattr(
            service,
            "discover_artwork",
            lambda *_a, **_k: {"recommended_candidate": None, "candidates": []},
        )
        monkeypatch.setattr(service, "_automatic_plex_repair_first", lambda *_a, **_k: None)
        monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)
        preview = service.preview_full_auto([seeded.source_path])
        result = service.execute_full_auto(
            [seeded.source_path], confirmation_id=str(preview["confirmation_id"])
        )
        item = result["items"][0]
        assert result["failed_count"] == 0, item
        assert item["candidate_id"] == approved["candidate_id"]
        assert item["metadata_operation_id"]
        written = inspect_mp3(Path(item.get("target_path") or seeded.source_path)).metadata
        assert written.album == "Once Upon a Time"
        assert written.date == "1985-10-21"
        assert written.title == "Synthetic Source"
    finally:
        service.close()


def test_manual_values_note_survives_desktop_style_renewal(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-approve-values-renewal")
    service = AutomationService.open(seeded.app_paths)
    try:
        approved = service.approve_values(
            seeded.source_path,
            artist="Simple Minds feat. Keith Forsey",
            evidence_note=NOTE,
        )
        renewed = service.approve(seeded.source_path, approved["candidate_id"])
        assert renewed["renewed"] is True
        decisions = service.history(limit=10)["decisions"]
        assert [item["reason"] for item in decisions[:2]] == [NOTE, NOTE]
        # Explicit values are recorded exactly: the featured-artist display policy does not
        # rewrite a reviewer's artist credit on renewal.
        assert decisions[0]["proposed_artist"] == "Simple Minds feat. Keith Forsey"
        with service.session_factory() as session:
            candidate = IdentificationReviewRepository(session).list_current_candidates(
                seeded.source_path, limit=1
            )[0]
        assert candidate.artist == "Simple Minds feat. Keith Forsey"
    finally:
        service.close()


def test_manual_values_note_kind_and_provider_constants_are_stable() -> None:
    assert MANUAL_VALUES_PROVIDER == "manual-values"
    assert MANUAL_VALUES_NOTE_KIND == "manual_values_note"


def test_manual_values_never_recommend_an_original_album_recheck(tmp_path: Path) -> None:
    from dataclasses import replace

    from beatneat.ui.review_items import review_item_requires_album_recheck

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-approve-values-hits")
    service = AutomationService.open(seeded.app_paths)
    try:
        # A hits album can be the song's first album appearance; the reviewer says so.
        approved = service.approve_values(
            seeded.source_path, album="Greatest Hits", evidence_note=NOTE
        )
        renewed = service.approve(seeded.source_path, approved["candidate_id"])
        assert renewed["album_recheck_recommended"] is False
        item = service._review_queue_item(seeded.source_path)
        assert item is not None and item.provider == MANUAL_VALUES_PROVIDER
        applied = replace(item, review_state="not_ready", candidate_status="applied")
        assert review_item_requires_album_recheck(applied) is False
    finally:
        service.close()
