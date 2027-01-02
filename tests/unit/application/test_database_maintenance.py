import json
import sqlite3
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest

import beatneat.application.database_maintenance as maintenance
from beatneat.application.database_maintenance import (
    BackupProgress,
    DatabaseMaintenanceError,
    DatabaseMaintenanceService,
)
from beatneat.db import sqlite_library
from beatneat.db.engine import create_database


@pytest.mark.parametrize(
    ("error", "code", "damaged"),
    [
        (sqlite3.DatabaseError("Unexpected page"), sqlite3.SQLITE_CORRUPT, True),
        (sqlite3.DatabaseError("Unexpected index"), sqlite3.SQLITE_CORRUPT_INDEX, True),
        (sqlite3.DatabaseError("Unknown file"), sqlite3.SQLITE_NOTADB, True),
        (sqlite3.OperationalError("malformed path"), sqlite3.SQLITE_BUSY, False),
        (sqlite3.DatabaseError("not a database"), None, False),
        (OSError("malformed path"), None, False),
    ],
)
def test_restore_reports_damage_only_for_sqlite_damage_codes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    code: int | None,
    damaged: bool,
) -> None:
    database = tmp_path / "inventory.sqlite3"
    files = (database, *maintenance._sidecars(database))
    for path in files:
        path.write_bytes(b"preserve")
    if code is not None:
        assert isinstance(error, sqlite3.DatabaseError)
        error.sqlite_errorcode = code

    def fail(*args: object, **kwargs: object) -> None:
        raise error

    monkeypatch.setattr(sqlite_library, "connect", fail)
    expected = "current database is damaged" if damaged else "cannot be written"
    with pytest.raises(DatabaseMaintenanceError, match=expected) as raised:
        maintenance._merge_write_ahead_log(database)
    assert raised.value.__cause__ is error
    assert all(path.read_bytes() == b"preserve" for path in files)


def test_backup_schedule_and_restart_restore_preserve_rescue_state(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    database = data_dir / "inventory.sqlite3"
    engine = create_database(database)
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "INSERT INTO app_settings (key, value, updated_at) VALUES "
            "('marker', '\"backup-value\"', CURRENT_TIMESTAMP)"
        )
    service = DatabaseMaintenanceService(database, data_dir)
    backup = service.create_backup(tmp_path / "approved.sqlite3")
    assert backup.size_bytes > 0
    assert len(backup.sha256) == 64

    with engine.begin() as connection:
        connection.exec_driver_sql("UPDATE app_settings SET value = '\"current-value\"'")
    engine.dispose()
    pending = service.schedule_restore(backup.path)
    assert pending.sha256 == backup.sha256

    restored = service.apply_pending_restore()
    assert restored is not None
    assert restored.restored_sha256 == backup.sha256
    assert restored.rescue_backup is not None and restored.rescue_backup.is_file()
    with sqlite_library.connect(database) as connection:
        assert connection.execute(
            "SELECT value FROM app_settings WHERE key = 'marker'"
        ).fetchone() == ('"backup-value"',)
    with sqlite_library.connect(restored.rescue_backup) as connection:
        assert connection.execute(
            "SELECT value FROM app_settings WHERE key = 'marker'"
        ).fetchone() == ('"current-value"',)


