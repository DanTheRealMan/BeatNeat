"""Review probes (0.8.65, maintenance in Activity): the desktop backup with progress.

These fail on 3504b440b. They describe what a fix must guarantee, not how to build it.
"""

from contextlib import closing
from pathlib import Path

import pytest

from beatneat.application.database_maintenance import DatabaseMaintenanceService
from beatneat.db import sqlite_library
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
        connection.exec_driver_sql("CREATE TABLE beat (at INTEGER)")
    engine.dispose()
    return DatabaseMaintenanceService(source, data)


def test_backup_with_progress_finishes_while_another_connection_commits(
    maintenance: DatabaseMaintenanceService, tmp_path: Path
) -> None:
    """The live database always has a writer: the writer lease's heartbeat commits every 20 s
    (db/writer_lease.py HEARTBEAT_SECONDS), from the desktop or from the automation server.

    The progress path copies 256 pages per step (``_COPY_BATCH_PAGES``) and releases its read
    snapshot between steps, so SQLite restarts the copy from the first page after any commit by
    another connection. An 11 GB database takes far longer than 20 s to copy, so the backup
    restarts for ever. Here the "heartbeat" commits after every second step of a four-step copy;
    the released one-step copy (``progress=None``) finishes regardless.
    """

    # The app's active SQLite library: two library copies on one file break POSIX locks.
    writer = sqlite_library.connect(maintenance.database_path, isolation_level=None)
    copy_reports = 0
    restarts = 0
    last_done = -1

    def report(phase: str, done: int, _total: int | None) -> None:
        nonlocal copy_reports, restarts, last_done
        if phase != "copying":
            return
        copy_reports += 1
        if done < last_done:
            restarts += 1
        last_done = done
        if copy_reports > 60:
            raise AssertionError(f"the copy restarted {restarts} times and never finished")
        if copy_reports % 2 == 0:
            writer.execute("INSERT INTO beat VALUES (?)", (copy_reports,))

    try:
        receipt = maintenance.create_backup(tmp_path / "backup.sqlite3", progress=report)
    finally:
        writer.close()

    assert receipt.path.exists()
    assert restarts == 0
    assert copy_reports > 2
    with closing(sqlite_library.connect(receipt.path)) as copied:
        assert copied.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert copied.execute("SELECT count(*) FROM beat").fetchone() == (0,)
