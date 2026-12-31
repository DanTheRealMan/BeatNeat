"""Application scan-service integration tests."""

from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.scan_service import ScanService
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel, ScanJobModel
from beatneat.db.repositories import (
    InventoryRepository,
    RootRepository,
    ScanJobRepository,
)
from beatneat.domain.library import metadata_inspection_current
from beatneat.domain.scope import OperationScope, ScanRoot


class RecordingInspector:
    """Test double that records inspected paths and isolates configured failures."""

    def __init__(self, failing_path: Path | None = None) -> None:
        self.failing_path = failing_path
        self.calls: list[Path] = []

    def __call__(self, path: Path) -> object:
        self.calls.append(path)
        if path == self.failing_path:
            raise OSError("synthetic read failure")
        return {
            "status": "ok",
            "error_message": None,
            "title": path.stem,
            "artist": "Artist",
            "album": "Album",
            "album_artist": None,
            "track_number": None,
            "track_total": None,
            "disc_number": None,
            "disc_total": None,
            "year": None,
            "date": None,
            "genre": None,
            "artwork_count": 0,
            "duration_seconds": None,
            "bitrate": None,
            "sample_rate": None,
            "channels": None,
        }


def _touch(path: Path, payload: bytes = b"id3") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return path


def test_inventory_relocation_is_single_row_and_fails_closed_for_unknown_or_occupied_paths(
    tmp_path: Path,
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    source = tmp_path / "incoming" / "source.mp3"
    target = tmp_path / "Artist" / "Album" / "01 - Song.mp3"
    occupied = tmp_path / "occupied.mp3"

    with session_factory.begin() as session:
        inventory = InventoryRepository(session)
        inventory.upsert_discovered_file(
            path=source, size_bytes=10, modified_time_ns=1, status="pending"
        )
        inventory.upsert_discovered_file(
            path=occupied, size_bytes=20, modified_time_ns=2, status="pending"
        )
        with pytest.raises(ValueError, match="unknown path"):
            inventory.relocate_discovered_file(
                source_path=tmp_path / "missing.mp3",
                target_path=target,
                size_bytes=30,
                modified_time_ns=3,
                status="ok",
            )
        with pytest.raises(ValueError, match="existing inventory path"):
            inventory.relocate_discovered_file(
                source_path=source,
                target_path=occupied,
                size_bytes=30,
                modified_time_ns=3,
                status="ok",
            )
        moved = inventory.relocate_discovered_file(
            source_path=source,
            target_path=target,
            size_bytes=30,
            modified_time_ns=3,
            status="ok",
        )
        unchanged = inventory.relocate_discovered_file(
            source_path=target,
            target_path=target,
            size_bytes=30,
            modified_time_ns=3,
            status="ok",
        )

        assert inventory.get_by_path(source) is None
        assert inventory.get_by_path(target) == unchanged
        assert moved.id == unchanged.id
        assert unchanged.filename == "01 - Song.mp3"


def test_scan_marks_unavailable_roots_without_aborting(tmp_path: Path) -> None:
    """Unavailable roots are persisted as offline instead of interpreted as deletion."""
    from beatneat.application.activity_feed import ScanDescription, read_activity

    engine = create_database(tmp_path / "inventory.sqlite3")
    session_factory = create_session_factory(engine)
    missing = tmp_path / "missing"

    result = ScanService(session_factory, inspector=RecordingInspector()).scan(
        OperationScope(roots=(ScanRoot(missing),))
    )

    assert result.files_seen == 0
    with session_factory() as session:
        roots = RootRepository(session).list_roots()
    assert roots[0].path == missing
    assert roots[0].available is False
    assert "unavailable" in (roots[0].last_error or "")
    assert result.unavailable_roots == 1
    empty = tmp_path / "empty"
    empty.mkdir()
    online = ScanService(session_factory, inspector=RecordingInspector()).scan(
        OperationScope(roots=(ScanRoot(empty),))
    )
    assert online.files_seen == 0 and online.unavailable_roots == 0
    missing.mkdir()
    scans = {
        entry.key: entry.description
        for entry in read_activity(session_factory).entries
        if isinstance(entry.description, ScanDescription)
    }
    assert scans[f"scan:{result.job_id}"].unavailable_folders
    assert not scans[f"scan:{online.job_id}"].unavailable_folders


def test_scan_persists_per_file_errors_and_continues(tmp_path: Path) -> None:
    """One unreadable/corrupt file records an error without stopping the scan."""
    good = _touch(tmp_path / "good.mp3")
    bad = _touch(tmp_path / "bad.mp3")
    engine = create_database(tmp_path / "inventory.sqlite3")
    session_factory = create_session_factory(engine)

    result = ScanService(session_factory, inspector=RecordingInspector(failing_path=bad)).scan(
        OperationScope(roots=(ScanRoot(tmp_path, recursive=False),))
    )

    assert result.files_seen == 2
    with session_factory() as session:
        inventory = InventoryRepository(session)
        good_row = inventory.get_by_path(good)
        bad_row = inventory.get_by_path(bad)
    assert good_row is not None
    assert good_row.status == "ok"
    assert bad_row is not None
    assert bad_row.status == "error"
    assert "synthetic read failure" in (bad_row.error_message or "")


def test_repeat_scan_upserts_unchanged_files_and_skips_inspection(tmp_path: Path) -> None:
    """A restart/repeat scan keeps one row and avoids inspecting unchanged paths."""
    path = _touch(tmp_path / "stable.mp3")
    engine = create_database(tmp_path / "inventory.sqlite3")
    session_factory = create_session_factory(engine)
    first_inspector = RecordingInspector()
    second_inspector = RecordingInspector()
    scope = OperationScope(roots=(ScanRoot(tmp_path, recursive=False),))

    ScanService(session_factory, inspector=first_inspector).scan(scope)
    repeated = ScanService(session_factory, inspector=second_inspector).scan(scope)

    with session_factory() as session:
        inventory = InventoryRepository(session)
        rows = inventory.list_page(limit=10, offset=0)
    assert len(rows) == 1
    assert rows[0].path == path
    assert first_inspector.calls == [path]
    assert second_inspector.calls == []
    assert repeated.files_seen == 1


def test_scan_reinspects_legacy_inventory_without_complete_credit_snapshot(tmp_path: Path) -> None:
    path = _touch(tmp_path / "legacy.mp3")
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    first = RecordingInspector()
    second = RecordingInspector()
    scope = OperationScope(roots=(ScanRoot(tmp_path, recursive=False),))
    ScanService(session_factory, inspector=first).scan(scope)
    with session_factory.begin() as session:
        model = session.scalar(
            select(InventoryRecordModel).where(InventoryRecordModel.path == str(path))
        )
        assert model is not None
        model.metadata_inspection_version = None

    ScanService(session_factory, inspector=second).scan(scope)

    assert second.calls == [path]
    with session_factory() as session:
        record = InventoryRepository(session).get_by_path(path)
    assert record is not None and record.metadata_inspection_version == 6


def test_the_next_scan_reads_an_m4a_with_two_channels_once_more(tmp_path: Path) -> None:
    """0.9.10: a mono AAC song was stored with two channels; Duplicates kept it from its MP3."""

    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    paths = [tmp_path / name for name in ("mono.m4a", "one.m4a", "song.flac")]
    for path in paths:
        path.write_bytes(b"synthetic")
    scope = OperationScope(roots=(ScanRoot(tmp_path, recursive=False),))
    ScanService(session_factory, inspector=RecordingInspector()).scan(scope)
    with session_factory.begin() as session:
        for path, channels in zip(paths, (2, 1, 2), strict=True):
            model = session.scalar(
                select(InventoryRecordModel).where(InventoryRecordModel.path == str(path))
            )
            assert model is not None
            model.metadata_inspection_version, model.channels = 5, channels
            # Its tags are current, so Review does not ask for a scan.
            assert metadata_inspection_current(5, path)

    again, later = RecordingInspector(), RecordingInspector()
    ScanService(session_factory, inspector=again).scan(scope)
    ScanService(session_factory, inspector=later).scan(scope)
    assert again.calls == [paths[0]] and later.calls == []


def test_scan_persists_completed_job_scope_and_progress(tmp_path: Path) -> None:
    """Every scan is a durable job with its immutable scope and final counters."""
    _touch(tmp_path / "one.mp3")
    _touch(tmp_path / "two.mp3")
    engine = create_database(tmp_path / "inventory.sqlite3")
    session_factory = create_session_factory(engine)
    scope = OperationScope(roots=(ScanRoot(tmp_path, recursive=False),))

    result = ScanService(session_factory, inspector=RecordingInspector(), batch_size=1).scan(scope)

    with session_factory() as session:
        job = ScanJobRepository(session).get(result.job_id)
    assert job is not None
    assert job.status == "completed"
    assert job.files_seen == 2
    assert job.files_completed == 2
    assert job.error_count == 0
    assert job.scope_snapshot == {
        "roots": [{"path": str(tmp_path), "recursive": False}],
        "selected_files": [],
    }


def test_scanned_files_are_exposed_as_bounded_automatic_fingerprint_work(
    tmp_path: Path,
) -> None:
    first = _touch(tmp_path / "one.mp3")
    second = _touch(tmp_path / "two.mp3")
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    ScanService(session_factory, inspector=RecordingInspector()).scan(
        OperationScope(roots=(ScanRoot(tmp_path, recursive=False),))
    )

    with session_factory() as session:
        pending = InventoryRepository(session).list_pending_fingerprint_paths(limit=1)
        # 0.7.95: the batch follows the inventory order (the record ids), which follows the
        # directory's own listing order: alphabetical on NTFS, the name hash on ext4 (the CI
        # runners' and WSL's file systems order these two names differently).
        by_id = session.scalars(
            select(InventoryRecordModel.path).order_by(InventoryRecordModel.id)
        ).all()

    assert sorted(Path(path) for path in by_id) == sorted([first, second])
    assert pending == (Path(by_id[0]),)
    assert Path(by_id[1]) not in pending


def test_scan_resumes_from_persisted_scope_snapshot(tmp_path: Path) -> None:
    """A queued/interrupted job resumes its original scope, not current UI state."""
    path = _touch(tmp_path / "resume.mp3")
    engine = create_database(tmp_path / "inventory.sqlite3")
    session_factory = create_session_factory(engine)
    original_scope = OperationScope(roots=(ScanRoot(tmp_path, recursive=False),))
    with session_factory() as session:
        jobs = ScanJobRepository(session)
        queued = jobs.create_queued(original_scope)
        session.commit()
    inspector = RecordingInspector()

    result = ScanService(session_factory, inspector=inspector).resume(queued.id)

    assert result.job_id == queued.id
    assert inspector.calls == [path]
    with session_factory() as session:
        resumed = ScanJobRepository(session).get(queued.id)
    assert resumed is not None
    assert resumed.status == "completed"


@pytest.mark.parametrize(
    "scope_snapshot",
    ('{"roots":"not-a-list","selected_files":[]}', "{not-valid-json"),
)
def test_resume_marks_malformed_scope_snapshot_failed(tmp_path: Path, scope_snapshot: str) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        queued = ScanJobRepository(session).create_queued(
            OperationScope(roots=(ScanRoot(tmp_path),))
        )
        model = session.get(ScanJobModel, queued.id)
        assert model is not None
        model.scope_snapshot = scope_snapshot
        session.commit()

    with pytest.raises((TypeError, ValueError)):
        ScanService(session_factory, inspector=RecordingInspector()).resume(queued.id)

    with session_factory() as session:
        failed = ScanJobRepository(session).get(queued.id)
    assert failed is not None
    assert failed.status == "failed"
    assert failed.last_error


def test_resume_rejects_empty_root_instead_of_scanning_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    unexpected = _touch(tmp_path / "unexpected.mp3")
    monkeypatch.chdir(tmp_path)
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        queued = ScanJobRepository(session).create_queued(
            OperationScope(roots=(ScanRoot(tmp_path),))
        )
        model = session.get(ScanJobModel, queued.id)
        assert model is not None
        model.scope_snapshot = '{"roots":[{"path":"","recursive":false}],"selected_files":[]}'
        session.commit()
    inspector = RecordingInspector()

    with pytest.raises(ValueError, match="root path"):
        ScanService(session_factory, inspector=inspector).resume(queued.id)

    assert inspector.calls == []
    assert unexpected.exists()
    with session_factory() as session:
        failed = ScanJobRepository(session).get(queued.id)
    assert failed is not None
    assert failed.status == "failed"


def test_scan_job_claim_allows_only_one_resumer(tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        queued = ScanJobRepository(session).create_queued(
            OperationScope(roots=(ScanRoot(tmp_path),))
        )
        session.commit()

    with session_factory() as first_session:
        first = ScanJobRepository(first_session).claim_running(queued.id)
        first_session.commit()
    with session_factory() as second_session:
        second = ScanJobRepository(second_session).claim_running(queued.id)
        second_session.commit()

    assert first is not None
    assert first.status == "running"
    assert second is None


def test_scan_progress_is_throttled_but_always_emits_final_count(tmp_path: Path) -> None:
    """Large scans avoid one UI event per file while still reporting final progress."""
    for index in range(5):
        _touch(tmp_path / f"progress-{index}.mp3")
    engine = create_database(tmp_path / "inventory.sqlite3")
    session_factory = create_session_factory(engine)
    progress_counts: list[int] = []

    result = ScanService(
        session_factory,
        inspector=RecordingInspector(),
        progress_every=2,
    ).scan(
        OperationScope(roots=(ScanRoot(tmp_path, recursive=False),)),
        progress_callback=lambda progress: progress_counts.append(progress.files_seen),
    )

    assert result.files_seen == 5
    assert progress_counts == [2, 4, 5]


def test_scan_can_cancel_before_inspecting_next_file(tmp_path: Path) -> None:
    """Cancellation is checked at a safe point before each file is inspected."""
    _touch(tmp_path / "cancelled.mp3")
    engine = create_database(tmp_path / "inventory.sqlite3")
    session_factory = create_session_factory(engine)

    class CancelImmediately:
        def is_cancelled(self) -> bool:
            return True

    inspector = RecordingInspector()
    result = ScanService(session_factory, inspector=inspector).scan(
        OperationScope(roots=(ScanRoot(tmp_path, recursive=False),)),
        cancellation_token=CancelImmediately(),
    )

    assert result.cancelled is True
    assert result.files_seen == 0
    assert inspector.calls == []
    with session_factory() as session:
        job = ScanJobRepository(session).get(result.job_id)
    assert job is not None
    assert job.status == "cancelled"


def test_scan_cancels_during_empty_directory_discovery(tmp_path: Path) -> None:
    """Cancellation is observed even when discovery never yields an MP3 file."""
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))

    class CancelImmediately:
        def is_cancelled(self) -> bool:
            return True

    result = ScanService(session_factory, inspector=RecordingInspector()).scan(
        OperationScope(roots=(ScanRoot(tmp_path, recursive=True),)),
        cancellation_token=CancelImmediately(),
    )

    assert result.cancelled is True
    with session_factory() as session:
        job = ScanJobRepository(session).get(result.job_id)
    assert job is not None
    assert job.status == "cancelled"