def test_changed_staged_restore_fails_before_live_database_replacement(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    database = data_dir / "inventory.sqlite3"
    create_database(database).dispose()
    service = DatabaseMaintenanceService(database, data_dir)
    backup = service.create_backup(tmp_path / "backup.sqlite3")
    pending = service.schedule_restore(backup.path)
    pending.staged_path.write_bytes(b"changed")
    original = database.read_bytes()

    with pytest.raises(DatabaseMaintenanceError, match=r"failed integrity|changed"):
        service.apply_pending_restore()

    assert database.read_bytes() == original


def test_backup_validates_live_database_destination_and_replace_policy(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    missing_service = DatabaseMaintenanceService(data_dir / "missing.sqlite3", data_dir)
    with pytest.raises(DatabaseMaintenanceError, match="not initialized"):
        missing_service.create_backup(tmp_path / "backup.sqlite3")

    database = data_dir / "inventory.sqlite3"
    create_database(database).dispose()
    service = DatabaseMaintenanceService(database, data_dir)
    with pytest.raises(DatabaseMaintenanceError, match="differ"):
        service.create_backup(database)

    target = tmp_path / "backup.sqlite3"
    target.write_bytes(b"occupied")
    with pytest.raises(DatabaseMaintenanceError, match="already exists"):
        service.create_backup(target)

    receipt = service.create_backup(target, replace=True)
    assert receipt.path == target.resolve()
    assert receipt.size_bytes > 0


def test_backup_cannot_create_a_source_that_disappears(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "inventory.sqlite3"
    create_database(source).dispose()
    original_backup = maintenance._sqlite_backup

    def moved_before_open(
        database: Path,
        target: Path,
        *,
        progress: BackupProgress | None = None,
        cancelled: Callable[[], bool] | None = None,
    ) -> None:
        database.rename(tmp_path / "moved.sqlite3")
        original_backup(database, target, progress=progress, cancelled=cancelled)

    monkeypatch.setattr(maintenance, "_sqlite_backup", moved_before_open)
    destination = tmp_path / "backup.sqlite3"
    with pytest.raises(DatabaseMaintenanceError):
        DatabaseMaintenanceService(source, tmp_path).create_backup(destination)
    assert not source.exists()
    assert not destination.exists()


def test_restore_schedule_can_be_inspected_and_cancelled(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    database = data_dir / "inventory.sqlite3"
    create_database(database).dispose()
    service = DatabaseMaintenanceService(database, data_dir)
    backup = service.create_backup(tmp_path / "backup.sqlite3")

    assert service.pending_restore() is None
    assert not service.cancel_pending_restore()
    pending = service.schedule_restore(backup.path)
    assert service.pending_restore() == pending
    assert service.cancel_pending_restore()
    assert service.pending_restore() is None
    assert not pending.staged_path.exists()


def test_restore_checks_space_for_the_staged_copy_and_rescue_before_reading_backup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = tmp_path / "data"
    data.mkdir()
    database = data / "inventory.sqlite3"
    create_database(database).dispose()
    service = DatabaseMaintenanceService(database, data)
    backup = service.create_backup(tmp_path / "backup.sqlite3")
    monkeypatch.setattr(
        maintenance.shutil,
        "disk_usage",
        lambda _path: SimpleNamespace(free=backup.size_bytes),
    )

    def unexpectedly_checked(*_args: object, **_kwargs: object) -> None:
        pytest.fail("The selected backup must not be read before the space check.")

    monkeypatch.setattr(maintenance, "_validate_database", unexpectedly_checked)
    with pytest.raises(DatabaseMaintenanceError, match=r"space.*rescue backup"):
        service.schedule_restore(backup.path)
    assert not service.staging_dir.exists()
    assert not service.pending_plan_path.exists()


def test_restore_reports_bytes_and_cancellation_preserves_the_previous_plan(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    create_database(database).dispose()
    service = DatabaseMaintenanceService(database, tmp_path)
    backup = service.create_backup(tmp_path / "backup.sqlite3")
    previous = service.schedule_restore(backup.path)
    plan = service.pending_plan_path.read_bytes()
    reports: list[tuple[str, int, int | None]] = []

    def report(phase: str, done: int, total: int | None) -> None:
        reports.append((phase, done, total))

    def cancel() -> bool:
        return any(name == "copying" and 0 < done < backup.size_bytes for name, done, _ in reports)

    with pytest.raises(DatabaseMaintenanceError, match="restore cancelled"):
        service.schedule_restore(backup.path, progress=report, cancelled=cancel)

    assert ("verifying", backup.size_bytes, backup.size_bytes) in reports
    assert ("copying", 0, backup.size_bytes) in reports
    assert service.pending_plan_path.read_bytes() == plan
    assert set(service.staging_dir.iterdir()) == {previous.staged_path}


def test_restore_rejects_live_database_and_non_regular_source(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    database = data_dir / "inventory.sqlite3"
    create_database(database).dispose()
    service = DatabaseMaintenanceService(database, data_dir)

    with pytest.raises(DatabaseMaintenanceError, match="live database"):
        service.schedule_restore(database)
    directory = tmp_path / "directory"
    directory.mkdir()
    with pytest.raises(DatabaseMaintenanceError, match="regular file"):
        service.schedule_restore(directory)


@pytest.mark.parametrize(
    "document",
    [
        {},
        {
            "schema_version": 2,
            "staged_name": "restore.sqlite3",
            "size_bytes": 1,
            "sha256": "a" * 64,
            "database_schema_revision": "head",
        },
        {
            "schema_version": 1,
            "staged_name": "../escape.sqlite3",
            "size_bytes": 1,
            "sha256": "a" * 64,
            "database_schema_revision": "head",
        },
        {
            "schema_version": 1,
            "staged_name": "restore.sqlite3",
            "size_bytes": True,
            "sha256": "short",
            "database_schema_revision": 1,
        },
    ],
    ids=("missing-fields", "schema", "path", "types"),
)
def test_pending_restore_rejects_malformed_plans(
    tmp_path: Path, document: dict[str, object]
) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    service = DatabaseMaintenanceService(data_dir / "inventory.sqlite3", data_dir)
    service.pending_plan_path.write_text(json.dumps(document), encoding="utf-8")

    with pytest.raises(DatabaseMaintenanceError, match="plan is invalid"):
        service.pending_restore()


def test_apply_pending_restore_without_live_database_moves_sidecars_safely(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.sqlite3"
    create_database(source).dispose()
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    database = data_dir / "inventory.sqlite3"
    service = DatabaseMaintenanceService(database, data_dir)
    pending = service.schedule_restore(source)
    wal = database.with_name(database.name + "-wal")
    shm = database.with_name(database.name + "-shm")
    wal.write_bytes(b"wal")
    shm.write_bytes(b"shm")

    receipt = service.apply_pending_restore()

    assert receipt is not None and receipt.rescue_backup is None
    assert database.is_file()
    assert not pending.staged_path.exists()
    assert (data_dir / "database-wal").read_bytes() == b"wal"
    assert (data_dir / "database-shm").read_bytes() == b"shm"
    assert service.apply_pending_restore() is None


def test_copy_verification_and_regular_file_guards_fail_closed(tmp_path: Path) -> None:
    source = tmp_path / "source.bin"
    source.write_bytes(b"source")
    destination = tmp_path / "destination.bin"
    with pytest.raises(DatabaseMaintenanceError, match="did not match"):
        maintenance._copy_verified(source, destination, "0" * 64)
    assert not destination.exists()

    directory = tmp_path / "folder"
    directory.mkdir()
    with pytest.raises(DatabaseMaintenanceError, match="regular file"):
        maintenance._require_regular_file(directory)


def test_atomic_json_write_replaces_complete_document(tmp_path: Path) -> None:
    target = tmp_path / "plan.json"
    target.write_text("old", encoding="utf-8")
    maintenance._atomic_json_write(target, {"schema_version": 1})
    assert json.loads(target.read_text(encoding="utf-8")) == {"schema_version": 1}


def test_backup_history_records_each_published_backup_without_exposing_paths(
    tmp_path: Path,
) -> None:
    database = tmp_path / "inventory.sqlite3"
    create_database(database).dispose()
    service = DatabaseMaintenanceService(database, tmp_path)

    first = service.create_backup(tmp_path / "one.sqlite3")
    second = service.create_backup(tmp_path / "two.sqlite3")
    with pytest.raises(DatabaseMaintenanceError, match="already exists"):
        service.create_backup(second.path)

    receipts = tuple((tmp_path / "database-backup-receipts").glob("*.json"))
    assert len(receipts) == 2
    for path in receipts:
        document = json.loads(path.read_text(encoding="utf-8"))
        assert document["size_bytes"] >= min(first.size_bytes, second.size_bytes)
        assert set(document) == {"schema", "completed_at", "size_bytes", "schema_revision"}
    latest = maintenance.latest_database_backup(tmp_path)
    assert latest is not None
    assert latest.size_bytes == second.size_bytes
    assert latest.schema_revision == second.schema_revision


def test_a_restore_forgets_which_permissions_counted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The backup can name permissions that were taken back since. The note is gone first, so a
    stop at any moment leaves folders that ask."""

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    database = data_dir / "inventory.sqlite3"
    create_database(database).dispose()
    service = DatabaseMaintenanceService(database, data_dir)
    service.schedule_restore(service.create_backup(tmp_path / "approved.sqlite3").path)
    note = data_dir / "inventory.sqlite3-permissions.json"
    note.write_text("{}", encoding="utf-8")
    before = database.read_bytes()

    # A note that can't go keeps the database as it is.
    unlink = Path.unlink

    def held(path: Path, missing_ok: bool = False) -> None:
        if path == note:
            raise PermissionError("held")
        unlink(path, missing_ok=missing_ok)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", held)
        with pytest.raises(DatabaseMaintenanceError, match="permissions"):
            service.apply_pending_restore()
    assert note.is_file() and database.read_bytes() == before

    def next_start() -> None:
        # The name of a rescue copy tells the second. The tries here follow one another faster.
        for rescue in data_dir.glob("inventory-before-restore-*"):
            rescue.unlink()

    next_start()
    replace = maintenance.os.replace

    def stopped(source: Path, target: Path) -> None:
        if Path(target) == database:
            raise OSError("stopped")
        replace(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(maintenance.os, "replace", stopped)
        with pytest.raises(OSError, match="stopped"):
            service.apply_pending_restore()
    assert not note.exists()
    next_start()
    assert service.apply_pending_restore() is not None
