"""v0.7.17 Full Auto Plex: renamed-track regrouping and path-stable waves that overlap writes."""

from __future__ import annotations

import threading
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from typing import Any

import pytest
from tests.retry_clock import clock_with_sleep
from tests.unit.automation.full_auto_preview import confirmed_preview

import beatneat.automation.service as automation_module
from beatneat.application.plex_integration import PlexArtist, PlexClient, PlexTrack
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import (
    AutomationService,
    _combine_plex_lane_results,
    _delayed_metadata_recheck_summary,
    _full_auto_regroup_scope,
    _FullAutoPlexWaves,
    _plex_regroup_candidates,
)
from beatneat.config import AppPaths
from beatneat.db.repositories import InventoryRepository, normalize_path

_MISFILED = {"artist": None, "album_artist": "Frou Frou", "album": "Rocks"}


class _PortablePlexPathMapper:
    def __init__(self, source_root: str, plex_root: str) -> None:
        self._source_root = Path(source_root).resolve()
        self._plex_root = PurePosixPath(plex_root)

    def to_plex(self, source: Path | str) -> str:
        relative = Path(source).resolve().relative_to(self._source_root)
        return str(self._plex_root.joinpath(*relative.parts))


class _MixedFolderPlex:
    """Plex whose scanner files a renamed track into another album of its mixed folder."""

    compare = PlexClient.compare

    def __init__(self, plex_path: str) -> None:
        self.plex_path = plex_path
        self.visible = False
        self.scan_pending = False
        self.state: dict[str, str | None] = {
            "title": "Synthetic Source",
            "artist": "MP3 Cleaner UAT",
            "album_artist": "MP3 Cleaner UAT",
            "album": "Synthetic Source Album",
            "date": "2024",
        }
        self.updates: list[dict[str, str]] = []
        self.scans: list[str] = []
        self.artwork_uploads: list[str] = []
        self.refreshed: list[str] = []

    def misfile(self) -> None:
        self.state.update(_MISFILED)

    def status(self) -> dict[str, str]:
        return {"status": "ready"}

    def scan_directory(self, _library_key: str, directory: str) -> None:
        self.scans.append(directory)
        self.scan_pending = True

    def scan_library(self, _library_key: str) -> None:
        self.scans.append("<library>")
        self.scan_pending = True

    def library_is_scanning(self, _library_key: str) -> bool:
        if self.scan_pending:
            # The scan discovers the renamed file and groups it with its folder neighbours.
            self.scan_pending = False
            self.visible = True
            self.misfile()
            return True
        return False

    def _track(self) -> PlexTrack:
        return PlexTrack(
            rating_key="42",
            file_path=self.plex_path,
            title=self.state["title"],
            artist=self.state["artist"],
            album=self.state["album"],
            date=self.state["date"],
            has_artwork=True,
            album_artist=self.state["album_artist"],
            parent_rating_key=f"album-{self.state['album']}",
            artist_rating_key=f"artist-{self.state['album_artist']}",
        )

    def list_tracks_for_paths(self, _library_key: str, **_kwargs: object) -> tuple[PlexTrack, ...]:
        return (self._track(),) if self.visible else ()

    def list_tracks(self, _library_key: str, **_kwargs: object) -> tuple[PlexTrack, ...]:
        return (self._track(),) if self.visible else ()

    def read_artists(self, keys: list[str]) -> tuple[PlexArtist, ...]:
        return tuple(
            PlexArtist(rating_key=key, title=key.removeprefix("artist-"), guid=None) for key in keys
        )

    def update_track_metadata(
        self, _library_key: str, _rating_key: str, *, values: dict[str, str]
    ) -> None:
        self.updates.append(dict(values))
        self.state.update(values)

    def clear_track_metadata(
        self, _library_key: str, _rating_key: str, *, fields: list[str]
    ) -> None:
        self.updates.append({field: "" for field in fields})

    def refresh_item(self, rating_key: str) -> None:
        self.refreshed.append(rating_key)

    def set_item_artwork(self, rating_key: str, _data: bytes, _mime_type: str) -> None:
        self.artwork_uploads.append(rating_key)


