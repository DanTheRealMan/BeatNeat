"""A local album picture is a companion file, never an edit to the audio it belongs to."""

from __future__ import annotations

import os
from contextlib import closing
from hashlib import sha256
from pathlib import Path, PureWindowsPath

import pytest
from tests.unit.application.test_album_cover_plan import _IMAGE, picture, saved_album
from tests.unit.application.test_v0743_folder_art import write_track
from tests.unit.automation.test_v0861_repair_on_apply import _candidate

from beatneat.application.metadata_mutation import (
    build_collision_safe_mutation_manifest,
    capture_source_identity,
)
from beatneat.application.saved_covers import save_approved_cover
from beatneat.audio.id3_writer import ManagedID3Values
from beatneat.audio.media import inspect_media
from beatneat.automation.service import AutomationService
from beatneat.db.repositories import InventoryRepository
from beatneat.providers.artwork import validate_artwork_bytes
from beatneat.providers.local_artwork import LocalArtworkGateway, LocalArtworkImageClient
from beatneat.ui.review_items import apply_change_rows
from beatneat.ui.tool_adapters_folder_art import FolderArtworkTool

_PREFIX = "media_servers.kodi.album_covers."
_ARTIST = "Synthetic Artist"
_ALBUM = "Synthetic Repairs"


def _review_companion(
    path: Path, backup: Path, decision: str, target: Path, expected: bytes | None
) -> None:
    """Use the same preview planner and confirmation rows as Review Apply, without moving audio."""
    proposed = build_collision_safe_mutation_manifest(
        decision_id=decision,
        source=capture_source_identity(path),
        library_root=path.parent.parent,
        target_relative_path=PureWindowsPath("Moved", path.name),
        managed_values=ManagedID3Values(
            title="Track",
            artist=_ARTIST,
            album_artist=_ARTIST,
            album=_ALBUM,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            date=None,
            genre=None,
        ),
        backup_root=backup,
        carry_companions=True,
        allow_folder_companions=True,
        intake_folders=(),
    )
    assert proposed.path_change_hold is None
    manifest = proposed.manifest
    rows = apply_change_rows(path.name, inspect_media(path).metadata, manifest)
    companions = [row for row in rows if row.kind == "companions"]
    if expected is None:
        assert not companions and not manifest.companions
        return
    (move,) = manifest.companions
    assert move.shared_folder and move.source.sha256_hex == sha256(expected).hexdigest()
    (row,) = companions
    assert row.before == str(target)
    assert row.after == str(manifest.target_path.with_name(target.name))


def _rescan(service: AutomationService, path: Path, target: Path) -> int | None:
    service.scan(roots=[path.parent.parent])
    with service.session_factory() as session:
        inventory = InventoryRepository(session)
        assert inventory.get_by_path(target) is None
        track = inventory.get_by_path(path)
        assert track is not None
        return track.outside_change_observed_at_ns


@pytest.mark.parametrize("filename", ["folder.jpg", "Cover.JPG"])
def test_library_and_review_reread_the_picture_after_write_and_undo(
    tmp_path: Path, filename: str
) -> None:
    service, seed, device, data = saved_album(tmp_path)
    with closing(service):
        # Review trusts a folder picture only when the directory identifies the album.
        path = write_track(
            seed.parent / _ALBUM / "Track.mp3",
            artist=_ARTIST,
            album_artist=_ARTIST,
            album=_ALBUM,
            title="Track",
        )
        service.scan(selected_files=[path])
        candidate = _candidate(service, path, "Track")
        with service.session_factory.begin() as session:
            decision = save_approved_cover(
                session,
                path=path,
                candidate_id=candidate,
                image=_IMAGE,
                payload=validate_artwork_bytes(
                    url=_IMAGE.image_url, data=data, content_type="image/jpeg"
                ),
            )
        target = path.with_name(filename)
        old = None if filename == "folder.jpg" else picture("blue")
        if old is not None:
            target.write_bytes(old)
        original = capture_source_identity(path)
        backup = Path(service._settings().backup_directory)
        library = FolderArtworkTool()
        gateway, images = LocalArtworkGateway(), LocalArtworkImageClient()

        def check(expected: bytes | None) -> None:
            # Read before rescanning. A picture write must not need an audio refresh.
            audit = library.audit(
                service,
                lambda *_: None,
                lambda: False,
                query={"folder": str(path.parent), "recursive": False, "refresh": True},
            )
            (row,) = audit.rows
            choices = [item for item in row.payload.candidates if item.kind == "file"]
            offers = gateway.search_context(
                source_path=path, artist=_ARTIST, album=_ALBUM, title="Track"
            )
            if expected is None:
                assert not choices and not offers
            else:
                (shown,) = choices
                assert str(shown.path) == str(target)
                assert shown.digest == sha256(expected).hexdigest()
                (offered,) = offers
                assert offered.image_url == target.as_uri()
                assert images.fetch(offered.image_url, maximum_bytes=25_000_000).data == expected
            _review_companion(path, backup, decision, target, expected)
            assert capture_source_identity(path) == original
            assert _rescan(service, path, target) is None

        check(old)
        preview = service.invoke(
            _PREFIX + "preview",
            {"path": str(path), "device": device, "replace_existing": old is not None},
        )
        receipt = service.invoke(
            _PREFIX + "execute", {"confirmation_id": preview["confirmation_id"]}
        )
        check(data)
        service.invoke(_PREFIX + "undo", {"operation_id": receipt["operation_id"]})
        check(old)

        # An actual change to the track must still trigger the outside-change indicator.
        os.utime(path, ns=(path.stat().st_atime_ns, original.modified_time_ns + 2_000_000_000))
        assert _rescan(service, path, target) is not None
