"""T0867-KODI, red tests for 0c90568c2 (tests/unit/automation/). One invented album, no Kodi."""

from __future__ import annotations

import ctypes
import os
import stat
import sys
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.test_album_cover_plan import picture, saved_album
from tests.unit.automation.test_kodi_album_cover_files import (
    PowerLoss,
    _execute,
    _preview,
    _row,
    _undo,
)

from beatneat.application import plex_nfo_transactions as runner
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.automation.service import AutomationService

OLD = picture("blue")


def _stop(*_: Any, **__: Any) -> None:
    raise PowerLoss


def _save(service: AutomationService, path: Path, device: str) -> str:
    target = path.parent / "folder.jpg"
    preview = _preview(service, path, device, target.exists())
    return str(_execute(service, preview["confirmation_id"])["operation_id"])


def _cut(
    service: AutomationService,
    patch: pytest.MonkeyPatch,
    where: str,
    action: Any,
    receipt: str,
) -> None:
    """End the program after the stage was written, or after the old picture was retired."""
    with patch.context() as context:
        if where == "staged":
            write = runner._write_new

            def write_then_stop(destination: Path, data: bytes) -> Any:
                result = write(destination, data)
                if "album-cover" in destination.name:
                    raise PowerLoss
                return result

            context.setattr(runner, "_write_new", write_then_stop)
        else:
            context.setattr(runner, "_publish", _stop)
        with pytest.raises(PowerLoss):
            action(service, receipt)


def test_a_kill_while_staging_does_not_lock_the_album_for_ever(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing was changed yet, the old picture is in place. The next try must work."""
    service, path, device, data = saved_album(tmp_path)
    with closing(service):
        target = path.parent / "folder.jpg"
        target.write_bytes(OLD)
        receipt = _preview(service, path, device, True)["confirmation_id"]
        _cut(service, monkeypatch, "staged", _execute, receipt)
        recover_media_transactions(service.session_factory)
        assert target.read_bytes() == OLD
        _save(service, path, device)
        assert target.read_bytes() == data


@pytest.mark.parametrize("undo", [False, True], ids=["write", "undo"])
def test_a_music_drive_that_is_away_at_the_next_start_is_tried_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, undo: bool
) -> None:
    """Power cut in the gap without a picture; at sign-in the NAS isn't there yet."""
    service, path, device, _ = saved_album(tmp_path)
    with closing(service):
        target = path.parent / "folder.jpg"
        target.write_bytes(OLD)
        receipt = _preview(service, path, device, True)["confirmation_id"]
        if undo:
            _execute(service, receipt)
        _cut(service, monkeypatch, "retired", _undo if undo else _execute, receipt)
        assert not target.exists()
        away = path.parent.with_name("drive-away")
        path.parent.rename(away)
        recover_media_transactions(service.session_factory)  # the start without the drive
        away.rename(path.parent)
        recover_media_transactions(service.session_factory)  # the next start
        assert target.exists() and target.read_bytes() == OLD


def test_an_unsettled_receipt_offers_a_way_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After a recovery that could not finish, the person can still give the album a picture."""
    service, path, device, data = saved_album(tmp_path)
    with closing(service):
        target = path.parent / "folder.jpg"
        target.write_bytes(OLD)
        receipt = _preview(service, path, device, True)["confirmation_id"]
        _cut(service, monkeypatch, "retired", _execute, receipt)
        target.write_bytes(picture("green"))  # someone else supplied one meanwhile
        recover_media_transactions(service.session_factory)
        row = _row(service, receipt)
        assert target.read_bytes() == picture("green")
        if not row["undo_operation"]:
            _save(service, path, device)
            assert target.read_bytes() == data


windows = pytest.mark.skipif(sys.platform != "win32", reason="Windows file attributes")


def _attributes(path: Path) -> int:
    return path.stat().st_file_attributes & (
        stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM | stat.FILE_ATTRIBUTE_READONLY
    )


@windows
def test_a_read_only_picture_is_replaced_or_refused_with_the_reason(tmp_path: Path) -> None:
    """The refusal says "changed. Preview again", however often the person does that."""
    service, path, device, data = saved_album(tmp_path)
    with closing(service):
        target = path.parent / "folder.jpg"
        target.write_bytes(OLD)
        os.chmod(target, stat.S_IREAD)
        try:
            try:
                _save(service, path, device)
            except ValueError as error:
                assert "read-only" in str(error).lower()
            else:
                assert target.read_bytes() == data
        finally:
            os.chmod(target, stat.S_IWRITE)


@windows
def test_undo_restores_the_hidden_picture_of_windows_media_player_as_it_was(
    tmp_path: Path,
) -> None:
    """Media Player writes Folder.jpg with the attributes Hidden and System."""
    service, path, device, _ = saved_album(tmp_path)
    with closing(service):
        target = path.parent / "Folder.jpg"
        target.write_bytes(OLD)
        hidden = stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM
        assert ctypes.WinDLL("kernel32").SetFileAttributesW(str(target), hidden)
        receipt = _save(service, path, device)
        _undo(service, receipt)
        assert target.read_bytes() == OLD
        assert _attributes(target) == hidden
