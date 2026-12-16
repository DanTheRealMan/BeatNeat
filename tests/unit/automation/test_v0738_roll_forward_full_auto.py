"""0.7.38: Full Auto's in-place write survives a scanner holding the new file, end to end.

Example (v0.7.37, a Full Auto run): "The Dixie Dregs - Take It Off
the Top.mp3" kept its name because a byte-identical twin held the standardized one, so the single
rewrite replaced it in place on the NAS. The promotion succeeded; the flush that reopens the new
file for writing hit a sharing violation (Plex scans the share), the rollback could not rename its
hidden copy over the file either, and the item failed with "Apply could not access the source,
backup, staging, or destination file". The transaction stayed RECOVERY_REQUIRED through restarts,
History offered only Review, the hidden ".<name>.rollback" copy stayed in the folder and the
inventory row stayed stale. Synthetic fixtures only.
"""

from __future__ import annotations

import base64
import os
import shutil
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3, TXXX
from sqlalchemy import select
from tests.retry_clock import clock_with_sleep

import beatneat.application.metadata_mutation as metadata_mutation_module
import beatneat.automation.service as automation_module
from beatneat.application import file_recovery as recovery_module
from beatneat.application.artwork_service import ArtworkCandidate, ArtworkDiscovery
from beatneat.application.audio_integrity import AudioIntegrityAuditService
from beatneat.application.metadata_mutation import MetadataMutationExecutor
from beatneat.application.mutation_plan import SourceIdentity
from beatneat.application.stale_inventory import (
    inventory_row_is_stale,
    refresh_stale_inventory,
)
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.audio.id3_reader import read_id3_metadata
from beatneat.automation.service import AutomationService
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.models import FileTransactionEventModel
from beatneat.db.repositories import InventoryRepository
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.providers.coverartarchive import CoverArtImage

_ONE_PIXEL_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)
_IMAGE_URL = "https://coverartarchive.org/release/v0738-roll-forward/front"
_STANDARD_NAME = "MP3 Cleaner UAT - Synthetic Verified Title.mp3"
_ACCESS_ERROR = (
    "Apply could not access the source, backup, staging, or destination file. Close any "
    "program using the MP3 and verify that the library and recovery locations are writable."
)


@pytest.fixture(autouse=True)
def _portable_verified_delete(monkeypatch: pytest.MonkeyPatch) -> None:
    """Use native recovery where supported. Only simulate removal on other platforms."""
    from beatneat.application.filesystem_safety import removes_verified_files

    if removes_verified_files():
        return

    def remove_after_descriptor_verification(path: Path, verifier: Callable[[int], bool]) -> bool:
        descriptor = os.open(path, os.O_RDONLY)
        try:
            if not verifier(descriptor):
                return False
            path.unlink()
            return True
        finally:
            os.close(descriptor)

    monkeypatch.setattr(
        recovery_module, "remove_verified_file_by_handle", remove_after_descriptor_verification
    )


def test_full_auto_commits_an_in_place_write_a_scanner_keeps_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0738-full-auto")
    original = seeded.source_path.read_bytes()
    service = _service(seeded, monkeypatch)
    try:
        _occupy_standardized_name(seeded)
        renames = _scanner_holds_the_written_file(monkeypatch, seeded.source_path, original)

        result = _run_full_auto(service, seeded, monkeypatch)
        item = result["items"][0]

        assert result["failed_count"] == 0
        assert (item["outcome"], item["applied"]) == ("applied", True)
        assert item["target_path"] == str(seeded.source_path)
        assert renames == []
        operation_id = item["metadata_operation_id"]
        assert _file_events(service, operation_id) == [
            "INTENT_RECORDED",
            "PREPARED",
            "PROMOTION_INTENT",
            "RECOVERY_INTENT",
            "FILESYSTEM_COMMITTED",
            "PROJECTION_INTENT",
            "PROJECTION_UPDATED",
            "COMMITTED",
        ]
        assert not _rollback_copy(seeded.source_path).exists()
        assert read_id3_metadata(seeded.source_path).title == "Synthetic Verified Title"
        record = _inventory(service, seeded.source_path)
        assert record.size_bytes == seeded.source_path.stat().st_size
        assert record.modified_time_ns == seeded.source_path.stat().st_mtime_ns
        assert service.recovery_attention()["count"] == 0

        undo_preview = service.preview_full_auto_item_undo(
            metadata_operation_id=operation_id, artwork_operation_ids=[]
        )
        service.execute_full_auto_item_undo(
            metadata_operation_id=operation_id,
            artwork_operation_ids=[],
            confirmation_id=str(undo_preview["confirmation_id"]),
        )
        assert seeded.source_path.read_bytes() == original
    finally:
        service.close()