def test_no_id3_is_successful_metadata_inspection_not_failure(tmp_path: Path) -> None:
    """Absence of an ID3 header is a valid read result, not an inspection error."""
    path = _touch(tmp_path / "untagged.mp3", payload=b"audio-without-id3")
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))

    result = ScanService(
        session_factory,
        inspector=lambda _path: {"status": "no_id3", "error_message": None},
    ).scan(OperationScope(roots=(ScanRoot(tmp_path, recursive=False),)))

    assert result.errors == 0
    with session_factory() as session:
        record = InventoryRepository(session).get_by_path(path)
    assert record is not None
    assert record.status == "no_id3"
    assert record.metadata_state.value == "read"
    assert record.error_message is None


def test_no_tags_is_successful_m4a_metadata_inspection_not_failure(tmp_path: Path) -> None:
    path = _touch(tmp_path / "untagged.m4a", payload=b"synthetic-container")
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))

    result = ScanService(
        session_factory,
        inspector=lambda _path: {"status": "no_tags", "error_message": None},
    ).scan(OperationScope(roots=(ScanRoot(tmp_path, recursive=False),)))

    assert result.errors == 0
    with session_factory() as session:
        record = InventoryRepository(session).get_by_path(path)
    assert record is not None
    assert record.status == "no_tags"
    assert record.metadata_state.value == "read"


