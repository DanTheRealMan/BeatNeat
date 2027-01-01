"""0.7.70 (roadmap 11 and 12): cover-only writes without a candidate; discovery for values rows.

A review of the artwork workflow: ``artwork.embed`` needs a current Review
candidate, so a track whose tags were already right (48 "cover only" rows), a values row and a
track research found nothing for had its reviewed cover written by separate scripts; 404 of
1,000 reviewed pins came from outside the tool's discovery because values rows never got one, and
29 cover holds had no discovery at all. Now:

* ``artwork.cover_only.preview`` / ``.execute`` write a reviewed cover with no candidate (a
  reviewer image, a reviewed-cover store pin, or a discovered image), with every artwork rule
  (validation, backup, verification, journal, ``artwork.undo``) and scope exact or cohort;
* ``artwork.discover`` / ``discover_many`` take ``reviewer_values`` instead of a candidate and
  remember the covers for Full Auto's ``artwork_choices`` and the cover-only write;
* Full Auto writes a held track's reviewed cover without a candidate
  (``full_auto_cover_only_without_candidate``, on), and so do cover-only retries.

Synthetic sandbox (UAT seed), fake discovery and image clients; no network.
"""

from __future__ import annotations

import hashlib
import shutil
from dataclasses import fields, replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from mutagen.id3 import ID3, TALB, TIT2, TPE1, TPE2, TPOS
from tests.unit.automation.test_v0764_reviewed_cover_kept_album import (
    _CAA_URL,
    _DEEZER_URL,
    _REVIEWED,
    _Artwork,
    _image,
    _png,
    _use_artwork,
)
from tests.unit.automation.test_v0765_held_track_covers import _hold, _run, _tags_without_pictures
from tests.unit.automation.test_v0765_reviewed_cover_repair import _ImageClient, _NoDiscovery

from beatneat.application.reviewed_cover_store import reviewed_cover_store_for
from beatneat.application.scan_service import ScanService
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.media import inspect_media, read_media_embedded_front_cover
from beatneat.automation import service as automation_module
from beatneat.automation.service import AutomationService
from beatneat.db.engine import create_session_factory
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.db.reviewed_cover_retry_repository import ReviewedCoverRetryRepository
from beatneat.domain.scope import OperationScope, ScanRoot
from beatneat.providers.artwork import validate_artwork_bytes
from beatneat.providers.coverartarchive import CoverArtRelease

_SHA = hashlib.sha256(_REVIEWED).hexdigest()
_VALUES = {"album": "Values Album", "album_artist": "Values Artist", "date": "1964"}


def _add_track(seeded: Any, name: str, *, album: str, album_artist: str, title: str) -> Path:
    """A second inventoried track of the sandbox, with no identification (no candidate)."""

    target = seeded.media_directory / name
    shutil.copyfile(seeded.source_path, target)
    tags = ID3(target)
    tags.setall("TALB", [TALB(encoding=3, text=[album])])
    tags.setall("TPE2", [TPE2(encoding=3, text=[album_artist])])
    tags.setall("TPE1", [TPE1(encoding=3, text=["Values Artist"])])
    tags.setall("TIT2", [TIT2(encoding=3, text=[title])])
    tags.save(target, v2_version=3)
    from beatneat.db.engine import create_database

    engine = create_database(seeded.app_paths.database_path)
    try:
        ScanService(
            create_session_factory(engine), inspector=inspect_media, batch_size=1, progress_every=1
        ).scan(OperationScope(roots=(ScanRoot(seeded.media_directory, recursive=True),)))
    finally:
        engine.dispose()
    return target


@pytest.fixture
def seeded(tmp_path: Path) -> Any:
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0770-cover-only")
    sandbox = SimpleNamespace(**{field.name: getattr(seed, field.name) for field in fields(seed)})
    sandbox.values_track = _add_track(
        sandbox,
        "Values Artist - Values Song.mp3",
        album="Former Album",
        album_artist="Former Act",
        title="Values Song",
    )
    return sandbox


def _cover(path: Path) -> bytes | None:
    cover = read_media_embedded_front_cover(path)
    return None if cover is None else cover.data


def _tags(path: Path) -> dict[str, list[str]]:
    return _tags_without_pictures(path)


def _candidates(service: AutomationService, path: Path) -> list[Any]:
    with service.session_factory() as session:
        return IdentificationReviewRepository(session).list_current_candidates(path, limit=100)


# --- roadmap 11: the cover-only write ---------------------------------------------------------


