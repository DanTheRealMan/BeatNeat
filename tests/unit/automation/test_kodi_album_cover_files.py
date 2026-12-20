"""Offline, approved pictures only, one file shared by all the album's readers."""

from __future__ import annotations

import base64
from contextlib import closing
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from tests.unit.application.test_album_cover_plan import picture, saved_album

from beatneat.application import plex_nfo_transactions as runner
from beatneat.application.folder_art import FolderArtAuditService
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.automation.service import AutomationService
from beatneat.db.repositories import InventoryRepository

PREFIX = "media_servers.kodi.album_covers."


def _preview(
    service: AutomationService, path: Path, device: str, replace: bool = False
) -> dict[str, Any]:
    return service.invoke(
        PREFIX + "preview",
        {"path": str(path), "device": device, "replace_existing": replace},
    )


def _execute(service: AutomationService, confirmation: str) -> dict[str, Any]:
    return service.invoke(PREFIX + "execute", {"confirmation_id": confirmation})


def _undo(service: AutomationService, receipt: str) -> dict[str, Any]:
    return service.invoke(PREFIX + "undo", {"operation_id": receipt})


def _history(service: AutomationService) -> list[Any]:
    return service.history()["album_cover_file_transactions"]


def _row(service: AutomationService, operation_id: str) -> dict[str, Any]:
    return next(
        item
        for item in service.activity_rows()["entries"]
        if item["key"] == f"album_cover_file:{operation_id}"
    )


def test_new_cover_works_offline_and_the_scan_observes_no_outside_change(tmp_path: Path) -> None:
    service, path, device, data = saved_album(tmp_path)
    with closing(service):
        original, time = path.read_bytes(), path.stat().st_mtime_ns
        target = path.parent / "folder.jpg"
        audit = service.invoke(PREFIX + "check", {"device": device})
        assert audit["items"][0]["state"] == "new"
        assert audit["items"][0]["path"] == str(path)
        assert not target.exists() and not _history(service)
        preview = _preview(service, path, device)
        assert preview["target"] == str(target) and preview["current_picture"] is None
        assert not target.exists()
        result = _execute(service, preview["confirmation_id"])
        receipt = result["operation_id"]
        assert target.read_bytes() == data
        assert "refresh" in result["message"].lower()
        assert path.read_bytes() == original and path.stat().st_mtime_ns == time
        row = _row(service, receipt)
        assert "Synthetic Source Album" in row["title"]
        assert row["undo_operation"] == PREFIX + "undo"
        assert service.activity_row_detail(row["key"])["steps"]
        with pytest.raises(ValueError):
            _execute(service, preview["confirmation_id"])

        factory = service.session_factory
        listing = FolderArtAuditService(factory, intake_folders=()).list_folder(path.parent)
        assert target in {entry.path for entry in listing.art_files}
        service.scan(roots=[path.parent])
        with factory() as session:
            indexed = InventoryRepository(session).get_by_path(path)
            assert indexed is not None and indexed.outside_change_observed_at_ns is None
        _undo(service, receipt)
        assert not target.exists() and path.read_bytes() == original
        assert _row(service, receipt)["outcome"] == "undone"
        backup = Path(service._settings().backup_directory) / "album-covers" / receipt
        assert any(p.read_bytes() == data for p in backup.glob("undo-*.jpg"))
        with pytest.raises(ValueError):
            _undo(service, receipt)


def test_replacement_has_two_pictures_exact_backup_and_drift_safe_undo(tmp_path: Path) -> None:
    service, path, device, data = saved_album(tmp_path)
    with closing(service):
        target = path.parent / "Cover.JPG"
        old = picture("blue")
        target.write_bytes(old)
        with pytest.raises(ValueError, match=r"replace|replacement"):
            _preview(service, path, device)
        assert not _history(service)
        preview = _preview(service, path, device, True)
        assert preview["target"] == str(target)
        assert (preview["existing_size_bytes"], preview["size_bytes"]) == (len(old), len(data))
        for key, source in (("current_picture", old), ("new_picture", data)):
            with (
                Image.open(BytesIO(base64.b64decode(preview[key]))) as shown,
                Image.open(BytesIO(source)) as expected,
            ):
                assert shown.convert("RGB").getpixel((0, 0)) == expected.getpixel((0, 0))
        receipt = _execute(service, preview["confirmation_id"])["operation_id"]
        backup = Path(service._settings().backup_directory) / "album-covers" / receipt
        original = backup / "original.JPG"
        assert original.read_bytes() == old and target.read_bytes() == data
        assert not (path.parent / "folder.jpg").exists()
        original.write_bytes(b"changed backup")
        with pytest.raises(ValueError):
            _undo(service, receipt)
        assert target.read_bytes() == data
        original.write_bytes(old)
        _undo(service, receipt)
        assert target.read_bytes() == old


@pytest.mark.parametrize("kind", ["JPEG", "PNG"])
def test_unchanged_or_unsupported_picture_creates_no_journal(tmp_path: Path, kind: str) -> None:
    service, path, device, data = saved_album(tmp_path, kind=kind)
    with closing(service):
        target = path.parent / "Folder.jpg"
        if kind == "JPEG":
            target.write_bytes(data)
        row = service.invoke(PREFIX + "check", {"device": device})["items"][0]
        assert row["state"] == ("unchanged" if kind == "JPEG" else "held")
        assert row["reason"]
        with pytest.raises(ValueError):
            _preview(service, path, device, True)
        assert not _history(service)
        if kind == "JPEG":
            assert target.read_bytes() == data
        else:
            assert not target.exists()