def test_completed_rescan_marks_missing_media_unavailable(tmp_path: Path) -> None:
    path = _touch(tmp_path / "removed.m4a")
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    scope = OperationScope(roots=(ScanRoot(tmp_path, recursive=False),))
    ScanService(session_factory, inspector=RecordingInspector()).scan(scope)
    path.unlink()

    result = ScanService(session_factory, inspector=RecordingInspector()).scan(scope)

    assert result.reconciled_unavailable == 1
    with session_factory() as session:
        record = InventoryRepository(session).get_by_path(path)
    assert record is not None
    assert record.status == "unavailable"


def test_inspection_errors_are_retried_on_rescan(tmp_path: Path) -> None:
    path = _touch(tmp_path / "retry.m4a")
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    scope = OperationScope(roots=(ScanRoot(tmp_path, recursive=False),))
    ScanService(session_factory, inspector=lambda _path: object()).scan(scope)
    healthy = RecordingInspector()

    result = ScanService(session_factory, inspector=healthy).scan(scope)

    assert result.errors == 0
    assert healthy.calls == [path]


def test_scan_rejects_invalid_inspector_result(tmp_path: Path) -> None:
    """Bad inspector contracts become per-file errors instead of scan aborts."""
    path = _touch(tmp_path / "bad-contract.mp3")
    engine = create_database(tmp_path / "inventory.sqlite3")
    session_factory = create_session_factory(engine)

    ScanService(session_factory, inspector=lambda _path: object()).scan(
        OperationScope(roots=(ScanRoot(tmp_path, recursive=False),))
    )

    with session_factory() as session:
        row = InventoryRepository(session).get_by_path(path)
    assert row is not None
    assert row.status == "error"
    assert "Inspector must return" in (row.error_message or "")