def _plex_service(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> tuple[AutomationService, _MixedFolderPlex, Path]:
    seeded = seed_synthetic_uat(tmp_path / name)
    service = AutomationService.open(seeded.app_paths)
    fake = _MixedFolderPlex(f"/music/{seeded.source_path.name}")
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


def _late_rescan_after_renamed_lane(
    service: AutomationService, monkeypatch: pytest.MonkeyPatch, fake: _MixedFolderPlex
) -> list[bool]:
    """Plex's scanner re-files the track again after the renamed lane verified it."""

    real = service._automatic_plex_after_apply
    lanes: list[bool] = []

    def after_apply(paths: list[Path], **kwargs: Any) -> dict[str, Any] | None:
        result = real(paths, **kwargs)
        lanes.append(bool(kwargs.get("scan_required")))
        if kwargs.get("scan_required"):
            fake.misfile()
        return result

    monkeypatch.setattr(service, "_automatic_plex_after_apply", after_apply)
    return lanes


@pytest.mark.parametrize("late_rescan", [True, False])
def test_renamed_track_misfiled_by_plex_is_regrouped_and_counted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, late_rescan: bool
) -> None:
    service, fake, renamed = _plex_service(tmp_path, monkeypatch, "mp3-cleaner-uat-regroup")
    lanes = _late_rescan_after_renamed_lane(service, monkeypatch, fake) if late_rescan else []
    events: list[dict[str, Any]] = []
    try:
        result = service._automatic_plex_after_full_auto(
            stable_paths=[],
            renamed_paths=[renamed],
            scan_roots=[renamed.parent],
            event_callback=events.append,
            is_cancelled=None,
        )
    finally:
        service.close()

    assert result is not None
    key = str(renamed)
    album_identity = {"artist", "album_artist", "album"}
    # The discovery-time repair is counted now; before 0.7.17 a renamed track never counted.
    renamed_lane = result["lanes"]["renamed"]
    assert renamed_lane["repaired_paths"] == [key]
    assert renamed_lane["album_identity_repaired_paths"] == [key]
    assert fake.state["album"] == "Synthetic Source Album"
    assert fake.state["album_artist"] == "MP3 Cleaner UAT"
    assert fake.state["artist"] == "MP3 Cleaner UAT"
    summary = result["renamed_regroup"]
    assert summary["checked_paths"] == [key]
    assert summary["scan_settled"] is True
    if late_rescan:
        assert lanes == [True, False]
        regroup = result["lanes"]["renamed_regroup"]
        assert regroup["reverification"] is True
        assert regroup["repaired_paths"] == [key]
        assert regroup["album_identity_repaired_paths"] == [key]
        assert set(regroup["field_repaired_paths"]) >= album_identity
        assert summary["status"] == "repaired"
        assert summary["candidate_paths"] == [key]
        assert summary["repaired_paths"] == [key]
        assert summary["album_identity_repaired_count"] == 1
        assert [set(update) for update in fake.updates] == [album_identity, album_identity]
        assert any(event.get("plex_lane") == "renamed_regroup" for event in events)
    else:
        assert "renamed_regroup" not in result["lanes"]
        assert summary["status"] == "converged"
        assert [set(update) for update in fake.updates] == [album_identity]
    # Combined counters stay per distinct track; the re-verification lane adds no tracks.
    assert result["track_count"] == 1
    assert result["tracks_repaired_count"] == 1
    assert result["album_identity_repaired_count"] == 1
    assert result["album_identity_repaired_paths"] == [key]
    assert result["verification"]["counts"] == {
        "synchronized": 1,
        "different": 0,
        "not_in_plex": 0,
    }
    # The misfiled album's poster belongs to other tracks; no cover went to it.
    assert "album-Rocks" not in fake.artwork_uploads


def test_compilation_keeping_track_is_never_fully_synced_when_plex_misfiles_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, fake, renamed = _plex_service(tmp_path, monkeypatch, "mp3-cleaner-uat-regroup-kept")
    _late_rescan_after_renamed_lane(service, monkeypatch, fake)
    key = str(renamed)
    try:
        result = service._automatic_plex_after_full_auto(
            stable_paths=[],
            renamed_paths=[renamed],
            scan_roots=[renamed.parent],
            event_callback=None,
            is_cancelled=None,
            restricted_fields_by_path={normalize_path(key): {"title", "artist"}},
        )
    finally:
        service.close()

    assert result is not None
    # Only the track Artist is ever published; Album and Album Artist stay with Plex.
    assert fake.updates == [{"artist": "MP3 Cleaner UAT"}, {"artist": "MP3 Cleaner UAT"}]
    assert fake.state["album"] == "Rocks"
    assert fake.state["album_artist"] == "Frou Frou"
    summary = result["renamed_regroup"]
    assert summary["candidate_paths"] == [key]
    assert summary["withheld_paths"] == [key]
    assert summary["album_identity_repaired_count"] == 0
    regroup = result["lanes"]["renamed_regroup"]
    assert regroup["allowed_fields"] == ["artist", "title"]
    assert regroup["album_identity_repaired_paths"] == []
    assert result["album_identity_repaired_count"] == 0
    assert result["field_repaired_paths"]["artist"] == [key]