def test_full_auto_holds_referenced_paths_for_review_before_a_move(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-full-auto-playlist-hold")
    source = seeded.source_path
    original_audio = source.read_bytes()
    service = _service(seeded, monkeypatch)
    try:
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "path_update_mode": "standardized",
                "naming_template": "{artist} - {title}.mp3",
                "plex_enabled": False,
            }
        )
        service.approve(source, seeded.candidate_id)

        def no_provider_preparation(*args: object, **kwargs: object) -> None:
            pytest.fail("A track held for playlist Review must not reach provider preparation.")

        monkeypatch.setattr(service, "process_library", no_provider_preparation)
        old_preview = service.preview_full_auto([source])
        playlist = source.with_name("Favorites.m3u8")
        playlist_bytes = f"{source.name}\n".encode()
        playlist.write_bytes(playlist_bytes)
        preview = service.preview_full_auto([source])
        (hold,) = preview["preview"]["playlist_review_holds"]
        assert hold["path"] == str(source)
        assert "local playlist" in hold["reason"]
        with pytest.raises(ValueError, match="current exact batch"):
            service.execute_full_auto([source], confirmation_id=old_preview["confirmation_id"])
        result = service.execute_full_auto([source], confirmation_id=preview["confirmation_id"])
        (item,) = result["items"]
        assert item["outcome"] == "playlist_review_required"
        assert item["requires_attention"]
        assert result["applied_count"] == 0
        assert source.read_bytes() == original_audio
        assert not source.with_name(_STANDARD_NAME).exists()
        assert playlist.read_bytes() == playlist_bytes

        tag_only = service.preview_full_auto([source], path_update_mode="keep_current")
        assert not tag_only["preview"].get("playlist_review_holds")
    finally:
        service.close()


def test_full_auto_refuses_a_playlist_move_discovered_during_preparation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-full-auto-late-playlist")
    source = seeded.source_path
    audio = source.read_bytes()
    playlist = source.with_name("Favorites.m3u8")
    body = f"{source.name}\n".encode()
    service = _service(seeded, monkeypatch)
    try:
        result = _run_full_auto(
            service, seeded, monkeypatch, during_preparation=lambda: playlist.write_bytes(body)
        )
        assert result["items"][0]["outcome"] == "playlist_review_required"
        assert source.read_bytes() == audio
        assert not source.with_name(_STANDARD_NAME).exists()
        assert playlist.read_bytes() == body
    finally:
        service.close()


@pytest.mark.parametrize("resolution", ["restart", "history"])
def test_the_v0737_incident_is_rolled_forward_by_restart_or_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, resolution: str
) -> None:
    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-v0738-{resolution}")
    original = seeded.source_path.read_bytes()
    service = _service(seeded, monkeypatch)
    try:
        _occupy_standardized_name(seeded)
        operation_id = _reproduce_the_v0737_incident(service, seeded, monkeypatch, original)
        copy = _rollback_copy(seeded.source_path)
        written_size = seeded.source_path.stat().st_size
        assert _inventory(service, seeded.source_path).size_bytes == len(original)
        attention = service.recovery_attention()
        assert attention["count"] == 1
        assert attention["items"][0]["stage"] == "Committed write not recorded"
        assert attention["items"][0]["resolution_options"] == [
            "reconcile_inventory",
            "open_in_review",
        ]

        if resolution == "restart":
            summary = recover_media_transactions(service.session_factory)
            assert (summary.file_rolled_forward, summary.file_rollback_copies_kept) == (1, 0)
        else:
            reconciled = service.reconcile_recovery_attention([operation_id])
            assert reconciled["reconciled"] == 1
            assert reconciled["media_changed"] is False
            assert "recorded as committed" in reconciled["items"][0]["detail"]

        assert _file_events(service, operation_id) == [
            "INTENT_RECORDED",
            "PREPARED",
            "PROMOTION_INTENT",
            "RECOVERY_INTENT",
            "RECOVERY_REQUIRED",
            "RECOVERY_INTENT",
            "FILESYSTEM_COMMITTED",
            "PROJECTION_INTENT",
            "PROJECTION_UPDATED",
            "COMMITTED",
        ]
        assert not copy.exists()
        record = _inventory(service, seeded.source_path)
        assert record.size_bytes == written_size
        assert service.recovery_attention()["count"] == 0
        executor = MetadataMutationExecutor(
            event_store=FileTransactionEventStore(service.session_factory)
        )
        assert executor.latest_undoable_receipt() is not None
    finally:
        service.close()