def test_optional_numeric_values_report_bad_types(tmp_path: Path) -> None:
    """Invalid numeric inspection values are surfaced as per-file errors."""
    path = _touch(tmp_path / "bad-number.mp3")
    engine = create_database(tmp_path / "inventory.sqlite3")
    session_factory = create_session_factory(engine)

    ScanService(session_factory, inspector=lambda _path: {"track_number": "not-a-number"}).scan(
        OperationScope(roots=(ScanRoot(tmp_path, recursive=False),))
    )

    with session_factory() as session:
        row = InventoryRepository(session).get_by_path(path)
    assert row is not None
    assert row.status == "error"
    assert "invalid literal" in (row.error_message or "")


def test_scan_batches_database_commits(tmp_path: Path) -> None:
    """Large scans commit bounded batches instead of multiple transactions per file."""

    class CountingSession(Session):
        commit_count = 0

        def commit(self) -> None:
            type(self).commit_count += 1
            super().commit()

    for index in range(5):
        _touch(tmp_path / f"song-{index}.mp3")
    engine = create_database(tmp_path / "inventory.sqlite3")
    session_factory = sessionmaker(
        bind=engine,
        class_=CountingSession,
        expire_on_commit=False,
        future=True,
    )

    ScanService(session_factory, inspector=RecordingInspector(), batch_size=2).scan(
        OperationScope(roots=(ScanRoot(tmp_path, recursive=False),))
    )

    assert CountingSession.commit_count <= 5


