"""v0.7.25: a track Full Auto declines for its own reasons says why, not "provider retry".

Example: 14,184 records are "partial" (a catalog fallback, a failed web search), and Full Auto
reported every such track it declined as ``provider_retry_queued`` ("A temporary provider failure
exhausted its bounded request retries...", 0.28 s, no provider request): Tom "T-Bone" Stankus
"Existential Blues" (a credit restyle, nothing confident on a Dr. Demento collection), "Melissa
Etheridge - Come to My Window.mp3" tagged "Bring Me Some Water" (filename and tags name different
songs), The Dave Edmunds Band "Run Rudolph Run" (twice). The outcome now names the decline reason,
and stays ``provider_retry_queued`` only while research runs or a retry of the current research is
pending. Everything runs on the synthetic UAT seed and never touches a provider.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3, TALB, TDRC, TIT2, TPE1, TPE2
from sqlalchemy import select

import beatneat.automation.service as automation_module
from beatneat.application.artwork_service import ArtworkDiscovery
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel

_SUMMARY = (
    "Deep Research used canonical recording data and original-release chronology "
    "(original-album verification v18; precision-guards policy v1). "
    "Human review remains required."
)
_RETRY_AT = datetime(2026, 10, 1, 6, 0, tzinfo=UTC)


def _retag(service: AutomationService, path: Path, **frames: str) -> None:
    tags = ID3(path)
    for frame, name in (
        (TIT2, "title"),
        (TPE1, "artist"),
        (TPE2, "album_artist"),
        (TALB, "album"),
        (TDRC, "date"),
    ):
        if name in frames:
            tags.setall(frame.__name__, [frame(encoding=3, text=[frames[name]])])
    tags.save(path)
    stat = path.stat()
    with service.session_factory.begin() as session:
        record = session.scalar(
            select(InventoryRecordModel).where(InventoryRecordModel.path == str(path))
        )
        assert record is not None
        record.size_bytes = stat.st_size
        record.modified_time_ns = stat.st_mtime_ns
        for name, value in frames.items():
            setattr(record, name, value)


def _seed(
    tmp_path: Path,
    name: str,
    *,
    tags: dict[str, str],
    provider_state: str = "partial",
    **changes: object,
) -> tuple[Any, AutomationService]:
    """A Review row whose research is complete but "partial" (a catalog fallback, say)."""

    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-{name}")
    service = AutomationService.open(seeded.app_paths)
    settings = service._settings().model_copy(
        update={"full_auto_moderate_evidence": "apply_confident_fields"}
    )
    service._settings = lambda: settings  # type: ignore[method-assign]
    _retag(service, seeded.source_path, **tags)
    with service.session_factory.begin() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        candidate = session.scalar(select(IdentificationCandidateModel))
        assert inventory is not None and candidate is not None
        candidate.provider = "musicbrainz-deep-research"
        candidate.provider_recording_id = "recording-id"
        candidate.provider_release_id = "release-id"
        candidate.release_group_id = "release-group-id"
        candidate.title = tags["title"]
        candidate.artist = tags["artist"]
        candidate.album = "Yes I Am"
        candidate.release_date = "1993-09-21"
        candidate.original_release_date = "1993-09-21"
        candidate.recording_confidence_score = 0.99
        # Below the release route's threshold: identity-only evidence.
        candidate.release_confidence_score = 0.10
        candidate.confidence_score = 0.95
        candidate.genre = None
        candidate.composer = None
        candidate.producer = None
        candidate.publisher = None
        candidate.query_summary = _SUMMARY
        candidate.status = "proposed"
        inventory.review_state = "required"
        inventory.provider_lookup_state = provider_state
        inventory.current_identification_run_id = candidate.identification_run_id
        for key, value in changes.items():
            target, field = key.split("__")
            setattr(inventory if target == "inventory" else candidate, field, value)
    return seeded, service


def _outcome(seeded: Any, service: AutomationService) -> dict[str, Any]:
    """What Full Auto reports for a track its selection declined (the caller's two steps)."""

    try:
        item, _preserved = service._full_auto_review_selection(seeded.source_path)
        assert item is None
        return service._full_auto_expected_outcome(seeded.source_path)
    finally:
        service.close()


# "Melissa Etheridge - Come to My Window.mp3" tagged "Bring Me Some Water": the seed's file is
# "Synthetic Source.mp3", a title-only filename naming another song than the tags (0.7.23).
_ANOTHER_SONG = {
    "title": "Bring Me Some Water",
    "artist": "Melissa Etheridge",
    "album_artist": "Melissa Etheridge",
    "album": "Greatest Hits: The Road Less Traveled",
    "date": "2005",
}
# Tom "T-Bone" Stankus on a Dr. Demento collection: research agrees with the tags, the release is
# unproven, so the identity route has nothing to write on the compilation.
_NOTHING_TO_WRITE = {
    "title": "Synthetic Source",
    "artist": "Tom T-Bone Stankus",
    "album_artist": "Dr. Demento",
    "album": "Dr. Demento 20th Anniversary Collection",
    "date": "1991",
}


def test_a_filename_naming_another_song_is_not_a_provider_retry(tmp_path: Path) -> None:
    seeded, service = _seed(tmp_path, "another-song", tags=_ANOTHER_SONG)

    outcome = _outcome(seeded, service)

    assert outcome["outcome"] == "manual_release_review"
    assert outcome["requires_attention"] is True
    assert outcome["classification"] == {"reason": "filename_title_names_another_song"}
    assert "Bring Me Some Water" in outcome["message"]


def test_nothing_confident_on_a_compilation_is_not_a_provider_retry(tmp_path: Path) -> None:
    seeded, service = _seed(tmp_path, "nothing-to-write", tags=_NOTHING_TO_WRITE)

    outcome = _outcome(seeded, service)

    assert outcome["outcome"] == "manual_release_review"
    assert outcome["classification"] == {"reason": "nothing_confident_to_write"}


def test_low_recording_confidence_names_the_threshold(tmp_path: Path) -> None:
    seeded, service = _seed(
        tmp_path,
        "low-confidence",
        tags=_NOTHING_TO_WRITE,
        candidate__recording_confidence_score=0.62,
    )

    outcome = _outcome(seeded, service)

    assert outcome["classification"] == {"reason": "recording_confidence_below_threshold"}
    assert "0.62" in outcome["message"]


def test_a_pending_retry_of_the_current_research_stays_a_provider_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        automation_module.IdentificationWorkRepository,
        "next_current_inventory_retry_at",
        lambda _self, _inventory_id: _RETRY_AT,
    )
    seeded, service = _seed(tmp_path, "retry-pending", tags=_ANOTHER_SONG)

    outcome = _outcome(seeded, service)

    assert outcome["outcome"] == "provider_retry_queued"
    assert outcome["requires_attention"] is False
    assert _RETRY_AT.isoformat() in outcome["message"]


