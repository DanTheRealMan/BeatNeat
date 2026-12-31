"""0.7.71 (part D): settings that really control the logic they claim to.

Writing part B's informationals found
settings whose logic ran past them. Each test here fails on ``85fc261`` (the merged 0.7.71
parts A-C):

* ``embed_artwork``: the automation's embed refusal named Settings / Safety; the switch is on
  the Artwork tab.
* ``plex_refresh_metadata`` off: the verification's residual cover retry still uploaded a cover.
* ``reviewer_decisions_close_research`` off: Library processing still skipped a row a keep
  closed, so new research could never send it back to Review.
* ``musicbrainz_enabled`` off: artwork discovery still asked MusicBrainz (album group, linked
  Discogs releases, Fanart.tv's artist).
* ``plex_scan_progress_wait_seconds`` / ``plex_scan_wait_max_seconds``: only the artist-name
  unification's sync knew Plex's newest track, so Full Auto's and the duplicate removals' scan
  waits could never go on while Plex indexed their files.
* Settings > Integrations > Test & Discover tried two hard-coded machine folders (a NAS
  share and a mapped drive).

Every test uses the synthetic UAT sandbox, fakes and temporary files.
"""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from typing import Any, cast

import pytest
from mutagen.id3 import ID3, TDRC
from PIL import Image
from sqlalchemy import select
from tests.retry_clock import clock_with_sleep
from tests.unit.automation.test_service import _PortablePlexPathMapper
from tests.unit.automation.test_v0761_duplicate_copies import _mp3, _scan

import beatneat.automation.service as automation_module
from beatneat.application.library_processing import LibraryProcessingService
from beatneat.application.plex_integration import (
    PlexClient,
    PlexMetadataComparison,
    PlexTrack,
    windows_root_candidates,
)
from beatneat.application.provider_runtime import create_artwork_discovery_service
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateProposal


@pytest.fixture
def seeded(tmp_path: Path) -> Any:
    return seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0771d")


@pytest.fixture
def service(seeded: Any) -> Iterator[AutomationService]:
    opened = AutomationService.open(seeded.app_paths)
    try:
        yield opened
    finally:
        opened.close()


def _png(path: Path) -> Path:
    buffer = BytesIO()
    Image.new("RGB", (40, 40), "navy").save(buffer, format="PNG")
    path.write_bytes(buffer.getvalue())
    return path


# -- embed_artwork ---------------------------------------------------------------------------


def test_an_embed_refused_for_the_switch_names_the_artwork_tab(
    service: AutomationService, seeded: Any, tmp_path: Path
) -> None:
    service.update_settings({"embed_artwork": False})

    with pytest.raises(ValueError, match="Settings > Covers and art > Writing covers") as refused:
        service.preview_cover_only(seeded.source_path, image_path=_png(tmp_path / "cover.png"))

    assert "Safety" not in str(refused.value)


# -- plex_refresh_metadata -------------------------------------------------------------------


class _ArtworkOnlyPlex:
    """A Plex track equal to the file in every field but its missing cover."""

    def __init__(self, track: PlexTrack) -> None:
        self.track = track
        self.artwork_updates: list[str] = []
        self.updated: list[str] = []

    def list_tracks(self, _key: str, **_kwargs: object) -> tuple[PlexTrack, ...]:
        return (self.track,)

    def list_tracks_for_paths(self, _key: str, **kwargs: object) -> tuple[PlexTrack, ...]:
        progress = kwargs.get("progress")
        if callable(progress):
            progress(1, 1, "exact_path")
        return (self.track,)

    def list_tracks_by_rating_keys(self, _keys: object, **_kwargs: object) -> list[PlexTrack]:
        return [self.track]

    def status(self) -> dict[str, str]:
        return {"status": "ready"}

    def compare(self, **values: Any) -> PlexMetadataComparison:
        return PlexClient.compare(cast(Any, self), **values)

    def scan_directory(self, _key: str, _directory: str) -> None:
        return None

    def scan_library(self, _key: str) -> None:
        return None

    def library_is_scanning(self, _key: str) -> bool:
        return False

    def refresh_item(self, rating_key: str) -> None:
        return None

    def set_item_artwork(self, rating_key: str, _data: bytes, _mime: str) -> None:
        self.artwork_updates.append(rating_key)

    def update_track_metadata(self, _key: str, rating_key: str, **_kwargs: object) -> None:
        self.updated.append(rating_key)

    def clear_track_metadata(self, _key: str, rating_key: str, **_kwargs: object) -> None:
        self.updated.append(rating_key)


