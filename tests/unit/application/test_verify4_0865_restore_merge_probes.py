"""Last-check probes (0.8.65): merging the -wal before a scheduled restore replaces the database.

Synthetic databases only. Each helper process is started, and ended, by its own test.
"""

from __future__ import annotations

import os
import stat
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

import pytest
from tests.unit.application.test_verify2_0865_restore_safety import _rows, _service

from beatneat.application import database_maintenance as maintenance
from beatneat.application.startup_restore import _apply_restore
from beatneat.db import sqlite_library

WHOLE = ["before backup", "committed since"]

_OPEN = """
import sys
from beatneat.db import sqlite_library
from pathlib import Path
connection = sqlite_library.connect(Path(sys.argv[1]), isolation_level=None)
connection.execute("SELECT count(*) FROM owner_rows").fetchone()
print("open", flush=True)
for line in sys.stdin:
    if line.strip() == "write":
        connection.execute("INSERT INTO owner_rows VALUES ('written beside')")
        print("written", flush=True)
    else:
        break
"""


def _beside(database: Path) -> subprocess.Popen[str]:
    child = subprocess.Popen(
        [sys.executable, "-c", _OPEN, str(database)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    assert child.stdout is not None and child.stdout.readline().strip() == "open"
    return child


def _restore(service: maintenance.DatabaseMaintenanceService) -> str:
    outcome = _apply_restore(service.database_path, service.data_dir, lambda _path: None)
    print(outcome.status, outcome.error)
    return outcome.status


def _next_start(service: maintenance.DatabaseMaintenanceService) -> None:
    time.sleep(1.1)  # the rescue copy is named by the second
    assert _restore(service) == "applied"
    assert _rows(service.database_path) == ["before backup"]
    assert service.pending_restore() is None
    rescues = sorted(service.data_dir.glob("inventory-before-restore-*.sqlite3"))
    assert WHOLE in [_rows(path) for path in rescues]


def test_another_process_with_the_database_open_and_idle_refuses_the_restore(
    tmp_path: Path,
) -> None:
    service = _service(tmp_path)
    service.schedule_restore(tmp_path / "owner-backup.sqlite3")
    child = _beside(service.database_path)
    try:
        assert _restore(service) == "failed"
        assert child.stdin is not None and child.stdout is not None
        child.stdin.write("write\n")
        child.stdin.flush()
        assert child.stdout.readline().strip() == "written"  # its work goes on, and is kept
    finally:
        child.communicate(timeout=30)
    assert _rows(service.database_path) == [*WHOLE, "written beside"]
    time.sleep(1.1)
    assert _restore(service) == "applied"
    rescues = sorted(service.data_dir.glob("inventory-before-restore-*.sqlite3"))
    assert [*WHOLE, "written beside"] in [_rows(path) for path in rescues]


@pytest.mark.skipif(os.name != "nt", reason="Windows byte-range locks are mandatory")
@pytest.mark.parametrize("page", ["first", "just past the end", "far past the end"])
def test_a_merge_whose_write_fails_part_way_keeps_the_whole_database(
    tmp_path: Path, page: str
) -> None:
    """As a full disk or a bad block does: some pages can't be written to the database file."""

    import ctypes
    from ctypes import wintypes

    service = _service(tmp_path)
    with closing(sqlite_library.connect(service.database_path, isolation_level=None)) as writer:
        writer.execute("PRAGMA wal_autocheckpoint=0")
        for number in range(200):
            writer.execute("INSERT INTO owner_rows VALUES (?)", (f"{number:04}" + "x" * 5000,))
        wal = service.database_path.with_name(service.database_path.name + "-wal")
        kept = (service.database_path.read_bytes(), wal.read_bytes())
    service.database_path.write_bytes(kept[0])
    wal.write_bytes(kept[1])
    whole = _rows_of_copy(tmp_path, kept)
    assert len(whole) == 202
    service.schedule_restore(tmp_path / "owner-backup.sqlite3")

    class _Overlapped(ctypes.Structure):
        _fields_ = [
            ("Internal", ctypes.c_void_p),
            ("InternalHigh", ctypes.c_void_p),
            ("Offset", wintypes.DWORD),
            ("OffsetHigh", wintypes.DWORD),
            ("hEvent", wintypes.HANDLE),
        ]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    # A CreateFile handle that shares everything, so only the write of this page is refused.
    kernel.CreateFileW.restype = wintypes.HANDLE
    handle = kernel.CreateFileW(str(service.database_path), 0xC0000000, 7, None, 3, 0, None)
    assert handle not in (None, wintypes.HANDLE(-1).value)
    pages = len(kept[0]) // 4096
    number = {"first": 0, "just past the end": pages, "far past the end": pages + 150}[page]
    region = _Overlapped(Offset=number * 4096)
    assert kernel.LockFileEx(wintypes.HANDLE(handle), 1, 0, 4096, 0, ctypes.byref(region))
    try:
        outcome = _apply_restore(service.database_path, service.data_dir, lambda _path: None)
        assert outcome.status == "failed"
        assert "Another program has the current database open" in str(outcome.error), outcome
    finally:
        kernel.CloseHandle(wintypes.HANDLE(handle))
        size_after = service.database_path.stat().st_size
        print(f"{page}: the file was {len(kept[0])} bytes, {size_after} after the refused merge")
    assert _rows(service.database_path) == whole
    time.sleep(1.1)
    assert _restore(service) == "applied"
    assert _rows(service.database_path) == ["before backup"]


def _rows_of_copy(tmp_path: Path, kept: tuple[bytes, bytes]) -> list[str]:
    copy = tmp_path / "copy"
    copy.mkdir()
    (copy / "c.sqlite3").write_bytes(kept[0])
    (copy / "c.sqlite3-wal").write_bytes(kept[1])
    return _rows(copy / "c.sqlite3")


@pytest.mark.parametrize("suffix", ["", "-wal"])
def test_a_read_only_file_refuses_the_restore_and_keeps_the_whole_database(
    tmp_path: Path, suffix: str
) -> None:
    service = _service(tmp_path)
    service.schedule_restore(tmp_path / "owner-backup.sqlite3")
    locked = service.database_path.with_name(service.database_path.name + suffix)
    os.chmod(locked, stat.S_IREAD)
    try:
        status = _restore(service)
    finally:
        if locked.exists():
            os.chmod(locked, stat.S_IREAD | stat.S_IWRITE)
    if status == "applied":
        rescues = sorted(service.data_dir.glob("inventory-before-restore-*.sqlite3"))
        assert WHOLE in [_rows(path) for path in rescues]
        return
    assert _rows(service.database_path) == WHOLE
    _next_start(service)


def test_a_process_ended_in_the_middle_of_the_merge_loses_nothing(tmp_path: Path) -> None:
    """A child merging a large -wal is ended at different moments (TerminateProcess / SIGKILL)."""

    service = _service(tmp_path)
    with closing(sqlite_library.connect(service.database_path, isolation_level=None)) as writer:
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("BEGIN")
        for number in range(6_000):
            writer.execute("INSERT INTO owner_rows VALUES (?)", (f"{number:05}" + "y" * 6000,))
        writer.execute("COMMIT")
        wal = service.database_path.with_name(service.database_path.name + "-wal")
        kept = (service.database_path.read_bytes(), wal.read_bytes())
    code = (
        "import sys; from pathlib import Path\n"
        "from beatneat.application.database_maintenance import _merge_write_ahead_log as m\n"
        "from beatneat.db import sqlite_library as s\n"
        "p = Path(sys.argv[1]); s.activate(p.parent)\n"
        "print('go', flush=True); m(p); print('merged', flush=True)\n"
    )
    ended = merged = partly = 0
    for step in range(14):
        service.database_path.write_bytes(kept[0])
        wal.write_bytes(kept[1])
        service.database_path.with_name(service.database_path.name + "-shm").unlink(missing_ok=True)
        child = subprocess.Popen(
            [sys.executable, "-c", code, str(service.database_path)],
            stdout=subprocess.PIPE,
            text=True,
        )
        assert child.stdout is not None and child.stdout.readline().strip() == "go"
        time.sleep(0.02 + step * 0.04)
        child.kill()
        out, _ = child.communicate(timeout=60)
        partly += (
            wal.exists()
            and wal.stat().st_size > 0
            and (service.database_path.read_bytes() != kept[0])
        )
        merged += "merged" in out
        ended += "merged" not in out
        assert len(_rows(service.database_path)) == 6_002, step
    print(
        f"ended while merging: {ended}; merged before: {merged}; "
        f"stopped with part of it written: {partly}"
    )


def test_a_change_committed_while_the_rescue_copy_is_made_is_in_the_rescue_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Making and checking the rescue copy of an 11 GB database takes minutes. A program that
    commits and closes in that time (a terminal command, a server started and stopped) has its
    change merged into the database that is then replaced, and the rescue copy is older."""

    service = _service(tmp_path)
    service.schedule_restore(tmp_path / "owner-backup.sqlite3")
    real = maintenance.DatabaseMaintenanceService.create_backup

    def copy_then_beside(self: object, *args: object, **kwargs: object) -> object:
        receipt = real(self, *args, **kwargs)  # type: ignore[arg-type]
        child = _beside(service.database_path)
        assert child.stdin is not None
        child.communicate("write\n", timeout=30)
        return receipt

    monkeypatch.setattr(maintenance.DatabaseMaintenanceService, "create_backup", copy_then_beside)
    status = _restore(service)
    found = [
        "written beside" in _rows(path)
        for path in (
            service.database_path,
            *service.data_dir.glob("inventory-before-restore-*.sqlite3"),
        )
    ]
    assert any(found), f"{status}: the change is in neither the database nor the rescue copy"


def test_a_finished_restore_names_no_older_rescue_copy_as_its_own(tmp_path: Path) -> None:
    """Finishing a restore that had no database to keep: an older restore's copy isn't its own."""

    service = _service(tmp_path)
    older = service.data_dir / "inventory-before-restore-20200101T000000Z.sqlite3"
    older.write_bytes(b"older")
    pending = service.schedule_restore(tmp_path / "owner-backup.sqlite3")
    for suffix in ("-wal", "-shm"):
        service.database_path.with_name(service.database_path.name + suffix).unlink()
    service.database_path.unlink()
    os.replace(pending.staged_path, service.database_path)  # stopped right here
    outcome = _apply_restore(service.database_path, service.data_dir, lambda _path: None)
    assert outcome.status == "applied"
    assert outcome.receipt is not None and outcome.receipt.rescue_backup != older


def test_a_change_while_the_rescue_copy_is_made_waits_for_the_next_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _service(tmp_path)
    service.schedule_restore(tmp_path / "owner-backup.sqlite3")
    real = maintenance.DatabaseMaintenanceService.create_backup

    def copy_then_beside(self: object, *args: object, **kwargs: object) -> object:
        receipt = real(self, *args, **kwargs)  # type: ignore[arg-type]
        _beside(service.database_path).communicate("write\n", timeout=30)
        return receipt

    with monkeypatch.context() as patched:
        patched.setattr(maintenance.DatabaseMaintenanceService, "create_backup", copy_then_beside)
        outcome = _apply_restore(service.database_path, service.data_dir, lambda _path: None)
    assert outcome.status == "failed"
    assert "changed the current database while its rescue copy was made" in str(outcome.error)
    assert _rows(service.database_path) == [*WHOLE, "written beside"]
    time.sleep(1.1)
    assert _restore(service) == "applied"
    assert _rows(service.database_path) == ["before backup"]
    rescues = sorted(service.data_dir.glob("inventory-before-restore-*.sqlite3"))
    assert _rows(rescues[-1]) == [*WHOLE, "written beside"]


def test_an_open_database_refuses_before_a_rescue_copy_is_made(tmp_path: Path) -> None:
    service = _service(tmp_path)
    service.schedule_restore(tmp_path / "owner-backup.sqlite3")
    child = _beside(service.database_path)
    try:
        assert _restore(service) == "failed"
    finally:
        child.communicate(timeout=30)
    assert list(service.data_dir.glob("*inventory-before-restore-*")) == []
    assert service.pending_restore() is not None


def test_a_damaged_current_database_is_named_and_left_alone(tmp_path: Path) -> None:
    service = _service(tmp_path)
    service.schedule_restore(tmp_path / "owner-backup.sqlite3")
    for suffix in ("-wal", "-shm"):
        service.database_path.with_name(service.database_path.name + suffix).unlink()
    service.database_path.write_bytes(b"no database at all" * 4096)
    outcome = _apply_restore(service.database_path, service.data_dir, lambda _path: None)
    assert outcome.status == "failed"
    assert "The current database is damaged" in str(outcome.error)
    assert service.database_path.read_bytes() == b"no database at all" * 4096


def test_a_finished_restore_names_the_rescue_copy_it_made(tmp_path: Path) -> None:
    service = _service(tmp_path)
    older = service.data_dir / "inventory-before-restore-20200101T000000Z.sqlite3"
    older.write_bytes(b"older")
    pending = service.schedule_restore(tmp_path / "owner-backup.sqlite3")
    made = service.data_dir / "inventory-before-restore-20261212T000000Z.sqlite3"
    service.create_backup(made)
    for suffix in ("-wal", "-shm"):
        service.database_path.with_name(service.database_path.name + suffix).unlink(missing_ok=True)
    os.replace(pending.staged_path, service.database_path)  # stopped right here
    outcome = _apply_restore(service.database_path, service.data_dir, lambda _path: None)
    assert outcome.receipt is not None and outcome.receipt.rescue_backup == made