def test_a_changed_file_whose_apply_waits_for_recovery_is_held_not_called_unreadable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The incident's stale row: Full Auto points at History until recovery records the write."""

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0738-held")
    original = seeded.source_path.read_bytes()
    service = _service(seeded, monkeypatch)
    try:
        _occupy_standardized_name(seeded)
        _reproduce_the_v0737_incident(service, seeded, monkeypatch, original)
        stale = _inventory(service, seeded.source_path)
        assert inventory_row_is_stale(stale)
        AudioIntegrityAuditService(service.session_factory).audit([stale], _NeverCancelled())

        review = service.source_recovery_review([seeded.source_path])["items"][0]
        refresh = refresh_stale_inventory(service.session_factory, [stale])

        assert review["status"] == "transaction_recovery_pending"
        assert review["recommended_action"] == "resolve_recovery_attention"
        assert review["signals"][0] == "file changed since inventory"
        assert (refresh.rescanned, refresh.held_for_recovery) == ((), (seeded.source_path,))

        recover_media_transactions(service.session_factory)

        assert not inventory_row_is_stale(_inventory(service, seeded.source_path))
        healthy = service.source_recovery_review([seeded.source_path])["items"][0]
        assert healthy["status"] == "healthy"
    finally:
        service.close()


class _NeverCancelled:
    @staticmethod
    def is_cancelled() -> bool:
        return False


def _reproduce_the_v0737_incident(
    service: AutomationService,
    seeded: UatSeedResult,
    monkeypatch: pytest.MonkeyPatch,
    original: bytes,
) -> str:
    """Run the incident through the real write path with v0.7.37's compensation."""

    # Rollback now cleans up its own published copy before startup recovery can see it.
    # Reproduce the old leftover only for this operation's exact rollback file.
    discard = metadata_mutation_module._discard_own_copy
    retained: list[Path] = []

    def keep_rollback(
        path: Path, created: os.stat_result, expected: SourceIdentity | None = None
    ) -> bool:
        if path != _rollback_copy(seeded.source_path):
            return discard(path, created, expected)
        assert expected is not None and expected.path == seeded.source_path
        assert os.path.samestat(path.lstat(), created)
        retained.append(path)
        return False

    with monkeypatch.context() as patch:
        _scanner_holds_the_written_file(patch, seeded.source_path, original)
        # v0.7.37 neither rolled forward nor removed the copy its failed rename left behind.
        patch.setattr(
            MetadataMutationExecutor, "_roll_forward_in_place", lambda *_args, **_kwargs: None
        )
        patch.setattr(metadata_mutation_module, "_discard_own_copy", keep_rollback)
        result = _run_full_auto(service, seeded, patch)
    item = result["items"][0]
    assert result["failed_count"] == 1
    assert _ACCESS_ERROR in str(item["error"])
    operation_id = _only_operation(service)
    assert _file_events(service, operation_id) == [
        "INTENT_RECORDED",
        "PREPARED",
        "PROMOTION_INTENT",
        "RECOVERY_INTENT",
        "RECOVERY_REQUIRED",
    ]
    copy = _rollback_copy(seeded.source_path)
    assert retained == [copy]
    assert copy.read_bytes() == original
    assert seeded.source_path.read_bytes() != original
    return operation_id