def test_regroup_candidates_keep_the_lane_field_scope() -> None:
    comparison = {
        "items": [
            {
                "source_path": "C:/Music/Full.mp3",
                "status": "different",
                "differences": {"album": ("Right", "Rocks"), "artwork": ("present", "missing")},
            },
            {
                "source_path": "C:/Music/Kept.mp3",
                "status": "different",
                "differences": {"album": ("Now 5", "Rocks"), "album_artist": ("A", "B")},
            },
            {
                "source_path": "C:/Music/Blank.mp3",
                "status": "different",
                "differences": {"album": ("Now 5", "[Unknown Album]")},
            },
            {
                "source_path": "C:/Music/ArtworkOnly.mp3",
                "status": "different",
                "differences": {"artwork": ("present", "missing")},
            },
            {"source_path": "C:/Music/Missing.mp3", "status": "not_in_plex", "differences": {}},
        ]
    }
    kept = {"title", "artist"}
    fields = {
        normalize_path("C:/Music/Full.mp3"): {
            "title",
            "artist",
            "album_artist",
            "album",
            "date",
            "artwork",
        },
        normalize_path("C:/Music/Kept.mp3"): kept,
        normalize_path("C:/Music/Blank.mp3"): kept,
        normalize_path("C:/Music/ArtworkOnly.mp3"): kept,
    }

    candidates, withheld = _plex_regroup_candidates(comparison, fields)

    assert candidates == [Path("C:/Music/Full.mp3"), Path("C:/Music/Blank.mp3")]
    assert withheld == [Path("C:/Music/Kept.mp3")]
    unrestricted, nothing_withheld = _plex_regroup_candidates(comparison, None)
    assert unrestricted == [
        Path("C:/Music/Full.mp3"),
        Path("C:/Music/Kept.mp3"),
        Path("C:/Music/Blank.mp3"),
    ]
    assert nothing_withheld == []


def test_regroup_scope_adds_path_stable_tracks_only_in_rescanned_folders(tmp_path: Path) -> None:
    mixed = tmp_path / "F00"
    other = tmp_path / "F01"
    renamed = mixed / "Artist - Title.mp3"
    neighbour = mixed / "Neighbour.mp3"
    elsewhere = other / "Elsewhere.mp3"

    scope = _full_auto_regroup_scope(
        [renamed], [neighbour, elsewhere, renamed], scan_roots=[mixed], library_scanned=False
    )
    assert scope == [renamed, neighbour]
    everything = _full_auto_regroup_scope(
        [renamed], [neighbour, elsewhere], scan_roots=[mixed], library_scanned=True
    )
    assert everything == [renamed, neighbour, elsewhere]


def test_reparenting_cannot_authorize_an_upload_or_refresh() -> None:
    uploads: list[str] = []
    updates: list[dict[str, str]] = []
    client = SimpleNamespace(
        update_track_metadata=lambda _key, _rating, *, values: updates.append(values),
        set_item_artwork=lambda rating_key, _data, _mime: uploads.append(rating_key),
        refresh_item=lambda _rating: None,
    )
    service = object.__new__(AutomationService)
    service._plex_artwork_fingerprint_cache = {}
    service._plex_artwork_fingerprint_cache_lock = threading.Lock()
    expected = {
        "title": "Title",
        "artist": "Artist",
        "album_artist": "Artist",
        "album": "Right Album",
        "date": "1990",
        "artwork": "present",
    }
    misfiled = {
        "source_path": "",
        "rating_key": "42",
        "artwork_rating_key": "album-rocks",
        "differences": {
            "album_artist": ("Artist", "Frou Frou"),
            "album": ("Right Album", "Rocks"),
            "artwork": ("present · media image", "present · different Plex image"),
        },
        "effective_expected": expected,
    }

    assert service._apply_plex_comparison_update(client, "1", misfiled) == (1, 0)  # type: ignore[arg-type]
    assert updates == [{"album_artist": "Artist", "album": "Right Album"}]
    assert uploads == []

    artwork_only = dict(misfiled, differences={"artwork": ("present", "missing")})
    assert service._apply_plex_comparison_update(client, "1", artwork_only) == (0, 0)  # type: ignore[arg-type]