@pytest.mark.parametrize("reconcile", [True, False])
def test_reconciliation_off_uploads_no_cover_not_even_in_the_retry(
    service: AutomationService, seeded: Any, monkeypatch: pytest.MonkeyPatch, reconcile: bool
) -> None:
    fake = _ArtworkOnlyPlex(
        PlexTrack(
            rating_key="42",
            file_path=f"/music/{seeded.source_path.name}",
            title="Synthetic Source",
            artist="MP3 Cleaner UAT",
            album="Synthetic Source Album",
            date=None,
            has_artwork=False,
            album_artist="MP3 Cleaner UAT",
            parent_rating_key="40",  # a cover goes only to the album that was confirmed
        )
    )
    monkeypatch.setattr(automation_module, "PlexPathMapper", _PortablePlexPathMapper)
    monkeypatch.setattr(service, "_plex_client", lambda _settings, **_kwargs: fake)
    monkeypatch.setattr(automation_module, "time", clock_with_sleep())
    service.update_settings(
        {
            "plex_enabled": True,
            "plex_library_key": "1",
            "plex_windows_root": str(seeded.source_path.parent),
            "plex_server_root": "/music",
            "plex_refresh_metadata": reconcile,
        }
    )
    preview = service.preview_plex_sync([seeded.source_path], scan_required=False)
    differences = preview["preview"]["comparisons"][0]["differences"]
    assert set(differences) == {"artwork"}

    service.execute_plex_sync(
        [seeded.source_path],
        confirmation_id=str(preview["confirmation_id"]),
        scan_required=False,
    )

    assert fake.updated == []
    # On: the direct edit uploads the cover (and its retry may upload it once more); off: none.
    assert bool(fake.artwork_updates) is reconcile


# -- reviewer_decisions_close_research ---------------------------------------------------------


def _processing(service: AutomationService) -> LibraryProcessingService:
    unused = cast(Any, None)
    return LibraryProcessingService(
        session_factory=service.session_factory,
        fingerprint=unused,
        identification_factory=unused,
        deep_research_factory=unused,
    )


def test_research_after_a_decision_governs_the_research_skip_of_a_kept_row(
    service: AutomationService, seeded: Any
) -> None:
    service.keep_reviewed(seeded.source_path, note="The tags are right.")
    with service.session_factory() as session:
        record = InventoryRepository(session).get_by_path(seeded.source_path)
    assert record is not None and record.review_state.value == "rejected"

    assert _processing(service)._decision_closes_research(record) is True
    service.update_settings({"reviewer_decisions_close_research": False})
    # Off: Library processing researches the row again under its ordinary rules (and the new
    # proposals return it to Review, test_v0770's reopen test).
    assert _processing(service)._decision_closes_research(record) is False


def test_a_keep_closes_its_own_row_whatever_the_setting(
    service: AutomationService, seeded: Any
) -> None:
    service.update_settings({"reviewer_decisions_close_research": False})

    service.keep_reviewed(seeded.source_path, note="The tags are right.")

    with service.session_factory() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        assert inventory is not None
        assert inventory.review_state == "rejected"
        assert (inventory.unresolved_reason or "").startswith("Kept as reviewed")


# -- musicbrainz_enabled ---------------------------------------------------------------------