def test_scan_service_rejects_invalid_batch_and_progress_intervals(tmp_path: Path) -> None:
    """Invalid bounds fail at construction instead of producing unsafe scan behavior."""
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))

    with pytest.raises(ValueError, match="batch_size"):
        ScanService(session_factory, inspector=RecordingInspector(), batch_size=0)
    with pytest.raises(ValueError, match="progress_every"):
        ScanService(session_factory, inspector=RecordingInspector(), progress_every=0)


def test_fatal_progress_callback_marks_job_failed(tmp_path: Path) -> None:
    """Caller callback failures are re-raised after durable failed-job recording."""
    _touch(tmp_path / "callback.mp3")
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))

    def fail_callback(_progress: object) -> None:
        raise RuntimeError("synthetic callback failure")

    with pytest.raises(RuntimeError, match="synthetic callback failure"):
        ScanService(
            session_factory,
            inspector=RecordingInspector(),
            progress_every=1,
        ).scan(
            OperationScope(roots=(ScanRoot(tmp_path, recursive=False),)),
            progress_callback=fail_callback,
        )

    with session_factory() as session:
        job = session.scalars(select(ScanJobModel)).one()
    assert job.status == "failed"
    assert "synthetic callback failure" in (job.last_error or "")


def test_resume_rejects_missing_running_and_terminal_jobs(tmp_path: Path) -> None:
    """Only queued or interrupted jobs may enter the resume path."""
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    service = ScanService(session_factory, inspector=RecordingInspector())
    scope = OperationScope(roots=(ScanRoot(tmp_path),))

    with pytest.raises(ValueError, match="Unknown scan job"):
        service.resume("missing")
    with session_factory() as session:
        jobs = ScanJobRepository(session)
        running = jobs.create_queued(scope)
        jobs.mark_running(running.id)
        terminal = jobs.create_queued(scope)
        jobs.finish(terminal.id, status="completed")
        session.commit()

    with pytest.raises(ValueError, match="expected queued or interrupted"):
        service.resume(running.id)
    with pytest.raises(ValueError, match="terminal scan job"):
        service.resume(terminal.id)


