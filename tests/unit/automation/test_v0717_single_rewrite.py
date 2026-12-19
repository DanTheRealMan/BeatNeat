"""Full Auto writes tags, filename and the confirmed cover in one staged rewrite (0.7.17)."""

from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3
from sqlalchemy import select

import beatneat.application.metadata_mutation as metadata_mutation_module
import beatneat.automation.service as automation_module
from beatneat.application.artwork_service import ArtworkCandidate, ArtworkDiscovery
from beatneat.application.mutation_plan import deserialize_mutation_manifest
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.audio.id3_reader import read_id3_metadata
from beatneat.audio.id3_writer import ID3WriteError
from beatneat.automation.service import AutomationService
from beatneat.db.models import ArtworkTransactionEventModel, FileTransactionEventModel
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.providers.coverartarchive import CoverArtImage

_ONE_PIXEL_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)
_IMAGE_URL = "https://coverartarchive.org/release/single-rewrite/front"
_TEMPLATE = "{artist} - {title}.mp3"


def test_full_auto_commits_tags_name_and_cover_in_one_transaction_and_undoes_exactly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-single-rewrite")
    original = seeded.source_path.read_bytes()
    service = _service(seeded, monkeypatch)
    events: list[dict[str, Any]] = []
    try:
        result = _run_full_auto(service, seeded, events, monkeypatch)
        item = result["items"][0]

        assert result["failed_count"] == 0
        assert (item["outcome"], item["applied"], item["artwork_embedded"]) == (
            "applied",
            True,
            True,
        )
        assert item["artwork_committed_with_metadata"] is True
        assert item["artwork_operation_ids"] == []
        assert "single_rewrite_fallback" not in item
        assert result["artwork_embedded_count"] == 1
        target = Path(item["target_path"])
        assert target.name == "MP3 Cleaner UAT - Synthetic Verified Title.mp3"
        assert not seeded.source_path.exists()
        operation_id = item["metadata_operation_id"]
        file_events = _file_events(service)
        assert {event.operation_id for event in file_events} == {operation_id}
        assert [event.event_type for event in file_events] == [
            "INTENT_RECORDED",
            "PREPARED",
            "PROMOTION_INTENT",
            "TARGET_PROMOTED",
            "SOURCE_REMOVAL_INTENT",
            "FILESYSTEM_COMMITTED",
            "PROJECTION_INTENT",
            "PROJECTION_UPDATED",
            "COMMITTED",
        ]
        assert _artwork_event_count(service) == 0
        manifest = deserialize_mutation_manifest(
            str(_payload(file_events[-1])["manifest_document"])
        )
        assert manifest.artwork is not None
        assert manifest.artwork.provenance.provider_key == "coverartarchive"
        covers = ID3(target).getall("APIC")
        assert len(covers) == 1
        assert hashlib.sha256(covers[0].data).hexdigest() == manifest.artwork.payload_sha256
        assert read_id3_metadata(target).title == "Synthetic Verified Title"
        assert manifest.backup_path.read_bytes() == original
        names = [event["event"] for event in events]
        assert names.index("artwork_applied") < names.index("metadata_applied")
        artwork_event = next(event for event in events if event["event"] == "artwork_applied")
        assert artwork_event["artwork_committed_with_metadata"] is True
        assert artwork_event["metadata_operation_id"] == operation_id

        undo_preview = service.preview_full_auto_item_undo(
            metadata_operation_id=operation_id, artwork_operation_ids=[]
        )
        undo = service.execute_full_auto_item_undo(
            metadata_operation_id=operation_id,
            artwork_operation_ids=[],
            confirmation_id=str(undo_preview["confirmation_id"]),
        )
        assert undo["operation_count"] == 1
        assert seeded.source_path.read_bytes() == original
        assert not target.exists()
    finally:
        service.close()


