"""A second program sharing deletion can still edit the same Windows file object."""

from __future__ import annotations

import ctypes
import os
import sys
from contextlib import closing
from ctypes import wintypes
from pathlib import Path

import pytest
from tests.unit.application.test_album_cover_plan import saved_album
from tests.unit.application.test_sidecar_settlements import OTHER
from tests.unit.automation.test_kodi_album_cover_files import _execute, _preview, _undo
from tests.unit.automation.test_review_album_cover_recovery import OLD

from beatneat.application import filesystem_safety


def _edit_if_allowed(target: Path) -> bool:
    """Try one ordinary write sharing reads, writes and deletes."""
    import msvcrt

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    )
    create.restype = wintypes.HANDLE
    write_access, share_all, open_existing = 0x40000000, 7, 3
    handle = create(str(target), write_access, share_all, None, open_existing, 0, None)
    if handle == ctypes.c_void_p(-1).value:
        assert ctypes.get_last_error() == 32  # sharing violation
        return False
    with os.fdopen(msvcrt.open_osfhandle(handle, os.O_WRONLY | os.O_BINARY), "wb") as output:
        output.write(OTHER)
        output.truncate()
        output.flush()
        os.fsync(output.fileno())
    return True


@pytest.mark.skipif(sys.platform != "win32", reason="Windows handle sharing")
@pytest.mark.parametrize("undo", [False, True], ids=["replace", "undo"])
def test_a_concurrent_edit_cannot_disappear_after_the_final_content_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, undo: bool
) -> None:
    service, track, device, approved = saved_album(tmp_path)
    with closing(service):
        target = track.parent / "folder.jpg"
        target.write_bytes(OLD)
        op = _preview(service, track, device, True)["confirmation_id"]
        if undo:
            _execute(service, op)
        original = target.stat()
        delete = filesystem_safety._mark_descriptor_for_deletion
        writes = []

        def edit_after_check(descriptor: int) -> bool:
            if os.path.samestat(os.fstat(descriptor), original):
                writes.append(_edit_if_allowed(target))
            return delete(descriptor)

        monkeypatch.setattr(filesystem_safety, "_mark_descriptor_for_deletion", edit_after_check)
        try:
            (_undo if undo else _execute)(service, op)
        except ValueError:
            assert target.read_bytes() == (OTHER if any(writes) else approved if undo else OLD)
        else:
            assert target.read_bytes() == (OLD if undo else approved)
            # A successful external write must never be discarded without a copy.
            recovery = Path(service._settings().backup_directory) / "album-covers" / op
            assert not any(writes) or any(p.read_bytes() == OTHER for p in recovery.glob("*.jpg"))