@pytest.mark.parametrize("musicbrainz", [True, False])
def test_artwork_discovery_asks_musicbrainz_only_while_it_is_enabled(
    tmp_path: Path, musicbrainz: bool
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    discovery = create_artwork_discovery_service(
        session_factory,
        UserSettings(
            online_lookup_enabled=True,
            musicbrainz_enabled=musicbrainz,
            fanarttv_enabled=True,
            fanarttv_credential_ref="keyring:beatneat/fanarttv",
        ),
    )
    names = {
        gateway.provider_name
        for gateway in discovery._release_group_cover_gateways  # type: ignore[attr-defined]
    }

    assert (discovery._release_group_gateway is not None) is musicbrainz  # type: ignore[attr-defined]
    assert bool(discovery._linked_release_gateways) is musicbrainz  # type: ignore[attr-defined]
    assert ("Fanart.tv album" in names) is musicbrainz
    assert ("fanarttv" in discovery._provider_image_clients) is musicbrainz  # type: ignore[attr-defined]
    # The sources that never ask MusicBrainz stay.
    assert "Cover Art Archive album" in names
    assert {gateway.provider_name for gateway in discovery._catalog_gateways} >= {  # type: ignore[attr-defined]
        "Apple iTunes",
        "Deezer album",
    }


# -- the scan-wait settings reach Full Auto and the duplicate removals -------------------------


def test_full_auto_reads_plex_newest_track_before_writing_and_its_lanes_pass_it_on(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The verified same-album no-op of test_service (one Plex lane, no media write)."""

    tags = ID3(seeded.source_path)
    tags.add(TDRC(encoding=3, text=["2004-11-30"]))
    tags.save(seeded.source_path)
    service = AutomationService.open(seeded.app_paths)
    lanes: list[str | None] = []
    try:
        service.scan(selected_files=[seeded.source_path])
        with service.session_factory.begin() as session:
            inventory = session.scalar(select(InventoryRecordModel))
            assert inventory is not None
            IdentificationReviewRepository(session).replace_candidates(
                seeded.source_path,
                (
                    CandidateProposal(
                        provider="independent-original-album",
                        provider_recording_id="itunes-track-7",
                        provider_release_id="itunes-collection-8",
                        title=inventory.title,
                        artist=inventory.artist,
                        album=inventory.album,
                        release_group_id=None,
                        release_date="2004-11-30",
                        original_release_date="2004-11-30",
                        edition="Official",
                        source_url=None,
                        confidence_score=0.98,
                        recording_confidence_score=0.98,
                        release_confidence_score=0.50,
                        rank=1,
                        query_summary=(
                            "original-album verification v18; precision-guards policy v1; "
                            "independent studio album proof v1. Human review remains required."
                        ),
                        retrieved_at=datetime.now(UTC),
                    ),
                ),
            )
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(seeded.backup_directory),
                "backup_strategy": "database_history",
                "path_update_mode": "keep_current",
                "plex_enabled": True,
                "plex_sync_mode": "automatic",
            }
        )
        original = seeded.source_path.read_bytes()

        def watermark() -> str:
            assert seeded.source_path.read_bytes() == original  # nothing written yet
            return "777"

        def lane(paths: list[Path], **kwargs: Any) -> None:
            watch = kwargs.get("scan_watch")
            lanes.append(None if watch is None else watch.new_items_after)

        monkeypatch.setattr(service, "_plex_track_watermark", watermark)
        monkeypatch.setattr(service, "process_library", lambda *_a, **_k: {"requested": 1})
        monkeypatch.setattr(
            automation_module, "_full_auto_integrity_audit_is_current", lambda _: True
        )
        monkeypatch.setattr(service, "_automatic_plex_repair_first", lambda *_a, **_k: None)
        monkeypatch.setattr(service, "_automatic_plex_after_apply", lane)
        preview = service.preview_full_auto([seeded.source_path])
        result = service.execute_full_auto(
            [seeded.source_path], confirmation_id=str(preview["confirmation_id"])
        )
    finally:
        service.close()

    assert result["failed_count"] == 0
    assert lanes == ["777"]


def test_a_lane_gives_the_watermark_to_its_sync_preview_and_execute(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path))
    paths = [tmp_path / "Music" / "one.mp3"]
    calls: list[tuple[str, str | None]] = []
    try:
        service.update_settings({"plex_enabled": True, "plex_sync_mode": "automatic"})

        def preview(_paths: list[Path], **kwargs: Any) -> dict[str, str]:
            calls.append(("preview", kwargs.get("new_items_after")))
            return {"confirmation_id": "confirmation"}

        def execute(_paths: list[Path], **kwargs: Any) -> dict[str, str]:
            calls.append(("execute", kwargs.get("new_items_after")))
            return {"status": "completed"}

        monkeypatch.setattr(service, "preview_plex_sync", preview)
        monkeypatch.setattr(service, "execute_plex_sync", execute)
        watch = automation_module._PlexScanWatch()
        watch.new_items_after = "1234"

        service._automatic_plex_after_apply(paths, scan_required=True, scan_watch=watch)
        service._automatic_plex_after_apply(paths, scan_required=True)
    finally:
        service.close()

    assert calls == [
        ("preview", "1234"),
        ("execute", "1234"),
        ("preview", None),
        ("execute", None),
    ]


def test_the_duplicate_removal_reads_the_watermark_before_it_removes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    folder = music / "Main Library"
    calls: list[dict[str, Any]] = []
    try:
        service.update_settings(
            {
                "backup_directory": str(tmp_path / "backups"),
                "duplicate_copies_location_priority": [str(folder), "*"],
                "plex_enabled": True,
            }
        )
        source = _mp3(folder / "A.mp3", title="A", marker=b"AAAA")
        shutil.copy2(source, folder / "A (2).mp3")
        service.add_root(music)
        _scan(service, music)

        def watermark() -> str:
            assert (folder / "A (2).mp3").exists()  # read before anything is removed
            return "555"

        def sync(paths: list[Path], **options: Any) -> dict[str, Any]:
            calls.append({"paths": paths, **options})
            return {"confirmation_id": "sync", "status": "completed"}

        monkeypatch.setattr(service, "_plex_track_watermark", watermark)
        monkeypatch.setattr(service, "preview_plex_sync", sync)
        monkeypatch.setattr(service, "execute_plex_sync", sync)
        monkeypatch.setattr(
            service._plex_playlists().__class__, "memberships", lambda _self, _paths: {}
        )
        monkeypatch.setattr(
            service, "_configured_plex", lambda **_kwargs: (service._settings(), None, None)
        )
        monkeypatch.setattr(
            "beatneat.application.duplicate_recycle.send2trash", lambda raw: Path(raw).unlink()
        )
        paths = [folder / "A.mp3", folder / "A (2).mp3"]
        plan = service.preview_duplicate_copies_removal(paths=paths)
        result = service.execute_duplicate_copies_removal(
            paths=paths, confirmation_id=str(plan["confirmation_id"])
        )
    finally:
        service.close()

    assert result["files_removed"] == 1
    assert [call["new_items_after"] for call in calls] == ["555", "555"]


def test_the_watermark_is_none_without_a_usable_plex(
    service: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert service._plex_track_watermark() is None  # Plex off

    class _Plex:
        def __init__(self, value: object) -> None:
            self.value = value

        def latest_track_rating_key(self, _key: str) -> object:
            if isinstance(self.value, Exception):
                raise self.value
            return self.value

    settings = UserSettings(plex_enabled=True, plex_library_key="1")
    for value, expected in (("9001", "9001"), ("12a", None), (None, None), (ValueError(), None)):
        monkeypatch.setattr(
            service,
            "_configured_plex",
            lambda _value=value, **_kwargs: (settings, _Plex(_value), None),
        )
        assert service._plex_track_watermark() == expected


def test_the_watermark_is_read_once_without_plex_read_retries(
    service: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Plex that does not answer at once must not delay a batch by the read retries."""

    retries: list[object] = []

    class _Once:
        def latest_track_rating_key(self, _key: str) -> str:
            return "42"

    class _Retrying:
        def with_read_retry(self, retry: object) -> _Once:
            retries.append(retry)
            return _Once()

        def latest_track_rating_key(self, _key: str) -> str:
            raise AssertionError("the retrying client is not used for the watermark")

    settings = UserSettings(plex_enabled=True, plex_library_key="1")
    monkeypatch.setattr(
        service, "_configured_plex", lambda **_kwargs: (settings, _Retrying(), None)
    )

    assert service._plex_track_watermark() == "42"
    assert retries == [None]


# -- Plex Test & Discover ----------------------------------------------------------------------


def test_the_mapping_candidates_come_from_the_configured_and_saved_roots(tmp_path: Path) -> None:
    filed = tmp_path / "Music" / "Main Library"
    backups = tmp_path / "Music" / "Device Copies"

    candidates = windows_root_candidates(("  ", str(tmp_path / "Plex root")), [filed, backups])

    assert candidates == (
        str(tmp_path / "Plex root"),
        str(filed),
        *(str(parent) for parent in filed.parents if parent.name),
        str(backups),
    )
    assert str(tmp_path / "Music") in candidates
    # No hard-coded machine folder: every candidate is on the configured roots' drive (no
    # network share, no other drive letter).
    drive = tmp_path.drive.casefold()
    assert all(Path(value).drive.casefold() == drive for value in candidates)
