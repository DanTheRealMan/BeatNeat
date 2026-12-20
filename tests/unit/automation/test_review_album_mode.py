"""Folder-scoped album decisions use current Review authority and verified writes."""

from __future__ import annotations

import shutil
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from mutagen.id3 import ID3, TDRC, TPOS, TRCK
from sqlalchemy import select

from beatneat.application.bulk_metadata_mutation import BulkMetadataMutationError
from beatneat.application.metadata_mutation import MetadataMutationExecutor
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateProposal

if TYPE_CHECKING:
    from collections.abc import Iterator


def _add_track(
    service: AutomationService,
    source: Path,
    target: Path,
    *,
    number: int,
    disc: int = 1,
    album: str = "Synthetic Original Album",
) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)
    tags = ID3(target)
    tags.add(TRCK(encoding=3, text=[str(number)]))
    tags.add(TPOS(encoding=3, text=[str(disc)]))
    tags.save(target)
    service.scan(selected_files=[target])
    with service.session_factory.begin() as session:
        IdentificationReviewRepository(session).replace_candidates(
            target,
            (
                CandidateProposal(
                    provider="synthetic",
                    provider_recording_id=None,
                    provider_release_id=None,
                    title=f"Proposed {target.stem}",
                    artist="MP3 Cleaner UAT",
                    album=album,
                    release_group_id=None,
                    release_date="2026-01-01",
                    original_release_date="2026-01-01",
                    edition=None,
                    source_url=None,
                    confidence_score=0.93,
                    rank=1,
                    query_summary="Offline album mode proposal.",
                    retrieved_at=datetime.now(UTC),
                    release_track_number=number,
                    release_disc_number=disc,
                    album_artist="MP3 Cleaner UAT",
                ),
            ),
        )


@pytest.fixture
def album(tmp_path: Path) -> Iterator[tuple[AutomationService, tuple[Path, ...], Path]]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-album-review")
    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings({"review_album_mode": "on"})
        root = seeded.media_directory / "Album"
        first = root / "Disc 1" / "One.mp3"
        second = root / "Disc 2" / "Two.mp3"
        outlier = root / "Disc 2" / "Three.mp3"
        other_copy = seeded.media_directory / "Another copy" / "One.mp3"
        _add_track(service, seeded.source_path, first, number=1)
        _add_track(service, seeded.source_path, second, number=1, disc=2)
        _add_track(
            service, seeded.source_path, outlier, number=2, disc=2, album="Different release"
        )
        _add_track(service, seeded.source_path, other_copy, number=1)
        yield service, (first, second, outlier), other_copy
    finally:
        service.close()


def test_album_scope_includes_disc_folders_and_keeps_outliers_separate(
    album: tuple[AutomationService, tuple[Path, ...], Path],
) -> None:
    service, (first, second, outlier), other_copy = album
    result = service.invoke("review.album.inspect", {"path": str(second)})

    assert result["folder"] == str(first.parent.parent)
    assert [item["path"] for item in result["tracks"]] == [str(first), str(second), str(outlier)]
    assert all(item["path"] != str(other_copy) for item in result["tracks"])
    assert [item["state"] for item in result["tracks"]] == [
        "ready",
        "ready",
        "separate",
    ]
    assert "album" in " ".join(result["tracks"][2]["reasons"]).lower()
    fields = {entry["name"]: entry for entry in result["tracks"][0]["fields"]}
    assert fields["title"] == {
        "name": "title",
        "current": "Synthetic Source",
        "proposed": "Proposed One",
    }
    assert fields["album_artist"]["proposed"] == "MP3 Cleaner UAT"
    assert fields["track"]["proposed"] == "1"
    assert fields["disc"]["proposed"] == "1"
    assert fields["genre"]["proposed"] is None


