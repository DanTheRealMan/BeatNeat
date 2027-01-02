"""0.8.63: approvals a failed Apply marked as used although it put the files back.

Production, 2026-11-29: a Review Bulk Apply of 23 files on 0.8.61 wrote 17 files, was refused
at the 18th (MPEG Layer II audio under an .mp3 name) and put the 17 back from their verified
backups. Each file kept its old tags, yet its approved candidate stayed ``applied``: Review
showed it as applied and its Approved queue no longer offered it. The same had happened that
morning to two files of a Bulk Apply of 32 that stopped at its third (Argent "Hold Your Head Up"
and Brian Auger "Bumpin' on Sunset", both approved on 2026-11-01 with the reviewer's own values).

These tests reproduce such batches through the real service (0.8.62's checkpoint switched off,
as 0.8.61 had none), then preview, give back, Apply again, Undo and preview again. Synthetic
files only.
"""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3, TIT2, TXXX
from sqlalchemy import select

from beatneat.application import uat_seed
from beatneat.application.bulk_metadata_mutation import BulkMetadataMutationExecutor
from beatneat.application.file_projection import FileProjectionService
from beatneat.application.fingerprint_service import FingerprintService
from beatneat.application.identification_service import IdentificationService
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    MetadataMutationExecutor,
)
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.audio.fingerprint import FingerprintAvailability, FingerprintResult
from beatneat.automation.rolled_back_approval_operations import (
    LEFT_OUT_REASONS,
    NOT_IN_LIBRARY,
)
from beatneat.automation.service import AutomationService
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.models import (
    DuplicateRecoveryEventModel,
    IdentificationCandidateModel,
    InventoryRecordModel,
    ReviewDecisionModel,
)
from beatneat.db.repositories import InventoryRepository, _reset_current_identification
from beatneat.db.review_repository import (
    IdentificationReviewRepository,
    ReviewDecisionTarget,
)
from beatneat.db.rolled_back_approvals import RESTORED_COLUMNS, record_state

PREVIEW = "review.rolled_back_approvals.preview"
EXECUTE = "review.rolled_back_approvals.execute"
UNDO = "review.rolled_back_approvals.undo"


def _use_put_back_for_the_test_batch(patch: pytest.MonkeyPatch) -> None:
    """Select the historical rollback behavior while constructing the test journal."""
    apply = BulkMetadataMutationExecutor.apply

    def put_back(executor: BulkMetadataMutationExecutor, **kwargs: Any) -> Any:
        kwargs["when_stopped"] = "put_back"
        return apply(executor, **kwargs)

    patch.setattr(BulkMetadataMutationExecutor, "apply", put_back)


class _Fingerprints:
    @staticmethod
    def availability() -> FingerprintAvailability:
        return FingerprintAvailability(True, "test-adapter", "Test adapter")

    def fingerprint(self, path: Path) -> FingerprintResult:
        del path
        return FingerprintResult(uat_seed._FINGERPRINT, 3.0)


def _copy(service: AutomationService, seeded: UatSeedResult, index: int) -> tuple[Path, str]:
    """Another researched file: a retagged copy of the seed, scanned, fingerprinted and
    identified like the seed (one proposal)."""

    path = seeded.media_directory / f"Copy {index}" / f"Track {index}.mp3"
    path.parent.mkdir()
    shutil.copyfile(seeded.source_path, path)
    tags = ID3(path)
    tags.add(TXXX(encoding=3, desc="MP3-CLEANER-TEST-COPY", text=[str(index)]))
    tags.setall("TIT2", [TIT2(encoding=3, text=[f"Old title {index}"])])
    tags.save(path, v2_version=3)
    service.scan(selected_files=[path])
    FingerprintService(service.session_factory, _Fingerprints()).fingerprint_file(path)
    IdentificationService(
        session_factory=service.session_factory,
        acoustid=uat_seed._SyntheticAcoustId(),
        musicbrainz=uat_seed._SyntheticMusicBrainz(),
        now=lambda: uat_seed._FIXED_TIME,
    ).identify(path)
    candidate = str(service.list_candidates(path)["items"][0]["id"])
    return path, candidate


