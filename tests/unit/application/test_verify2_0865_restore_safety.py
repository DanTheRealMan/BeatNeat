"""Last-check probes (0.8.65, maintenance): restore copies and the live database survive."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import textwrap
import time
from contextlib import closing
from pathlib import Path

import pytest

from beatneat.application.database_maintenance import (
    DatabaseMaintenanceError,
    DatabaseMaintenanceService,
)
from beatneat.application.startup_restore import _apply_restore
from beatneat.db import sqlite_library
from beatneat.db.engine import create_database


def _service(root: Path) -> DatabaseMaintenanceService:
    """A live database whose newest committed rows are still only in its -wal (a hard stop)."""

    made = root / "made"
    made.mkdir()
    create_database(made / "inventory.sqlite3").dispose()
    data = root / "data"
    data.mkdir()
    with closing(
        sqlite_library.connect(made / "inventory.sqlite3", isolation_level=None)
    ) as writer:
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("CREATE TABLE owner_rows (name TEXT)")
        writer.execute("INSERT INTO owner_rows VALUES ('before backup')")
        writer.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        backup_source = DatabaseMaintenanceService(made / "inventory.sqlite3", made)
        backup_source.create_backup(root / "owner-backup.sqlite3")
        writer.execute("INSERT INTO owner_rows VALUES ('committed since')")
        for suffix in ("", "-wal", "-shm"):
            shutil.copy2(made / f"inventory.sqlite3{suffix}", data / f"inventory.sqlite3{suffix}")
    assert (data / "inventory.sqlite3-wal").stat().st_size > 0
    return DatabaseMaintenanceService(data / "inventory.sqlite3", data)


def _rows(path: Path) -> list[str]:
    with closing(sqlite_library.connect(path)) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        return [row[0] for row in connection.execute("SELECT name FROM owner_rows ORDER BY rowid")]


PLANS = {
    "empty": b"",
    "half written": b'{"schema_version": 1, "staged_na',
    "zeros": b"\x00" * 300,
    "list": b"[]",
    "null": b"null",
    "newer version": b'{"schema_version": 2, "stages": ["x"]}',
}


@pytest.mark.parametrize("plan", list(PLANS.values()), ids=list(PLANS))
def test_an_unreadable_plan_protects_every_staged_copy(tmp_path: Path, plan: bytes) -> None:
    service = _service(tmp_path)
    pending = service.schedule_restore(tmp_path / "owner-backup.sqlite3")
    saved = service.pending_plan_path.read_bytes()
    service.pending_plan_path.unlink()
    preview = service.unused_restore_copies()
    assert [item.path for item in preview] == [pending.staged_path]
    service.pending_plan_path.write_bytes(plan)
    taken: list[Path] = []

    with pytest.raises(DatabaseMaintenanceError):
        service.unused_restore_copies()
    with pytest.raises(DatabaseMaintenanceError):
        service.recycle_unused_restore_copies(preview, taken.append)
    assert taken == [] and pending.staged_path.exists()
    newer = service.schedule_restore(tmp_path / "owner-backup.sqlite3")
    assert pending.staged_path.exists() and newer.staged_path.exists()
    service.pending_plan_path.write_bytes(saved)
    assert service.pending_restore() == pending


def test_links_and_foreign_files_are_never_unused_copies(tmp_path: Path) -> None:
    service = _service(tmp_path)
    service.staging_dir.mkdir()
    owner = tmp_path / "owner-backup.sqlite3"
    os.link(owner, service.staging_dir / f"restore-{'a' * 32}.sqlite3")
    shutil.copy2(owner, service.staging_dir / "restore-mine.sqlite3")
    shutil.copy2(owner, service.staging_dir / f"restore-{'b' * 32}.sqlite3.bak")
    (service.staging_dir / f"restore-{'c' * 32}.sqlite3").mkdir()
    assert service.unused_restore_copies() == ()


def test_a_redirected_staging_folder_is_refused(tmp_path: Path) -> None:
    service = _service(tmp_path)
    outside = tmp_path / "owner files"
    outside.mkdir()
    kept = outside / f"restore-{'d' * 32}.sqlite3"
    kept.write_bytes(b"owner")
    if os.name == "nt":
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(service.staging_dir), str(outside)],
            check=True,
            capture_output=True,
        )
    else:
        service.staging_dir.symlink_to(outside, target_is_directory=True)
    with pytest.raises(DatabaseMaintenanceError):
        service.unused_restore_copies()
    with pytest.raises(DatabaseMaintenanceError):
        service.schedule_restore(tmp_path / "owner-backup.sqlite3")
    assert kept.read_bytes() == b"owner"


_CHILD = """
import os, sys
from pathlib import Path
import beatneat.application.database_maintenance as m
from beatneat.application.startup_restore import _apply_restore
action, where, database, source = sys.argv[1:5]
database = Path(database)
service = m.DatabaseMaintenanceService(database, database.parent)
real = {"replace": os.replace, "path_replace": Path.replace, "unlink": Path.unlink}
def stop():
    print("stopped", flush=True); os._exit(77)