def test_delayed_recheck_regroups_before_the_poster_check_with_one_bounded_retry() -> None:
    service = object.__new__(AutomationService)
    calls: list[str] = []
    statuses = iter(["repaired", "converged"])

    def regroup(paths: list[Path], **kwargs: Any) -> tuple[dict[str, Any] | None, dict[str, Any]]:
        status = next(statuses)
        calls.append(f"metadata:{status}")
        assert kwargs["allowed_fields_by_path"] == {normalize_path("a.mp3"): {"title", "artist"}}
        summary = {
            "status": status,
            "checked_count": len(paths),
            "checked_paths": [str(path) for path in paths],
            "candidate_paths": ["a.mp3"] if status == "repaired" else [],
            "repaired_paths": ["a.mp3"] if status == "repaired" else [],
            "repaired_count": 1 if status == "repaired" else 0,
            "withheld_paths": [],
        }
        lane = {"operation_id": "regroup", "reverification": True} if status == "repaired" else None
        return lane, summary

    def artwork(paths: list[Path], **_kwargs: Any) -> dict[str, Any]:
        calls.append("artwork")
        return {"status": "converged", "checked_count": len(paths)}

    service._plex_regroup_pass = regroup  # type: ignore[method-assign]
    service._plex_artwork_recheck_now = artwork  # type: ignore[method-assign]

    artwork_result, metadata, lanes = service._delayed_plex_rechecks(
        artwork_paths=[Path("b.mp3")],
        metadata_paths=[Path("a.mp3")],
        metadata_fields_by_path={normalize_path("a.mp3"): {"title", "artist"}},
        is_cancelled=None,
        delay_seconds=0.01,
    )

    assert calls == ["metadata:repaired", "artwork", "metadata:converged"]
    assert artwork_result == {"status": "converged", "checked_count": 1}
    assert metadata is not None
    assert metadata["status"] == "resynchronized"
    assert metadata["round_count"] == 2
    assert metadata["regrouped_paths"] == ["a.mp3"]
    assert metadata["repaired_paths"] == ["a.mp3"]
    assert all("checked_paths" not in summary for summary in metadata["rounds"])
    assert list(lanes) == ["delayed_metadata_recheck_1"]


def test_delayed_recheck_is_disabled_without_delay_and_rounds_are_bounded() -> None:
    service = object.__new__(AutomationService)
    rounds: list[int] = []

    def regroup(_paths: list[Path], **_kwargs: Any) -> tuple[dict[str, Any], dict[str, Any]]:
        rounds.append(1)
        return {"operation_id": f"op-{len(rounds)}"}, {
            "status": "attention",
            "checked_count": 1,
            "candidate_paths": ["a.mp3"],
            "repaired_count": 1,
        }

    service._plex_regroup_pass = regroup  # type: ignore[method-assign]
    assert service._delayed_plex_rechecks(
        artwork_paths=[],
        metadata_paths=[Path("a.mp3")],
        metadata_fields_by_path=None,
        is_cancelled=None,
        delay_seconds=0,
    ) == (None, None, {})
    _artwork, metadata, lanes = service._delayed_plex_rechecks(
        artwork_paths=[],
        metadata_paths=[Path("a.mp3")],
        metadata_fields_by_path=None,
        is_cancelled=None,
        delay_seconds=0.01,
        rounds=2,
    )
    assert len(rounds) == 2
    assert metadata is not None and metadata["status"] == "attention"
    assert list(lanes) == ["delayed_metadata_recheck_1", "delayed_metadata_recheck_2"]

    # A repair that keeps failing is not retried after another delay.
    rounds.clear()

    def failing(_paths: list[Path], **_kwargs: Any) -> tuple[dict[str, Any], dict[str, Any]]:
        rounds.append(1)
        return {"operation_id": "failing"}, {
            "status": "attention",
            "checked_count": 1,
            "candidate_paths": ["a.mp3"],
            "repaired_count": 0,
        }

    service._plex_regroup_pass = failing  # type: ignore[method-assign]
    service._delayed_plex_rechecks(
        artwork_paths=[],
        metadata_paths=[Path("a.mp3")],
        metadata_fields_by_path=None,
        is_cancelled=None,
        delay_seconds=0.01,
    )
    assert len(rounds) == 1


