"""0.7.65 (C8): a held track gets its reviewed cover as a cover-only write.

Example: "Barbra Streisand - The Main Event _ Fight (Short Version).mp3" and
"Railroad Earth - Mighty River.mp3" had the right tags and a generic compilation sleeve; Full Auto
held them (a reviewer's decision stood) and reported the reviewed cover as
``artwork_choice_not_applied`` / ``track_held``, so it was embedded by hand with
``artwork.embed`` (scope exact). The rule: when a track is held but has an explicit
reviewed cover, embed that cover alone and leave the tags untouched
(``full_auto_reviewed_cover_on_held_tracks``, default on).

Synthetic sandbox, fake artwork providers and transports; no network.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3
from tests.unit.automation.test_v0764_reviewed_cover_kept_album import (
    _CAA_URL,
    _KEPT_ALBUM,
    _REVIEWED,
    _Artwork,
    _cover,
    _enable,
    _image,
    _is_reviewed_cover,
    _png,
    _use_artwork,
)

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.media import (
    inspect_media,
    media_audio_payload_digest,
    read_media_embedded_front_cover,
)
from beatneat.automation.service import (
    AutomationService,
    _full_auto_hold_cover_exclusion,
    _full_auto_item_is_hold,
    _FullAutoExpectedOutcome,
)
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore

_CHOICE = {"provider_key": "coverartarchive", "image_id": 7}


@pytest.fixture
def seeded(tmp_path: Path) -> Any:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0765-held")
    assert inspect_media(seeded.source_path).metadata.album == _KEPT_ALBUM
    assert read_media_embedded_front_cover(seeded.source_path) is not None
    return seeded


def _tags_without_pictures(path: Path) -> dict[str, list[str]]:
    tags = ID3(path)
    return {
        key: [str(text) for text in getattr(frame, "text", [repr(frame)])]
        for key, frame in sorted(tags.items())
        if not key.startswith("APIC")
    }


def _hold(service: AutomationService, monkeypatch: pytest.MonkeyPatch, outcome: str) -> None:
    def held(_source: Path) -> tuple[Any, bool]:
        raise _FullAutoExpectedOutcome(
            outcome=outcome,
            requires_attention=True,
            message=f"The track is held ({outcome}).",
        )

    monkeypatch.setattr(service, "_full_auto_review_selection", held)


def _run(
    service: AutomationService,
    seeded: Any,
    monkeypatch: pytest.MonkeyPatch,
    choice: dict[str, Any] | None,
    **settings: Any,
) -> dict[str, Any]:
    _enable(service, seeded.backup_directory, **settings)
    monkeypatch.setattr(service, "process_library", lambda _paths, **_kwargs: {})
    monkeypatch.setattr(service, "_automatic_plex_repair_first", lambda *_a, **_k: None)
    plex_calls: list[dict[str, Any]] = []

    def plex_after(**kwargs: Any) -> None:
        plex_calls.append(kwargs)
        return None

    monkeypatch.setattr(service, "_automatic_plex_after_full_auto", plex_after)
    path = seeded.source_path
    options: dict[str, Any] = {} if choice is None else {"artwork_choices": {str(path): choice}}
    preview = service.preview_full_auto([path], **options)
    events: list[dict[str, Any]] = []
    result = service.execute_full_auto(
        [path],
        confirmation_id=str(preview["confirmation_id"]),
        event_callback=events.append,
        **options,
    )
    return {
        "preview": preview,
        "result": result,
        "item": result["items"][0],
        "events": events,
        "plex": plex_calls,
    }


@pytest.mark.parametrize(
    "outcome",
    ["manual_release_review", "provider_retry_queued", "filename_review_required"],
)
def test_a_held_track_gets_its_reviewed_cover_and_keeps_its_tags(
    seeded: Any, monkeypatch: pytest.MonkeyPatch, outcome: str
) -> None:
    before_tags = _tags_without_pictures(seeded.source_path)
    before_audio = media_audio_payload_digest(seeded.source_path)
    old = read_media_embedded_front_cover(seeded.source_path)
    assert old is not None
    _use_artwork(monkeypatch, _Artwork((_image(7, _CAA_URL),)))
    service = AutomationService.open(seeded.app_paths)
    try:
        _hold(service, monkeypatch, outcome)
        run = _run(service, seeded, monkeypatch, dict(_CHOICE))
        artwork_events = list(
            ArtworkTransactionEventStore(service.session_factory).list_events(
                run["item"]["artwork_operation_ids"][0]
            )
        )
        activity = WorkflowActivityEventStore(service.session_factory).list_recent(limit=5)
    finally:
        service.close()

    item, result = run["item"], run["result"]
    # The hold stays the hold; only the cover was written.
    assert item["outcome"] == outcome
    assert item["artwork_embedded"] is True
    assert item["artwork_embedded_on_hold"] is True
    assert item["artwork_embedded_on_hold_outcome"] == outcome
    assert item["metadata_operation_id"] is None and item["filename_operation_id"] is None
    assert "artwork_choice_not_applied" not in item
    assert any("cover-only write" in text for text in item["warnings"])
    assert result["artwork_embedded_on_hold_count"] == 1
    assert result["artwork_embedded_on_hold_paths"] == [str(seeded.source_path)]
    assert result["artwork_embedded_count"] == 1
    assert result["artwork_choice_not_applied_count"] == 0
    assert result["applied_count"] == 0
    # One artwork transaction of this file (the artwork.embed path, scope exact).
    assert artwork_events and artwork_events[0].payload["artwork_provenance"]["candidate_id"] == "7"
    embedded = read_media_embedded_front_cover(seeded.source_path)
    assert embedded is not None and embedded.data != old.data
    assert _is_reviewed_cover(embedded.data)
    assert _tags_without_pictures(seeded.source_path) == before_tags
    assert media_audio_payload_digest(seeded.source_path) == before_audio
    assert seeded.source_path.exists()  # not renamed
    event = next(event for event in run["events"] if event["event"] == "artwork_embedded_on_hold")
    assert (event["path"], event["outcome"]) == (str(seeded.source_path), outcome)
    completed = next(event for event in run["events"] if event["event"] == "batch_completed")
    assert completed["artwork_embedded_on_hold_count"] == 1
    track = next(event for event in run["events"] if event["event"] == "track_completed")
    assert track["artwork_embedded_on_hold"] is True and track["outcome"] == outcome
    assert any("held track(s) received their reviewed cover" in entry.message for entry in activity)
    # Plex gets the cover only: the hold has no metadata decision to publish.
    (plex,) = run["plex"]
    assert seeded.source_path in plex["stable_paths"]
    assert plex["restricted_fields_by_path"] == {normalize_path(seeded.source_path): {"artwork"}}


def test_a_track_settled_as_verified_correct_as_is_gets_its_reviewed_cover(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    before_tags = _tags_without_pictures(seeded.source_path)
    _use_artwork(monkeypatch, _Artwork((_image(7, _CAA_URL),)))
    service = AutomationService.open(seeded.app_paths)
    try:
        _hold(service, monkeypatch, "manual_release_review")
        # The album folder agrees with the tags: the hold is closed as verified (real decision).
        monkeypatch.setattr(
            service, "_full_auto_local_grouping_paths", lambda paths, _records: set(paths)
        )
        run = _run(service, seeded, monkeypatch, dict(_CHOICE))
    finally:
        service.close()

    item = run["item"]
    assert item["outcome"] == "verified_as_is"
    assert item["artwork_embedded_on_hold"] is True
    assert _is_reviewed_cover(_cover(item, seeded))
    assert _tags_without_pictures(seeded.source_path) == before_tags


def test_with_the_setting_off_a_held_track_keeps_its_cover_as_before(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = seeded.source_path.read_bytes()
    artwork = _Artwork((_image(7, _CAA_URL),))
    _use_artwork(monkeypatch, artwork)
    service = AutomationService.open(seeded.app_paths)
    try:
        _hold(service, monkeypatch, "manual_release_review")
        run = _run(
            service,
            seeded,
            monkeypatch,
            dict(_CHOICE),
            full_auto_reviewed_cover_on_held_tracks=False,
        )
    finally:
        service.close()

    item, result = run["item"], run["result"]
    assert run["preview"]["preview"]["settings"]["full_auto_reviewed_cover_on_held_tracks"] is False
    assert item["artwork_embedded"] is False
    assert "artwork_embedded_on_hold" not in item
    assert item["artwork_choice_not_applied_reason"] == "track_held"
    assert "artwork_on_hold_exclusion" not in item
    assert result["artwork_embedded_on_hold_count"] == 0
    assert result["artwork_choice_not_applied_count"] == 1
    assert artwork.fetched == []
    assert seeded.source_path.read_bytes() == before


@pytest.mark.parametrize(
    "outcome", ["source_recovery_required", "write_refused", "recovery_capacity_required"]
)
def test_a_hold_that_must_not_be_written_keeps_the_file_untouched(
    seeded: Any, monkeypatch: pytest.MonkeyPatch, outcome: str
) -> None:
    before = seeded.source_path.read_bytes()
    artwork = _Artwork((_image(7, _CAA_URL),))
    _use_artwork(monkeypatch, artwork)
    service = AutomationService.open(seeded.app_paths)
    try:
        _hold(service, monkeypatch, outcome)
        run = _run(service, seeded, monkeypatch, dict(_CHOICE))
    finally:
        service.close()

    item, result = run["item"], run["result"]
    assert item["outcome"] == outcome
    assert item["artwork_embedded"] is False
    assert item["artwork_on_hold_exclusion"] == outcome
    assert item["artwork_choice_not_applied_reason"] == "track_held_excluded"
    assert "a held track is not written in this case" in item["artwork_choice_not_applied_message"]
    assert result["artwork_embedded_on_hold_count"] == 0
    assert artwork.fetched == []
    assert seeded.source_path.read_bytes() == before


def test_a_damaged_source_from_the_preflight_is_never_written(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = seeded.source_path.read_bytes()
    _use_artwork(monkeypatch, _Artwork((_image(7, _CAA_URL),)))
    service = AutomationService.open(seeded.app_paths)
    try:
        monkeypatch.setattr(
            service,
            "_full_auto_source_health_outcome",
            lambda _source, **_kwargs: {
                "outcome": "source_recovery_required",
                "requires_attention": True,
                "message": "The source is unreadable.",
            },
        )
        run = _run(service, seeded, monkeypatch, dict(_CHOICE))
    finally:
        service.close()

    item = run["item"]
    assert item["outcome"] == "source_recovery_required"
    assert item["artwork_on_hold_exclusion"] == "source_recovery_required"
    assert item["artwork_choice_not_applied_reason"] == "track_held_excluded"
    assert seeded.source_path.read_bytes() == before


def test_a_source_that_changed_since_its_inventory_is_never_written(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _use_artwork(monkeypatch, _Artwork((_image(7, _CAA_URL),)))
    service = AutomationService.open(seeded.app_paths)
    try:

        def held(source: Path) -> tuple[Any, bool]:
            stat = source.stat()
            os.utime(source, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
            raise _FullAutoExpectedOutcome(
                outcome="manual_release_review", requires_attention=True, message="Held."
            )

        monkeypatch.setattr(service, "_full_auto_review_selection", held)
        before = seeded.source_path.read_bytes()
        run = _run(service, seeded, monkeypatch, dict(_CHOICE))
    finally:
        service.close()

    item = run["item"]
    assert item["artwork_on_hold_exclusion"] == "source_changed"
    assert item["artwork_choice_not_applied_reason"] == "track_held_excluded"
    assert seeded.source_path.read_bytes() == before


def test_keep_current_on_a_held_track_keeps_the_cover_and_reports_nothing(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = seeded.source_path.read_bytes()
    _use_artwork(monkeypatch, _Artwork((_image(7, _CAA_URL),)))
    service = AutomationService.open(seeded.app_paths)
    try:
        _hold(service, monkeypatch, "manual_release_review")
        run = _run(service, seeded, monkeypatch, {"keep_current": True})
    finally:
        service.close()

    item = run["item"]
    assert "artwork_embedded_on_hold" not in item and "artwork_choice_not_applied" not in item
    assert seeded.source_path.read_bytes() == before


def test_a_held_track_without_a_review_candidate_is_reported(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = seeded.source_path.read_bytes()
    _use_artwork(monkeypatch, _Artwork((_image(7, _CAA_URL),)))
    service = AutomationService.open(seeded.app_paths)
    try:
        _hold(service, monkeypatch, "unresolved_after_complete_research")
        original = IdentificationReviewRepository.list_current_candidates

        def no_candidates(self: Any, source: Path, *, limit: int = 100) -> list[Any]:
            if limit == 100:  # the held cover's lookup (the preview asks with its own limits)
                return []
            return original(self, source, limit=limit)

        monkeypatch.setattr(
            IdentificationReviewRepository, "list_current_candidates", no_candidates
        )
        # 0.7.70: with full_auto_cover_only_without_candidate (on) such a cover is written
        # without a candidate (test_v0770_cover_only_writes.py); off, it is excluded as before.
        run = _run(
            service,
            seeded,
            monkeypatch,
            dict(_CHOICE),
            full_auto_cover_only_without_candidate=False,
        )
    finally:
        service.close()

    item = run["item"]
    assert item["artwork_on_hold_exclusion"] == "no_review_candidate"
    assert item["artwork_choice_not_applied_reason"] == "track_held_excluded"
    assert seeded.source_path.read_bytes() == before


def test_the_image_checks_apply_to_a_held_tracks_cover(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A reviewed download that does not match its SHA-256 is refused on hold too."""

    before = seeded.source_path.read_bytes()
    artwork = _Artwork(())
    _use_artwork(monkeypatch, artwork)
    service = AutomationService.open(seeded.app_paths)
    try:
        _hold(service, monkeypatch, "manual_release_review")
        run = _run(
            service,
            seeded,
            monkeypatch,
            {
                "provider_key": "coverartarchive",
                "image_id": 7,
                "image_url": _CAA_URL,
                "sha256": hashlib.sha256(_png("maroon")).hexdigest(),
            },
            # 0.7.69: without the preview's reviewed-cover check, as in 0.7.65.
            full_auto_reviewed_cover_store=False,
        )
    finally:
        service.close()

    item = run["item"]
    assert item["artwork_embedded"] is False
    assert item["artwork_choice_not_applied_reason"] == "reviewed_image_mismatch"
    assert any("held track's reviewed cover was not written" in t for t in item["warnings"])
    assert len(artwork.fetched) == 2  # the C7 uncached refetch, then the refusal
    assert seeded.source_path.read_bytes() == before


