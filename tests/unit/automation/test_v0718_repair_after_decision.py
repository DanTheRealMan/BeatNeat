"""v0.7.18: Full Auto trims a truncated final frame only on a track it actually writes.

``truncated_frame_handling = repair`` means "repair only when written". Earlier the source-health
preflight trimmed every truncated source of the batch up front, so tracks Full Auto then held,
settled or left unchanged had their bytes changed. Now the gate only checks that the frame can be
trimmed; each write path trims it immediately before its write and binds the write to the
verified repaired bytes.
"""

from __future__ import annotations

import base64
import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

import beatneat.application.metadata_mutation as metadata_mutation_module
import beatneat.automation.service as automation_module
from beatneat.application.artwork_service import ArtworkCandidate, ArtworkDiscovery
from beatneat.application.truncated_frame_repair import locate_truncated_final_frame
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.audio.id3_reader import read_id3_metadata
from beatneat.audio.id3_writer import ID3WriteError
from beatneat.automation.service import AutomationService
from beatneat.db.audio_repair_repository import AudioRepairRepository
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.repositories import InventoryRepository
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.providers.coverartarchive import CoverArtImage

# MPEG-1 Layer III, 128 kbps, 44.1 kHz, no padding: 417-byte frames.
_FRAME = bytes.fromhex("fffb9000") + bytes(413)
_PARTIAL = 150
_ONE_PIXEL_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)
_IMAGE_URL = "https://coverartarchive.org/release/repair-after-decision/front"
_TEMPLATE = "{artist} - {title}.mp3"
_MANUAL_REASON = "Human review is mandatory for this release; nothing is auto-applied."


@pytest.mark.parametrize(
    ("settled", "expected_outcome"),
    [
        (None, "manual_release_review"),
        ("verified_as_is", "verified_as_is"),
        ("kept_source_version", "kept_source_version"),
        ("unresolved", "unresolved_after_complete_research"),
    ],
)
def test_only_the_written_track_of_a_batch_is_trimmed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    settled: str | None,
    expected_outcome: str,
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-repair-after-decision")
    service = _service(seeded, monkeypatch)
    try:
        written, held = _two_truncated_tracks(service, seeded)
        written_original = written.read_bytes()
        held_original = held.read_bytes()
        held_stat = held.stat()
        if settled not in {None, "unresolved"}:
            monkeypatch.setattr(service, "_full_auto_settle_hold", lambda _source, _record: settled)

        result = _run_full_auto(
            service,
            seeded,
            [held, written],
            monkeypatch,
            # No reviewable identity at all: the track stays unresolved.
            held_item=None if settled == "unresolved" else _MANUAL,
        )
        items = {item["path"]: item for item in result["items"]}

        assert result["failed_count"] == 0
        # The held / settled / unresolved track: not one byte, size or timestamp changed.
        held_item = items[str(held)]
        assert held_item["outcome"] == expected_outcome
        assert not held_item["applied"]
        assert "truncated_frame_repair_operation_id" not in held_item
        assert held.read_bytes() == held_original
        assert (held.stat().st_size, held.stat().st_mtime_ns) == (
            held_stat.st_size,
            held_stat.st_mtime_ns,
        )
        assert _receipts(service, held) == ()
        # The written track: trimmed immediately before its single rewrite, then written.
        written_item = items[str(written)]
        assert written_item["outcome"] == "applied"
        assert written_item["artwork_committed_with_metadata"] is True
        (receipt,) = _receipts(service, written)
        assert written_item["truncated_frame_repair_operation_id"] == receipt.operation_id
        assert receipt.removed_bytes == _PARTIAL
        assert receipt.backup_path is not None
        assert receipt.backup_path.read_bytes() == written_original
        target = Path(written_item["target_path"])
        assert locate_truncated_final_frame(target.read_bytes()) is None
        assert read_id3_metadata(target).title == "Synthetic Verified Title"

        # Undo keeps its layers: the Full Auto item Undo restores the trimmed file with its
        # original tags and name, and the repair receipt then restores the exact original bytes.
        undo_preview = service.preview_full_auto_item_undo(
            metadata_operation_id=written_item["metadata_operation_id"],
            artwork_operation_ids=[],
        )
        service.execute_full_auto_item_undo(
            metadata_operation_id=written_item["metadata_operation_id"],
            artwork_operation_ids=[],
            confirmation_id=str(undo_preview["confirmation_id"]),
        )
        assert written.read_bytes() == written_original[:-_PARTIAL]
        service.undo_truncated_frame_repair(receipt.operation_id)
        assert written.read_bytes() == written_original
    finally:
        service.close()