def test_poster_recheck_never_uploads_to_a_misfiled_album() -> None:
    service = object.__new__(AutomationService)
    executed: list[list[str]] = []

    def compare(paths: list[Path], **_kwargs: Any) -> dict[str, Any]:
        # After the upload Plex shows the reverted track's cover (0.8.1 fetches it back).
        reverted = "same_image" if executed else "different_image"
        return {
            "items": [
                {
                    "source_path": "misfiled.mp3",
                    "artwork_content_status": "different_image",
                    "differences": {"album": ("Right", "Rocks"), "artwork": ("a", "b")},
                },
                {
                    "source_path": "reverted.mp3",
                    "artwork_content_status": reverted,
                    "differences": {"artwork": ("a", "b")} if not executed else {},
                },
            ]
        }

    service.compare_plex = compare  # type: ignore[method-assign]
    service.preview_plex_sync = lambda paths, **_k: {"confirmation_id": "c"}  # type: ignore[method-assign]
    service.execute_plex_sync = lambda paths, **_k: (  # type: ignore[method-assign]
        executed.append([str(path) for path in paths]) or {"status": "accepted"}
    )

    result = service._plex_artwork_recheck_now(
        [Path("misfiled.mp3"), Path("reverted.mp3")], is_cancelled=None
    )

    assert executed == [["reverted.mp3"]]
    assert result["reverted_paths"] == ["reverted.mp3"]
    assert result["regroup_pending_paths"] == ["misfiled.mp3"]


def test_metadata_recheck_summary_reports_the_last_round() -> None:
    assert _delayed_metadata_recheck_summary([{"status": "converged", "checked_count": 3}])[
        "status"
    ] == ("converged")
    failed = _delayed_metadata_recheck_summary(
        [{"status": "failed", "checked_count": 2, "message": "Plex unavailable"}]
    )
    assert failed["status"] == "failed"
    assert failed["checked_count"] == 2


def test_reverification_lanes_do_not_count_tracks_twice() -> None:
    combined = _combine_plex_lane_results(
        {
            "renamed": {"status": "accepted", "operation_id": "a", "track_count": 3},
            "renamed_regroup": {
                "status": "accepted",
                "operation_id": "b",
                "track_count": 2,
                "reverification": True,
            },
        }
    )
    assert combined is not None
    assert combined["track_count"] == 3
    assert combined["lane_count"] == 2


def test_plex_waves_hand_each_path_over_once_in_commit_order(tmp_path: Path) -> None:
    started: list[tuple[str, list[Path], dict[str, set[str]] | None]] = []
    release = threading.Event()

    def run(name: str, paths: list[Path], fields: dict[str, set[str]] | None) -> dict[str, Any]:
        started.append((name, paths, fields))
        assert release.wait(timeout=5)
        if name == "path_stable_wave_2":
            raise RuntimeError("Plex unavailable")
        return {"status": "accepted", "operation_id": name, "track_count": len(paths)}

    paths = [tmp_path / f"{index}.mp3" for index in range(5)]
    for path in paths:
        path.write_bytes(b"audio")
    waves = _FullAutoPlexWaves(wave_size=2, run=run)
    kept = {normalize_path(paths[1]): {"title", "artist"}}

    assert waves.submit(paths[:1], restricted_fields_by_path=kept) is None
    assert waves.submit(paths[:2], restricted_fields_by_path=kept) == (
        "path_stable_wave_1",
        paths[:2],
    )
    # One wave at a time: finished tracks accumulate while the first wave runs.
    assert waves.submit(paths[:4], restricted_fields_by_path=kept) is None
    assert waves.collect(wait=False) is None
    release.set()
    first = waves.collect(wait=True)
    assert first is not None and first[0] == "path_stable_wave_1"
    assert waves.submit(paths[:4], restricted_fields_by_path=None) == (
        "path_stable_wave_2",
        paths[2:4],
    )
    second = waves.close()
    assert second is not None
    assert second[2] == {
        "status": "failed",
        "message": "Plex unavailable",
        "media_apply_retained": True,
    }
    assert [name for name, *_ in started] == ["path_stable_wave_1", "path_stable_wave_2"]
    assert started[0][2] == {
        normalize_path(paths[0]): {"title", "artist", "album_artist", "album", "date", "artwork"},
        normalize_path(paths[1]): {"title", "artist"},
    }
    assert started[1][2] is None
    assert list(waves.lanes) == ["path_stable_wave_1", "path_stable_wave_2"]
    assert waves.pending(paths) == [paths[4]]
    assert waves.elapsed_seconds >= waves.wait_seconds >= 0
    # An item undone while the batch was paused changes its file after hand-over.
    paths[1].write_bytes(b"restored audio")
    assert waves.changed_after_submission() == [paths[1]]


