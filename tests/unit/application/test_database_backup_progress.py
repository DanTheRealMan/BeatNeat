from pathlib import Path

import pytest

from beatneat.application.database_maintenance import (
    DatabaseMaintenanceService,
    latest_database_backup,
)
from beatneat.db.engine import create_database


@pytest.fixture
def maintenance(tmp_path: Path) -> DatabaseMaintenanceService:
    data = tmp_path / "data"
    data.mkdir()
    source = data / "inventory.sqlite3"
    engine = create_database(source)
    with engine.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE sample (data BLOB)")
        connection.exec_driver_sql("INSERT INTO sample VALUES (zeroblob(4000000))")
    engine.dispose()
    return DatabaseMaintenanceService(source, data)


def test_backup_reports_copy_and_verification_before_publication(
    maintenance: DatabaseMaintenanceService, tmp_path: Path
) -> None:
    target = tmp_path / "elsewhere" / "backup.sqlite3"
    reports: list[tuple[str, int, int | None]] = []

    def report(phase: str, done: int, total: int | None) -> None:
        assert not target.exists()
        reports.append((phase, done, total))

    receipt = maintenance.create_backup(target, progress=report)

    for phase in ("copying", "verifying"):
        counted = [(done, total) for name, done, total in reports if name == phase and total]
        assert counted[0][0] == 0
        assert any(0 < done < total for done, total in counted if total is not None)
        assert counted[-1] == (receipt.size_bytes, receipt.size_bytes)
    assert target.exists()
    assert latest_database_backup(maintenance.data_dir) is not None


@pytest.mark.parametrize("cancel_phase", ["copying", "verifying"])
def test_cancel_removes_partial_backup_and_preserves_existing_target(
    maintenance: DatabaseMaintenanceService, tmp_path: Path, cancel_phase: str
) -> None:
    from beatneat.application.database_maintenance import DatabaseBackupCancelled

    target = tmp_path / "keep.sqlite3"
    target.write_bytes(b"previous copy")
    cancelled = False

    def report(phase: str, done: int, _total: int | None) -> None:
        nonlocal cancelled
        if phase == cancel_phase and done > 0:
            cancelled = True

    with pytest.raises(DatabaseBackupCancelled):
        maintenance.create_backup(
            target, replace=True, progress=report, cancelled=lambda: cancelled
        )

    assert target.read_bytes() == b"previous copy"
    assert set(tmp_path.iterdir()) == {maintenance.data_dir, target}
    assert latest_database_backup(maintenance.data_dir) is None


def test_check_destination_reports_required_space_before_creating_a_file(
    maintenance: DatabaseMaintenanceService, tmp_path: Path
) -> None:
    target = tmp_path / "new-folder" / "backup.sqlite3"

    result = maintenance.check_backup_destination(target)

    assert result.same_volume
    assert result.required_bytes >= 4_000_000
    assert result.available_bytes > 0
    assert not target.parent.exists()