@pytest.mark.parametrize(
    "write_path",
    ["single_rewrite", "two_step_fallback", "cover_then_rename", "metadata_apply", "rename_only"],
)
def test_every_full_auto_write_path_trims_first_and_binds_the_repaired_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, write_path: str
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-repair-write-paths")
    service = _service(seeded, monkeypatch)
    try:
        written, held = _two_truncated_tracks(service, seeded)
        held_original = held.read_bytes()
        if write_path == "two_step_fallback":
            real_stage = metadata_mutation_module.stage_id3_copy

            def refuse_combined_stage(*args: Any, **kwargs: Any) -> Path:
                if kwargs.get("artwork") is not None:
                    raise ID3WriteError("synthetic single-rewrite staging failure")
                return real_stage(*args, **kwargs)

            monkeypatch.setattr(metadata_mutation_module, "stage_id3_copy", refuse_combined_stage)
        if write_path in {"cover_then_rename", "rename_only"}:
            monkeypatch.setattr(
                automation_module, "_review_item_has_metadata_changes", lambda _item: False
            )
            # 0.7.96 part A: written track numbers are a tag change of their own; none here.
            monkeypatch.setattr(automation_module, "_positions_change", lambda *_a: False)
        if write_path in {"metadata_apply", "rename_only"}:

            def no_cover(*_args: object, **_kwargs: object) -> dict[str, Any]:
                raise ValueError("synthetic artwork discovery outage")

            monkeypatch.setattr(service, "discover_artwork", no_cover)

        result = _run_full_auto(service, seeded, [held, written], monkeypatch)
        items = {item["path"]: item for item in result["items"]}

        written_item = items[str(written)]
        assert result["failed_count"] == 0, written_item.get("error")
        assert written_item["outcome"] == "applied"
        (receipt,) = _receipts(service, written)
        assert written_item["truncated_frame_repair_operation_id"] == receipt.operation_id
        target = Path(written_item["target_path"])
        assert target != written and not written.exists()
        assert locate_truncated_final_frame(target.read_bytes()) is None
        if write_path == "two_step_fallback":
            assert "synthetic" in written_item["single_rewrite_fallback"]
            assert len(written_item["artwork_operation_ids"]) == 1
        if write_path == "cover_then_rename":
            assert written_item["artwork_embedded"] is True
            assert written_item["filename_operation_id"]
        if write_path == "metadata_apply":
            assert written_item["artwork_embedded"] is False
            assert read_id3_metadata(target).title == "Synthetic Verified Title"
        if write_path == "rename_only":
            assert written_item["metadata_operation_id"] is None
            assert written_item["filename_operation_id"]
        assert held.read_bytes() == held_original
        assert _receipts(service, held) == ()
    finally:
        service.close()


def test_a_write_that_fails_after_the_trim_keeps_the_undoable_repair_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-repair-aborted-write")
    service = _service(seeded, monkeypatch)
    try:
        written, held = _two_truncated_tracks(service, seeded)
        written_original = written.read_bytes()

        def no_cover(*_args: object, **_kwargs: object) -> dict[str, Any]:
            raise ValueError("synthetic artwork discovery outage")

        def failing_apply(*_args: object, **_kwargs: object) -> dict[str, Any]:
            raise RuntimeError("synthetic metadata transaction failure")

        monkeypatch.setattr(service, "discover_artwork", no_cover)
        monkeypatch.setattr(service, "execute_review_apply", failing_apply)

        result = _run_full_auto(service, seeded, [held, written], monkeypatch)
        written_item = next(item for item in result["items"] if item["path"] == str(written))

        assert "synthetic metadata transaction failure" in written_item["error"]
        # The trim committed as its own transaction before the write was attempted; the item
        # names it so the operator can undo it.
        (receipt,) = _receipts(service, written)
        assert written_item["truncated_frame_repair_operation_id"] == receipt.operation_id
        assert written.read_bytes() == written_original[:-_PARTIAL]
        assert receipt.backup_path is not None
        service.undo_truncated_frame_repair(receipt.operation_id)
        assert written.read_bytes() == written_original
    finally:
        service.close()