def test_preview_drift_and_undo_drift_never_replace_another_picture(tmp_path: Path) -> None:
    service, path, device, data = saved_album(tmp_path)
    with closing(service):
        target = path.parent / "folder.jpg"
        preview = _preview(service, path, device)
        other = picture("green")
        target.write_bytes(other)
        with pytest.raises(ValueError):
            _execute(service, preview["confirmation_id"])
        assert target.read_bytes() == other
        replacement = _preview(service, path, device, True)
        receipt = _execute(service, replacement["confirmation_id"])["operation_id"]
        assert target.read_bytes() == data
        target.write_bytes(other)
        with pytest.raises(ValueError):
            _undo(service, receipt)
        assert target.read_bytes() == other


class PowerLoss(BaseException):
    pass


@pytest.mark.parametrize("undo", [False, True], ids=["write", "undo"])
@pytest.mark.parametrize(
    "boundary", ["intent", "backup", "staged", "prepared", "retired", "published"]
)
def test_restart_after_each_file_boundary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, boundary: str, undo: bool
) -> None:
    service, path, device, data = saved_album(tmp_path)
    with closing(service):
        old = picture("blue")
        target = path.parent / "folder.jpg"
        target.write_bytes(old)
        original = path.read_bytes()
        preview = _preview(service, path, device, True)
        receipt = preview["confirmation_id"]
        if undo:
            _execute(service, receipt)
        write = runner._write_new
        retire = runner._retire
        publish = runner._publish_without_replace
        advance = runner.PlexNfoEventStore.advance

        def stop_after_phase(*args: Any, **kwargs: Any) -> Any:
            event = advance(*args, **kwargs)
            if (boundary == "intent" and event.phase in {"INTENT_RECORDED", "UNDO_INTENT"}) or (
                boundary == "prepared" and event.phase in {"PREPARED", "UNDO_PREPARED"}
            ):
                raise PowerLoss
            return event

        def stop_after_copy(destination: Path, contents: bytes) -> Any:
            result = write(destination, contents)
            backup = destination.parent != target.parent
            if (backup and boundary == "backup") or (not backup and boundary == "staged"):
                raise PowerLoss
            return result

        def stop_after_retire(*args: Any, **kwargs: Any) -> None:
            retire(*args, **kwargs)
            if boundary == "retired":
                raise PowerLoss

        def stop_after_publish(source: Path, destination: Path) -> None:
            publish(source, destination)
            if boundary == "published":
                raise PowerLoss

        with monkeypatch.context() as patch:
            patch.setattr(runner.PlexNfoEventStore, "advance", stop_after_phase)
            patch.setattr(runner, "_write_new", stop_after_copy)
            patch.setattr(runner, "_retire", stop_after_retire)
            patch.setattr(runner, "_publish_without_replace", stop_after_publish)
            with pytest.raises(PowerLoss):
                (_undo if undo else _execute)(service, receipt)

        assert "Synthetic Source Album" in _row(service, receipt)["title"]
        assert not target.exists() or target.read_bytes() in (old, data)
        assert recover_media_transactions(service.session_factory).album_covers_examined == 1
        assert recover_media_transactions(service.session_factory).album_covers_examined == 0
        assert target.read_bytes() in (old, data)
        if target.read_bytes() == data:
            assert _row(service, receipt)["undo_operation"] == PREFIX + "undo"
            _undo(service, receipt)
        assert target.read_bytes() == old and path.read_bytes() == original


@pytest.mark.parametrize("intruder", [True, False])
def test_interrupted_recovery_preserves_any_new_arrival_and_the_verified_backup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, intruder: bool
) -> None:
    service, path, device, _ = saved_album(tmp_path)
    with closing(service):
        target = path.parent / "Cover.JPG"
        old, other = picture("blue"), picture("green")
        target.write_bytes(old)
        receipt = _preview(service, path, device, True)["confirmation_id"]
        backup = (
            Path(service._settings().backup_directory) / "album-covers" / receipt / "original.JPG"
        )

        def stop_before_publish(*args: Any) -> None:
            raise PowerLoss

        with monkeypatch.context() as patch:
            patch.setattr(runner, "_publish", stop_before_publish)
            with pytest.raises(PowerLoss):
                _execute(service, receipt)
            assert not target.exists() and backup.read_bytes() == old
            with pytest.raises(PowerLoss):
                recover_media_transactions(service.session_factory)
        if intruder:
            target.write_bytes(other)
        assert recover_media_transactions(service.session_factory).album_covers_examined == 1
        assert target.read_bytes() == (other if intruder else old)
        assert backup.read_bytes() == old
        if intruder:
            row = _row(service, receipt)
            assert row["outcome"] == "failed"
            assert row["undo_operation"] == "history.sidecar_settlement.preview"
            assert row["undo_operation_id"] == receipt
            assert "recovery" in (row["title"] + row["detail"]).lower()
