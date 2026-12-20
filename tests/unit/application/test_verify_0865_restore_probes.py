"""Verification probe (0.8.65, maintenance in Activity): restore staging on e96bf4711.

It fails on e96bf4711 and on 0.8.64 alike (the behaviour is older than this part). It describes
what a fix must guarantee, not how to build it.
"""

from pathlib import Path

import pytest

from beatneat.application import database_maintenance
from beatneat.application.database_maintenance import DatabaseMaintenanceService
from beatneat.db.engine import create_database


def test_a_second_scheduled_restore_leaves_no_orphaned_staged_copy(tmp_path: Path) -> None:
    """Scheduling a restore again replaces the plan but leaves the first staged copy on disk.

    Nothing names that copy any more: Cancel scheduled restore and the next start only touch
    the plan's own copy. With a large database each orphan is about 11 GB in the data
    folder on C: (bad blocks), and the new space check counts it as used space.
    """

    data = tmp_path / "data"
    data.mkdir()
    source = data / "inventory.sqlite3"
    create_database(source).dispose()
    maintenance = DatabaseMaintenanceService(source, data)
    first = maintenance.create_backup(tmp_path / "first.sqlite3")
    second = maintenance.create_backup(tmp_path / "second.sqlite3")

    maintenance.schedule_restore(first.path)
    pending = maintenance.schedule_restore(second.path)

    assert sorted(maintenance.staging_dir.iterdir()) == [pending.staged_path]


def test_replacing_a_plan_leaves_a_staged_file_whose_bytes_changed(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    create_database(database).dispose()
    maintenance = DatabaseMaintenanceService(database, tmp_path)
    backup = maintenance.create_backup(tmp_path / "backup.sqlite3")
    first = maintenance.schedule_restore(backup.path)
    with first.staged_path.open("r+b") as stream:
        stream.write(b"changed")

    current = maintenance.schedule_restore(backup.path)

    assert maintenance.pending_restore() == current
    assert first.staged_path.exists()
    assert [item.path for item in maintenance.unused_restore_copies()] == [first.staged_path]


def test_confirmed_cleanup_skips_changed_and_pending_restore_copies(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    create_database(database).dispose()
    maintenance = DatabaseMaintenanceService(database, tmp_path)
    backup = maintenance.create_backup(tmp_path / "backup.sqlite3")
    pending = maintenance.schedule_restore(backup.path)
    first = maintenance.staging_dir / ("restore-" + "0" * 32 + ".sqlite3")
    second = maintenance.staging_dir / ("restore-" + "1" * 32 + ".sqlite3")
    first.write_bytes(b"abandoned copy")
    second.write_bytes(b"another abandoned copy")
    unrelated = maintenance.staging_dir / "restore-keep.sqlite3"
    unrelated.write_bytes(b"unrelated file")
    preview = maintenance.unused_restore_copies()
    assert [item.path for item in preview] == [first, second]
    first.write_bytes(b"different bytes after the preview")
    recycled: list[Path] = []

    assert maintenance.recycle_unused_restore_copies(preview, recycled.append) == 1
    assert recycled == [second]
    assert pending.staged_path.is_file()
    assert unrelated.is_file()


def test_failed_plan_publication_keeps_the_previous_plan_and_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "inventory.sqlite3"
    create_database(database).dispose()
    maintenance = DatabaseMaintenanceService(database, tmp_path)
    backup = maintenance.create_backup(tmp_path / "backup.sqlite3")
    previous = maintenance.schedule_restore(backup.path)

    def fail_to_publish(_path: Path, _document: dict[str, object]) -> None:
        raise OSError("synthetic publication error")

    monkeypatch.setattr(database_maintenance, "_atomic_json_write", fail_to_publish)
    with pytest.raises(OSError, match="synthetic publication error"):
        maintenance.schedule_restore(backup.path)

    assert maintenance.pending_restore() == previous
    assert sorted(maintenance.staging_dir.iterdir()) == [previous.staged_path]


def test_confirmed_cleanup_rechecks_the_active_restore_plan(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    create_database(database).dispose()
    maintenance = DatabaseMaintenanceService(database, tmp_path)
    backup = maintenance.create_backup(tmp_path / "backup.sqlite3")
    pending = maintenance.schedule_restore(backup.path)

    # While the plan is absent, inspection sees its unchanged stage as unused.
    # Restore the plan before confirming that inspection.
    saved_plan = tmp_path / "saved-plan.json"
    maintenance.pending_plan_path.replace(saved_plan)
    preview = maintenance.unused_restore_copies()
    assert [copy.path for copy in preview] == [pending.staged_path]
    saved_plan.replace(maintenance.pending_plan_path)

    recycled: list[Path] = []
    assert maintenance.recycle_unused_restore_copies(preview, recycled.append) == 0
    assert recycled == []
    assert maintenance.pending_restore() == pending
    assert pending.staged_path.exists()
