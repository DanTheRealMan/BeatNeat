"""Making the database smaller at the next start (0.8.36, part LM).

A scheduled compaction copies the database while nothing can write (SQLite's exclusive lock),
checks the copy (quick_check, revision, every table's row count) and swaps it in, keeping the
previous file unchanged beside it; another open connection, too little space or a failed check
leaves the database as it was (the first two keep the plan for a later start), and the startup
restore applies it after a scheduled restore, under the writer-lease rule.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import text

from beatneat.application import database_compaction
from beatneat.application.database_compaction import (
    KEPT_PREFIX,
    PLAN_NAME,
    DatabaseCompactionError,
    DatabaseCompactionService,
    pending_compaction_document,
)
from beatneat.application.startup_restore import apply_pending_restore_at_startup
from beatneat.db import sqlite_library
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel


def _plenty(_path: Path) -> Any:
    return SimpleNamespace(free=1 << 50)


def _rows(database: Path) -> dict[str, list[tuple[Any, ...]]]:
    connection = sqlite_library.connect(f"file:{database.as_posix()}?mode=ro", uri=True)
    try:
        return {
            "inventory": connection.execute(
                "SELECT id, path, size_bytes FROM inventory_records ORDER BY id"
            ).fetchall(),
            "revision": connection.execute("SELECT version_num FROM alembic_version").fetchall(),
        }
    finally:
        connection.close()


@pytest.fixture
def database(tmp_path: Path) -> Iterator[Path]:
    """A migrated database with rows and, after deleting most of them, free pages."""

    path = tmp_path / "inventory.sqlite3"
    engine = create_database(path)
    factory = create_session_factory(engine)
    with factory.begin() as session:
        for index in range(1500):
            session.add(
                InventoryRecordModel(
                    path=f"D:\\Music\\{index:05d} " + "x" * 400 + ".mp3",
                    normalized_path=f"d:\\music\\{index:05d} " + "x" * 400 + ".mp3",
                    filename=f"{index:05d}.mp3",
                    size_bytes=index,
                    modified_time_ns=1,
                    status="ok",
                    discovered_at=datetime(2026, 11, 21, 12, tzinfo=UTC),
                )
            )
    with engine.begin() as connection:
        connection.execute(text("DELETE FROM inventory_records WHERE id > 100"))
    engine.dispose()
    yield path


def _files(folder: Path) -> list[str]:
    """The folder's files, without SQLite's own sidecars (an open connection's WAL)."""

    return sorted(p.name for p in folder.iterdir() if not p.name.endswith(("-wal", "-shm")))


def _service(database: Path, **kwargs: Any) -> DatabaseCompactionService:
    return DatabaseCompactionService(database, database.parent, disk_usage=_plenty, **kwargs)


def test_a_scheduled_compaction_makes_the_file_smaller_and_keeps_the_old_one(
    database: Path,
) -> None:
    before = _rows(database)
    size_before = database.stat().st_size
    service = _service(database)
    pending = service.schedule()
    assert (database.parent / PLAN_NAME).exists()
    assert pending.used_bytes < pending.file_bytes
    document = pending_compaction_document(database, database.parent)
    assert document["scheduled"] and document["valid"]
    assert "restore-apply" in document["applies"]

    receipt = service.apply()

    assert receipt is not None
    # The kept file stands alone: no sidecar of the old database was moved beside it.
    assert not list(database.parent.glob(f"{KEPT_PREFIX}*-wal"))
    assert not list(database.parent.glob(f"{KEPT_PREFIX}*-shm"))
    assert receipt.after_bytes < size_before
    assert receipt.kept_as.name.startswith(KEPT_PREFIX) and receipt.kept_as.exists()
    assert receipt.rows >= 100 and receipt.tables > 50
    assert _rows(database) == before
    assert _rows(receipt.kept_as) == before
    assert not (database.parent / PLAN_NAME).exists()
    assert service.apply() is None
    leftovers = [path.name for path in database.parent.iterdir() if ".tmp" in path.name]
    assert leftovers == []
    # The swapped-in file is an ordinary application database.
    create_database(database).dispose()
    assert _rows(database) == before


def test_another_open_connection_postpones_it_with_nothing_changed(database: Path) -> None:
    service = _service(database)
    service.schedule()
    names = _files(database.parent)
    # The application's own SQLite: two SQLite copies in one process (the standard library's and
    # the bundled one) do not see each other's POSIX locks on Linux, as another process's are seen.
    reader = sqlite_library.connect(database)
    try:
        reader.execute("SELECT count(*) FROM inventory_records").fetchone()
        with pytest.raises(DatabaseCompactionError, match="has the database open") as refused:
            service.apply()
    finally:
        reader.close()
    assert refused.value.retry_later
    assert service.pending() is not None
    assert _files(database.parent) == names


def test_a_long_read_postpones_it_to_a_start_that_then_compacts(database: Path) -> None:
    """0.8.64 (review T1008h, the WAL note): the Full decode check's findings read holds one read
    transaction (about 2.5 s at 310,000 Library rows), longer than the 2 s the compaction waits
    for its lock. The compaction takes the database only while no other connection has it open at
    all, so a read in a running desktop or server postpones it (the plan kept, nothing changed),
    and a later start compacts, the commits made beside the read included; its checkpoint then has
    no reader to wait for."""

    service = _service(database)
    service.schedule()
    reader = sqlite_library.connect(database)
    try:
        reader.execute("BEGIN")
        assert reader.execute("SELECT count(*) FROM inventory_records").fetchone()[0] == 100
        writer = sqlite_library.connect(database)
        try:
            writer.execute("DELETE FROM inventory_records WHERE id <= 10")
            writer.commit()
        finally:
            writer.close()
        with pytest.raises(DatabaseCompactionError, match="has the database open") as refused:
            service.apply()
        assert reader.execute("SELECT count(*) FROM inventory_records").fetchone()[0] == 100
    finally:
        reader.close()
    assert refused.value.retry_later and service.pending() is not None
    after = _rows(database)
    assert len(after["inventory"]) == 90
    receipt = service.apply()
    assert receipt is not None and service.pending() is None
    assert _rows(database) == after


def test_too_little_space_refuses_before_anything_is_written(database: Path) -> None:
    def short(_path: Path) -> Any:
        return SimpleNamespace(free=1024)

    with pytest.raises(DatabaseCompactionError, match="bytes free") as refused:
        DatabaseCompactionService(database, database.parent, disk_usage=short).schedule()
    assert refused.value.retry_later
    _service(database).schedule()
    with pytest.raises(DatabaseCompactionError, match="bytes free"):
        DatabaseCompactionService(database, database.parent, disk_usage=short).apply()
    assert _service(database).pending() is not None


def test_a_copy_that_fails_its_check_is_removed_and_the_plan_dropped(
    database: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = _rows(database)
    service = _service(database)
    service.schedule()
    real_facts = database_compaction._facts
    calls = {"n": 0}

    def facts(connection: Any) -> tuple[str, dict[str, int]]:
        revision, counts = real_facts(connection)
        calls["n"] += 1
        if calls["n"] == 2:  # the copy's: one row short in one table
            counts = {**counts, "inventory_records": counts["inventory_records"] - 1}
        return revision, counts

    monkeypatch.setattr(database_compaction, "_facts", facts)
    with pytest.raises(DatabaseCompactionError, match="inventory_records") as refused:
        service.apply()
    assert not refused.value.retry_later
    assert service.pending() is None
    assert _rows(database) == before
    assert [path.name for path in database.parent.iterdir() if ".tmp" in path.name] == []
    assert not list(database.parent.glob(f"{KEPT_PREFIX}*"))


def test_a_failed_rename_puts_the_database_back(
    database: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = _rows(database)
    service = _service(database)
    service.schedule()
    real_rename = os.rename

    def rename(source: Any, target: Any) -> None:
        if Path(target) == database and Path(source).name.startswith(".inventory-compacting"):
            raise OSError("refused")
        real_rename(source, target)

    monkeypatch.setattr(database_compaction.os, "rename", rename)
    with pytest.raises(DatabaseCompactionError, match="refused"):
        service.apply()
    monkeypatch.setattr(database_compaction.os, "rename", real_rename)
    assert _rows(database) == before
    assert not list(database.parent.glob(f"{KEPT_PREFIX}*"))


def test_the_swap_is_undone_when_the_kept_file_turns_out_open(
    database: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = _rows(database)
    service = _service(database)
    service.schedule()
    monkeypatch.setattr(database_compaction, "_nobody_has_open", lambda _path: False)
    with pytest.raises(DatabaseCompactionError, match="undone") as refused:
        service.apply()
    assert refused.value.retry_later
    assert _rows(database) == before
    assert not list(database.parent.glob(f"{KEPT_PREFIX}*"))


def test_the_start_applies_it_under_the_writer_lease_rule(database: Path) -> None:
    service = _service(database)
    service.schedule()

    postponed = apply_pending_restore_at_startup(
        database, database.parent, holder=lambda _path: "automation API server (process 1)"
    )
    assert postponed.status == "none"
    assert postponed.compaction is not None and postponed.compaction.status == "postponed"
    assert "writer lease" in (postponed.message() or "")
    assert service.pending() is not None

    applied = apply_pending_restore_at_startup(database, database.parent, holder=lambda _p: None)
    assert applied.compaction is not None and applied.compaction.status == "applied"
    assert "made smaller" in (applied.message() or "")
    assert applied.document()["compaction"]["receipt"]["kept_as"].endswith(".sqlite3")
    nothing = apply_pending_restore_at_startup(database, database.parent, holder=lambda _p: None)
    assert nothing.compaction is None and nothing.message() is None


def test_an_invalid_plan_is_reported_and_nothing_changes(database: Path) -> None:
    (database.parent / PLAN_NAME).write_text("{not json", encoding="utf-8")
    outcome = apply_pending_restore_at_startup(database, database.parent, holder=lambda _p: None)
    assert outcome.compaction is not None and outcome.compaction.status == "failed"
    assert pending_compaction_document(database, database.parent)["valid"] is False
    assert _service(database).cancel() is True
    assert _service(database).cancel() is False


def test_the_automation_operation_schedules_reports_and_cancels(tmp_path: Path) -> None:
    from beatneat.automation.service import AutomationService
    from beatneat.config import AppPaths

    paths = AppPaths.from_base(tmp_path / "app")
    service = AutomationService.open(paths)
    try:
        scheduled = service.invoke("maintenance.database.compact", {"at_next_start": True})
        assert scheduled["scheduled"] is True and scheduled["expected_bytes"] > 0
        activity = service.system_activity()["database_restore"]
        assert activity["compaction"]["scheduled"] is True
        cancelled = service.invoke("maintenance.database.compact", {"cancel_scheduled": True})
        assert cancelled == {"cancelled": True, "scheduled": False}
        assert service.system_activity()["database_restore"]["compaction"] == {"scheduled": False}
        service.invoke("maintenance.database.compact", {"at_next_start": True})
    finally:
        service.close()
    outcome = apply_pending_restore_at_startup(
        paths.database_path, paths.data_dir, holder=lambda _p: None
    )
    assert outcome.compaction is not None and outcome.compaction.status == "applied"
