"""0.7.38: research and Full Auto rescan a file that changed since it was inventoried.

Example: after the Dixie Dregs Apply the file held new bytes while its inventory row
kept the old size, tags and modification time. An integrity audit of the row reported
``stale_inventory`` ("The file changed since inventory; scan it again"), a failure, so the next
Full Auto refused the file with ``source_recovery_required`` ("The source is not safely readable
and no exact verified application backup was found ...") until an explicit ``library.scan`` of
the file and ``library.integrity_audit``; ``library.process`` audited it again without rescanning
it. A genuinely unreadable source must still be refused. Synthetic fixtures only.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace
from typing import Any

import pytest
from mutagen.id3 import ID3, TIT2, TPE1

import beatneat.automation.service as automation_module
from beatneat.application.artwork_service import ArtworkDiscovery
from beatneat.application.audio_integrity import AudioIntegrityAuditService
from beatneat.application.library_processing import LibraryProcessingService
from beatneat.application.metadata_mutation import MetadataMutationExecutor
from beatneat.application.mutation_plan import (
    ManagedID3Values,
    MutationAuthorization,
    build_mutation_manifest,
)
from beatneat.application.scan_service import ScanService
from beatneat.application.stale_inventory import (
    inventory_row_is_stale,
    refresh_stale_inventory,
)
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.audio.media import inspect_media
from beatneat.automation.service import AutomationService
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.models import ReviewDecisionModel
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_execution_repository import ReviewExecutionSnapshotRepository
from beatneat.domain.pipeline import FingerprintState
from beatneat.domain.scope import OperationScope

_NOT_SAFELY_READABLE = "The source is not safely readable"


class _Cancellation:
    @staticmethod
    def is_cancelled() -> bool:
        return False

    @staticmethod
    def wait_for_permission() -> bool:
        return True


class _NoFingerprint:
    @staticmethod
    def fingerprint_file(_path: Path) -> SimpleNamespace:
        return SimpleNamespace(fingerprint_state=FingerprintState.FAILED)


def test_library_process_rescans_a_changed_file_before_auditing_it(tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    source = _mp3(tmp_path / "music" / "song.mp3")
    ScanService(session_factory, inspector=inspect_media).scan(
        OperationScope(roots=(), selected_files=(source,))
    )
    _retitle(source, "Written Elsewhere")
    assert inventory_row_is_stale(_record(session_factory, source))
    service = LibraryProcessingService(
        session_factory=session_factory,
        fingerprint=_NoFingerprint(),  # type: ignore[arg-type]
        identification_factory=lambda: pytest.fail("no identification expected"),
        deep_research_factory=lambda: pytest.fail("no Deep Research expected"),
    )
    messages: list[str] = []

    result = service.process(
        [source], _Cancellation(), progress=lambda event: messages.append(event.message)
    )

    record = _record(session_factory, source)
    assert (result.stale_inventory_rescanned, result.stale_inventory_held_for_recovery) == (1, 0)
    assert "Rescanned a file that changed since it was inventoried." in messages
    assert (record.size_bytes, record.modified_time_ns) == (
        source.stat().st_size,
        source.stat().st_mtime_ns,
    )
    assert record.title == "Written Elsewhere"
    assert "stale_inventory" not in _finding_codes(record)
    # Nothing is stale any more, so a second pass rescans nothing.
    again = service.process([source], _Cancellation())
    assert again.stale_inventory_rescanned == 0


def test_a_changed_file_whose_transaction_needs_recovery_is_held_not_rescanned(
    tmp_path: Path,
) -> None:
    """The pending projection of the Apply that changed the file records it instead."""

    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    source = _mp3(tmp_path / "library" / "song.mp3")
    ScanService(session_factory, inspector=inspect_media).scan(
        OperationScope(roots=(), selected_files=(source,))
    )
    store = FileTransactionEventStore(session_factory)
    manifest = build_mutation_manifest(
        decision_id="0b8d6f8e-0d0e-5a6c-9a4a-38a1b6f0c738",
        source=_identity(source),
        managed_values=ManagedID3Values(
            title="Recovered Title",
            artist="Recovered Artist",
            album_artist=None,
            album=None,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            date=None,
            genre=None,
        ),
        library_root=source.parent,
        target_relative_path=PureWindowsPath("song.mp3"),
        backup_root=(tmp_path / "backups").resolve(),
    )
    authorization = MutationAuthorization(manifest.manifest_id, True, False, "candidate-1")
    with session_factory.begin() as session:
        session.add(
            ReviewDecisionModel(
                id=manifest.decision_id,
                batch_id="5d0b7a8e-7c43-5d0c-8c41-6c1a2f0e0738",
                inventory_record_id=_record(session_factory, source).id,
                candidate_id="candidate-1",
                path=str(manifest.source.path),
                decision="approved",
                reason=None,
                provider="synthetic",
                provider_recording_id=None,
                provider_release_id=None,
                proposed_title="Recovered Title",
                proposed_artist="Recovered Artist",
                proposed_album=None,
                confidence_score=0.99,
                decided_at=datetime(2026, 10, 2, tzinfo=UTC),
            )
        )
        session.flush()
        ReviewExecutionSnapshotRepository(session).bind(manifest, authorization)
    MetadataMutationExecutor(event_store=store).apply(
        manifest=manifest, authorization=authorization
    )
    assert inventory_row_is_stale(_record(session_factory, source))

    refresh = refresh_stale_inventory(session_factory, [_record(session_factory, source)])

    assert refresh.rescanned == ()
    assert refresh.held_for_recovery == (source,)
    assert inventory_row_is_stale(_record(session_factory, source))


@pytest.mark.parametrize("answered", [True, False], ids=["looked up", "no answer yet"])
def test_full_auto_rescans_a_changed_file_instead_of_refusing_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answered: bool
) -> None:
    """The run looks the song up again itself (its proposal waits as a question until then)."""

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0738-stale")
    service = AutomationService.open(seeded.app_paths)
    try:
        _retitle(seeded.source_path, "Retagged Elsewhere")
        retagged = seeded.source_path.read_bytes()
        _audit_stale_row(service, seeded.source_path)
        review = service.source_recovery_review([seeded.source_path])
        assert review["items"][0]["status"] == "inventory_stale"
        assert review["items"][0]["recommended_action"] == "rescan_source"
        events: list[dict[str, Any]] = []

        asked: list[Path] = []
        result = _run_full_auto(service, seeded, monkeypatch, events, asked, approved=answered)

        item = result["items"][0]
        assert asked == [seeded.source_path]
        assert result["stale_inventory_rescanned_count"] == 1
        assert result["stale_inventory_held_for_recovery_count"] == 0
        assert result["source_recovery_preflight_count"] == 0
        assert item.get("outcome") != "source_recovery_required"
        # The approval was given for the old bytes; the rescan withdrew it, so nothing is written
        # until research proposes values for the current file (process_library is stubbed here).
        if answered:
            assert "Approve this exact Review proposal" in str(item.get("error"))
        else:
            assert item["outcome"] == "manual_release_review" and item["requires_attention"]
            assert "Check the recording" in item["reason"]
        assert seeded.source_path.read_bytes() == retagged
        assert _NOT_SAFELY_READABLE not in json.dumps(item)
        rescanned = next(event for event in events if event["event"] == "stale_inventory_rescanned")
        assert rescanned["rescanned_count"] == 1
        record = service.get_inventory(seeded.source_path)
        assert record["size_bytes"] == seeded.source_path.stat().st_size
        assert record["title"] == "Retagged Elsewhere"
        assert record["audio_integrity_state"] != "fail"
    finally:
        service.close()


def test_full_auto_still_refuses_a_changed_file_that_is_not_readable_audio(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0738-unreadable")
    service = AutomationService.open(seeded.app_paths)
    try:
        seeded.source_path.write_bytes(b"not audio any more" * 512)
        _audit_stale_row(service, seeded.source_path)

        result = _run_full_auto(service, seeded, monkeypatch, [])

        item = result["items"][0]
        assert result["stale_inventory_rescanned_count"] == 1
        assert item["outcome"] == "source_recovery_required"
        assert _NOT_SAFELY_READABLE in item["reason"]
        assert item["recovery_classification"]["status"] == "external_known_good_source_required"
        assert item["recovery_classification"]["signals"] == ["inventory source unreadable"]
    finally:
        service.close()


# --- helpers ---------------------------------------------------------------------------------


def _audit_stale_row(service: AutomationService, source: Path) -> None:
    """What the example recorded: an audit of the stale row fails with ``stale_inventory``."""

    with service.session_factory() as session:
        record = InventoryRepository(session).get_by_path(source)
    assert record is not None and inventory_row_is_stale(record)
    AudioIntegrityAuditService(service.session_factory).audit([record], _Cancellation())
    with service.session_factory() as session:
        audited = InventoryRepository(session).get_by_path(source)
    assert audited is not None
    assert audited.audio_integrity_state == "fail"
    assert _finding_codes(audited) == {"stale_inventory"}


def _run_full_auto(
    service: AutomationService,
    seeded: UatSeedResult,
    monkeypatch: pytest.MonkeyPatch,
    events: list[dict[str, Any]],
    asked: list[Path] | None = None,
    *,
    approved: bool = True,
) -> dict[str, Any]:
    service.update_settings(
        {
            "full_auto_processing_enabled": True,
            "online_lookup_enabled": True,
            "embed_artwork": True,
            "backup_directory": str(seeded.backup_directory),
            "path_update_mode": "keep_current",
        }
    )
    discovery = ArtworkDiscovery(
        release=None, candidates=(), context_id=seeded.candidate_id, collection_binding=None
    )

    class NoArtwork:
        @staticmethod
        def discover(*_args: object, **_kwargs: object) -> ArtworkDiscovery:
            return discovery

    monkeypatch.setattr(
        automation_module,
        "create_artwork_discovery_service",
        lambda *_args, **_kwargs: NoArtwork(),
    )
    review_item = service._review_queue_item(seeded.source_path)
    assert review_item is not None
    choice = replace(
        review_item,
        review_state="approved",
        reason="High-confidence provider evidence agrees with the explicit filename.",
    )

    def look_up(paths: Any, **_options: Any) -> dict[str, int]:
        if asked is not None:
            asked.extend(paths)
        return {"requested": 1}

    monkeypatch.setattr(service, "process_library", look_up)
    if approved:
        monkeypatch.setattr(service, "_full_auto_review_selection", lambda _path: (choice, False))
    monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_args, **_kwargs: None)
    preview = service.preview_full_auto([seeded.source_path])
    return service.execute_full_auto(
        [seeded.source_path],
        confirmation_id=str(preview["confirmation_id"]),
        event_callback=events.append,
    )


def _record(session_factory: Any, path: Path) -> Any:
    with session_factory() as session:
        record = InventoryRepository(session).get_by_path(path)
    assert record is not None
    return record


def _finding_codes(record: Any) -> set[str]:
    findings = json.loads(record.audio_integrity_findings or "[]")
    return {finding["code"] for finding in findings if finding["severity"] == "fail"}


def _identity(path: Path) -> Any:
    from beatneat.application.metadata_mutation import capture_source_identity

    return capture_source_identity(path)


def _mp3(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\xff\xfb\x90\x64" + bytes(413) * 40)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Old Title"]))
    tags.add(TPE1(encoding=3, text=["Old Artist"]))
    tags.save(path)
    return path.resolve()


def _retitle(path: Path, title: str) -> None:
    tags = ID3(path)
    tags.add(TIT2(encoding=3, text=[title]))
    tags.save(path, v2_version=3, padding=lambda _info: 0)
