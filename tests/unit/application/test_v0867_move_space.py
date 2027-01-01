"""A full drive can interrupt any step, even after the library has changed names."""

from __future__ import annotations

import errno
import os
import shutil
import sqlite3
from types import SimpleNamespace

import pytest
from tests.unit.application.test_v0867_data_move import DB
from tests.unit.application.test_v0867_data_move import pair as pair

from beatneat import data_folders
from beatneat.application import data_move as move
from beatneat.application import data_move_backup as backup
from beatneat.application import database_maintenance


def _full(*args, **kwargs):
    raise OSError(errno.ENOSPC, "full")


@pytest.mark.parametrize("back", [False, True])
@pytest.mark.parametrize("step", ["prepare", "proof", "rename"])
def test_move_reports_small_records_and_current_free_space(pair, monkeypatch, back, step):
    old, new = pair
    if back:
        move.execute(move.preview(old, new))
    plan = move.preview(old, new)
    original = (plan.source / DB).read_bytes()
    with monkeypatch.context() as patch:
        patch.setattr(shutil, "disk_usage", lambda _: SimpleNamespace(free=17))
        if step == "prepare":
            # The lock and folder probes wrap the initial OSError.
            patch.setattr(os, "open", _full)
        elif step == "proof":
            patch.setattr(os, "fsync", _full)
        else:
            patch.setattr(move, "_exchange_available", lambda: False)
            patch.setattr(move, "publish_directory", _full)
        with pytest.raises(move.MoveError) as raised:
            move.execute(plan)
    message = str(raised.value)
    notes = 64 + (
        32 if back else len(move._marker(old, plan.identifier)) + len(data_folders.move_notice(new))
    )
    assert "space" in message and "17 bytes" in message
    assert "needs" in message and "notes" in message and f"{notes:,} bytes" in message
    assert f"{len(original):,}" not in message
    assert isinstance(raised.value, move.TemporaryMoveError)
    assert (plan.source / DB).read_bytes() == original
    move.execute(move.preview(old, new))
    assert (plan.destination / DB).read_bytes() == original


@pytest.mark.parametrize("winerror", [39, 112])
def test_windows_full_drive_survives_an_unavailable_space_reading(pair, monkeypatch, winerror):
    def full(*_):
        error = OSError(errno.EIO, "write failed")
        error.winerror = winerror
        raise error

    monkeypatch.setattr(move, "_write", full)
    monkeypatch.setattr(shutil, "disk_usage", _full)
    with pytest.raises(move.MoveError) as raised:
        move.execute(move.preview(*pair))
    message = str(raised.value)
    assert "space" in message and "needs" in message and "available" in message
    assert "0 bytes available" not in message
    assert (pair[0] / DB).is_file()


def test_retries_distinguish_permission_failures_from_full_drives(pair, monkeypatch):
    def denied(*_):
        raise PermissionError(errno.EACCES, "denied")

    monkeypatch.setattr(move, "_write", denied)
    with pytest.raises(move.MoveError) as raised:
        move.execute(move.preview(*pair))
    assert "Too little space" not in str(raised.value)
    monkeypatch.setattr(move, "_write", _full)
    with pytest.raises(move.TemporaryMoveError, match="Too little space"):
        move.execute(move.preview(*pair))
    assert (pair[0] / DB).is_file()


def test_full_after_rename_keeps_the_real_location_and_recovery_advice(pair, monkeypatch):
    old, new = pair
    publish = move.publish_directory

    def fill(src, dest):
        if dest == old:
            _full()
        publish(src, dest)

    monkeypatch.setattr(move, "_exchange_available", lambda: False)
    monkeypatch.setattr(move, "publish_directory", fill)
    monkeypatch.setattr(shutil, "disk_usage", lambda _: SimpleNamespace(free=3))
    with pytest.raises(move.MoveError) as raised:
        move.execute(move.preview(old, new))
    message = str(raised.value)
    assert "3 bytes" in message and "space" in message
    assert str(new) in message and "both places" in message
    assert not isinstance(raised.value, move.TemporaryMoveError)
    assert (new / DB).is_file() and not old.exists()