def test_album_approval_preserves_the_more_precise_date_on_every_member(
    album: tuple[AutomationService, tuple[Path, ...], Path],
) -> None:
    service, (first, second, _), _other = album
    dates = ("2026-04-15", "2026-04-15")
    for path, file_date in zip((first, second), dates, strict=True):
        tags = ID3(path)
        tags.setall("TDRC", [TDRC(encoding=3, text=[file_date])])
        tags.save(path)
        stat = path.stat()
        with service.session_factory.begin() as session:
            inventory = session.scalar(
                select(InventoryRecordModel).where(InventoryRecordModel.path == str(path))
            )
            assert inventory is not None
            inventory.date = file_date
            inventory.size_bytes = stat.st_size
            inventory.modified_time_ns = stat.st_mtime_ns
            candidate = session.scalar(
                select(IdentificationCandidateModel).where(
                    IdentificationCandidateModel.inventory_record_id == inventory.id
                )
            )
            assert candidate is not None
            candidate.original_release_date = candidate.release_date = "2026"

    scope = service.invoke("review.album.inspect", {"path": str(first)})
    approved = service.invoke(
        "review.album.approve", {"path": str(first), "review_id": scope["review_id"]}
    )
    assert approved["approved"] == 2
    with service.session_factory() as session:
        repository = IdentificationReviewRepository(session)
        for path, file_date in zip((first, second), dates, strict=True):
            row = repository.get_queue_item(path)
            assert row is not None and row.proposed_date == file_date
            decision = repository.get_approved_decision(path, row.top_candidate_id)
            assert decision is not None and decision.proposed_date == file_date


@pytest.mark.parametrize("change_at_confirmation", [False, True])
def test_album_apply_requires_fresh_plan_and_has_one_undo_with_history_only_setting(
    album: tuple[AutomationService, tuple[Path, ...], Path],
    change_at_confirmation: bool,
) -> None:
    service, (first, second, outlier), other = album
    if not change_at_confirmation:
        service.update_settings({"backup_strategy": "database_history"})
    originals = {path: path.read_bytes() for path in (first, second, outlier, other)}

    def invoke(operation: str, **values: object) -> dict:
        return service.invoke(f"review.album.{operation}", {"path": str(first), **values})

    inspected = invoke("inspect")
    with pytest.raises(ValueError, match="changed"):
        invoke("approve", review_id="stale")
    with pytest.raises(ValueError, match="Approve"):
        invoke("apply.preview", review_id=inspected["review_id"])
    approved = invoke("approve", review_id=inspected["review_id"])
    assert approved["approved"] == 2
    assert [item["state"] for item in approved["tracks"]] == ["approved", "approved", "separate"]
    assert all(path.read_bytes() == content for path, content in originals.items())

    preview = invoke("apply.preview", review_id=approved["review_id"])
    assert preview["recovery_capacity"]["planned_bytes"] == sum(
        len(originals[path]) for path in (first, second)
    )
    from beatneat.ui.review_album_dialog import _confirmation

    assert _confirmation(preview).confirm_label == "Apply album"
    assert preview["backup_retained"] is True
    if change_at_confirmation:
        service.update_settings({"backup_strategy": "database_history"})
    with pytest.raises(ValueError, match="confirmation"):
        invoke(
            "apply.execute",
            review_id=approved["review_id"],
            confirmation_id=preview["bulk_plan_id"],
        )
    run = service.submit_operation_run(
        "review.album.apply.execute",
        {
            "path": str(first),
            "review_id": approved["review_id"],
            "confirmation_id": preview["confirmation_id"],
            "source_removal_confirmation_id": preview["source_removal_confirmation_id"],
        },
    )
    assert run["status"] == "completed", run.get("error")
    assert run["progress"]["position"] == {"done": 2, "total": 2}
    assert run["progress"]["percent"] == 100
    result = run["result"]
    assert result["backup_retained"]
    assert len(result["member_receipts"]) == 2
    assert first.read_bytes() != originals[first]
    assert second.read_bytes() != originals[second]
    assert outlier.read_bytes() == originals[outlier]
    assert other.read_bytes() == originals[other]
    reopened = AutomationService.open(service.paths)
    try:
        reopened.undo_bulk_review_apply(result["operation_id"])
    finally:
        reopened.close()
    assert all(path.read_bytes() == content for path, content in originals.items())