def wrap(module, name, test):
    old = getattr(module, name)
    def call(*a, **k):
        if test(*a, **k): stop()
        return old(*a, **k)
    setattr(module, name, call)
if where == "copying":
    chunks = []
    old_copy = m._copy_verified
    def copy(source, destination, digest, *, progress=None, cancelled=None):
        destination.parent.mkdir(exist_ok=True); destination.write_bytes(b"x" * 5000); stop()
    m._copy_verified = copy
elif where == "waiting in copy":
    def copy(source, destination, digest, *, progress=None, cancelled=None):
        destination.write_bytes(b"x" * 5000); print("staging", flush=True); sys.stdin.read()
        os._exit(77)
    m._copy_verified = copy
elif where == "before plan":
    m._atomic_json_write = lambda *a, **k: stop()
elif where == "after plan":
    m.DatabaseMaintenanceService._discard_superseded_stage = lambda *a, **k: stop()
elif where == "rescue":
    wrap(m, "_validate_database", lambda p, **k: p.name.endswith(".tmp"))
elif where == "after rescue":
    wrap(m, "_merge_write_ahead_log", lambda p: True)
elif where == "after wal":
    wrap(Path, "unlink", lambda p, **k: p.name == database.name + "-shm")
elif where == "before database":
    wrap(os, "replace", lambda s, t: Path(t) == database)
elif where == "after database":
    wrap(Path, "unlink", lambda p, **k: p == service.pending_plan_path)
if action == "schedule":
    service.schedule_restore(Path(source))
else:
    print(_apply_restore(database, database.parent, lambda _p: None))