@pytest.mark.parametrize("state", ["queued", "running"])
def test_research_in_progress_stays_a_provider_retry(tmp_path: Path, state: str) -> None:
    seeded, service = _seed(
        tmp_path, f"in-progress-{state}", tags=_ANOTHER_SONG, provider_state=state
    )

    assert _outcome(seeded, service)["outcome"] == "provider_retry_queued"


def test_a_completed_research_run_reports_the_same_reason(tmp_path: Path) -> None:
    """Unchanged for a "completed" provider state, except that the reason is now named."""

    seeded, service = _seed(tmp_path, "completed", tags=_ANOTHER_SONG, provider_state="completed")

    outcome = _outcome(seeded, service)

    assert outcome["outcome"] == "manual_release_review"
    assert outcome["classification"] == {"reason": "filename_title_names_another_song"}


def test_without_a_known_decline_a_partial_track_keeps_the_provider_label(
    tmp_path: Path,
) -> None:
    """No recorded decline (a track the selection never reached): the old outcome stands."""

    seeded, service = _seed(tmp_path, "unknown", tags=_ANOTHER_SONG)
    try:
        outcome = service._full_auto_expected_outcome(seeded.source_path)
    finally:
        service.close()

    assert outcome["outcome"] == "provider_retry_queued"


class _NoArtwork:
    def discover(self, release_id: str | None, **kwargs: Any) -> ArtworkDiscovery:
        return ArtworkDiscovery(release=None, candidates=(), context_id=str(kwargs["context_id"]))


def test_full_auto_items_carry_the_decline_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seed(tmp_path, "execute", tags=_ANOTHER_SONG)
    del service._settings  # the saved settings below decide
    monkeypatch.setattr(
        automation_module, "create_artwork_discovery_service", lambda *_a, **_k: _NoArtwork()
    )
    try:
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "full_auto_moderate_evidence": "apply_confident_fields",
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(seeded.backup_directory),
            }
        )
        monkeypatch.setattr(service, "process_library", lambda _paths, **_kwargs: {})
        monkeypatch.setattr(service, "_automatic_plex_repair_first", lambda *_a, **_k: None)
        monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)
        preview = service.preview_full_auto([seeded.source_path])
        result = service.execute_full_auto(
            [seeded.source_path], confirmation_id=str(preview["confirmation_id"])
        )
    finally:
        service.close()

    item = result["items"][0]
    assert item["outcome"] == "manual_release_review", item
    assert item["requires_attention"] is True
    assert item["recovery_classification"] == {"reason": "filename_title_names_another_song"}
    assert result["provider_retry_queued_count"] == 0
