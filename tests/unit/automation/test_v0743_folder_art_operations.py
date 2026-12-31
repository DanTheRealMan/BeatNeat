"""v0.7.43: folder-art audit, quarantine, Undo, plex.compare's folder_art_override and repair.

Example: seven Plex albums with tracks in ``Main Library\\Club Style`` all showed William
Orbit "Strange Cargos" - the folder's ``Folder.jpg``. Three of the four sampled files embed no
cover (Plex falls back to the folder image), and the William Orbit file embeds its own cover yet
Plex still shows the folder image. The Plex server here is a synthetic in-process fake.
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterator, Mapping
from pathlib import Path, PurePath, PurePosixPath
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from tests.unit.application.test_v0743_folder_art import (
    GUID,
    club_style,
    cover_image,
    single_album,
    write_track,
)

from beatneat.application.plex_integration import PlexClient
from beatneat.automation.folder_art_operations import (
    FolderArtOperations,
    invalidate_folder_art_cache,
)
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore

FOLDER_IMAGE = cover_image(1)
ORBIT_COVER = cover_image(2)


class Mapper:
    def __init__(self, root: Path) -> None:
        self.root = root

    def to_plex(self, source: Path | str) -> str:
        return "/music/" + "/".join(Path(source).relative_to(self.root).parts)

    def to_windows(self, plex_path: str) -> PurePath | None:
        parts = PurePosixPath(plex_path).parts
        return self.root.joinpath(*parts[2:]) if parts[:2] == ("/", "music") else None


class FakePlex:
    """Tracks, album posters, refreshes and poster uploads of a synthetic Plex server."""

    def __init__(self) -> None:
        self.tracks: dict[str, dict[str, str]] = {}
        self.album_thumb: dict[str, str | None] = {}
        self.images: dict[str, bytes] = {}
        self.refreshed: list[str] = []
        self.uploads: list[str] = []
        self.refresh_effect: dict[str, bytes | None] = {}
        self._counter = 0

    def add(self, key: str, *, file: str, album: str, title: str, artist: str, album_title: str):
        self.tracks[key] = {
            "file": file,
            "album": album,
            "title": title,
            "artist": artist,
            "album_title": album_title,
        }

    def set_poster(self, album: str, data: bytes | None) -> None:
        if data is None:
            self.album_thumb[album] = None
            return
        self._counter += 1
        path = f"/library/metadata/{album}/thumb/{self._counter}"
        self.images[path] = data
        self.album_thumb[album] = path

    def _item(self, key: str) -> dict[str, Any]:
        track = self.tracks[key]
        thumb = self.album_thumb.get(track["album"])
        return {
            "ratingKey": key,
            "parentRatingKey": track["album"],
            "grandparentRatingKey": "9" + track["album"],
            "title": track["title"],
            "originalTitle": track["artist"],
            "grandparentTitle": track["artist"],
            "parentTitle": track["album_title"],
            "thumb": thumb,
            "parentThumb": thumb,
            "Media": [{"Part": [{"file": track["file"]}]}],
        }

    def __call__(
        self, method: str, url: str, headers: Mapping[str, str], _t: float, _m: int
    ) -> bytes:
        parsed = urlparse(url)
        path = parsed.path
        query = parse_qs(parsed.query)
        if method == "PUT" and path.endswith("/refresh"):
            album = path.split("/")[3]
            self.refreshed.append(album)
            if album in self.refresh_effect:
                self.set_poster(album, self.refresh_effect[album])
            return b""
        if "/thumb/" in path:
            return self.images[path]
        if path.endswith("/children"):
            album = path.split("/")[3]
            keys = [key for key, track in self.tracks.items() if track["album"] == album]
        elif path.startswith("/library/metadata/"):
            keys = [key for key in path.split("/")[3].split(",") if key in self.tracks]
        elif path.endswith("/all"):
            wanted = query.get("file", [None])[0]
            keys = [key for key, track in self.tracks.items() if wanted in {None, track["file"]}]
        else:
            keys = []
        items = [self._item(key) for key in keys]
        return json.dumps(
            {
                "MediaContainer": {
                    "offset": 0,
                    "size": len(items),
                    "totalSize": len(items),
                    "Metadata": items,
                }
            }
        ).encode()

    def upload(
        self, _method: str, url: str, _headers: Mapping[str, str], _t: float, _m: int, body: bytes
    ) -> bytes:
        album = urlparse(url).path.split("/")[3]
        self.uploads.append(album)
        self.set_poster(album, body)
        return b""


@pytest.fixture(autouse=True)
def _fresh_folder_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    invalidate_folder_art_cache()
    monkeypatch.setattr(FolderArtOperations, "verify_delays_seconds", (0.0, 0.0))
    monkeypatch.setattr(FolderArtOperations, "network_path", lambda _path: True)
    monkeypatch.setattr(FolderArtOperations, "recycle", None)


def _service(tmp_path: Path) -> tuple[AutomationService, Path]:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    library = tmp_path / "Music"
    library.mkdir(parents=True, exist_ok=True)
    (tmp_path / "Recovery").mkdir()
    service.update_settings({"backup_directory": str(tmp_path / "Recovery")})
    return service, library


def _with_plex(
    service: AutomationService, library: Path, monkeypatch: pytest.MonkeyPatch, plex: FakePlex
) -> None:
    settings = UserSettings(
        plex_enabled=True,
        plex_credential_ref="keyring:synthetic",
        plex_library_key="1",
        plex_windows_root=str(library),
        plex_server_root="/music",
        backup_directory=service._settings().backup_directory,
    )
    client = PlexClient("http://127.0.0.1:32400", transport=plex, upload_transport=plex.upload)
    monkeypatch.setattr(
        service, "_configured_plex", lambda **_kwargs: (settings, client, Mapper(library))
    )


def _club_plex(library: Path, folder: Path) -> FakePlex:
    plex = FakePlex()
    rows = (
        ("1", "Dirty Vegas - Days Go By.mp3", "285797", "Days Go By", "Dirty Vegas", "Rock 2003"),
        (
            "2",
            "William Orbit - Barber's Adagio.mp3",
            "285851",
            "Days Go By",
            "William Orbit",
            "Barber's Adagio For Strings",
        ),
        (
            "3",
            "Darude - Sandstorm.mp3",
            "285781",
            "Days Go By",
            "Darude",
            "Classic Trance Nation",
        ),
    )
    plex_folder = "/music/" + "/".join(folder.relative_to(library).parts)
    for key, name, album, title, artist, album_title in rows:
        plex.add(
            key,
            file=f"{plex_folder}/{name}",
            album=album,
            title=title,
            artist=artist,
            album_title=album_title,
        )
        # Plex shows its own rendition of the folder image as every album's poster.
        plex.set_poster(album, cover_image(1, size=200))
    return plex


def _club(tmp_path: Path) -> tuple[AutomationService, Path, Path]:
    service, library = _service(tmp_path)
    folder = club_style(library)
    single_album(library)
    service.add_root(library)
    service.scan(roots=[library])
    return service, library, folder


def test_service_audit_lists_the_library_and_filters_eligible_folders(tmp_path: Path) -> None:
    service, library, folder = _club(tmp_path)
    club_style(library / "Unfiled")
    try:
        service.update_settings({"intake_folders": [str(library / "Unfiled")]})
        everything = service.audit_folder_art()
        eligible = service.audit_folder_art(classification="eligible")
        exact = service.audit_folder_art([folder / "Darude - Sandstorm.mp3"])
    finally:
        service.close()

    assert everything["mode"] == "library" and everything["read_only"] is True
    assert everything["summary"]["folders_with_art"] == 3
    assert everything["summary"]["mixed_album_folders"] == 2
    assert everything["summary"]["manual_lane_folders"] == 1
    assert everything["summary"]["eligible_folders"] == 1
    assert everything["summary"]["eligible_art_files"] == 3
    assert everything["summary"]["eligible_art_files_by_kind"] == {
        "plex_poster": 1,
        "wmp_album_art": 2,
    }
    assert [item["folder"] for item in eligible["items"]] == [str(folder)]
    item = eligible["items"][0]
    assert item["album_count"] == 3 and item["albums_without_embedded_cover"] == 2
    assert item["inventoried_track_count"] == 3
    assert exact["mode"] == "paths" and exact["count"] == 1
    assert eligible["next_action"] == "library.folder_art.quarantine.preview"


def test_quarantine_preview_execute_and_undo_through_the_service(tmp_path: Path) -> None:
    service, library, folder = _club(tmp_path)
    manual = club_style(library / "Unfiled")
    single = library / "Main Library" / "Darude - Before the Storm"
    names = sorted(path.name for path in folder.iterdir())
    try:
        service.update_settings({"intake_folders": [str(library / "Unfiled")]})
        preview = service.preview_folder_art_quarantine([folder, single, manual])
        assert preview["file_count"] == 3 and preview["folder_count"] == 1
        assert {item["reason"] for item in preview["skipped"]} == {
            "single_album_folder",
            "manual_lane",
        }
        assert {Path(member["path"]).name for member in preview["members"]} == {
            "Folder.jpg",
            "AlbumArtSmall.jpg",
            f"AlbumArt_{GUID}_Large.jpg",
        }
        assert not any(member["path"].endswith(".mp3") for member in preview["members"])
        with pytest.raises(ValueError, match="does not match"):
            service.execute_folder_art_quarantine([folder, single, manual], confirmation_id="x")

        result = service.execute_folder_art_quarantine(
            [folder, single, manual], confirmation_id=preview["confirmation_id"]
        )
        assert result["status"] == "completed" and result["moved_count"] == 3
        assert sorted(path.name for path in folder.iterdir()) == [
            "Darude - Sandstorm.mp3",
            "Dirty Vegas - Days Go By.mp3",
            "William Orbit - Barber's Adagio.mp3",
            "notes.txt",
        ]
        assert (single / "Folder.jpg").exists() and (manual / "Folder.jpg").exists()
        events = DuplicateRecoveryEventStore(service.session_factory).list_recent(limit=10)
        assert [(event.transaction_kind, event.event_type) for event in events][:2] == [
            ("library_delete", "COMPLETED"),
            ("library_delete", "STARTED"),
        ]
        assert events[0].payload["details"]["artifact"] == "folder_art"
        assert events[0].payload["source_path"] == str(folder)
        with pytest.raises(ValueError, match="nothing would be quarantined"):
            service.preview_folder_art_quarantine([folder])

        undo = service.restore_folder_art(result["batch_operation_id"])
        assert undo["status"] == "restored" and undo["restored_count"] == 3
        assert sorted(path.name for path in folder.iterdir()) == names
        with pytest.raises(ValueError, match="already restored"):
            service.restore_folder_art(result["batch_operation_id"])
        with pytest.raises(ValueError, match="Unknown completed"):
            service.restore_folder_art("f" * 32)
    finally:
        service.close()


def test_preview_names_exact_recovery_files_and_cannot_be_redirected(tmp_path: Path) -> None:
    service, _library, folder = _club(tmp_path)
    try:
        service.update_settings({"local_removal_destination": "managed_recovery"})
        first = service.preview_folder_art_quarantine([folder])
        preview = service.preview_folder_art_quarantine([folder])
        destinations = preview["recovery_paths"]
        assert set(destinations) == {member["path"] for member in preview["members"]}
        assert not set(destinations.values()).intersection(first["recovery_paths"].values())
        for source, target in destinations.items():
            assert Path(target).is_relative_to(tmp_path / "Recovery" / "folder-art-recovery")
            assert Path(target).name == Path(source).name
            assert not Path(target).parent.exists()
        assert not DuplicateRecoveryEventStore(service.session_factory).list_recent(limit=10)
        for prefix in ("../", first["confirmation_id"][:32]):
            with pytest.raises(ValueError, match="does not match"):
                service.execute_folder_art_quarantine(
                    [folder], confirmation_id=prefix + preview["confirmation_id"][32:]
                )
        assert all(Path(source).exists() for source in destinations)
        occupied = Path(next(iter(first["recovery_paths"].values())))
        occupied.parent.mkdir(parents=True)
        occupied.write_bytes(b"keep")
        with pytest.raises(ValueError, match="does not match"):
            service.execute_folder_art_quarantine(
                [folder], confirmation_id=first["confirmation_id"]
            )
        assert occupied.read_bytes() == b"keep" and all(Path(p).exists() for p in destinations)
        result = service.execute_folder_art_quarantine(
            [folder], confirmation_id=preview["confirmation_id"]
        )
        assert {
            receipt["path"]: receipt["recovery_path"]
            for operation in result["operations"]
            for receipt in operation["receipts"]
        } == destinations
        assert service.restore_folder_art(result["batch_operation_id"])["status"] == "restored"
        with pytest.raises(ValueError, match="does not match"):
            service.execute_folder_art_quarantine(
                [folder], confirmation_id=preview["confirmation_id"]
            )
    finally:
        service.close()


def test_quarantine_refuses_images_changed_after_the_preview(tmp_path: Path) -> None:
    service, _library, folder = _club(tmp_path)
    try:
        preview = service.preview_folder_art_quarantine([folder])
        (folder / "Folder.jpg").write_bytes(cover_image(8))
        with pytest.raises(ValueError, match="does not match"):
            service.execute_folder_art_quarantine(
                [folder], confirmation_id=preview["confirmation_id"]
            )
        assert (folder / "Folder.jpg").read_bytes() == cover_image(8)
    finally:
        service.close()


def test_intake_location_protects_only_its_own_tree_and_keeps_explicit_exclusions(
    tmp_path: Path,
) -> None:
    service, library, ordinary = _club(tmp_path)
    intake = library / "For Review"
    manual = club_style(intake / "New")
    decoy = club_style(library / "Elsewhere" / "For Review")
    hand_sorted = club_style(library / "Hand Sorted")
    excluded = library / "Excluded"
    excluded_album = club_style(excluded)
    try:
        # No Intake folder saved: no folder is held back, whatever its name.
        paths = [ordinary, hand_sorted]
        empty_audit = service.audit_folder_art(paths=paths)
        assert "intake_note" not in empty_audit
        assert not any(item["manual_lane"] for item in empty_audit["items"])
        empty_preview = service.preview_folder_art_quarantine(paths)
        assert "intake_note" not in empty_preview
        assert {Path(member["path"]).parent for member in empty_preview["members"]} == {
            ordinary,
            hand_sorted,
        }
        assert service._settings().intake_folders == []
        update = service.update_settings({"intake_folders": [str(library)]})
        assert any("whole library" in str(warning) for warning in update["warnings"])
        if library.drive:
            update = service.update_settings({"intake_folders": [library.anchor]})
            assert any("drive root" in str(warning) for warning in update["warnings"])
        service.update_settings({"intake_folders": [str(intake)]})
        audit = service.audit_folder_art(excluded_roots=[excluded])
        assert "intake_note" not in audit
        rows = {item["folder"]: item for item in audit["items"]}
        assert rows[str(manual)]["manual_lane"] is True
        assert rows[str(excluded_album)]["manual_lane"] is True
        assert rows[str(decoy)]["manual_lane"] is False
        assert rows[str(hand_sorted)]["manual_lane"] is False
        preview = service.preview_folder_art_quarantine(
            [ordinary, manual, excluded_album], excluded_roots=[excluded]
        )
        assert {Path(member["path"]).parent for member in preview["members"]} == {ordinary}
    finally:
        service.close()


def test_new_intake_location_invalidates_a_quarantine_confirmation(tmp_path: Path) -> None:
    service, library, folder = _club(tmp_path)
    other = club_style(library / "Other Mixes")
    image = folder / "Folder.jpg"
    original = image.read_bytes()
    try:
        targets = [folder, other]
        preview = service.preview_folder_art_quarantine(targets)
        service.update_settings({"intake_folders": [str(folder)]})
        with pytest.raises(ValueError, match="does not match"):
            service.execute_folder_art_quarantine(
                targets, confirmation_id=preview["confirmation_id"]
            )
        assert image.read_bytes() == original
        assert (other / "Folder.jpg").is_file()
        assert DuplicateRecoveryEventStore(service.session_factory).list_recent(limit=10) == ()
    finally:
        service.close()


def test_quarantine_limits_and_backup_folder_requirement(tmp_path: Path) -> None:
    service, library, folder = _club(tmp_path)
    try:
        folders = [library / f"f{index}" for index in range(256)]
        for empty in folders:
            empty.mkdir()
        selected = [*folders, folder]
        plan = service.preview_folder_art_quarantine(selected)
        assert plan["confirmation_id"] and len(plan["skipped"]) == 256
        with pytest.raises(ValueError, match="distinct"):
            service.preview_folder_art_quarantine([folder, folder])
        service.update_settings({"backup_directory": None})
        with pytest.raises(ValueError, match="recovery folder"):
            service.preview_folder_art_quarantine([folder])
    finally:
        service.close()


def test_invoke_reaches_every_folder_art_operation(tmp_path: Path) -> None:
    service, _library, folder = _club(tmp_path)
    try:
        audit = service.invoke("library.folder_art.audit", {"paths": [str(folder)]})
        preview = service.invoke(
            "library.folder_art.quarantine.preview", {"folders": [str(folder)]}
        )
        executed = service.invoke(
            "library.folder_art.quarantine.execute",
            {"folders": [str(folder)], "confirmation_id": preview["confirmation_id"]},
        )
        restored = service.invoke(
            "library.folder_art.restore", {"operation_id": executed["batch_operation_id"]}
        )
        capabilities = {item["name"]: item for item in service.capabilities()["operations"]}
    finally:
        service.close()
    assert audit["count"] == 1
    assert executed["moved_count"] == 3 and restored["restored_count"] == 3
    assert capabilities["library.folder_art.audit"]["mutates_media"] is False
    assert capabilities["library.folder_art.quarantine.execute"]["confirmation"] == "preview_id"
    assert capabilities["library.folder_art.restore"]["confirmation"] == "operation_id"
    assert capabilities["plex.folder_art.repair.execute"]["uses_network"] is True


def test_compare_reports_folder_art_override_with_and_without_an_embedded_cover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, library, folder = _club(tmp_path)
    plex = _club_plex(library, folder)
    _with_plex(service, library, monkeypatch, plex)
    tracks = sorted(folder.glob("*.mp3"))
    try:
        compared = service.compare_plex(tracks, verify_artwork_content=True)
        presence = service.compare_plex(tracks, verify_artwork_content=False)
    finally:
        service.close()

    by_name = {Path(item["source_path"]).name: item for item in compared["items"]}
    vegas = by_name["Dirty Vegas - Days Go By.mp3"]
    orbit = by_name["William Orbit - Barber's Adagio.mp3"]
    assert vegas["artwork_content_status"] == "folder_art_override"
    assert vegas["needs_cover"] is True
    assert vegas["folder_art_override"]["folder"] == str(folder)
    assert vegas["folder_art_override"]["action"] == "library.folder_art.quarantine.preview"
    assert orbit["artwork_content_status"] == "folder_art_override"
    assert orbit["needs_cover"] is False
    assert "artwork" in orbit["differences"]  # the embedded cover is uploaded by plex.sync
    assert "artwork" not in vegas["differences"]  # nothing to upload; never a deletion
    assert compared["folder_art_override_count"] == 3
    assert compared["folder_art_attention"]["folder_count"] == 1
    assert compared["folder_art_attention"]["track_count"] == 3
    # Without content verification the old presence-only semantics are unchanged.
    assert {item["artwork_content_status"] for item in presence["items"]} == {"presence_only"}
    assert presence["folder_art_attention"] is None


def test_a_single_album_folders_own_image_is_not_an_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, library = _service(tmp_path)
    folder = library / "Album"
    write_track(folder / "01.mp3", album="Rock 2003")
    write_track(folder / "02.mp3", album="Rock 2003", title="Other")
    (folder / "Folder.jpg").write_bytes(FOLDER_IMAGE)
    service.scan(roots=[library])
    plex = FakePlex()
    for key, name in (("1", "01.mp3"), ("2", "02.mp3")):
        plex.add(
            key,
            file=f"/music/Album/{name}",
            album="77",
            title="Days Go By",
            artist="Dirty Vegas",
            album_title="Rock 2003",
        )
    plex.set_poster("77", cover_image(1, size=200))
    _with_plex(service, library, monkeypatch, plex)
    try:
        compared = service.compare_plex(sorted(folder.glob("*.mp3")))
    finally:
        service.close()
    assert {item["artwork_content_status"] for item in compared["items"]} == {"presence_only"}
    assert compared["folder_art_attention"]["folder_count"] == 0


def test_plex_repair_uploads_embedded_covers_and_refreshes_the_others(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, library, folder = _club(tmp_path)
    plex = _club_plex(library, folder)
    _with_plex(service, library, monkeypatch, plex)
    try:
        before = service.preview_plex_folder_art_repair([folder])
        statuses = {album["rating_key"]: album["status"] for album in before["albums"]}
        assert statuses == {
            "285851": "upload_embedded_cover",
            "285797": "folder_art_still_in_folder",
            "285781": "folder_art_still_in_folder",
        }
        preview = service.preview_folder_art_quarantine([folder])
        service.execute_folder_art_quarantine([folder], confirmation_id=preview["confirmation_id"])

        plan = service.preview_plex_folder_art_repair([folder])
        assert plan["upload_count"] == 1 and plan["refresh_count"] == 2
        assert plan["needs_cover_count"] == 2
        assert all("folder_image_fingerprints" not in album for album in plan["albums"])
        plex.refresh_effect = {"285797": None, "285781": cover_image(7, size=200)}
        with pytest.raises(ValueError, match="does not match"):
            service.execute_plex_folder_art_repair([folder], confirmation_id="x")
        result = service.execute_plex_folder_art_repair(
            [folder], confirmation_id=plan["confirmation_id"]
        )
    finally:
        service.close()

    outcomes = {album["rating_key"]: album["outcome"] for album in result["albums"]}
    assert outcomes == {
        "285851": "uploaded_verified",
        "285797": "refreshed_no_poster",
        "285781": "refreshed_other_poster",
    }
    assert plex.uploads == ["285851"]
    assert sorted(plex.refreshed) == ["285781", "285797"]
    assert result["needs_cover_count"] == 2
    assert {album["rating_key"] for album in result["needs_cover"]} == {"285797", "285781"}
    assert result["media_files_changed"] is False


def test_plex_repair_reports_a_refresh_that_keeps_the_folder_image(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, library, folder = _club(tmp_path)
    plex = _club_plex(library, folder)
    _with_plex(service, library, monkeypatch, plex)
    try:
        preview = service.preview_folder_art_quarantine([folder])
        service.execute_folder_art_quarantine([folder], confirmation_id=preview["confirmation_id"])
        plan = service.preview_plex_folder_art_repair([folder])
        result = service.execute_plex_folder_art_repair(
            [folder], confirmation_id=plan["confirmation_id"]
        )
    finally:
        service.close()
    outcomes = {album["rating_key"]: album["outcome"] for album in result["albums"]}
    assert outcomes["285797"] == "still_folder_art"
    assert result["status"] == "attention"


def test_delayed_recheck_uploads_over_folder_art_and_reports_needed_covers() -> None:
    service = AutomationService.__new__(AutomationService)
    calls: list[tuple[str, list[str], dict[str, Any]]] = []
    items = {
        "orbit.mp3": {"artwork_content_status": "folder_art_override", "needs_cover": False},
        "vegas.mp3": {"artwork_content_status": "folder_art_override", "needs_cover": True},
        "same.mp3": {"artwork_content_status": "same_image"},
    }

    def compare_plex(paths: list[Path], **kwargs: Any) -> dict[str, Any]:
        calls.append(("compare", [str(path) for path in paths], kwargs))
        return {"items": [{"source_path": str(path), **items[str(path)]} for path in paths]}

    def preview_plex_sync(paths: list[Path], **kwargs: Any) -> dict[str, Any]:
        calls.append(("preview", [str(path) for path in paths], kwargs))
        return {"confirmation_id": "confirm"}

    def execute_plex_sync(paths: list[Path], **kwargs: Any) -> dict[str, Any]:
        calls.append(("execute", [str(path) for path in paths], kwargs))
        # Plex shows the uploaded cover afterwards (0.8.1 fetches the poster back).
        for path in paths:
            items[str(path)] = {"artwork_content_status": "same_image"}
        return {"status": "accepted"}

    service.compare_plex = compare_plex  # type: ignore[method-assign]
    service.preview_plex_sync = preview_plex_sync  # type: ignore[method-assign]
    service.execute_plex_sync = execute_plex_sync  # type: ignore[method-assign]

    result = service._plex_artwork_recheck_now([Path(name) for name in items], is_cancelled=None)

    assert result["status"] == "resynchronized"
    assert result["reverted_paths"] == ["orbit.mp3"]
    assert result["needs_cover_paths"] == ["vegas.mp3"]
    assert result["folder_art_action"] == "library.folder_art.quarantine.preview"
    execute = next(call for call in calls if call[0] == "execute")
    assert execute[1] == ["orbit.mp3"] and execute[2]["allowed_fields"] == {"artwork"}


def test_written_tracks_in_mixed_folders_are_reported_not_quarantined(tmp_path: Path) -> None:
    service, library, folder = _club(tmp_path)
    try:
        attention = service._folder_art().attention_for_paths(
            [
                folder / "Darude - Sandstorm.mp3",
                library / "Main Library" / "Darude - Before the Storm" / "01 Track.mp3",
            ]
        )
        empty = service._folder_art().attention_for_paths([])
    finally:
        service.close()
    assert attention["folder_count"] == 1 and attention["track_count"] == 1
    assert attention["folders"][0]["folder"] == str(folder)
    assert attention["folders"][0]["written_track_count"] == 1
    assert attention["action"] == "library.folder_art.quarantine.preview"
    assert "Folder Artwork" in attention["message"]
    assert (folder / "Folder.jpg").exists()
    assert empty["folder_count"] == 0 and empty["message"] is None


def test_a_folder_with_many_images_is_journaled_in_bounded_operations(tmp_path: Path) -> None:
    service, _library, folder = _club(tmp_path)
    for index in range(12):
        guid = f"{{{index:08X}-D3D1-4814-84EE-1E90AFEFAE94}}"
        for size in ("Large", "Small"):
            (folder / f"AlbumArt_{guid}_{size}.jpg").write_bytes(cover_image(10 + index))
    try:
        preview = service.preview_folder_art_quarantine([folder])
        assert preview["file_count"] == 27
        result = service.execute_folder_art_quarantine(
            [folder], confirmation_id=preview["confirmation_id"]
        )
        assert result["moved_count"] == 27
        assert [operation["moved_count"] for operation in result["operations"]] == [24, 3]
        assert not list(folder.glob("*.jpg"))
        undo = service.restore_folder_art(result["batch_operation_id"])
    finally:
        service.close()
    assert undo["restored_count"] == 27 and len(undo["restores"]) == 2
    assert len(list(folder.glob("*.jpg"))) == 27


def _finished(service: AutomationService, operation: str, arguments: dict[str, Any]) -> Any:
    run = service.submit_operation_run(operation, arguments)
    deadline = time.monotonic() + 30
    while run["status"] not in {"completed", "failed", "refused", "cancelled"}:
        assert time.monotonic() < deadline
        run = service.get_operation_run(run["run_id"], wait_seconds=1.0)
    assert run["status"] == "completed", run
    json.dumps(run["result"])  # a server sends it to the window
    return run["result"]


@pytest.fixture
def club(tmp_path: Path) -> Iterator[tuple[AutomationService, Path, Path]]:
    found = _club(tmp_path)
    yield found
    found[0].close()


def test_moving_and_bringing_back_shared_images_works_as_a_run(club: Any) -> None:
    """0.9.9: through the server the window's tools start these as runs: up to 256 folders are
    read, and one request would end while the server still works."""

    service, _library, folder = club
    folders = [str(folder)]
    planned = _finished(service, "library.folder_art.quarantine.preview", {"folders": folders})
    assert planned["members"] and (folder / "Folder.jpg").is_file()
    moved = _finished(
        service,
        "library.folder_art.quarantine.execute",
        {"folders": folders, "confirmation_id": planned["confirmation_id"]},
    )
    assert moved["moved_count"] == len(planned["members"])
    assert not (folder / "Folder.jpg").exists()
    back = _finished(
        service, "library.folder_art.restore", {"operation_id": moved["batch_operation_id"]}
    )
    assert back["blocked_count"] == 0 and (folder / "Folder.jpg").is_file()


def test_the_poster_repair_works_as_a_run(club: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    service, library, folder = club
    plex = _club_plex(library, folder)
    _with_plex(service, library, monkeypatch, plex)
    folders = [str(folder)]
    planned = _finished(service, "plex.folder_art.repair.preview", {"folders": folders})
    assert planned["upload_count"] + planned["refresh_count"] and not plex.uploads
    done = _finished(
        service,
        "plex.folder_art.repair.execute",
        {"folders": folders, "confirmation_id": planned["confirmation_id"]},
    )
    assert done["outcome_counts"]


def test_the_folder_steps_say_which_folder_they_are_at(club: Any) -> None:
    service, _library, folder = club
    told: list[tuple[int, int, str]] = []
    planned = service.preview_folder_art_quarantine([folder], progress=lambda *at: told.append(at))
    assert told and told[0][1] == 1
    moved = service.execute_folder_art_quarantine(
        [folder], confirmation_id=planned["confirmation_id"]
    )
    told.clear()
    service.restore_folder_art(moved["batch_operation_id"], progress=lambda *at: told.append(at))
    assert told == [(0, 1, folder.name)]