def test_full_auto_combined_rewrite_carries_and_restores_the_confirmed_companion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-full-auto-companion")
    original_audio = seeded.source_path.read_bytes()
    companion = seeded.source_path.with_suffix(".lrc")
    original_lyrics = b"[00:00.00]Synthetic lyrics"
    companion.write_bytes(original_lyrics)
    service = _service(seeded, monkeypatch)
    try:
        result = _run_full_auto(service, seeded, [], monkeypatch)
        item = result["items"][0]
        assert result["failed_count"] == 0
        assert item["outcome"] == "applied"
        assert item["artwork_committed_with_metadata"]
        assert not item.get("path_change_hold")
        target = Path(item["target_path"])
        assert target != seeded.source_path
        assert read_id3_metadata(target).title == "Synthetic Verified Title"
        assert len(ID3(target).getall("APIC")) == 1
        assert not seeded.source_path.exists() and not companion.exists()
        moved = target.with_suffix(".lrc")
        assert moved.read_bytes() == original_lyrics
        assert item["companions"][0]["target_path"] == str(moved)
        manifest = deserialize_mutation_manifest(
            str(_payload(_file_events(service)[-1])["manifest_document"])
        )
        assert manifest.artwork is not None
        (planned,) = manifest.companions
        assert planned.source.path == companion and planned.target_path == moved
        assert manifest.companion_backup(planned).read_bytes() == original_lyrics
        operation_id = item["metadata_operation_id"]
        undo = service.preview_full_auto_item_undo(
            metadata_operation_id=operation_id, artwork_operation_ids=[]
        )
        service.execute_full_auto_item_undo(
            metadata_operation_id=operation_id,
            artwork_operation_ids=[],
            confirmation_id=str(undo["confirmation_id"]),
        )
        assert seeded.source_path.read_bytes() == original_audio
        assert companion.read_bytes() == original_lyrics
        assert not target.exists() and not moved.exists()
    finally:
        service.close()


def test_full_auto_late_companion_holds_before_any_cover_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-late-cover")
    source = seeded.source_path
    original = source.read_bytes()
    sidecar = source.with_suffix(".png")
    service = _service(seeded, monkeypatch)
    try:
        _settings(service, seeded)
        review = service._review_queue_item(source)
        assert review is not None
        service.approve(source, seeded.candidate_id)
        approved = replace(review, review_state="approved")

        def research(*_args, **_kwargs):
            sidecar.write_bytes(_ONE_PIXEL_PNG)
            return {"requested": 1}

        monkeypatch.setattr(service, "process_library", research)
        monkeypatch.setattr(service, "_full_auto_review_selection", lambda _path: (approved, False))
        preview = service.preview_full_auto([source])
        result = service.execute_full_auto([source], confirmation_id=preview["confirmation_id"])
        (held,) = result["items"]
        assert held["outcome"] == "companion_review_required", held
        assert held["companion_review"]["companions"][0]["source"]["path"] == str(sidecar)
        assert source.read_bytes() == original and sidecar.read_bytes() == _ONE_PIXEL_PNG
        assert not _file_events(service) and not _artwork_event_count(service)
    finally:
        service.close()


def test_full_auto_falls_back_to_the_two_step_path_after_a_compensated_single_rewrite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-single-rewrite-fallback")
    original = seeded.source_path.read_bytes()
    service = _service(seeded, monkeypatch)
    real_stage = metadata_mutation_module.stage_id3_copy

    def refuse_combined_stage(*args: Any, **kwargs: Any) -> Path:
        if kwargs.get("artwork") is not None:
            raise ID3WriteError("synthetic single-rewrite staging failure")
        return real_stage(*args, **kwargs)

    monkeypatch.setattr(metadata_mutation_module, "stage_id3_copy", refuse_combined_stage)
    try:
        result = _run_full_auto(service, seeded, [], monkeypatch)
        item = result["items"][0]

        assert result["failed_count"] == 0
        assert item["outcome"] == "applied"
        assert "synthetic single-rewrite staging failure" in item["single_rewrite_fallback"]
        assert "artwork_committed_with_metadata" not in item
        assert len(item["artwork_operation_ids"]) == 1
        latest = _latest_file_events(service)
        assert sorted(latest.values()) == ["COMMITTED", "RECOVERED_NOT_PROMOTED"]
        assert latest[item["metadata_operation_id"]] == "COMMITTED"
        assert _artwork_event_count(service) > 0
        target = Path(item["target_path"])
        assert len(ID3(target).getall("APIC")) == 1
        assert read_id3_metadata(target).title == "Synthetic Verified Title"

        undo_preview = service.preview_full_auto_item_undo(
            metadata_operation_id=item["metadata_operation_id"],
            artwork_operation_ids=item["artwork_operation_ids"],
        )
        service.execute_full_auto_item_undo(
            metadata_operation_id=item["metadata_operation_id"],
            artwork_operation_ids=item["artwork_operation_ids"],
            confirmation_id=str(undo_preview["confirmation_id"]),
        )
        assert seeded.source_path.read_bytes() == original
    finally:
        service.close()