def _scanner_holds_the_written_file(
    monkeypatch: pytest.MonkeyPatch, source: Path, original: bytes
) -> list[str]:
    """Plex has the promoted file open for reading without write or delete sharing."""

    real_fsync = metadata_mutation_module._fsync_file
    real_replace = os.replace
    renames: list[str] = []

    def flush(path: Path) -> None:
        if path == source and source.read_bytes() != original:
            raise PermissionError(13, "The process cannot access the file", str(path))
        real_fsync(path)

    def replace_file(src: Any, dst: Any) -> None:
        if Path(src).name.endswith(".rollback") and Path(dst) == source:
            renames.append(str(src))
            raise PermissionError(13, "The process cannot access the file", str(dst))
        real_replace(src, dst)

    monkeypatch.setattr(metadata_mutation_module, "_fsync_file", flush)
    monkeypatch.setattr(metadata_mutation_module.os, "replace", replace_file)
    monkeypatch.setattr(metadata_mutation_module, "time", clock_with_sleep())
    return renames


def _occupy_standardized_name(seeded: UatSeedResult) -> Path:
    """Another file holds "Artist - Title.mp3", so the write stays in place (as in the example)."""

    occupant = seeded.source_path.with_name(_STANDARD_NAME)
    shutil.copyfile(seeded.source_path, occupant)
    tags = ID3(occupant)
    tags.add(TXXX(encoding=3, desc="MP3-CLEANER-UAT-OCCUPANT", text=["twin"]))
    tags.save(occupant, v2_version=3)
    return occupant


def _rollback_copy(source: Path) -> Path:
    return source.parent / f".{source.name}.rollback"


def _service(seeded: UatSeedResult, monkeypatch: pytest.MonkeyPatch) -> AutomationService:
    image = CoverArtImage(
        image_id=7,
        image_url=_IMAGE_URL,
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment="Synthetic roll-forward artwork",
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


def _run_full_auto(
    service: AutomationService,
    seeded: UatSeedResult,
    monkeypatch: pytest.MonkeyPatch,
    *,
    during_preparation: Callable[[], object] | None = None,
) -> dict[str, Any]:
    service.update_settings(
        {
            "full_auto_processing_enabled": True,
            "online_lookup_enabled": True,
            "embed_artwork": True,
            "backup_directory": str(seeded.backup_directory),
            "path_update_mode": "standardized",
            "naming_template": "{artist} - {title}.mp3",
        }
    )
    review_item = service._review_queue_item(seeded.source_path)
    assert review_item is not None
    service.approve(seeded.source_path, seeded.candidate_id)
    approved = replace(
        review_item,
        review_state="approved",
        reason="High-confidence provider evidence agrees with the explicit filename.",
    )

    def prepare(_paths: object, **_kwargs: object) -> dict[str, int]:
        if during_preparation is not None:
            during_preparation()
        return {"requested": 1}

    monkeypatch.setattr(service, "process_library", prepare)
    monkeypatch.setattr(service, "_full_auto_review_selection", lambda _path: (approved, False))
    monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_args, **_kwargs: None)
    preview = service.preview_full_auto([seeded.source_path])
    return service.execute_full_auto(
        [seeded.source_path], confirmation_id=str(preview["confirmation_id"])
    )


def _file_events(service: AutomationService, operation_id: str) -> list[str]:
    with service.session_factory() as session:
        return [
            event.event_type
            for event in session.scalars(
                select(FileTransactionEventModel)
                .where(FileTransactionEventModel.operation_id == operation_id)
                .order_by(FileTransactionEventModel.sequence)
            )
        ]


def _only_operation(service: AutomationService) -> str:
    with service.session_factory() as session:
        operations = set(session.scalars(select(FileTransactionEventModel.operation_id)))
    assert len(operations) == 1
    return operations.pop()


def _inventory(service: AutomationService, path: Path) -> Any:
    with service.session_factory() as session:
        record = InventoryRepository(session).get_by_path(path)
    assert record is not None
    return record
