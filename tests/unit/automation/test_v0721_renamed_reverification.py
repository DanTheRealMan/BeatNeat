"""v0.7.21: renamed tracks get a second, fresh Plex verification after Plex settles.

Example: right after Full Auto renamed files, Plex re-added some of them
as new items filed under unrelated artists and albums with no track artist (Album Artist
"Frou Frou", albums "Sound & Color" and "CrazySexyCool"), although Full Auto's post-apply
verification had counted them synchronized; a later Plex-only sync repaired all of them. The
delayed re-check compared through the cached Plex identity of each path, which still named the
item the renamed lane had verified, and ignored a renamed track Plex no longer resolved.
"""

from __future__ import annotations

import threading
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from typing import Any

import pytest
from tests.retry_clock import clock_with_sleep
from tests.unit.automation.full_auto_preview import confirmed_preview

import beatneat.automation.service as automation_module
from beatneat.application.plex_integration import (
    PlexArtist,
    PlexClient,
    PlexTrack,
    _resolve_track_matches,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService, _plex_regroup_candidates
from beatneat.config import AppPaths
from beatneat.db.repositories import InventoryRepository, normalize_path

_TAGS: dict[str, str | None] = {
    "title": "Synthetic Source",
    "artist": "MP3 Cleaner UAT",
    "album_artist": "MP3 Cleaner UAT",
    "album": "Synthetic Source Album",
    "date": "2024",
}
_READDED: dict[str, str | None] = {
    "title": "Synthetic Source",
    "artist": None,
    "album_artist": "Frou Frou",
    "album": "Sound & Color",
    "date": "2024",
}


class _PortablePlexPathMapper:
    def __init__(self, source_root: str, plex_root: str) -> None:
        self._source_root = Path(source_root).resolve()
        self._plex_root = PurePosixPath(plex_root)

    def to_plex(self, source: Path | str) -> str:
        relative = Path(source).resolve().relative_to(self._source_root)
        return str(self._plex_root.joinpath(*relative.parts))


class _ReaddingPlex:
    """Plex that re-adds a renamed file as a new, misfiled item after it verified.

    The item the renamed lane verified stays readable by rating key (as a trashed item is), so
    a cached identity keeps verifying it; the physical-path index returns the new item.
    """

    compare = PlexClient.compare

    def __init__(self, plex_path: str) -> None:
        self.plex_path = plex_path
        self.items: dict[str, dict[str, str | None]] = {"42": dict(_TAGS)}
        self.indexed = ["42"]
        self.updates: list[tuple[str, dict[str, str]]] = []

    def readd(self, *, old_item_indexed: bool = False) -> None:
        self.items["43"] = dict(_READDED)
        self.indexed = ["42", "43"] if old_item_indexed else ["43"]

    def status(self) -> dict[str, str]:
        return {"status": "ready"}

    def scan_directory(self, _library_key: str, _directory: str) -> None:
        return None

    def scan_library(self, _library_key: str) -> None:
        return None

    def library_is_scanning(self, _library_key: str) -> bool:
        return False

    def _track(self, rating_key: str) -> PlexTrack:
        state = self.items[rating_key]
        return PlexTrack(
            rating_key=rating_key,
            file_path=self.plex_path,
            title=state["title"],
            artist=state["artist"],
            album=state["album"],
            date=state["date"],
            has_artwork=True,
            album_artist=state["album_artist"],
            parent_rating_key=f"album-{state['album']}",
            artist_rating_key=f"artist-{state['album_artist']}",
        )

    def list_tracks_for_paths(
        self, _library_key: str, *, path_titles: dict[str, str | None], **_kwargs: object
    ) -> tuple[PlexTrack, ...]:
        candidates = [self._track(key) for key in self.indexed]
        return tuple(_resolve_track_matches(tuple(path_titles), candidates).values())

    def list_tracks(self, _library_key: str, **_kwargs: object) -> tuple[PlexTrack, ...]:
        return tuple(self._track(key) for key in self.indexed)

    def read_artists(self, keys: list[str]) -> tuple[PlexArtist, ...]:
        return tuple(
            PlexArtist(rating_key=key, title=key.removeprefix("artist-"), guid=None) for key in keys
        )

    def list_tracks_by_rating_keys(
        self, rating_keys: list[str], **_kwargs: object
    ) -> tuple[PlexTrack, ...]:
        return tuple(self._track(key) for key in rating_keys if key in self.items)

    def update_track_metadata(
        self, _library_key: str, rating_key: str, *, values: dict[str, str]
    ) -> None:
        self.updates.append((rating_key, dict(values)))
        self.items[rating_key].update(values)

    def clear_track_metadata(self, _library_key: str, _rating_key: str, **_kwargs: object) -> None:
        return None

    def refresh_item(self, _rating_key: str) -> None:
        return None

    def set_item_artwork(self, _rating_key: str, _data: bytes, _mime_type: str) -> None:
        return None


def _plex_service(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> tuple[AutomationService, _ReaddingPlex, Path]:
    seeded = seed_synthetic_uat(tmp_path / name)
    service = AutomationService.open(seeded.app_paths)
    fake = _ReaddingPlex(f"/music/{seeded.source_path.name}")
    monkeypatch.setattr(automation_module, "PlexPathMapper", _PortablePlexPathMapper)
    monkeypatch.setattr(service, "_plex_client", lambda _settings, **_kwargs: fake)
    monkeypatch.setattr(automation_module, "time", clock_with_sleep())
    service.update_settings(
        {
            "plex_enabled": True,
            "plex_sync_mode": "automatic",
            "plex_refresh_metadata": True,
            "plex_library_key": "1",
            "plex_windows_root": str(seeded.source_path.parent),
            "plex_server_root": "/music",
        }
    )
    return service, fake, seeded.source_path


@pytest.mark.parametrize("renamed_reverification", [True, False])
def test_a_renamed_track_plex_re_added_is_found_and_resynchronized(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, renamed_reverification: bool
) -> None:
    service, fake, renamed = _plex_service(tmp_path, monkeypatch, "mp3-cleaner-uat-readd")
    try:
        (verified,) = service.compare_plex([renamed], verify_artwork_content=False)["items"]
        assert (verified["status"], verified["rating_key"]) == ("synchronized", "42")
        fake.readd()
        # The gap: the cached identity still verifies the item Plex replaced.
        (masked,) = service.compare_plex([renamed], verify_artwork_content=False)["items"]
        assert (masked["status"], masked["rating_key"]) == ("synchronized", "42")
        assert masked["match_strategy"] == "cached_rating_key"

        _artwork, metadata, lanes = service._delayed_plex_rechecks(
            artwork_paths=[],
            metadata_paths=[renamed],
            metadata_fields_by_path=None,
            is_cancelled=None,
            delay_seconds=0.01,
            renamed_paths=[renamed] if renamed_reverification else [],
        )
    finally:
        service.close()

    assert metadata is not None
    key = str(renamed)
    if not renamed_reverification:
        # Before 0.7.21 the delayed re-check converged on the replaced item.
        assert metadata["status"] == "converged"
        assert metadata["renamed_resynchronized_count"] == 0
        assert fake.items["43"]["album_artist"] == "Frou Frou"
        assert lanes == {}
        return
    assert metadata["status"] == "resynchronized"
    assert metadata["renamed_reverified_count"] == 1
    assert metadata["renamed_resynchronized_count"] == 1
    assert metadata["renamed_resynchronized_paths"] == [key]
    assert metadata["renamed_reverify_skipped_count"] == 0
    assert metadata["repaired_paths"] == [key]
    # The second round found nothing left to repair.
    assert metadata["round_count"] == 2
    assert [summary["renamed_resynchronized_count"] for summary in metadata["rounds"]] == [1, 0]
    # Only the item Plex re-added was written, back to the file's tags.
    assert {rating_key for rating_key, _values in fake.updates} == {"43"}
    assert {field: fake.items["43"][field] for field in _TAGS} == _TAGS
    lane = lanes["delayed_metadata_recheck_1"]
    assert lane["reverification"] is True
    (item,) = lane["verification"]["items"]
    assert (item["status"], item["rating_key"]) == ("synchronized", "43")


def test_a_renamed_track_plex_no_longer_resolves_is_reported_for_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, fake, renamed = _plex_service(tmp_path, monkeypatch, "mp3-cleaner-uat-ambiguous")
    try:
        service.compare_plex([renamed], verify_artwork_content=False)
        # Both the replaced item and the new one still list the path: no unique Plex item.
        fake.readd(old_item_indexed=True)

        _artwork, metadata, lanes = service._delayed_plex_rechecks(
            artwork_paths=[],
            metadata_paths=[renamed],
            metadata_fields_by_path=None,
            is_cancelled=None,
            delay_seconds=0.01,
            renamed_paths=[renamed],
        )
    finally:
        service.close()

    assert metadata is not None
    # The attempt stays visible for review. Plex never confirmed this song.
    assert metadata["status"] == "attention"
    assert metadata["regrouped_paths"] == [str(renamed)]
    assert metadata["renamed_resynchronized_paths"] == []
    assert metadata["round_count"] == 1
    (item,) = lanes["delayed_metadata_recheck_1"]["verification"]["items"]
    assert item["status"] == "not_in_plex"
    assert fake.updates == []


def test_only_reverified_renamed_tracks_that_plex_lost_become_candidates() -> None:
    comparison = {
        "items": [
            {"source_path": "C:/Music/Renamed.mp3", "status": "not_in_plex", "differences": {}},
            {"source_path": "C:/Music/Stable.mp3", "status": "not_in_plex", "differences": {}},
            {
                "source_path": "C:/Music/Moved.mp3",
                "status": "different",
                "differences": {"album_artist": ("A", "Frou Frou")},
            },
        ]
    }

    candidates, withheld = _plex_regroup_candidates(
        comparison, None, unresolved_keys={normalize_path("C:/Music/Renamed.mp3")}
    )

    assert candidates == [Path("C:/Music/Renamed.mp3"), Path("C:/Music/Moved.mp3")]
    assert withheld == []
    assert _plex_regroup_candidates(comparison, None)[0] == [Path("C:/Music/Moved.mp3")]


def test_the_renamed_reverification_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    service = object.__new__(AutomationService)
    seen: list[list[Path]] = []

    def regroup(paths: list[Path], **kwargs: Any) -> tuple[None, dict[str, Any]]:
        seen.append(list(kwargs["reverify_paths"]))
        return None, {
            "status": "converged",
            "checked_count": len(paths),
            "renamed_reverified_count": len(kwargs["reverify_paths"]),
        }

    service._plex_regroup_pass = regroup  # type: ignore[method-assign]
    monkeypatch.setattr(automation_module, "_PLEX_RENAMED_REVERIFY_MAX_TRACKS", 2)
    renamed = [Path(f"{index}.mp3") for index in range(3)]

    _artwork, metadata, _lanes = service._delayed_plex_rechecks(
        artwork_paths=[],
        metadata_paths=renamed,
        metadata_fields_by_path=None,
        is_cancelled=None,
        delay_seconds=0.01,
        renamed_paths=[*renamed, renamed[0]],
    )

    assert seen == [renamed[:2]]
    assert metadata is not None
    assert metadata["renamed_reverified_count"] == 2
    assert metadata["renamed_reverify_skipped_count"] == 1


def test_full_auto_reverifies_every_renamed_track_after_the_settle_delay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    paths = [tmp_path / "track-0.mp3", tmp_path / "track-1.mp3"]
    renamed_target = tmp_path / "Artist - Title.mp3"
    events: list[dict[str, Any]] = []
    rechecks: list[dict[str, Any]] = []
    review_item = SimpleNamespace(
        top_candidate_id="candidate",
        review_state="required",
        trusted_tag_folder=False,
        confidence_score=0.99,
        provider="musicbrainz",
        reason="Supported fixture release.",
        current_album="Album",
        proposed_album="Album",
        current_album_artist="Artist",
        approval_origin=None,
        date_choices=(),
    )
    values = {"title": "Title", "artist": "Artist", "album": "Album"}
    try:
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(tmp_path / "backups"),
                "path_update_mode": "keep_current",
                "plex_enabled": True,
                "plex_sync_mode": "automatic",
            }
        )
        monkeypatch.setattr(service, "full_auto_plex_wave_tracks", 0)
        monkeypatch.setattr(
            service,
            "preview_full_auto",
            confirmed_preview(paths),
        )
        monkeypatch.setattr(service, "_inventory_records", lambda *_a, **_k: [])
        monkeypatch.setattr(service, "_full_auto_source_health_outcome", lambda *_a, **_k: None)
        monkeypatch.setattr(service, "process_library", lambda selected, **_k: {})
        monkeypatch.setattr(service, "_full_auto_review_selection", lambda _p: (review_item, False))
        monkeypatch.setattr(service, "_full_auto_locked_fields", lambda _item: [])
        monkeypatch.setattr(service, "approve", lambda *_a, **_k: {"approved": True})
        monkeypatch.setattr(service, "_review_queue_item", lambda _path: review_item)
        monkeypatch.setattr(
            automation_module, "_full_auto_requires_manual_review", lambda _item: False
        )
        monkeypatch.setattr(service, "_full_auto_written_release_values", lambda *_a: None)
        monkeypatch.setattr(automation_module, "_full_auto_current_values", lambda _i: values)
        monkeypatch.setattr(automation_module, "_full_auto_proposed_values", lambda _i: values)
        monkeypatch.setattr(
            automation_module, "_full_auto_release_position_review", lambda *_a, **_k: None
        )
        monkeypatch.setattr(
            automation_module, "_review_item_has_metadata_changes", lambda _item: True
        )
        monkeypatch.setattr(
            InventoryRepository,
            "get_by_path",
            lambda _self, _path: SimpleNamespace(artwork_count=1, album="Album"),
        )
        monkeypatch.setattr(
            service,
            "preview_review_apply",
            lambda *_a, **_k: {"confirmation_id": "apply", "source_removal_confirmation_id": None},
        )

        def execute_review_apply(source: Path, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
            target = renamed_target if source == paths[0] else source
            return {"operation_id": f"op-{source.stem}", "target_path": str(target)}

        monkeypatch.setattr(service, "execute_review_apply", execute_review_apply)
        post_apply_calls: list[dict[str, Any]] = []

        def after_full_auto(**kwargs: Any) -> dict[str, Any]:
            post_apply_calls.append(kwargs)
            lane = {
                "status": "accepted",
                "operation_id": "renamed",
                "track_count": 1,
                "verification": {
                    "items": [
                        {
                            "source_path": str(path),
                            "status": "synchronized",
                            "full_comparison_status": "synchronized",
                        }
                        for path in [renamed_target, paths[1]]
                    ]
                },
            }
            # The immediate regroup pass failed, which used to skip the delayed re-check.
            return {
                "status": "accepted",
                "lanes": {"renamed": lane},
                "renamed_regroup": {"status": "failed", "checked_paths": []},
            }

        monkeypatch.setattr(service, "_automatic_plex_after_full_auto", after_full_auto)
        lock = threading.Lock()

        def delayed(**kwargs: Any) -> tuple[None, dict[str, Any], dict[str, Any]]:
            with lock:
                rechecks.append(kwargs)
            return (
                None,
                {
                    "status": "resynchronized",
                    "renamed_reverified_count": 1,
                    "renamed_resynchronized_count": 1,
                    "renamed_resynchronized_paths": [str(renamed_target)],
                },
                {},
            )

        monkeypatch.setattr(service, "_delayed_plex_rechecks", delayed)

        result = service.execute_full_auto(
            paths, confirmation_id="confirmed", event_callback=events.append
        )
    finally:
        service.close()

    assert post_apply_calls[0]["renamed_paths"] == [renamed_target]
    (recheck,) = rechecks
    assert recheck["renamed_paths"] == [renamed_target]
    assert recheck["metadata_paths"] == [renamed_target]
    assert result["plex_delayed_metadata_recheck"]["renamed_resynchronized_count"] == 1
    (completed,) = [event for event in events if event["event"] == "batch_completed"]
    assert completed["plex_renamed_resynchronized_count"] == 1
    # No cover was written, so no poster re-check; the delayed-recheck time is reported.
    assert recheck["artwork_paths"] == []
    assert result["plex_poster_recheck_skipped_count"] == 0
    assert result["timing"]["plex_delayed_recheck_seconds"] >= 0
    assert result["timing"]["plex_scan_wait_seconds"] == 0.0