def _library(
    tmp_path: Path, name: str, count: int
) -> tuple[AutomationService, list[dict[str, str]]]:
    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-{name}")
    service = AutomationService.open(seeded.app_paths)
    service.update_settings({"backup_directory": str(seeded.backup_directory)})
    selections = [{"path": str(seeded.source_path), "candidate_id": seeded.candidate_id}]
    for index in range(1, count):
        path, candidate = _copy(service, seeded, index)
        selections.append({"path": str(path), "candidate_id": candidate})
    for selection in selections:
        service.approve(Path(selection["path"]), selection["candidate_id"])
    return service, selections


def _failed_bulk_apply_as_in_0861(
    service: AutomationService,
    selections: list[dict[str, str]],
    monkeypatch: pytest.MonkeyPatch,
    *,
    failing: int,
) -> None:
    """A Bulk Apply refused at member ``failing`` after writing the members before it, which it
    puts back; 0.8.62's checkpoint is switched off, so their approvals stay consumed."""

    original = MetadataMutationExecutor.apply
    calls = 0

    def refuse(self: MetadataMutationExecutor, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == failing + 1:
            raise MetadataMutationError("The writer refused the file.")
        return original(self, **kwargs)

    preview = service.preview_bulk_review_apply(selections)
    with monkeypatch.context() as patch:
        _use_put_back_for_the_test_batch(patch)
        patch.setattr(MetadataMutationExecutor, "apply", refuse)
        patch.setattr(
            BulkMetadataMutationExecutor,
            "_restore_review_checkpoint",
            lambda self, checkpoint: False,
        )
        with pytest.raises(Exception, match="Bulk Apply stopped"):
            service.execute_bulk_review_apply(
                selections,
                confirmation_id=str(preview["confirmation_id"]),
                source_removal_confirmation_id=preview["source_removal_confirmation_id"],
                synchronize_plex=False,
            )


def _states(service: AutomationService, selections: list[dict[str, str]]) -> list[tuple[Any, ...]]:
    """Each file's record state (every restored column) and its candidate's status."""

    found = []
    with service.session_factory() as session:
        for selection in selections:
            record = session.scalar(
                select(InventoryRecordModel).where(InventoryRecordModel.path == selection["path"])
            )
            candidate = session.get(IdentificationCandidateModel, selection["candidate_id"])
            assert record is not None and candidate is not None
            state = record_state(record)
            found.append((tuple(sorted(state.items())), candidate.status))
    return found


def _approved_paths(service: AutomationService) -> set[str]:
    """The files Review's Approved queue offers."""

    with service.session_factory() as session:
        rows = IdentificationReviewRepository(session).list_queue_page(limit=50, state="approved")
    return {str(row.path) for row in rows}


def test_a_failed_bulk_apply_s_put_back_files_get_their_approvals_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, selections = _library(tmp_path, "bulk", 3)
    try:
        before_apply = {Path(item["path"]).read_bytes() for item in selections}
        _failed_bulk_apply_as_in_0861(service, selections, monkeypatch, failing=2)
        # The two files written were put back byte for byte, but lost their approvals.
        assert {Path(item["path"]).read_bytes() for item in selections} == before_apply
        stranded = _states(service, selections)
        assert [status for _state, status in stranded] == ["applied", "applied", "selected"]
        assert _approved_paths(service) == {selections[2]["path"]}

        def song_snapshots() -> dict[Path, tuple[bytes, int, int]]:
            snapshots = {}
            for item in selections:
                path = Path(item["path"])
                stat = path.stat()
                snapshots[path] = (path.read_bytes(), stat.st_size, stat.st_mtime_ns)
            return snapshots

        before_approval = song_snapshots()
        preview = service.invoke(PREVIEW, {})
        assert preview["read_only"] is True
        assert [item["path"] for item in preview["items"]] == [
            selections[0]["path"],
            selections[1]["path"],
        ]
        assert preview["left_out"] == [] and preview["not_in_library"] == []
        first = preview["items"][0]
        assert first["approved"]["title"] == "Synthetic Verified Title"
        assert first["put_back"]["kind"] == "failed_batch"
        assert first["put_back"]["member_position"] == 1
        assert first["put_back"]["member_count"] == 3
        assert first["put_back"]["failed_position"] == 3
        assert first["reason_text"].startswith(
            "A Bulk Apply of 3 files wrote it (file 1 of 3), stopped at file 3 and put it back "
            "from its verified backup on "
        )
        assert first["reason_text"].endswith(
            "Its approval was marked as used, though nothing was written: the file still holds "
            "exactly its bytes from before the Apply."
        )
        assert first["file"]["checked"] == "sha256"
        assert preview["confirmation_id"]

        result = service.invoke(EXECUTE, {"confirmation_id": preview["confirmation_id"]})
        assert result["restored_count"] == 2 and result["left_out"] == []
        assert result["files_written"] == 0
        assert song_snapshots() == before_approval
        assert {Path(item["path"]).read_bytes() for item in selections} == before_apply
        assert _approved_paths(service) == {item["path"] for item in selections}
        restored = _states(service, selections)
        assert [status for _state, status in restored] == ["selected"] * 3
        with service.session_factory() as session:
            for selection in selections[:2]:
                record = session.scalar(
                    select(InventoryRecordModel).where(
                        InventoryRecordModel.path == selection["path"]
                    )
                )
                assert record is not None
                assert (record.review_state, record.identification_state) == (
                    "approved",
                    "identified",
                )
                assert record.current_identification_run_id is not None
                assert record.current_fingerprint_id is not None
                assert record.fingerprint_state == "ready"
                assert record.fingerprint == uat_seed._FINGERPRINT

        # Preview again: nothing left to give back, and the old confirmation changes nothing.
        again = service.invoke(PREVIEW, {})
        assert again["items"] == [] and again["confirmation_id"] is None
        with pytest.raises(ValueError, match="Nothing to give back"):
            service.invoke(EXECUTE, {"confirmation_id": preview["confirmation_id"]})
        assert _states(service, selections) == restored

        # Undo puts back exactly what the records held; a second Undo changes nothing.
        undone = service.invoke(UNDO, {"run_id": result["run_id"]})
        assert undone["undone_count"] == 2 and undone["left_count"] == 0
        assert song_snapshots() == before_approval
        assert _states(service, selections) == stranded
        twice = service.invoke(UNDO, {"run_id": result["run_id"]})
        assert [item["state"] for item in twice["results"]] == ["already_undone"] * 2
        assert _states(service, selections) == stranded
    finally:
        service.close()


def test_the_approvals_given_back_are_ready_to_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, selections = _library(tmp_path, "rewrite", 3)
    try:
        _failed_bulk_apply_as_in_0861(service, selections, monkeypatch, failing=2)
        preview = service.invoke(PREVIEW, {})
        service.invoke(EXECUTE, {"confirmation_id": preview["confirmation_id"]})

        # Review's Apply records fresh authority for the approved files first, as the desktop
        # does for every Apply (an automation client calls review.approve again).
        with service.session_factory.begin() as session:
            IdentificationReviewRepository(session).renew_approved_candidates(
                tuple(
                    ReviewDecisionTarget(path=Path(item["path"]), candidate_id=item["candidate_id"])
                    for item in selections
                ),
                reuse_unused=True,
            )
        again = service.preview_bulk_review_apply(selections)
        receipt = service.execute_bulk_review_apply(
            selections,
            confirmation_id=str(again["confirmation_id"]),
            source_removal_confirmation_id=again["source_removal_confirmation_id"],
            synchronize_plex=False,
        )
    finally:
        service.close()

    assert len(receipt["member_receipts"]) == 3
    for selection in selections:
        tags = ID3(selection["path"])
        assert str(tags["TIT2"]) == "Synthetic Verified Title"


@pytest.mark.parametrize("removed", [True, False])
def test_a_put_back_follows_only_its_proved_folder_move(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, removed: bool
) -> None:
    from tests.moved_folder_world import remember, take_over_folder

    service, selections = _library(tmp_path, "moved", 2)
    try:
        _failed_bulk_apply_as_in_0861(service, selections, monkeypatch, failing=1)
        song = Path(selections[0]["path"])
        remember(service, song)
        if removed:
            with service.session_factory.begin() as session:
                session.add(
                    DuplicateRecoveryEventModel(
                        operation_id="a" * 32,
                        event_index=1,
                        transaction_kind="library_delete",
                        event_type="STARTED",
                        occurred_at=datetime.now(UTC),
                        payload_document=json.dumps(
                            {"source_path": str(song), "message": "Started"}
                        ),
                    )
                )
        old = song.parent
        new = old.rename(tmp_path / "Moved")
        take_over_folder(service, old, new)
        preview = service.invoke(PREVIEW, {})
        if removed:
            assert not preview["items"]
            assert preview["left_out"][0]["reason"] == "newer_decision"
        else:
            assert [item["path"] for item in preview["items"]] == [str(new / song.name)], preview[
                "left_out"
            ]
    finally:
        service.close()


def test_files_in_doubt_are_left_out_with_their_reasons(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, selections = _library(tmp_path, "doubt", 4)
    try:
        _failed_bulk_apply_as_in_0861(service, selections, monkeypatch, failing=3)
        changed, decided, kept = (Path(item["path"]) for item in selections[:3])
        # The first file changed on disk since its write was put back.
        tags = ID3(changed)
        tags.add(TXXX(encoding=3, desc="EDITED-ELSEWHERE", text=["yes"]))
        tags.save(changed, v2_version=3)
        # The second got a newer decision since (kept as it is).
        with service.session_factory.begin() as session:
            latest = session.scalar(
                select(ReviewDecisionModel)
                .where(ReviewDecisionModel.path == str(decided))
                .order_by(ReviewDecisionModel.sequence.desc())
                .limit(1)
            )
            assert latest is not None
            session.add(
                ReviewDecisionModel(
                    id="00000000-0000-4000-8000-000000000863",
                    batch_id="00000000-0000-4000-8000-000000000864",
                    inventory_record_id=latest.inventory_record_id,
                    candidate_id=latest.candidate_id,
                    path=latest.path,
                    decision="kept_unresolved",
                    reason="Kept as it is in a test.",
                    provider=latest.provider,
                    proposed_title=latest.proposed_title,
                    proposed_artist=latest.proposed_artist,
                    confidence_score=latest.confidence_score,
                    decided_at=latest.decided_at,
                    origin="manual",
                )
            )

        preview = service.invoke(PREVIEW, {})
    finally:
        service.close()

    assert [item["path"] for item in preview["items"]] == [str(kept)]
    reasons = {item["path"]: item["reason"] for item in preview["left_out"]}
    assert reasons == {str(changed): "file_changed", str(decided): "newer_decision"}
    texts = {item["reason"]: item["reason_text"] for item in preview["left_out"]}
    assert texts["file_changed"] == LEFT_OUT_REASONS["file_changed"]
    assert preview["counts"]["left_out_by_reason"] == {"file_changed": 1, "newer_decision": 1}


def test_a_file_no_longer_in_the_library_is_never_offered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Record 1601 on production: deliberately moved to managed recovery by library.delete
    after the snapshot; its record is ``unavailable``. Such a file, or one gone from disk, is
    listed apart with no action."""

    service, selections = _library(tmp_path, "gone", 3)
    try:
        _failed_bulk_apply_as_in_0861(service, selections, monkeypatch, failing=2)
        removed, missing = (Path(item["path"]) for item in selections[:2])
        with service.session_factory.begin() as session:
            InventoryRepository(session).mark_source_unavailable(
                path=removed, reason="Moved to managed recovery by a test."
            )
        missing.unlink()

        preview = service.invoke(PREVIEW, {})
    finally:
        service.close()

    assert preview["items"] == [] and preview["confirmation_id"] is None
    assert preview["left_out"] == []
    gone = {item["path"]: item for item in preview["not_in_library"]}
    assert set(gone) == {str(removed), str(missing)}
    assert gone[str(removed)]["reason"] == "unavailable"
    assert gone[str(missing)]["reason"] == "missing"
    for item in gone.values():
        assert item["reason_text"].startswith(f"{NOT_IN_LIBRARY}: ")


def test_an_apply_undone_on_request_keeps_its_approval_used(tmp_path: Path) -> None:
    """A single-file Apply the user undid with Undo was not put back by a failed Apply: the
    journal proves no failure, so it is left out with the reason."""

    service, selections = _library(tmp_path, "undone", 1)
    [selection] = selections
    path = Path(selection["path"])
    try:
        preview = service.preview_review_apply(path, selection["candidate_id"])
        receipt = service.execute_review_apply(
            path,
            selection["candidate_id"],
            confirmation_id=str(preview["confirmation_id"]),
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
        )
        service.undo_review_apply(str(receipt["operation_id"]))

        (row,) = service.list_review()["items"]
        assert row["undone_at"]
        page = service.review_queue_page(state="decide")
        assert [item["undone_at"] for item in page["rows"]] == [row["undone_at"]]
        assert not service.review_queue_page(state="applied")["rows"]
        from beatneat.automation.browser_review.projection import QueueQuery

        model = service.review_read_model()
        query = QueueQuery.parse(
            state="decide", facets=None, search=None, sort=None, descending=False
        )
        record_id = model.page(query, cursor=None).rows[0]["_record_id"]
        old_skip = QueueQuery.parse(
            state="skipped", facets=None, search=None, sort=None, descending=False
        )
        assert not model.page(old_skip, cursor=None, skipped=[record_id]).rows
        assert service.approve_all()["approved"] == 0

        found = service.invoke(PREVIEW, {})
    finally:
        service.close()

    assert found["items"] == []
    [left] = found["left_out"]
    assert (left["path"], left["reason"]) == (str(path), "undone_on_request")
    assert left["reason_text"] == LEFT_OUT_REASONS["undone_on_request"]


def test_a_single_file_apply_put_back_by_recovery_after_its_projection(tmp_path: Path) -> None:
    """The single-file case: an Apply whose projection consumed the approval, then put back by
    transaction recovery (the journal ends RECOVERED_NOT_PROMOTED). Its file holds the bytes from
    before the write again, so its approval comes back."""

    service, selections = _library(tmp_path, "single", 1)
    [selection] = selections
    path = Path(selection["path"])
    original = path.read_bytes()
    store = FileTransactionEventStore(service.session_factory)
    try:
        preview = service.preview_review_apply(path, selection["candidate_id"])

        def stop_before_commit(self: FileProjectionService, operation_id: str) -> None:
            # The projection ran (it consumed the approval), then the process stopped.
            latest = store.load_transaction(operation_id)[-1]
            if latest.event_type == "FILESYSTEM_COMMITTED":
                latest = store.append(
                    operation_id=operation_id,
                    transaction_kind="file_apply",
                    event_type="PROJECTION_INTENT",
                    payload=latest.payload,
                )
                self._project_atomically(latest)
            raise RuntimeError("The process stopped after the projection.")

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(FileProjectionService, "project", stop_before_commit)
            with pytest.raises(Exception, match="stopped after the projection"):
                service.execute_review_apply(
                    path,
                    selection["candidate_id"],
                    confirmation_id=str(preview["confirmation_id"]),
                    source_removal_confirmation_id=preview["source_removal_confirmation_id"],
                )
        [operation_id] = {
            event.operation_id
            for event in store.list_recent(limit=20)
            if event.transaction_kind == "file_apply"
        }
        latest = store.load_transaction(operation_id)[-1]
        assert latest.event_type == "PROJECTION_UPDATED"
        # Recovery put the source back and recorded that the write was not kept.
        path.write_bytes(original)
        for event_type in ("RECOVERY_REQUIRED", "RECOVERY_INTENT", "RECOVERED_NOT_PROMOTED"):
            store.append(
                operation_id=operation_id,
                transaction_kind="file_apply",
                event_type=event_type,  # type: ignore[arg-type]
                payload=latest.payload,
            )
        stat = path.stat()
        with service.session_factory.begin() as session:
            InventoryRepository(session).relocate_discovered_file(
                source_path=path,
                target_path=path,
                size_bytes=stat.st_size,
                modified_time_ns=stat.st_mtime_ns,
                status="ok",
            )
        with service.session_factory() as session:
            candidate = session.get(IdentificationCandidateModel, selection["candidate_id"])
            assert candidate is not None and candidate.status == "applied"

        found = service.invoke(PREVIEW, {})
        [item] = found["items"]
        assert item["put_back"]["kind"] == "recovered"
        assert item["reason_text"].startswith(
            "Transaction recovery put back an interrupted Apply of this file on "
        )
        result = service.invoke(EXECUTE, {"confirmation_id": found["confirmation_id"]})
        assert result["restored_count"] == 1
        assert _approved_paths(service) == {str(path)}
        assert path.read_bytes() == original
    finally:
        service.close()


def test_an_approval_lost_before_0910_comes_back_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Up to 0.9.9 the put-back also cleared the song's research. Such a record is given back
    with it."""

    service, selections = _library(tmp_path, "older", 2)
    try:
        before = _states(service, selections)[0]
        _failed_bulk_apply_as_in_0861(service, selections, monkeypatch, failing=1)
        with service.session_factory.begin() as session:
            record = session.scalar(
                select(InventoryRecordModel).where(
                    InventoryRecordModel.path == selections[0]["path"]
                )
            )
            assert record is not None
            _reset_current_identification(record, record.pipeline_updated_at)
        preview = service.invoke(PREVIEW, {})
        assert [item["path"] for item in preview["items"]] == [selections[0]["path"]]
        service.invoke(EXECUTE, {"confirmation_id": preview["confirmation_id"]})
        after = _states(service, selections)[0]
    finally:
        service.close()

    kept = ("current_identification_run_id", "confidence_score", "review_state", "candidate_count")
    assert after[1] == before[1] == "selected"
    assert [dict(after[0])[name] for name in kept] == [dict(before[0])[name] for name in kept]


def test_the_journal_keeps_each_record_s_before_and_after(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, selections = _library(tmp_path, "journal", 2)
    try:
        _failed_bulk_apply_as_in_0861(service, selections, monkeypatch, failing=1)
        preview = service.invoke(PREVIEW, {})
        result = service.invoke(EXECUTE, {"confirmation_id": preview["confirmation_id"]})
        from beatneat.db.plex_repair_journal import RepairJournal
        from beatneat.db.rolled_back_approvals import APPROVAL_RESTORE_SPEC

        [entry] = RepairJournal(service.session_factory, APPROVAL_RESTORE_SPEC).run_entries(
            result["run_id"]
        )
    finally:
        service.close()

    assert entry.state == "RESTORED" and entry.scope == selections[0]["path"]
    started = entry.started
    assert set(started["before"]) == set(RESTORED_COLUMNS) == set(started["after"])
    assert started["before"]["review_state"] == "not_ready"
    assert started["after"]["review_state"] == "approved"
    # 0.9.10: a verified write keeps the song's research; only its approval was used up.
    research = started["before"]["current_identification_run_id"]
    assert research and research == started["after"]["current_identification_run_id"]
    assert started["evidence"]["kind"] == "failed_batch"
    assert started["candidate_status"] == {"before": "applied", "after": "selected"}


def test_an_automation_client_approves_again_before_it_applies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One approval authorizes one write, and the write that was put back used it: the server's
    Apply refuses it alone, and applies it once the client recorded fresh authority."""

    service, selections = _library(tmp_path, "client", 3)
    try:
        _failed_bulk_apply_as_in_0861(service, selections, monkeypatch, failing=2)
        preview = service.invoke(PREVIEW, {})
        service.invoke(EXECUTE, {"confirmation_id": preview["confirmation_id"]})
        given_back = selections[:2]

        used = service.preview_bulk_review_apply(given_back)
        with pytest.raises(Exception, match=r"it was applied before.*Approve it again in Review"):
            service.execute_bulk_review_apply(
                given_back,
                confirmation_id=str(used["confirmation_id"]),
                source_removal_confirmation_id=used["source_removal_confirmation_id"],
                synchronize_plex=False,
            )
        for item in given_back:
            service.approve(Path(item["path"]), item["candidate_id"])
        fresh = service.preview_bulk_review_apply(given_back)
        receipt = service.execute_bulk_review_apply(
            given_back,
            confirmation_id=str(fresh["confirmation_id"]),
            source_removal_confirmation_id=fresh["source_removal_confirmation_id"],
            synchronize_plex=False,
        )
    finally:
        service.close()

    assert len(receipt["member_receipts"]) == 2
    for item in given_back:
        assert str(ID3(item["path"])["TIT2"]) == "Synthetic Verified Title"