def test_newly_held_track_invalidates_the_entire_album_decision(
    album: tuple[AutomationService, tuple[Path, ...], Path],
) -> None:
    service, (first, second, _outlier), _other = album
    arguments = {"path": str(first)}
    current = service.invoke("review.album.inspect", arguments)
    service.record_reviewer_decision(second, kind="hold", note="Listen before deciding")

    with pytest.raises(ValueError, match="changed"):
        service.invoke("review.album.approve", {**arguments, "review_id": current["review_id"]})
    refreshed = service.invoke("review.album.inspect", arguments)
    assert refreshed["tracks"][1]["state"] == "separate"
    assert refreshed["tracks"][1]["reasons"]
    with service.session_factory() as session:
        states = session.scalars(
            select(InventoryRecordModel.review_state).where(
                InventoryRecordModel.path.in_([str(first), str(second)])
            )
        )
        assert "approved" not in states


def test_insufficient_disk_space_refuses_album_preview_before_any_media_write(
    album: tuple[AutomationService, tuple[Path, ...], Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, (first, second, _outlier), _other = album
    scope = {"path": str(first)}
    view = service.invoke("review.album.inspect", scope)
    approved = service.invoke("review.album.approve", {**scope, "review_id": view["review_id"]})
    originals = first.read_bytes(), second.read_bytes()
    check = service._recovery_capacity

    def capacity(*args, **kwargs):
        return replace(check(*args, **kwargs), disk_free_bytes=1)

    monkeypatch.setattr(service, "_recovery_capacity", capacity)
    with pytest.raises(ValueError, match="does not have room"):
        service.invoke("review.album.apply.preview", {**scope, "review_id": approved["review_id"]})
    assert (first.read_bytes(), second.read_bytes()) == originals


def test_hold_recorded_during_preflight_refuses_execution_before_a_file_write(
    album: tuple[AutomationService, tuple[Path, ...], Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, (first, second, _outlier), _other = album
    scope = {"path": str(first)}
    view = service.invoke("review.album.inspect", scope)
    approved = service.invoke("review.album.approve", {**scope, "review_id": view["review_id"]})
    scope["review_id"] = approved["review_id"]
    preview = service.invoke("review.album.apply.preview", scope)
    originals = first.read_bytes(), second.read_bytes()
    plan = service._build_bulk_plan

    def competing_hold(selections, **options):
        candidate_plan = plan(selections, **options)
        service.record_reviewer_decision(second, kind="hold", note="Listen before deciding")
        return candidate_plan

    monkeypatch.setattr(service, "_build_bulk_plan", competing_hold)
    with pytest.raises(ValueError, match="changed"):
        service.invoke(
            "review.album.apply.execute",
            {**scope, "confirmation_id": preview["confirmation_id"]},
        )
    assert (first.read_bytes(), second.read_bytes()) == originals


def test_failed_second_album_write_restores_first_file(
    album: tuple[AutomationService, tuple[Path, ...], Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, (first, second, _outlier), _other = album
    scope = {"path": str(first)}
    view = service.invoke("review.album.inspect", scope)
    approved = service.invoke("review.album.approve", {**scope, "review_id": view["review_id"]})
    scope["review_id"] = approved["review_id"]
    preview = service.invoke("review.album.apply.preview", scope)
    apply = MetadataMutationExecutor.apply
    originals = first.read_bytes(), second.read_bytes()

    def fail_second(executor, *, manifest, **kwargs):
        if manifest.source.path == second:
            raise OSError("synthetic second track write failed")
        return apply(executor, manifest=manifest, **kwargs)

    monkeypatch.setattr(MetadataMutationExecutor, "apply", fail_second)
    with pytest.raises(BulkMetadataMutationError, match="put back from its verified backup"):
        service.invoke(
            "review.album.apply.execute",
            {**scope, "confirmation_id": preview["confirmation_id"]},
        )
    assert (first.read_bytes(), second.read_bytes()) == originals