def test_a_held_track_whose_cover_is_already_embedded_is_not_written(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    current = read_media_embedded_front_cover(seeded.source_path)
    assert current is not None
    photo = seeded.media_directory / "front.png"
    photo.write_bytes(_REVIEWED)
    _use_artwork(monkeypatch, _Artwork(()))
    service = AutomationService.open(seeded.app_paths)
    try:
        _enable(service, seeded.backup_directory)
        arguments = {"scope": "exact", "image_path": str(photo)}
        preview = service.preview_artwork_embed(
            seeded.source_path, seeded.candidate_id, **arguments
        )
        service.execute_artwork_embed(
            seeded.source_path,
            seeded.candidate_id,
            confirmation_id=preview["confirmation_id"],
            synchronize_plex=False,
            **arguments,
        )
        before = seeded.source_path.read_bytes()
        _hold(service, monkeypatch, "manual_release_review")
        run = _run(service, seeded, monkeypatch, {"image_path": str(photo)})
    finally:
        service.close()

    item = run["item"]
    assert item["artwork_choice_already_embedded"] is True
    assert "artwork_embedded_on_hold" not in item and "artwork_choice_not_applied" not in item
    assert seeded.source_path.read_bytes() == before


def test_the_exclusions_and_holds_are_classified() -> None:
    assert _full_auto_item_is_hold({"outcome": "manual_release_review"})
    assert _full_auto_item_is_hold({"outcome": "verified_as_is"})
    assert not _full_auto_item_is_hold({"outcome": "applied"})
    assert not _full_auto_item_is_hold({"outcome": "no_changes_plex_synchronized"})
    assert not _full_auto_item_is_hold({"outcome": "manual_release_review", "error": "boom"})
    assert _full_auto_hold_cover_exclusion({"outcome": "manual_release_review"}) is None
    assert (
        _full_auto_hold_cover_exclusion(
            {"outcome": "manual_release_review", "release_preserved": True}
        )
        == "release_preserved"
    )
    assert (
        _full_auto_hold_cover_exclusion(
            {
                "outcome": "manual_release_review",
                "recovery_classification": {"reason": "album_cover_unavailable"},
            }
        )
        == "cover_unavailable"
    )
    for outcome in ("source_recovery_required", "write_refused", "recovery_capacity_required"):
        assert _full_auto_hold_cover_exclusion({"outcome": outcome}) == outcome


def test_a_manual_album_change_whose_cover_failed_is_not_retried_on_hold(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """C5 does not regress: the deferred manual approval reports album_deferred only (0.7.69:
    with full_auto_reviewed_cover_retry off; on, the album is written and the cover retried)."""

    before = seeded.source_path.read_bytes()
    _use_artwork(monkeypatch, _Artwork((_image(7, _CAA_URL),), fail_fetch=True))
    service = AutomationService.open(seeded.app_paths)
    try:
        service.approve_values(
            seeded.source_path, album="Another Album", evidence_note="The single, 2002."
        )
        run = _run(
            service, seeded, monkeypatch, dict(_CHOICE), full_auto_reviewed_cover_retry=False
        )
    finally:
        service.close()

    item = run["item"]
    assert item["album_deferred"] is True and item["album_deferred_scope"] == "track"
    assert "artwork_embedded_on_hold" not in item
    assert item["artwork_choice_not_applied_reason"] == "provider_error"
    assert run["result"]["album_change_deferred_count"] == 1
    assert seeded.source_path.read_bytes() == before


def test_the_preview_binds_the_setting_only_with_choices(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _use_artwork(monkeypatch, _Artwork((_image(7, _CAA_URL),)))
    service = AutomationService.open(seeded.app_paths)
    try:
        _enable(service, seeded.backup_directory)
        path = seeded.source_path
        plain = service.preview_full_auto([path])
        chosen = service.preview_full_auto([path], artwork_choices={str(path): dict(_CHOICE)})
        service.update_settings({"full_auto_reviewed_cover_on_held_tracks": False})
        chosen_off = service.preview_full_auto([path], artwork_choices={str(path): dict(_CHOICE)})
        plain_off = service.preview_full_auto([path])
    finally:
        service.close()

    assert "full_auto_reviewed_cover_on_held_tracks" not in plain["preview"]["settings"]
    assert chosen["preview"]["settings"]["full_auto_reviewed_cover_on_held_tracks"] is True
    assert chosen_off["preview_id"] != chosen["preview_id"]
    assert plain_off["preview_id"] == plain["preview_id"]


def test_the_catalog_and_interfaces_describe_held_track_covers(seeded: Any) -> None:
    from beatneat.automation import api, mcp_server

    service = AutomationService.open(seeded.app_paths)
    try:
        catalog = {item["name"]: item for item in service.capabilities()["operations"]}
    finally:
        service.close()
    execute = catalog["library.full_auto.execute"]["summary"]
    for text in (
        "artwork_embedded_on_hold",
        "artwork_embedded_on_hold_count",
        "full_auto_reviewed_cover_on_held_tracks",
        "track_held_excluded",
    ):
        assert text in execute
    for module in (api, mcp_server):
        source = Path(module.__file__).read_text(encoding="utf-8")
        assert "artwork_embedded_on_hold" in source, module.__name__
        assert "full_auto_reviewed_cover_on_held_tracks" in source, module.__name__