def test_a_trim_that_fails_before_the_write_quarantines_only_that_track(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-repair-refused")
    service = _service(seeded, monkeypatch)
    try:
        written, held = _two_truncated_tracks(service, seeded)
        held_original = held.read_bytes()
        refusals: list[Path] = []

        def refuse(source: Path, **_kwargs: object) -> Any:
            refusals.append(source)
            raise automation_module.TruncatedFrameRepairError(
                "The source changed before promotion; nothing was changed."
            )

        monkeypatch.setattr(automation_module, "repair_truncated_final_frame", refuse)
        before = written.read_bytes()

        result = _run_full_auto(service, seeded, [held, written], monkeypatch)
        written_item = next(item for item in result["items"] if item["path"] == str(written))

        assert result["failed_count"] == 0
        assert refusals == [written]
        assert written_item["outcome"] == "source_recovery_required"
        assert written_item["requires_attention"] is True
        assert "was not written" in written_item["outcome_reason"]
        assert not written_item["applied"]
        assert written.read_bytes() == before
        assert held.read_bytes() == held_original
        assert _receipts(service, written) == () and _receipts(service, held) == ()
    finally:
        service.close()


# ---- fixtures --------------------------------------------------------------------------------


def _truncated_audio(tagged: bytes) -> bytes:
    """Keep the ID3v2 tag, then 400 whole frames and a 150-byte partial final frame."""

    assert tagged[:3] == b"ID3"
    size = (tagged[6] << 21) | (tagged[7] << 14) | (tagged[8] << 7) | tagged[9]
    tag_end = 10 + size + (10 if tagged[5] & 0x10 else 0)
    return tagged[:tag_end] + _FRAME * 400 + _FRAME[:_PARTIAL]


def _record_truncated_audit(repository: InventoryRepository, source: Path) -> None:
    record = repository.get_by_path(source)
    assert record is not None
    repository.save_audio_integrity_if_current(
        inventory_record_id=record.id,
        expected_size_bytes=record.size_bytes,
        expected_modified_time_ns=record.modified_time_ns,
        state="fail",
        summary="Fail - 1 audit finding(s)",
        findings_document=json.dumps(
            [
                {
                    "code": "truncated_final_frame",
                    "severity": "fail",
                    "summary": "A final MPEG frame header declares bytes beyond the audio tail.",
                }
            ]
        ),
        audit_version="media-structural-v4",
        checked_at=datetime.now(UTC),
    )


def _two_truncated_tracks(service: AutomationService, seeded: UatSeedResult) -> tuple[Path, Path]:
    """The researched seeded source and a second, held source, both ending in a partial frame."""

    written = seeded.source_path
    held = seeded.media_directory / "Held Source.mp3"
    prior = written.stat()
    audio = _truncated_audio(written.read_bytes())
    written.write_bytes(audio)
    held.write_bytes(audio)
    current = written.stat()
    held_stat = held.stat()
    with service.session_factory.begin() as session:
        repository = InventoryRepository(session)
        # Research and the approval stay bound to the source (as after a rescan that kept them).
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
        repository.upsert_discovered_file(
            path=held,
            size_bytes=held_stat.st_size,
            modified_time_ns=held_stat.st_mtime_ns,
            status="ok",
        )
        _record_truncated_audit(repository, written)
        _record_truncated_audit(repository, held)
    assert service._full_auto_source_health_outcome(written) is None
    assert service._full_auto_source_health_outcome(held) is None
    return written, held


def _receipts(service: AutomationService, source: Path) -> tuple[Any, ...]:
    with service.session_factory() as session:
        return AudioRepairRepository(session).list_for_path(source)


def _service(seeded: UatSeedResult, monkeypatch: pytest.MonkeyPatch) -> AutomationService:
    image = CoverArtImage(
        image_id=7,
        image_url=_IMAGE_URL,
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment="Synthetic repair-after-decision artwork",
        provider_key="coverartarchive",
    )
    payload = ArtworkImageBytes(
        url=_IMAGE_URL,
        content_type="image/png",
        data=_ONE_PIXEL_PNG,
        width=1,
        height=1,
        final_url=_IMAGE_URL,
    )
    discovery = ArtworkDiscovery(
        release=None,
        candidates=(ArtworkCandidate(image=image, thumbnail=payload),),
        context_id=seeded.candidate_id,
        collection_binding=None,
    )

    class SyntheticArtworkService:
        @staticmethod
        def discover(*_args: object, **_kwargs: object) -> ArtworkDiscovery:
            return discovery

        @staticmethod
        def fetch_full_resolution(_discovery: object, _candidate: object) -> ArtworkImageBytes:
            return payload

    monkeypatch.setattr(
        automation_module,
        "create_artwork_discovery_service",
        lambda *_args, **_kwargs: SyntheticArtworkService(),
    )
    return AutomationService.open(seeded.app_paths)


_MANUAL = object()


def _run_full_auto(
    service: AutomationService,
    seeded: UatSeedResult,
    paths: list[Path],
    monkeypatch: pytest.MonkeyPatch,
    *,
    held_item: Any = _MANUAL,
) -> dict[str, Any]:
    """Run Full Auto: the seeded source is approved; every other source is held for Review."""

    service.update_settings(
        {
            "full_auto_processing_enabled": True,
            "online_lookup_enabled": True,
            "embed_artwork": True,
            "backup_directory": str(seeded.backup_directory),
            "backup_strategy": "full_file",
            "truncated_frame_handling": "repair",
            "path_update_mode": "standardized",
            "naming_template": _TEMPLATE,
        }
    )
    review_item = service._review_queue_item(seeded.source_path)
    assert review_item is not None
    approved = replace(
        review_item,
        review_state="approved",
        reason="High-confidence provider evidence agrees with the explicit filename.",
    )
    held = (
        replace(review_item, review_state="required", reason=_MANUAL_REASON)
        if held_item is _MANUAL
        else held_item
    )
    monkeypatch.setattr(
        service,
        "_full_auto_review_selection",
        lambda path: (approved, False) if path == seeded.source_path else (held, False),
    )
    service.approve(seeded.source_path, seeded.candidate_id)
    monkeypatch.setattr(service, "process_library", lambda _paths, **_kwargs: {"requested": 2})
    monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_args, **_kwargs: None)
    preview = service.preview_full_auto(paths)
    return service.execute_full_auto(paths, confirmation_id=str(preview["confirmation_id"]))