def test_a_reviewer_url_cover_is_written_on_a_track_without_a_candidate(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    track = seeded.values_track
    before_cover, before_tags = _cover(track), _tags(track)
    client = _ImageClient({_DEEZER_URL: _REVIEWED})
    _use_artwork(monkeypatch, _NoDiscovery(Mock(), None, provider_image_clients={"deezer": client}))
    service = AutomationService.open(seeded.app_paths)
    try:
        assert _candidates(service, track) == []
        # artwork.embed needs a Review candidate; this track has none.
        with pytest.raises(ValueError, match="Review candidate"):
            service.preview_artwork_embed(track, "no-candidate", image_url=_DEEZER_URL)
        preview = service.preview_cover_only(track, image_url=_DEEZER_URL, sha256=_SHA)
        result = service.execute_cover_only(
            track, confirmation_id=preview["confirmation_id"], synchronize_plex=False
        )
        written = _cover(track)
        undo = service.undo_artwork(result["undo"]["operation_ids"][0])
        restored = _cover(track)
    finally:
        service.close()

    assert preview["cover_only"] is True and preview["candidate_id"] is None
    assert preview["context_id"].startswith("cover-only:")
    assert preview["cover_source"] == "reviewer_image"
    assert preview["scope"] == "exact" and preview["cohort_paths"] == [str(track)]
    assert preview["reviewer_image"]["kind"] == "image_url"
    assert result["cover_only"] is True and result["failed_paths"] == []
    assert written is not None and written != before_cover
    assert _tags(track) == before_tags
    assert undo["parent_operation_id"] == result["undo"]["operation_ids"][0]
    assert restored == before_cover


def test_a_reviewer_file_cover_and_its_changed_file_is_refused(
    seeded: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    track = seeded.values_track
    image = tmp_path / "front.png"
    image.write_bytes(_REVIEWED)
    service = AutomationService.open(seeded.app_paths)
    try:
        preview = service.preview_cover_only(track, image_path=str(image))
        image.write_bytes(_png("maroon"))
        with pytest.raises(ValueError):
            service.execute_cover_only(
                track, confirmation_id=preview["confirmation_id"], synchronize_plex=False
            )
    finally:
        service.close()

    assert preview["reviewer_image"]["kind"] == "image_path"
    assert preview["reviewer_image"]["sha256"] == _SHA


def test_identical_cover_is_up_to_date_unless_the_setting_is_off(
    seeded: Any, tmp_path: Path
) -> None:
    track = seeded.values_track
    image = tmp_path / "front.png"
    image.write_bytes(_png("navy", size=500))
    service = AutomationService.open(seeded.app_paths)
    try:
        first = service.preview_cover_only(track, image_path=str(image))
        service.execute_cover_only(
            track, confirmation_id=first["confirmation_id"], synchronize_plex=False
        )
        before = track.read_bytes(), track.stat().st_mtime_ns
        second = service.preview_cover_only(track, image_path=str(image))
        assert second["cohort_paths"] == []
        assert second["skipped_covers"] == [{"path": str(track), "reason": "up_to_date"}]
        assert second["confirmation_id"] is None
        assert (track.read_bytes(), track.stat().st_mtime_ns) == before

        service.update_settings({"cover_write_skip_identical": False})
        assert service.preview_cover_only(track, image_path=str(image))["cohort_paths"] == [
            str(track)
        ]
    finally:
        service.close()


def test_smaller_cover_requires_an_explicit_preview_override(seeded: Any, tmp_path: Path) -> None:
    track = seeded.values_track
    image = tmp_path / "front.png"
    image.write_bytes(_png("navy", size=500))
    service = AutomationService.open(seeded.app_paths)
    try:
        first = service.preview_cover_only(track, image_path=str(image))
        service.execute_cover_only(
            track, confirmation_id=first["confirmation_id"], synchronize_plex=False
        )
        before = track.read_bytes()
        image.write_bytes(_png("teal", size=360))
        second = service.preview_cover_only(track, image_path=str(image))
        assert second["cohort_paths"] == []
        assert second["skipped_covers"] == [
            {
                "path": str(track),
                "reason": "larger_existing",
                "width": 500,
                "height": 500,
            }
        ]
        assert track.read_bytes() == before

        override = service.preview_cover_only(
            track, image_path=str(image), replace_larger_existing=True
        )
        assert override["cohort_paths"] == [str(track)]
        assert override["confirmation_id"] != second["confirmation_id"]
        service.execute_cover_only(
            track, confirmation_id=override["confirmation_id"], synchronize_plex=False
        )
        assert _cover(track) == image.read_bytes()
    finally:
        service.close()


def test_downscaling_requires_the_confirmed_folder_original(seeded: Any, tmp_path: Path) -> None:
    album = seeded.media_directory / "Single Album"
    album.mkdir()
    track = _add_track(
        seeded,
        "Single Album/Track.mp3",
        album="Single Album",
        album_artist="Values Artist",
        title="Track",
    )
    image = tmp_path / "front.png"
    original = album / "Folder.png"
    large_cover = _png("navy", size=320)
    image.write_bytes(large_cover)
    before = track.read_bytes()

    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings({"artwork_max_dimension": 300})
        overridden = service.preview_cover_only(
            track, image_path=image, preserve_capped_original=True
        )
        assert [entry["path"] for entry in overridden["companion_images"]] == [str(original)]
        written = service.execute_cover_only(
            track, confirmation_id=overridden["confirmation_id"], synchronize_plex=False
        )
        assert original.read_bytes() == large_cover
        service.undo_artwork(written["undo"]["operation_ids"][0])
        assert track.read_bytes() == before and not original.exists()
        service.update_settings(
            {"artwork_max_dimension": 300, "artwork_preserve_capped_originals": True}
        )
        without_original = service.preview_cover_only(
            track, image_path=image, preserve_capped_original=False
        )
        assert not without_original.get("companion_images")
        create = service.preview_cover_only(track, image_path=str(image))
        assert (create["selected_width"], create["selected_height"]) == (320, 320)
        assert (create["embedded_width"], create["embedded_height"]) == (300, 300)
        assert [entry["path"] for entry in create["companion_images"]] == [str(original)]
        assert not original.exists() and track.read_bytes() == before
        created = service.execute_cover_only(
            track, confirmation_id=create["confirmation_id"], synchronize_plex=False
        )
        assert original.read_bytes() == large_cover
        assert created["companion_images"][0]["status"] == "created"
        service.undo_artwork(created["undo"]["operation_ids"][0])
        assert track.read_bytes() == before and not original.exists()

        original.write_bytes(large_cover)
        preview = service.preview_cover_only(track, image_path=str(image))
        assert preview["preserved_original"]["paths"] == [str(original)]
        original.write_bytes(b"changed")
        with pytest.raises(ValueError, match="full-size original"):
            service.execute_cover_only(
                track, confirmation_id=preview["confirmation_id"], synchronize_plex=False
            )
        assert track.read_bytes() == before

        original.write_bytes(large_cover)
        preview = service.preview_cover_only(track, image_path=str(image))
        result = service.execute_cover_only(
            track, confirmation_id=preview["confirmation_id"], synchronize_plex=False
        )
        assert result["failed_paths"] == []
        assert original.read_bytes() == large_cover
        picture = read_media_embedded_front_cover(track)
        assert picture is not None
        checked = validate_artwork_bytes(
            url=image.as_uri(), content_type=picture.mime_type, data=picture.data
        )
        assert (checked.width, checked.height) == (300, 300)
        service.undo_artwork(result["undo"]["operation_ids"][0])
        assert track.read_bytes() == before
    finally:
        service.close()


@pytest.mark.parametrize(
    "collision_timing", ["before_execute", "during_publish", "after_earlier_publish"]
)
def test_archive_back_and_numbered_discs_are_previewed_written_and_undone_as_files(
    seeded: Any,
    monkeypatch: pytest.MonkeyPatch,
    collision_timing: str,
) -> None:
    from beatneat.application import companion_creation

    album = seeded.media_directory / "Reviewed Album"
    album.mkdir()
    tracks = tuple(
        _add_track(
            seeded,
            f"Reviewed Album/Track {number}.mp3",
            album="Reviewed Album",
            album_artist="Values Artist",
            title=f"Track {number}",
        )
        for number in (1, 2)
    )
    for number, track in enumerate(tracks, start=1):
        tags = ID3(track)
        tags.setall("TPOS", [TPOS(encoding=3, text=[f"{number}/2"])])
        tags.save(track, v2_version=3)
    before = [track.read_bytes() for track in tracks]
    release_url = _CAA_URL.rsplit("/", 1)[0]
    front = replace(_image(7, _CAA_URL), provider_url=release_url)
    back = replace(
        _image(8, f"{release_url}/8.jpg"),
        types=("Back",),
        front=False,
        back=True,
        provider_url=release_url,
    )
    discs = tuple(
        replace(
            _image(10 + number, f"{release_url}/{10 + number}.jpg"),
            types=("Medium",),
            front=False,
            comment=f"Disc {number}",
            provider_url=release_url,
        )
        for number in (1, 2)
    )
    art = _Artwork((front,))
    _use_artwork(monkeypatch, art)
    release = CoverArtRelease(
        release_url.rsplit("/", 1)[-1],
        (front, back, *discs),
        datetime.now(UTC),
        True,
    )
    archive = SimpleNamespace(release=lambda _identity: release)
    monkeypatch.setattr(
        automation_module,
        "create_cover_art_archive_gateway",
        lambda *_args: archive,
    )
    values = {"album": "Reviewed Album", "album_artist": "Values Artist"}
    service = AutomationService.open(seeded.app_paths)
    try:
        service.scan(roots=[seeded.media_directory])
        assert service.get_settings()["artwork_save_back_cover"] is False
        assert service.get_settings()["artwork_save_disc_images"] is False
        service.update_settings(
            {
                "online_lookup_enabled": True,
                "artwork_save_back_cover": True,
                "artwork_save_disc_images": True,
            }
        )
        service.discover_artwork(tracks[0], reviewer_values=values)
        preview = service.preview_cover_only(tracks[0], provider_key="coverartarchive", image_id=7)
        expected = {album / name for name in ("back.png", "disc1.png", "disc2.png")}
        assert {Path(item["path"]) for item in preview["companion_images"]} == expected
        assert all(not path.exists() for path in expected)

        collision = album / (
            "back.jpg" if collision_timing == "after_earlier_publish" else "disc2.jpg"
        )
        with monkeypatch.context() as race:
            if collision_timing == "before_execute":
                collision.write_bytes(b"existing image")
            else:
                publish = companion_creation._publish_without_replace

                def publish_with_late_competitor(staged: Path, target: Path) -> None:
                    if target.name == "disc2.png":
                        collision.write_bytes(b"existing image")
                    publish(staged, target)

                race.setattr(
                    companion_creation, "_publish_without_replace", publish_with_late_competitor
                )
            with pytest.raises(ValueError, match="already exists"):
                service.execute_cover_only(
                    tracks[0],
                    confirmation_id=preview["confirmation_id"],
                    synchronize_plex=False,
                )
        assert collision.read_bytes() == b"existing image"
        assert [track.read_bytes() for track in tracks] == before
        assert all(not path.exists() for path in expected)
        collision.unlink()

        preview = service.preview_cover_only(tracks[0], provider_key="coverartarchive", image_id=7)
        result = service.execute_cover_only(
            tracks[0],
            confirmation_id=preview["confirmation_id"],
            synchronize_plex=False,
        )
        assert {item["status"] for item in result["companion_images"]} == {"created"}
        assert all(path.read_bytes() == _REVIEWED for path in expected)
        assert len(ID3(tracks[0]).getall("APIC")) == 1
        assert tracks[1].read_bytes() == before[1]
        service.undo_artwork(result["undo"]["operation_ids"][0])
        assert all(not path.exists() for path in expected)
        assert [track.read_bytes() for track in tracks] == before
    finally:
        service.close()


def test_a_pin_alone_is_answered_by_the_reviewed_cover_store(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    track = seeded.values_track
    store = reviewed_cover_store_for(seeded.app_paths.data_dir)
    store.put(
        validate_artwork_bytes(
            url=_DEEZER_URL, content_type="image/png", data=_REVIEWED, final_url=_DEEZER_URL
        ),
        pins=(_SHA,),
        provider_key="deezer",
        source_url=_DEEZER_URL,
    )
    # The provider no longer serves the cover at all.
    client = _ImageClient({})
    _use_artwork(monkeypatch, _NoDiscovery(Mock(), None, provider_image_clients={"deezer": client}))
    service = AutomationService.open(seeded.app_paths)
    try:
        preview = service.preview_cover_only(track, sha256=_SHA)
        result = service.execute_cover_only(
            track, confirmation_id=preview["confirmation_id"], synchronize_plex=False
        )
    finally:
        service.close()

    assert preview["cover_source"] == "reviewed_cover_store"
    assert preview["reviewed_cover_from_store"] is True
    assert client.requests == []
    assert result["cohort_count"] == 1 and _cover(track) is not None


def test_a_pin_the_store_does_not_keep_is_refused(seeded: Any) -> None:
    service = AutomationService.open(seeded.app_paths)
    try:
        with pytest.raises(ValueError, match="reviewed-cover store keeps no cover"):
            service.preview_cover_only(seeded.values_track, sha256="ab" * 32)
        with pytest.raises(ValueError, match="Name the cover"):
            service.preview_cover_only(seeded.values_track)
    finally:
        service.close()


def test_the_two_plans_are_not_interchangeable(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _ImageClient({_DEEZER_URL: _REVIEWED})
    _use_artwork(monkeypatch, _NoDiscovery(Mock(), None, provider_image_clients={"deezer": client}))
    service = AutomationService.open(seeded.app_paths)
    try:
        cover_only = service.preview_cover_only(
            seeded.values_track, image_url=_DEEZER_URL, sha256=_SHA
        )
        with pytest.raises(ValueError, match="does not match"):
            service.execute_artwork_embed(
                seeded.values_track,
                cover_only["context_id"],
                image_url=_DEEZER_URL,
                sha256=_SHA,
                confirmation_id=cover_only["confirmation_id"],
                scope="exact",
            )
        embed = service.preview_artwork_embed(
            seeded.source_path,
            seeded.candidate_id,
            image_url=_DEEZER_URL,
            sha256=_SHA,
            scope="exact",
        )
        with pytest.raises(ValueError, match="cover_only preview"):
            service.execute_cover_only(seeded.source_path, confirmation_id=embed["confirmation_id"])
        # Another file never takes the plan either.
        with pytest.raises(ValueError, match="cover_only preview"):
            service.execute_cover_only(
                seeded.source_path, confirmation_id=cover_only["confirmation_id"]
            )
    finally:
        service.close()


def test_cohort_scope_binds_the_files_tagged_with_the_album_only(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    sibling = _add_track(
        seeded,
        "Values Artist - Second Song.mp3",
        album="Former Album",
        album_artist="Former Act",
        title="Second Song",
    )
    client = _ImageClient({_DEEZER_URL: _REVIEWED})
    _use_artwork(monkeypatch, _NoDiscovery(Mock(), None, provider_image_clients={"deezer": client}))
    service = AutomationService.open(seeded.app_paths)
    try:
        cohort = service.preview_cover_only(
            seeded.values_track, image_url=_DEEZER_URL, sha256=_SHA, scope="cohort"
        )
        # The reviewer's album is not what the tags name yet: only the file.
        narrowed = service.preview_cover_only(
            seeded.values_track,
            image_url=_DEEZER_URL,
            sha256=_SHA,
            scope="cohort",
            reviewer_values=_VALUES,
        )
    finally:
        service.close()

    assert cohort["scope"] == "cohort"
    assert sorted(cohort["cohort_paths"]) == sorted(
        str(path.resolve()) for path in (seeded.values_track, sibling)
    )
    assert str(seeded.source_path.resolve()) not in cohort["cohort_paths"]
    assert narrowed["cohort_paths"] == [str(seeded.values_track.resolve())]
    assert narrowed["cohort_shareable"] is False
    assert "not the album this file's tags name" in narrowed["cohort_scope_reason"]
    assert narrowed["reviewer_values"]["album"] == "Values Album"


# --- roadmap 12: discovery for values rows ----------------------------------------------------


class _ValuesArtwork(_Artwork):
    """Offers the given images and records each discovery's keywords."""

    def __init__(self, offered: tuple[Any, ...]) -> None:
        super().__init__(offered)
        self.calls: list[dict[str, Any]] = []

    def discover(self, release_id: str | None, **kwargs: Any) -> Any:
        self.calls.append({"release_id": release_id, **kwargs})
        return super().discover(release_id, **kwargs)


def test_values_are_discovered_without_a_candidate_and_the_cover_written(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    track = seeded.values_track
    artwork = _ValuesArtwork((_image(7, _CAA_URL),))
    _use_artwork(monkeypatch, artwork)
    service = AutomationService.open(seeded.app_paths)
    try:
        discovery = service.discover_artwork(track, reviewer_values=_VALUES)
        preview = service.preview_cover_only(track, provider_key="coverartarchive", image_id=7)
        result = service.execute_cover_only(
            track, confirmation_id=preview["confirmation_id"], synchronize_plex=False
        )
        with pytest.raises(ValueError, match="Choose either the Review candidate or the album"):
            service.discover_artwork(track)
        with pytest.raises(ValueError, match="Choose either the Review candidate or the album"):
            service.discover_artwork(track, "candidate", reviewer_values=_VALUES)
        with pytest.raises(ValueError, match="needs the reviewer's album"):
            service.discover_artwork(track, reviewer_values={"album_artist": "X"})
        with pytest.raises(ValueError, match="date"):
            service.discover_artwork(track, reviewer_values={"album": "X", "date": "1964-1"})
    finally:
        service.close()

    (call,) = artwork.calls
    assert call["release_id"] is None and call["reviewer_album"] is True
    assert (call["album"], call["album_artist"], call["artist"], call["title"]) == (
        "Values Album",
        "Values Artist",
        "Values Artist",
        "Values Song",
    )
    assert call["release_date"] == "1964" and call["source_path"] == track
    assert discovery["context_id"].startswith("reviewer-values:")
    assert discovery["reviewer_values"] == {
        "album": "Values Album",
        "album_artist": "Values Artist",
        "artist": "Values Artist",
        "title": "Values Song",
        "date": "1964",
    }
    assert [item["image"]["image_id"] for item in discovery["candidates"]] == [7]
    assert preview["cover_source"] == "values_discovery"
    assert result["failed_paths"] == [] and _cover(track) is not None


def test_a_cover_only_preview_runs_the_values_discovery_itself(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    artwork = _ValuesArtwork((_image(7, _CAA_URL),))
    _use_artwork(monkeypatch, artwork)
    service = AutomationService.open(seeded.app_paths)
    try:
        preview = service.preview_cover_only(
            seeded.values_track,
            provider_key="coverartarchive",
            image_id=7,
            reviewer_values=_VALUES,
        )
        with pytest.raises(ValueError, match="was not found"):
            service.preview_cover_only(
                seeded.values_track, provider_key="coverartarchive", image_id=8
            )
    finally:
        service.close()

    assert preview["cover_source"] == "fresh_values_discovery"
    # The second preview names no reviewer values: nothing is searched again.
    assert len(artwork.calls) == 1


def test_discover_many_takes_reviewer_values_items(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    artwork = _ValuesArtwork((_image(7, _CAA_URL),))
    _use_artwork(monkeypatch, artwork)
    service = AutomationService.open(seeded.app_paths)
    try:
        result = service.invoke(
            "artwork.discover_many",
            {
                "items": [
                    {"path": str(seeded.values_track), "reviewer_values": _VALUES},
                    {"path": str(seeded.source_path), "candidate_id": seeded.candidate_id},
                ]
            },
        )
        with pytest.raises(ValueError, match="Choose either a Review candidate"):
            service.invoke(
                "artwork.discover_many",
                {
                    "items": [
                        {
                            "path": str(seeded.values_track),
                            "candidate_id": "x",
                            "reviewer_values": _VALUES,
                        }
                    ]
                },
            )
    finally:
        service.close()

    values_item, candidate_item = result["items"]
    assert values_item["reviewer_values"] == _VALUES and "candidate_id" not in values_item
    assert values_item["discovery"]["context_id"].startswith("reviewer-values:")
    assert candidate_item["candidate_id"] == seeded.candidate_id
    assert result["error_count"] == 0


def test_full_auto_resolves_a_reviewed_cover_from_the_values_discovery(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A values row: discovered by its values at pre-review, approved with its values, then
    written by Full Auto with the reviewed choice found in the values discovery."""

    track = seeded.source_path
    artwork = _ValuesArtwork((_image(7, _CAA_URL),))
    _use_artwork(monkeypatch, artwork)
    service = AutomationService.open(seeded.app_paths)
    try:
        service.discover_artwork(track, reviewer_values=_VALUES)
        # Later discoveries (the approved values' candidate) no longer offer it.
        artwork.offered = ()
        service.approve_values(
            track,
            album="Values Album",
            album_artist="Values Artist",
            date="1964",
            evidence_note="The reviewer's album.",
        )
        run = _run(service, seeded, monkeypatch, {"provider_key": "coverartarchive", "image_id": 7})
    finally:
        service.close()

    item = run["item"]
    assert item["artwork_embedded"] is True, item["warnings"]
    assert item["artwork_choice_source"] == "values_discovery"


# --- roadmap 11 in Full Auto and the cover retries ---------------------------------------------


def _no_candidates(monkeypatch: pytest.MonkeyPatch) -> None:
    original = IdentificationReviewRepository.list_current_candidates

    def no_candidates(self: Any, source: Path, *, limit: int = 100) -> list[Any]:
        if limit == 100:  # the held cover's lookup (the preview asks with its own limits)
            return []
        return original(self, source, limit=limit)

    monkeypatch.setattr(IdentificationReviewRepository, "list_current_candidates", no_candidates)


def test_full_auto_writes_a_held_tracks_cover_without_a_candidate(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    before_tags = _tags(seeded.source_path)
    client = _ImageClient({_DEEZER_URL: _REVIEWED})
    _use_artwork(monkeypatch, _NoDiscovery(Mock(), None, provider_image_clients={"deezer": client}))
    service = AutomationService.open(seeded.app_paths)
    try:
        _hold(service, monkeypatch, "unresolved_after_complete_research")
        _no_candidates(monkeypatch)
        run = _run(service, seeded, monkeypatch, {"image_url": _DEEZER_URL, "sha256": _SHA})
    finally:
        service.close()

    item = run["item"]
    assert run["preview"]["preview"]["settings"]["full_auto_cover_only_without_candidate"] is True
    assert item["artwork_embedded_on_hold"] is True, item["warnings"]
    assert item["artwork_cover_only_without_candidate"] is True
    assert "artwork_on_hold_exclusion" not in item
    assert any("embedded as a cover-only write" in warning for warning in item["warnings"])
    assert _tags(seeded.source_path) == before_tags


def test_with_the_setting_off_a_track_without_a_candidate_is_excluded_as_before(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = seeded.source_path.read_bytes()
    client = _ImageClient({_DEEZER_URL: _REVIEWED})
    _use_artwork(monkeypatch, _NoDiscovery(Mock(), None, provider_image_clients={"deezer": client}))
    service = AutomationService.open(seeded.app_paths)
    try:
        _hold(service, monkeypatch, "unresolved_after_complete_research")
        _no_candidates(monkeypatch)
        run = _run(
            service,
            seeded,
            monkeypatch,
            {"image_url": _DEEZER_URL, "sha256": _SHA},
            full_auto_cover_only_without_candidate=False,
        )
    finally:
        service.close()

    assert run["item"]["artwork_on_hold_exclusion"] == "no_review_candidate"
    assert seeded.source_path.read_bytes() == before


def test_a_cover_retry_of_a_file_without_a_candidate_is_written(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    track = seeded.values_track
    client = _ImageClient({_DEEZER_URL: _REVIEWED})
    _use_artwork(monkeypatch, _NoDiscovery(Mock(), None, provider_image_clients={"deezer": client}))
    service = AutomationService.open(seeded.app_paths)
    try:
        with service.session_factory.begin() as session:
            ReviewedCoverRetryRepository(session).record(
                path=track,
                source_path=track,
                choice={"image_url": _DEEZER_URL, "provider_key": "deezer", "sha256": _SHA},
                candidate_id=None,
                reason="provider_error",
                message="The provider did not answer.",
                album="Former Album",
            )
        preview = service.preview_cover_retries()
        result = service.execute_cover_retries(
            confirmation_id=preview["confirmation_id"], synchronize_plex=False
        )
    finally:
        service.close()

    assert preview["ready_count"] == 1
    (item,) = result["items"]
    assert item["status"] == "embedded", item
    assert item["cover_only"] is True
    assert result["remaining_count"] == 0
    assert item["selection_reason"] == preview["items"][0]["selection_reason"] == "manual"
    assert item["release_id"] == preview["items"][0]["release_id"]
    assert item["payload_sha256"] == _SHA


def test_a_collection_like_album_shares_no_cover_with_cohort_scope(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = _add_track(
        seeded, "Hits One.mp3", album="Greatest Hits", album_artist="Hits Act", title="One"
    )
    _add_track(seeded, "Hits Two.mp3", album="Greatest Hits", album_artist="Hits Act", title="Two")
    client = _ImageClient({_DEEZER_URL: _REVIEWED})
    _use_artwork(monkeypatch, _NoDiscovery(Mock(), None, provider_image_clients={"deezer": client}))
    service = AutomationService.open(seeded.app_paths)
    try:
        preview = service.preview_cover_only(
            first, image_url=_DEEZER_URL, sha256=_SHA, scope="cohort"
        )
    finally:
        service.close()

    assert preview["cohort_paths"] == [str(first.resolve())]
    assert preview["cohort_shareable"] is False
    assert "collection-like" in preview["cohort_scope_reason"]


def test_cover_policy_locks_a_track_and_refuses_stale_confirmation(
    seeded: Any, tmp_path: Path
) -> None:
    track = seeded.values_track
    image = tmp_path / "front.png"
    image.write_bytes(_REVIEWED)
    original = track.read_bytes()
    service = AutomationService.open(seeded.app_paths)
    try:
        ready = service.preview_cover_only(track, image_path=image)
        service.update_settings({"field_policy_cover": "never_change"})
        with pytest.raises(ValueError, match="Cover kept by your field policy"):
            service.execute_cover_only(
                track, confirmation_id=ready["confirmation_id"], synchronize_plex=False
            )
        locked = service.preview_cover_only(track, image_path=image)
        assert locked["confirmation_id"] is None
        assert locked["skipped_covers"] == [
            {
                "path": str(track),
                "reason": "field_policy",
                "message": "Cover kept by your field policy (Never change).",
            }
        ]
        assert track.read_bytes() == original
    finally:
        service.close()


def test_cover_preview_narrows_to_checked_album_paths(seeded: Any, tmp_path: Path) -> None:
    track = seeded.values_track
    sibling = _add_track(
        seeded,
        "Sibling.mp3",
        album="Former Album",
        album_artist="Former Act",
        title="Sibling",
    )
    image = tmp_path / "front.png"
    image.write_bytes(_REVIEWED)
    service = AutomationService.open(seeded.app_paths)
    try:
        preview = service.preview_cover_only(
            track, image_path=image, scope="cohort", paths=(track,)
        )
        assert preview["cohort_paths"] == [str(track)]
        preview = service.preview_cover_only(
            track, image_path=image, scope="cohort", paths=(track, sibling)
        )
        assert set(preview["cohort_paths"]) == {str(track), str(sibling)}
        with pytest.raises(ValueError, match="same album"):
            service.preview_cover_only(
                track,
                image_path=image,
                scope="cohort",
                paths=(track, seeded.source_path),
            )
        omitted = service.preview_cover_only(
            track, image_path=image, scope="cohort", paths=(sibling,)
        )
        assert omitted["cohort_paths"] == [str(sibling)]
        sibling_before = sibling.read_bytes()
        track.write_bytes(track.read_bytes() + b"changed")
        with pytest.raises(ValueError, match="anchor changed"):
            service.execute_cover_only(
                track, confirmation_id=omitted["confirmation_id"], synchronize_plex=False
            )
        assert sibling.read_bytes() == sibling_before
    finally:
        service.close()


def test_jpeg_folder_option_is_previewed_and_undoable(seeded: Any, tmp_path: Path) -> None:
    album = seeded.media_directory / "Another Album"
    album.mkdir()
    track = _add_track(
        seeded,
        "Another Album/Track.mp3",
        album="Another Album",
        album_artist="Values Artist",
        title="Track",
    )
    image = tmp_path / "front.png"
    original = track.read_bytes()
    image.write_bytes(_png("navy", size=320))
    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings(
            {"artwork_max_dimension": 300, "artwork_folder_image_format": "jpeg"}
        )
        preview = service.preview_cover_only(track, image_path=image, preserve_capped_original=True)
        (companion,) = preview["companion_images"]
        folder_image = album / "Folder.jpg"
        assert companion["path"] == str(folder_image)
        assert (companion["width"], companion["height"]) == (320, 320)
        assert not folder_image.exists()
        service.update_settings({"artwork_folder_image_format": "original"})
        with pytest.raises(ValueError, match="Folder image format changed"):
            service.execute_cover_only(
                track, confirmation_id=preview["confirmation_id"], synchronize_plex=False
            )
        assert not folder_image.exists() and track.read_bytes() == original
        service.update_settings({"artwork_folder_image_format": "jpeg"})
        preview = service.preview_cover_only(track, image_path=image, preserve_capped_original=True)
        result = service.execute_cover_only(
            track, confirmation_id=preview["confirmation_id"], synchronize_plex=False
        )
        prepared = folder_image.read_bytes()
        assert len(prepared) == companion["size_bytes"]
        assert hashlib.sha256(prepared).hexdigest() == companion["sha256"]
        validated = validate_artwork_bytes(
            url=folder_image.as_uri(), content_type="image/jpeg", data=prepared
        )
        assert (validated.width, validated.height) == (320, 320)
        service.undo_artwork(result["undo"]["operation_ids"][0])
        assert track.read_bytes() == original and not folder_image.exists()
    finally:
        service.close()