@pytest.mark.parametrize("step", ["preflight", "database", "covers", "probe"])
def test_extra_backup_counts_saved_work_and_checks_the_right_drive(
    pair, tmp_path, monkeypatch, step
):
    old, new = pair
    state = old / "library-deep-checkup-state.json"
    state.write_bytes(b"{}")
    copies = tmp_path / "copies"
    copies.mkdir()
    plan = move.preview(old, new)
    size = backup.estimate(plan)
    # Database, the two saved bytes and the separate 64-byte copy marker.
    assert size == (old / DB).stat().st_size + 2 + 64
    remaining = 23 if step in {"preflight", "probe"} else size * 2

    def space(folder):
        # The database copy also asks for its own unfinished folder, on the same drive.
        assert copies in (folder, folder.parent)
        return SimpleNamespace(free=remaining)

    def sqlite_full(*args, **kwargs):
        nonlocal remaining
        remaining = 23
        error = sqlite3.OperationalError("full")
        error.sqlite_errorcode = sqlite3.SQLITE_FULL
        raise error

    def copy_full(*args, **kwargs):
        nonlocal remaining
        remaining = 23
        try:
            _full()
        except OSError as exc:
            raise backup.CutoverBlocked("copy failed") from exc

    monkeypatch.setattr(shutil, "disk_usage", space)
    if step == "database":
        monkeypatch.setattr(database_maintenance, "_sqlite_backup", sqlite_full)
    elif step == "covers":
        saved = SimpleNamespace(schema_revision=plan.revision)
        monkeypatch.setattr(
            backup.DatabaseMaintenanceService, "create_backup", lambda *a, **k: saved
        )
        monkeypatch.setattr(backup, "_copy_file", copy_full)
    elif step == "probe":
        monkeypatch.setattr(backup, "ensure_folder_location", _full)
    with pytest.raises(move.MoveError) as raised:
        move.execute(plan, backup_parent=copies)
    message = str(raised.value)
    assert "space" in message and str(copies) in message
    assert f"{size:,} bytes" in message and "23 bytes" in message
    assert isinstance(raised.value, move.TemporaryMoveError)
    assert (old / DB).is_file() and not new.exists()
    assert not list(copies.glob("BeatNeat-*"))
    if step in {"preflight", "probe"}:
        assert not list(copies.iterdir())


def test_copy_marker_can_put_an_otherwise_fitting_backup_over_the_limit(
    pair, tmp_path, monkeypatch
):
    old, new = pair
    copies = tmp_path / "copies"
    copies.mkdir()
    size = (old / DB).stat().st_size
    monkeypatch.setattr(shutil, "disk_usage", lambda _: SimpleNamespace(free=size + 63))
    with pytest.raises(move.MoveError) as raised:
        move.execute(move.preview(old, new), backup_parent=copies)
    message = str(raised.value)
    assert f"{size + 64:,} bytes" in message and f"{size + 63:,} bytes" in message
    assert "library drive" in message
    assert not list(copies.iterdir())


def test_no_space_for_the_backup_receipt_identifies_the_library_drive(pair, tmp_path, monkeypatch):
    from tests.unit.application.test_v0867_data_move import established_library

    old, new = pair
    established_library(old)
    copies = tmp_path / "copies"
    copies.mkdir()
    original = backup._write
    needed = 0

    def full_on_receipt(path, data):
        nonlocal needed
        if path.parent == old and path.name.startswith(".beatneat-complete-"):
            needed = len(data)
            _full()
        original(path, data)

    monkeypatch.setattr(backup, "_write", full_on_receipt)
    monkeypatch.setattr(
        shutil, "disk_usage", lambda folder: SimpleNamespace(free=5 if folder == old else 10**9)
    )
    with pytest.raises(move.TemporaryMoveError) as raised:
        move.execute(move.preview(old, new), backup_parent=copies)
    message = str(raised.value)
    assert needed > 0 and f"{needed:,} bytes" in message
    assert str(old) in message and "5 bytes" in message
    assert "backup" in message and "Nothing was moved" in message
    assert (old / DB).is_file() and not new.exists()
    (saved,) = copies.glob("BeatNeat-*")
    assert (saved / DB).is_file()


def test_full_while_reserving_the_source_cannot_blame_the_backup_drive(pair, tmp_path, monkeypatch):
    old, new = pair
    copies = tmp_path / "copies"
    copies.mkdir()
    connect = backup.sqlite_library.connect

    def full_on_reservation(database, **options):
        if not any(copies.iterdir()):
            return connect(database, **options)
        assert str(database) == backup.sqlite_file_uri(old / DB, mode="rw")
        # SQLite builds without extended codes still give this exact diagnostic.
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(backup.sqlite_library, "connect", full_on_reservation)
    monkeypatch.setattr(
        shutil, "disk_usage", lambda folder: SimpleNamespace(free=10**9 if folder == copies else 7)
    )
    with pytest.raises(move.TemporaryMoveError) as raised:
        move.execute(move.preview(old, new), backup_parent=copies)
    message = str(raised.value)
    assert str(old.parent) in message and "7 bytes" in message
    assert "temporary" in message and str(copies) not in message
    assert (old / DB).is_file() and not new.exists()