def test_immediately_cancelled_resume_preserves_durable_progress(tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        queued = ScanJobRepository(session).create_queued(
            OperationScope(roots=(ScanRoot(tmp_path),))
        )
        model = session.get(ScanJobModel, queued.id)
        assert model is not None
        model.status = "interrupted"
        model.files_seen = 7
        model.files_completed = 6
        model.error_count = 1
        model.last_error = "prior durable error"
        session.commit()

    class CancelImmediately:
        def is_cancelled(self) -> bool:
            return True

    result = ScanService(session_factory, inspector=RecordingInspector()).resume(
        queued.id,
        cancellation_token=CancelImmediately(),
    )

    with session_factory() as session:
        cancelled = ScanJobRepository(session).get(queued.id)
    assert result.cancelled is True
    assert result.files_seen == 7
    assert result.errors == 1
    assert cancelled is not None
    assert cancelled.status == "cancelled"
    assert cancelled.files_seen == 7
    assert cancelled.files_completed == 6
    assert cancelled.error_count == 1
    assert cancelled.last_error == "prior durable error"


def test_disappearing_file_records_error_and_scan_continues(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A path disappearing after discovery becomes a completed per-file error."""
    missing = tmp_path / "vanished.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    # 0.8.36 (part RC): discovery yields each file with its folder listing's stat (none here).
    monkeypatch.setattr(
        "beatneat.application.scan_service.discover_media_entries",
        lambda _scope, **_options: iter(((missing, None),)),
    )

    result = ScanService(session_factory, inspector=RecordingInspector()).scan(
        OperationScope(roots=(ScanRoot(tmp_path, recursive=False),))
    )

    assert result.files_seen == 1
    assert result.errors == 1
    with session_factory() as session:
        row = InventoryRepository(session).get_by_path(missing)
    assert row is not None
    assert row.status == "error"


def test_inspector_object_to_record_contract_is_supported(tmp_path: Path) -> None:
    """The real ID3 inspection DTO path works in addition to mapping test doubles."""
    path = _touch(tmp_path / "object-result.mp3")
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))

    class InspectionObject:
        def to_record(self) -> dict[str, object]:
            return {"status": "ok", "title": "Object title"}

    ScanService(session_factory, inspector=lambda _path: InspectionObject()).scan(
        OperationScope(roots=(ScanRoot(tmp_path, recursive=False),))
    )

    with session_factory() as session:
        row = InventoryRepository(session).get_by_path(path)
    assert row is not None
    assert row.title == "Object title"


@pytest.mark.parametrize(
    "snapshot",
    [
        {},
        {"roots": [], "selected_files": "not-a-list"},
        {"roots": ["not-an-object"], "selected_files": []},
        {"roots": [{"path": 123, "recursive": True}], "selected_files": []},
        {"roots": [], "selected_files": [123]},
    ],
)
def test_resume_rejects_malformed_scope_snapshots(
    snapshot: dict[str, object], tmp_path: Path
) -> None:
    """Corrupt persisted scopes fail closed instead of broadening an operation."""
    import json

    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        job = ScanJobRepository(session).create_queued(OperationScope(roots=(ScanRoot(tmp_path),)))
        model = session.get(ScanJobModel, job.id)
        assert model is not None
        model.scope_snapshot = json.dumps(snapshot)
        session.commit()

    with pytest.raises(ValueError, match=r"scope|root|selected"):
        ScanService(session_factory, inspector=RecordingInspector()).resume(job.id)


def test_finishing_counts_missing_file_checks_separately(tmp_path: Path) -> None:
    for index in range(3):
        _touch(tmp_path / f"Track {index}.mp3")
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    events = []
    ScanService(factory, inspector=RecordingInspector(), report_finishing=True).scan(
        OperationScope(roots=(ScanRoot(tmp_path, recursive=False),)),
        progress_callback=events.append,
    )
    missing = [event for event in events if event.phase == "missing"]
    assert missing[0].step_done == 0
    assert missing[-1].step_done == missing[-1].step_total == 3
    assert all(event.files_seen == 3 for event in missing)
