"""0.8.37 (part SC): a scan records its inspected files in batches and still records exactly what
the per-file writes recorded (``application/scan_service``, ``db/repositories``).

A changed or new file was written with ``upsert_discovered_file`` and ``mark_inspected``: two
lookups of its row and two flushes, about 3 ms a file of the ORM's own work (part QD, 0.8.35).
``InventoryRepository.record_scanned_files`` gives every row of a batch the same values with one
query for the stored rows and one flush; a commit, a block's unchanged check and every per-file
write of an error record the files waiting first.

The reference is the per-file write itself (the two calls per file, monkeypatched in), on a first
scan and a rescan after files changed, went away, arrived, failed to read or were empty, with
cover facts and the zero-length audit on.
"""

from __future__ import annotations

import os
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import event
from tests.integration.test_v0835d_parallel_scan import _rows, _table
from tests.integration.test_v0836rc_scan_fast_path import _OLD, _library, _mp3

from beatneat.application import parallel_work, scan_service
from beatneat.application.scan_service import ScanService
from beatneat.audio.media import inspect_media
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository, ScannedFile
from beatneat.domain.scope import OperationScope, ScanRoot


@pytest.fixture(autouse=True)
def _no_worker_left_behind() -> Iterator[None]:
    parallel_work.shutdown_worker_pool(wait_seconds=5.0)
    yield
    parallel_work.shutdown_worker_pool(wait_seconds=5.0)


def _per_file(self: InventoryRepository, files: Sequence[ScannedFile]) -> None:
    """The writes of 0.8.36: each file's two calls, in order."""

    for scanned in files:
        self.upsert_discovered_file(
            path=scanned.path,
            size_bytes=scanned.size_bytes,
            modified_time_ns=scanned.modified_time_ns,
            status="pending",
            observed_by_scan=True,
        )
        self.mark_inspected(path=scanned.path, **scanned.fields)


def _scan(database: Path, root: Path, *, lookups: list[str] | None = None) -> Any:
    engine = create_database(database)
    if lookups is not None:

        @event.listens_for(engine, "before_cursor_execute")
        def _count(*args: Any) -> None:
            statement = str(args[2])
            single_row = (
                "FROM inventory_records" in statement and "normalized_path = ?" in statement
            )
            if single_row and statement.lstrip().upper().startswith("SELECT"):
                lookups.append(statement)

    service = ScanService(
        create_session_factory(engine),
        inspector=inspect_media,
        batch_size=16,
        progress_every=10,
        cover_facts_at_scan=True,
        zero_length_at_scan=True,
    )
    result = service.scan(
        OperationScope(roots=(ScanRoot(path=root, recursive=True),)),
        progress_callback=lambda _progress: None,
    )
    engine.dispose()
    return result


def _same(first: Path, second: Path) -> None:
    assert _rows(first, InventoryRecordModel, "normalized_path") == _rows(
        second, InventoryRecordModel, "normalized_path"
    )
    for table in ("cover_facts", "unsupported_media_files", "scan_roots"):
        assert _table(first, table) == _table(second, table), table


def test_batched_writes_record_what_the_per_file_writes_recorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "library"
    paths = _library(root)
    (root / "Odd" / "empty.mp3").write_bytes(b"")
    os.utime(root / "Odd" / "empty.mp3", (_OLD, _OLD))
    reference, batched = tmp_path / "reference.sqlite3", tmp_path / "batched.sqlite3"

    def both() -> tuple[Any, Any]:
        with monkeypatch.context() as patch:
            patch.setattr(InventoryRepository, "record_scanned_files", _per_file)
            here = _scan(reference, root)
        return here, _scan(batched, root)

    first = both()
    assert first[0].files_seen == first[1].files_seen == 62
    assert (first[0].errors, first[0].zero_length_recorded, first[0].cover_facts_recorded) == (
        first[1].errors,
        first[1].zero_length_recorded,
        first[1].cover_facts_recorded,
    )
    assert first[1].zero_length_recorded == 1 and first[1].cover_facts_recorded > 50
    _same(reference, batched)

    # Files change, go and arrive; one more becomes unreadable.
    _mp3(paths[3], 103)
    paths[7].write_bytes(paths[7].read_bytes()[:-1] + b"!")
    os.utime(paths[7], (_OLD, _OLD))
    paths[11].unlink()
    paths[20].write_bytes(b"\x00not audio" * 50)
    os.utime(paths[20], (_OLD, _OLD))
    _mp3(root / "New" / "Album" / "01 New.mp3", 500)
    second = both()
    assert second[0].files_seen == second[1].files_seen == 62
    assert second[0].errors == second[1].errors
    assert second[0].reconciled_unavailable == second[1].reconciled_unavailable == 1
    _same(reference, batched)


def test_a_batch_looks_its_rows_up_together(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "library"
    _library(root)
    lookups: list[str] = []
    _scan(tmp_path / "inventory.sqlite3", root, lookups=lookups)
    # 61 new files: 0.8.36 looked each file's row up twice (122 single-row lookups); now only
    # the error file's per-file writes look a row up (twice).
    assert len(lookups) <= 4

    # Each commit holds every file before it: a scan stopped part-way left recorded rows only.
    monkeypatch.setattr(scan_service, "SCAN_WRITE_BATCH", 1000)
    database = tmp_path / "stopped.sqlite3"
    engine = create_database(database)
    factory = create_session_factory(engine)
    seen: list[int] = []

    class StopAfter:
        def is_cancelled(self) -> bool:
            return len(seen) >= 3

    service = ScanService(factory, inspector=inspect_media, batch_size=16, progress_every=10)
    result = service.scan(
        OperationScope(roots=(ScanRoot(path=root, recursive=True),)),
        progress_callback=lambda found: seen.append(found.files_seen),
        cancellation_token=StopAfter(),
    )
    assert result.cancelled
    with factory() as session:
        recorded = session.query(InventoryRecordModel).count()
    engine.dispose()
    assert recorded == result.files_seen - result.errors or recorded >= 30