def test_disabled_waves_keep_every_path_for_the_final_lane(tmp_path: Path) -> None:
    waves = _FullAutoPlexWaves(wave_size=0, run=lambda *_args: pytest.fail("no wave"))
    paths = [tmp_path / f"{index}.mp3" for index in range(3)]
    assert waves.submit(paths, restricted_fields_by_path=None) is None
    assert waves.close() is None
    assert waves.pending(paths) == paths


def test_full_auto_overlaps_path_stable_plex_waves_with_later_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    paths = [tmp_path / f"track-{index}.mp3" for index in range(5)]
    applied: list[Path] = []
    plex_calls: list[tuple[list[Path], bool, int]] = []
    third_applied = threading.Event()
    events: list[dict[str, Any]] = []
    review_item = SimpleNamespace(
        top_candidate_id="candidate",
        review_state="required",
        confidence_score=0.99,
        provider="musicbrainz",
        reason="Supported fixture release.",
        trusted_tag_folder=None,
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
        monkeypatch.setattr(service, "full_auto_plex_wave_tracks", 2)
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
            applied.append(source)
            if len(applied) == 3:
                third_applied.set()
            return {"operation_id": f"op-{source.stem}", "target_path": str(source)}

        monkeypatch.setattr(service, "execute_review_apply", execute_review_apply)

        def after_apply(
            selected: list[Path],
            *,
            scan_required: bool,
            progress: Any = None,
            **_kwargs: Any,
        ) -> dict[str, Any]:
            plex_calls.append((list(selected), scan_required, len(applied)))
            if len(plex_calls) == 1:
                # The first wave is still running when the third track is written.
                assert third_applied.wait(timeout=5)
            if callable(progress):
                progress(1, 2, "Updating")
            return {
                "status": "accepted",
                "operation_id": f"plex-{len(plex_calls)}",
                "track_count": len(selected),
                "album_container_merge_count": 0,
                "repaired_paths": [str(path) for path in selected],
                "album_identity_repaired_paths": [],
                "field_repaired_paths": {"artist": [str(path) for path in selected]},
                "verification": {
                    "items": [
                        {
                            "source_path": str(path),
                            "status": "synchronized",
                            "full_comparison_status": "synchronized",
                        }
                        for path in selected
                    ]
                },
            }

        monkeypatch.setattr(service, "_automatic_plex_after_apply", after_apply)

        result = service.execute_full_auto(
            paths, confirmation_id="confirmed", event_callback=events.append
        )
    finally:
        service.close()

    assert applied == paths
    assert [item["path"] for item in result["items"]] == [str(path) for path in paths]
    assert result["applied_count"] == 5 and result["failed_count"] == 0
    # The first wave started after two finished tracks and overlapped the third write.
    assert plex_calls[0][:2] == (paths[:2], False)
    assert plex_calls[0][2] == 2
    assert all(scan_required is False for _paths, scan_required, _count in plex_calls)
    # Every path reached Plex exactly once, in commit order across the ordered lanes.
    assert [path for call, *_ in plex_calls for path in call] == paths
    lanes = list(result["plex_sync"]["lanes"])
    waves = [lane for lane in lanes if lane.startswith("path_stable_wave_")]
    assert waves == [f"path_stable_wave_{number}" for number in range(1, len(waves) + 1)]
    assert lanes == [*waves, *(["path_stable"] if len(plex_calls) > len(waves) else [])]
    assert result["plex_path_stable_waves"]["wave_count"] == len(waves)
    assert result["plex_path_stable_waves"]["track_count"] >= 2
    assert result["plex_sync"]["track_count"] == 5
    assert result["plex_sync"]["tracks_repaired_count"] == 5
    assert all(item["plex_sync_status"] == "synchronized" for item in result["items"])
    assert not any(item.get("plex_review_required") for item in result["items"])
    timing = result["timing"]
    assert (
        timing["plex_path_stable_wave_elapsed_seconds"]
        >= timing["plex_path_stable_wave_wait_seconds"]
    )
    assert timing["plex_seconds"] >= timing["plex_path_stable_wave_wait_seconds"]
    wave_progress = [
        event
        for event in events
        if event["event"] == "plex_progress"
        and str(event.get("plex_lane", "")).startswith("path_stable_wave_")
    ]
    assert wave_progress and all(event["background"] is True for event in wave_progress)
    kinds = [event["event"] for event in events]
    assert kinds.count("plex_wave_started") == len(waves)
    assert kinds.count("plex_wave_completed") == len(waves)
