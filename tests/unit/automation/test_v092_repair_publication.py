"""A repair can put the song back by the method it checked before taking it aside."""

from __future__ import annotations

import errno
import hashlib
import os
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation import audio_trim_support, repair_bench

from beatneat.application import exact_files, filename_rename
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.automation import media_repairs
from beatneat.automation import recovery_transaction as recovery
from beatneat.filesystem import no_replace

fingerprints = audio_trim_support.fingerprints


class _Drive:
    """Simulate only the publication primitive. Leave pathlib and the test runner alone."""

    name = "posix"

    def __getattr__(self, name: str) -> Any:
        return getattr(os, name)


def _unsupported(*args: object, **kwargs: object) -> None:
    raise OSError(errno.EINVAL, "exclusive rename not supported")


def _posix(monkeypatch: pytest.MonkeyPatch) -> _Drive:
    drive = _Drive()
    for module in (recovery, exact_files, filename_rename):
        monkeypatch.setattr(module, "os", drive)
    monkeypatch.setattr(no_replace, "move_posix", _unsupported)
    return drive


@pytest.mark.parametrize("kind", repair_bench.KINDS)
def test_link_only_drive_can_repair_restart_and_undo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    with repair_bench.opened(kind, tmp_path, monkeypatch) as bench:
        _posix(monkeypatch)
        result = bench.repair()
        assert bench.song.is_file(), result
        assert result["state"] in {"REPAIRED", "CONVERTED"}, result
        repaired = bench.song.read_bytes()
        assert repaired != bench.original
        for _ in range(2):
            recover_media_transactions(bench.service.session_factory)
            assert bench.song.read_bytes() == repaired
        assert bench.undo()["state"] == "UNDONE"
        assert bench.song.read_bytes() == bench.original


def test_undo_rechecks_link_support_before_the_song_leaves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with repair_bench.opened("header", tmp_path, monkeypatch) as bench:
        assert bench.repair()["state"] == "REPAIRED"
        repaired = bench.song.read_bytes()
        drive = _posix(monkeypatch)
        monkeypatch.setattr(drive, "link", _unsupported)
        monkeypatch.setattr(media_repairs, "take_off", lambda swap: pytest.fail("song left"))
        result = bench.undo()
        assert result["state"] == "UNDO_FAILED"
        assert "without the risk of replacing" in result["error"]
        assert bench.song.read_bytes() == repaired


def _swap(root: Path) -> recovery.Swap:
    original, incoming = root / "track.mp3", root / "incoming"
    original.write_bytes(b"old")
    incoming.write_bytes(b"new")
    return recovery.Swap(
        original,
        hashlib.sha256(b"old").hexdigest(),
        hashlib.sha256(b"new").hexdigest(),
        incoming,
        root / "original",
    )


@pytest.mark.parametrize("restore", [False, True])
def test_drive_with_no_file_ids_can_publish_or_restore(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, restore: bool
) -> None:
    swap = _swap(tmp_path)
    drive = _posix(monkeypatch)

    def without_id(fd: int) -> os.stat_result:
        info = os.fstat(fd)
        values = list(info)
        values[1] = 0
        fields = {k: getattr(info, k) for k in dir(info) if k.startswith("st_")}
        return os.stat_result(values, {**fields, "st_ino": 0})

    monkeypatch.setattr(drive, "fstat", without_id)
    assert swap.incoming is not None
    recovery.require_publication_without_replace(swap.incoming)
    recovery.take_off(swap)
    if restore:
        recovery.give_back(swap)
    else:
        recovery.put_in_place(swap)
    assert swap.place.read_bytes() == (b"old" if restore else b"new")


def test_external_save_sharing_deletes_is_returned_even_while_open_for_writing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    swap = _swap(tmp_path)
    swap.place.write_bytes(b"saved by the listener")

    # The program shares deletes, so an ordinary rename succeeds. It still has a
    # writer open, so a second handle denying writes would fail on Windows.
    def sharing_violation(path: Path, **kwargs: object) -> int:
        raise PermissionError(errno.EACCES, "sharing violation", str(path))

    monkeypatch.setattr(exact_files.safety, "open_for_change", sharing_violation)
    with pytest.raises(recovery.SongChanged):
        recovery.take_off(swap)
    assert swap.place.read_bytes() == b"saved by the listener"


def test_busy_message_names_a_path_argument(tmp_path: Path) -> None:
    song = tmp_path / "Track 1.mp3"
    message = recovery.words(PermissionError(errno.EACCES, "in use", song))
    assert str(song) in message and "open in another program" in message


@pytest.mark.parametrize("replace", ["hidden", "place"])
def test_link_publication_keeps_both_names_if_one_changed_during_publication(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, replace: str
) -> None:
    swap = _swap(tmp_path)
    drive = _posix(monkeypatch)
    recovery.take_off(swap)
    hidden = swap.aside
    assert hidden is not None
    changed = swap.place if replace == "place" else hidden
    other = hidden if replace == "place" else swap.place

    def exchanged(source: Path, target: Path, **kwargs: Any) -> None:
        os.link(source, target, **kwargs)
        changed.unlink()
        changed.write_bytes(b"late edit")

    monkeypatch.setattr(drive, "link", exchanged)
    with pytest.raises(OSError):
        recovery.give_back(swap)
    assert changed.read_bytes() == b"late edit"
    assert other.read_bytes() == b"old"


def test_recovery_never_publishes_over_an_arrival(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    swap = _swap(tmp_path)
    _posix(monkeypatch)
    recovery.take_off(swap)
    swap.place.write_bytes(b"late arrival")
    with pytest.raises(FileExistsError):
        recovery.put_in_place(swap)
    assert swap.place.read_bytes() == b"late arrival"
    assert swap.aside and swap.aside.read_bytes() == b"old"
    assert swap.incoming and swap.incoming.read_bytes() == b"new"


@pytest.mark.skipif(os.name != "nt", reason="Windows programs can share deletes while writing.")
def test_windows_can_put_back_an_edit_while_its_writer_stays_open(tmp_path: Path) -> None:
    import ctypes
    from ctypes import wintypes

    swap = _swap(tmp_path)
    swap.place.write_bytes(b"the listener's new save")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    )
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    write, share_all, open_existing = 0x40000000, 7, 3
    writer = kernel.CreateFileW(str(swap.place), write, share_all, None, open_existing, 0, None)
    assert writer != ctypes.c_void_p(-1).value
    try:
        with pytest.raises(recovery.SongChanged):
            recovery.take_off(swap)
        assert swap.place.read_bytes() == b"the listener's new save"
    finally:
        kernel.CloseHandle(writer)


def test_link_only_recovery_when_all_names_and_handles_lack_ids(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    swap = _swap(tmp_path)
    _posix(monkeypatch)

    def without_id(real: Any) -> Any:
        def lookup(*args: object, **kwargs: object) -> os.stat_result:
            info = real(*args, **kwargs)
            fields = {k: getattr(info, k) for k in dir(info) if k.startswith("st_")}
            values = list(info)
            values[1] = fields["st_ino"] = 0
            return os.stat_result(values, fields)

        return lookup

    with monkeypatch.context() as poor:
        for name in ("stat", "lstat", "fstat"):
            poor.setattr(os, name, without_id(getattr(os, name)))
        assert swap.place.lstat().st_ino == 0
        recovery.take_off(swap)
        recovery.give_back(swap)
    assert swap.place.read_bytes() == b"old"
