"""Use only album picture names a player can display. Preserve other files and spellings."""

from __future__ import annotations

from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest
from tests.unit.application.test_album_cover_plan import picture, saved_album
from tests.unit.automation.test_kodi_album_cover_files import PREFIX, _execute, _preview, _undo

from beatneat.application.album_cover_plan import AlbumCoverPlan, plan_album_cover
from beatneat.application.album_cover_transactions import AlbumCoverTransactions
from beatneat.application.companion_files import CompanionFileError
from beatneat.application.plex_nfo_planning import read_sidecar_file
from beatneat.application.reviewed_cover_store import reviewed_cover_store_for


def test_typed_artist_image_destinations_offer_the_same_kodi_choice() -> None:
    from beatneat.automation.api import ArtistImagesPreviewRequest
    from beatneat.automation.interface_map import mcp_tools

    http = ArtistImagesPreviewRequest.model_json_schema()
    mcp = mcp_tools()["artwork_artist_images_preview"].parameters
    for schema in (http, mcp):
        assert set(schema["properties"]["destination"]["enum"]) == {
            "folder",
            "navidrome",
            "kodi",
            "plex",
        }


@pytest.mark.parametrize("name", ["COVER.JPG", "COVER.JPEG", "folder.jpeg", "front.jpg"])
def test_ignored_jpeg_keeps_its_name_and_bytes_after_save_and_undo(
    tmp_path: Path, name: str
) -> None:
    service, path, device, data = saved_album(tmp_path)
    with closing(service):
        ignored = path.with_name(name)
        previous = picture("blue")
        ignored.write_bytes(previous)
        identity = ignored.stat()
        expected = path.with_name("folder.jpg")
        row = service.invoke(PREFIX + "check", {"device": device})["items"][0]
        assert row["state"] == "new" and row["target"] == str(expected)
        assert "Kodi" in row["reason"] and name in row["reason"]
        assert expected.name in row["reason"]
        preview = _preview(service, path, device)
        assert preview["reason"] == row["reason"] and preview["current_picture"] is None
        assert not expected.exists()
        receipt = _execute(service, preview["confirmation_id"])
        assert expected.read_bytes() == data and ignored.read_bytes() == previous
        checked = service.invoke(PREFIX + "check", {"device": device})["items"][0]
        assert checked["state"] == "unchanged"
        _undo(service, receipt["operation_id"])
        assert not expected.exists() and ignored.read_bytes() == previous
        assert ignored.stat().st_ino == identity.st_ino
        assert ignored.stat().st_mtime_ns == identity.st_mtime_ns
        assert name in {p.name for p in path.parent.iterdir()}


def test_free_fallback_preserves_the_ignored_file_and_refuses_two_occupied_names(
    tmp_path: Path,
) -> None:
    service, path, device, data = saved_album(tmp_path)
    with closing(service):
        ignored = path.with_name("FOLDER.JPG")
        ignored.write_bytes(picture("blue"))
        identity = ignored.stat()
        target = path.with_name("cover.jpg")
        preview = _preview(service, path, device)
        assert preview["target"] == str(target)
        assert "cover.jpg" in preview["reason"] and "FOLDER.JPG" in preview["reason"]
        receipt = _execute(service, preview["confirmation_id"])
        assert target.read_bytes() == data
        _undo(service, receipt["operation_id"])
        assert not target.exists()
        other = path.with_name("COVER.JPG")
        other.write_bytes(picture("green"))
        with pytest.raises(ValueError, match=r"folder\.jpg.*cover\.jpg"):
            _preview(service, path, device, True)
        assert ignored.stat().st_ino == identity.st_ino and ignored.read_bytes() == picture("blue")
        assert other.read_bytes() == picture("green")


def test_only_exact_thumb_is_replaced_after_comparing_and_restored_by_undo(tmp_path: Path) -> None:
    service, path, device, data = saved_album(tmp_path)
    with closing(service):
        target = path.with_name("thumb.jpg")
        target.write_bytes(picture("blue"))
        with pytest.raises(ValueError):
            _preview(service, path, device)
        preview = _preview(service, path, device, True)
        assert preview["current_picture"] and preview["new_picture"]
        receipt = _execute(service, preview["confirmation_id"])
        assert target.read_bytes() == data and not path.with_name("folder.jpg").exists()
        _undo(service, receipt["operation_id"])
        assert target.read_bytes() == picture("blue")
        target.rename(path.with_name("THUMB.JPG"))
        with pytest.raises(ValueError):
            _preview(service, path, device, True)


def test_a_case_alias_appearing_after_preview_is_never_replaced(tmp_path: Path) -> None:
    service, path, device, _ = saved_album(tmp_path)
    with closing(service):
        ignored = path.with_name("COVER.JPG")
        ignored.write_bytes(picture("blue"))
        preview = _preview(service, path, device)
        obstacle = path.with_name("FOLDER.JPG")
        obstacle.write_bytes(picture("green"))
        with pytest.raises(ValueError):
            _execute(service, preview["confirmation_id"])
        assert obstacle.read_bytes() == picture("green")
        assert ignored.read_bytes() == picture("blue")
        assert "folder.jpg" not in {p.name for p in path.parent.iterdir()}


def test_old_receipt_can_still_find_an_ignored_name_but_cannot_replace_it(tmp_path: Path) -> None:
    service, path, device, _ = saved_album(tmp_path)
    with closing(service):
        plan, _ = plan_album_cover(
            service.session_factory,
            service._settings(),
            reviewed_cover_store_for(service.paths.data_dir),
            device,
            path,
        )
        ignored = path.with_name("COVER.JPG")
        previous = picture("blue")
        ignored.write_bytes(previous)
        existing, _ = read_sidecar_file(ignored, maximum_bytes=len(previous))
        earlier = replace(plan, target=ignored, existing=existing)
        receipt = AlbumCoverPlan.deserialize(earlier.serialize())
        assert receipt.current_target() == receipt.settlement_target() == existing
        runner = AlbumCoverTransactions(service.session_factory, service.paths.data_dir)
        with pytest.raises(CompanionFileError, match="Preview"):
            runner.preview(receipt, replace_existing=True)
        assert ignored.read_bytes() == previous
        assert not path.with_name("folder.jpg").exists()


def test_the_ignored_name_shown_in_the_preview_must_still_be_current(tmp_path: Path) -> None:
    service, path, device, _ = saved_album(tmp_path)
    with closing(service):
        ignored = path.with_name("COVER.JPG")
        ignored.write_bytes(picture("blue"))
        preview = _preview(service, path, device)
        changed = ignored.rename(path.with_name("folder.jpeg"))
        with pytest.raises(ValueError, match="Preview"):
            _execute(service, preview["confirmation_id"])
        assert changed.read_bytes() == picture("blue")
        assert not path.with_name("folder.jpg").exists()


def test_unknown_mixed_case_is_never_treated_as_a_visible_replacement(tmp_path: Path) -> None:
    service, path, device, _ = saved_album(tmp_path)
    with closing(service):
        selected = path.with_name("CoVeR.JPG")
        original = picture("blue")
        selected.write_bytes(original)
        with pytest.raises(ValueError, match="can't verify that Kodi shows CoVeR"):
            service.invoke(
                PREFIX + "preview", {"path": str(path), "device": device, "replace_existing": True}
            )
        assert selected.read_bytes() == original
        assert not path.with_name("folder.jpg").exists()