"""


def _child(action: str, where: str, database: Path, source: Path) -> subprocess.Popen[str]:
    return subprocess.Popen(
        [sys.executable, "-c", textwrap.dedent(_CHILD), action, where, str(database), str(source)],
        stdout=subprocess.PIPE,
        stdin=subprocess.PIPE,
        text=True,
    )


@pytest.mark.parametrize("where", ["copying", "before plan", "after plan"])
def test_a_stop_while_scheduling_keeps_a_usable_plan(tmp_path: Path, where: str) -> None:
    service = _service(tmp_path)
    first = service.schedule_restore(tmp_path / "owner-backup.sqlite3")
    child = _child("schedule", where, service.database_path, tmp_path / "owner-backup.sqlite3")
    out, _ = child.communicate(timeout=60)
    assert child.returncode == 77, out

    pending = service.pending_restore()
    assert pending is not None and pending.staged_path.exists()
    assert (pending == first) is (where != "after plan")
    unused = service.unused_restore_copies()
    assert pending.staged_path not in [item.path for item in unused]
    outcome = _apply_restore(service.database_path, service.data_dir, lambda _path: None)
    assert outcome.status == "applied", outcome
    assert _rows(service.database_path) == ["before backup"]


def test_a_copy_another_process_is_staging_is_out_of_reach(tmp_path: Path) -> None:
    service = _service(tmp_path)
    service.staging_dir.mkdir()
    child = _child(
        "schedule", "waiting in copy", service.database_path, tmp_path / "owner-backup.sqlite3"
    )
    try:
        assert child.stdout is not None and child.stdout.readline().strip() == "staging"
        taken: list[Path] = []
        with pytest.raises(DatabaseMaintenanceError, match="Wait for the other"):
            service.unused_restore_copies()
        with pytest.raises(DatabaseMaintenanceError, match="Wait for the other"):
            service.recycle_unused_restore_copies((), taken.append)
        with pytest.raises(DatabaseMaintenanceError, match="Wait for the other"):
            service.cancel_pending_restore()
        assert len(list(service.staging_dir.iterdir())) == 1
    finally:
        child.communicate(timeout=30)


@pytest.mark.parametrize(
    "where",
    ["rescue", "after rescue", "after wal", "before database", "after database"],
)
def test_a_stop_while_applying_never_loses_committed_rows(tmp_path: Path, where: str) -> None:
    """The next start applies the restore, or keeps the whole current database."""

    service = _service(tmp_path)
    service.schedule_restore(tmp_path / "owner-backup.sqlite3")
    child = _child("apply", where, service.database_path, tmp_path / "owner-backup.sqlite3")
    out, _ = child.communicate(timeout=60)
    assert child.returncode == 77, out
    time.sleep(1.1)  # the rescue copy is named by the second; a real next start is later

    outcome = _apply_restore(service.database_path, service.data_dir, lambda _path: None)
    rescues = sorted(service.data_dir.glob("inventory-before-restore-*.sqlite3"))
    print(where, outcome.status, outcome.error, _rows(service.database_path), rescues)
    assert outcome.status == "applied", outcome
    assert _rows(service.database_path) == ["before backup"]
    assert ["before backup", "committed since"] in [_rows(path) for path in rescues]


def test_a_restore_that_cannot_replace_the_database_keeps_its_newest_rows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Start-up says "the current database was kept" when the replacement is refused (another
    program, a scanner or a backup tool, has the file open without sharing deletion). The newest
    commits can still be only in its -wal after a hard stop, and the -wal was renamed away first.
    """

    service = _service(tmp_path)
    service.schedule_restore(tmp_path / "owner-backup.sqlite3")
    real = os.replace

    def refuse(source: str | Path, target: str | Path) -> None:
        if Path(target) == service.database_path:
            raise PermissionError(13, "The file is open in another program")
        real(source, target)

    monkeypatch.setattr(os, "replace", refuse)
    outcome = _apply_restore(service.database_path, service.data_dir, lambda _path: None)
    assert outcome.status == "failed"
    assert _rows(service.database_path) == ["before backup", "committed since"]


@pytest.mark.skipif(os.name != "nt", reason="Windows refuses to replace an open file")
def test_a_plain_open_handle_on_windows_is_enough(tmp_path: Path) -> None:
    """The same loss with nothing replaced by a fake: one ordinary reader of the file."""

    service = _service(tmp_path)
    service.schedule_restore(tmp_path / "owner-backup.sqlite3")
    with service.database_path.open("rb"):
        outcome = _apply_restore(service.database_path, service.data_dir, lambda _path: None)
    assert outcome.status == "failed"
    assert _rows(service.database_path) == ["before backup", "committed since"]


@pytest.mark.skipif(os.name != "nt", reason="Windows refuses to rename an open file")
def test_another_app_process_with_the_database_open_fails_safe(tmp_path: Path) -> None:
    service = _service(tmp_path)
    service.schedule_restore(tmp_path / "owner-backup.sqlite3")
    with closing(sqlite_library.connect(service.database_path)) as reader:
        reader.execute("SELECT count(*) FROM owner_rows").fetchone()
        outcome = _apply_restore(service.database_path, service.data_dir, lambda _path: None)
        assert outcome.status == "failed"
    assert _rows(service.database_path) == ["before backup", "committed since"]
    assert service.pending_restore() is not None