def test_full_auto_stops_without_a_second_write_when_the_single_rewrite_is_ambiguous(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-single-rewrite-ambiguous")
    original = seeded.source_path.read_bytes()
    service = _service(seeded, monkeypatch)
    real_promote = metadata_mutation_module._promote_without_replace

    def promote_then_fail(staged: Path, target: Path) -> None:
        real_promote(staged, target)
        raise OSError("synthetic failure after promotion")

    monkeypatch.setattr(metadata_mutation_module, "_promote_without_replace", promote_then_fail)
    monkeypatch.setattr(metadata_mutation_module, "_rollback_apply", lambda **_kwargs: False)
    try:
        result = _run_full_auto(service, seeded, [], monkeypatch)
        item = result["items"][0]

        assert result["failed_count"] == 1
        assert "error" in item
        assert item["artwork_operation_ids"] == []
        assert not item.get("artwork_retry_required")
        assert _artwork_event_count(service) == 0
        assert list(_latest_file_events(service).values()) == ["RECOVERY_REQUIRED"]
        assert seeded.source_path.read_bytes() == original
    finally:
        service.close()


def test_single_rewrite_refuses_before_intent_when_the_file_changed_after_confirmation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-single-rewrite-changed")
    service = _service(seeded, monkeypatch)
    try:
        _settings(service, seeded)
        service.approve(seeded.source_path, seeded.candidate_id)
        service.discover_artwork(seeded.source_path, seeded.candidate_id)
        preview = service._preview_artwork_embed(
            seeded.source_path,
            seeded.candidate_id,
            image_id=7,
            provider_key="coverartarchive",
            scope_paths=(seeded.source_path,),
        )
        plan = service._take_confirmed_artwork_plan(
            seeded.source_path,
            seeded.candidate_id,
            image_id=7,
            provider_key="coverartarchive",
            confirmation_id=str(preview["confirmation_id"]),
        )
        assert plan is not None
        with seeded.source_path.open("ab") as stream:
            stream.write(b"\x00")
        changed = seeded.source_path.read_bytes()

        with pytest.raises(automation_module._SingleRewriteUnavailable, match="changed"):
            service._execute_full_auto_single_rewrite(
                seeded.source_path,
                seeded.candidate_id,
                plan,
                naming_template=_TEMPLATE,
                path_update_mode="standardized",
            )

        assert seeded.source_path.read_bytes() == changed
        assert _file_events(service) == []
        other = replace(plan, cohort=replace(plan.cohort, paths=(plan.source, plan.source)))
        with pytest.raises(automation_module._SingleRewriteUnavailable, match="scoped"):
            service._execute_full_auto_single_rewrite(
                seeded.source_path,
                seeded.candidate_id,
                other,
                naming_template=_TEMPLATE,
                path_update_mode="standardized",
            )
    finally:
        service.close()


def _service(seeded: UatSeedResult, monkeypatch: pytest.MonkeyPatch) -> AutomationService:
    image = CoverArtImage(
        image_id=7,
        image_url=_IMAGE_URL,
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment="Synthetic single-rewrite artwork",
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


def _settings(service: AutomationService, seeded: UatSeedResult) -> None:
    service.update_settings(
        {
            "full_auto_processing_enabled": True,
            "online_lookup_enabled": True,
            "embed_artwork": True,
            "backup_directory": str(seeded.backup_directory),
            "path_update_mode": "standardized",
            "naming_template": _TEMPLATE,
        }
    )


def _run_full_auto(
    service: AutomationService,
    seeded: UatSeedResult,
    events: list[dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> dict[str, Any]:
    _settings(service, seeded)
    review_item = service._review_queue_item(seeded.source_path)
    assert review_item is not None
    service.approve(seeded.source_path, seeded.candidate_id)
    approved = replace(
        review_item,
        review_state="approved",
        reason="High-confidence provider evidence agrees with the explicit filename.",
    )
    monkeypatch.setattr(service, "process_library", lambda _paths, **_kwargs: {"requested": 1})
    monkeypatch.setattr(service, "_full_auto_review_selection", lambda _path: (approved, False))
    monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_args, **_kwargs: None)
    preview = service.preview_full_auto([seeded.source_path])
    return service.execute_full_auto(
        [seeded.source_path],
        confirmation_id=str(preview["confirmation_id"]),
        event_callback=events.append,
    )


def _file_events(service: AutomationService) -> list[FileTransactionEventModel]:
    with service.session_factory() as session:
        return list(
            session.scalars(
                select(FileTransactionEventModel).order_by(FileTransactionEventModel.sequence)
            )
        )


def _latest_file_events(service: AutomationService) -> dict[str, str]:
    latest: dict[str, str] = {}
    for event in _file_events(service):
        latest[event.operation_id] = event.event_type
    return latest


def _artwork_event_count(service: AutomationService) -> int:
    with service.session_factory() as session:
        return len(list(session.scalars(select(ArtworkTransactionEventModel))))


def _payload(event: FileTransactionEventModel) -> dict[str, object]:
    document = json.loads(event.payload_document)
    assert isinstance(document, dict)
    return document
