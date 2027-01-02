from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from threading import Event
from typing import Any

import pytest

from beatneat.application.intake_inbox import IntakeFile
from beatneat.automation import intake_operations
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.intake_repository import IntakeRepository
from beatneat.db.models import FingerprintModel, InventoryRecordModel
from beatneat.db.repositories import InventoryRepository


@pytest.fixture
def inbox_service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    root = tmp_path / "Incoming"
    root.mkdir()
    settings = UserSettings(intake_folders=[str(root)])
    monkeypatch.setattr(service, "_settings", lambda: settings)
    try:
        yield service, root, settings
    finally:
        service.close()


def test_full_auto_holds_configured_and_discovered_intake_paths(
    inbox_service: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, root, settings = inbox_service
    source = root / "Arrival.wav"
    with pytest.raises(ValueError, match="Full Auto is off for intake files"):
        service.preview_full_auto([source])
    with service.session_factory.begin() as session:
        IntakeRepository(session).remember([(source, 32, 100)])
    monkeypatch.setattr(
        service, "_settings", lambda: settings.model_copy(update={"intake_folders": []})
    )
    with pytest.raises(ValueError, match="Full Auto is off for intake files"):
        service.execute_full_auto([source], confirmation_id="unconfirmed")


def test_intake_stop_leaves_future_work_without_calling_the_pipeline(
    inbox_service: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, root, _ = inbox_service
    source = root / "Arrival.mp3"
    source.write_bytes(b"synthetic bytes")
    facts = source.stat()
    settled = IntakeFile(source, facts.st_size, facts.st_mtime_ns)
    monkeypatch.setattr(intake_operations, "discover_intake_files", lambda *args, **kw: [settled])
    monkeypatch.setattr(
        service, "process_library", lambda *args, **kw: pytest.fail("processing after Stop")
    )
    outcome = service.run_intake_inbox(is_cancelled=lambda: True)
    assert outcome["cancelled"] is True
    assert source.read_bytes() == b"synthetic bytes"


def test_the_same_intake_operation_run_can_continue_after_stop(
    inbox_service: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _, _ = inbox_service
    service.operation_runs.background = True
    first_discovery, release = Event(), Event()
    calls = 0

    def discover(*_args: Any, **_kwargs: Any) -> list[IntakeFile]:
        nonlocal calls
        calls += 1
        if calls == 1:
            first_discovery.set()
            assert release.wait(10)
        return []

    from beatneat.automation import inbox_run

    def work(*args: Any, **kwargs: Any) -> dict[str, Any]:
        discover()
        return {"status": "checked", "folders": []}

    monkeypatch.setattr(inbox_run, "tick", work)
    try:
        run_id = service.submit_operation_run("library.intake.run")["run_id"]
        assert first_discovery.wait(10)
        service.stop_operation_run(run_id)
        release.set()
        stopped = service.get_operation_run(run_id, wait_seconds=10)
        assert stopped["status"] == "paused"
        assert stopped["stop_reason"] == "paused"
        assert stopped["controls"]["resume"]
        service.resume_operation_run(run_id)
        resumed = service.get_operation_run(run_id, wait_seconds=10)
        assert resumed["status"] == "completed"
        assert calls == 2
    finally:
        release.set()


def test_intake_without_folders_does_not_discover_files(
    inbox_service: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _, settings = inbox_service
    monkeypatch.setattr(
        service, "_settings", lambda: settings.model_copy(update={"intake_folders": []})
    )
    monkeypatch.setattr(
        intake_operations, "discover_intake_files", lambda *args, **kw: pytest.fail("discovery")
    )
    assert service.run_intake_inbox()["count"] == 0


def test_intake_ranks_a_matching_library_file_and_skips_unchanged_arrivals(
    inbox_service: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, root, _ = inbox_service
    source = root / "Arrival.flac"
    source.write_bytes(b"synthetic source")
    facts = source.stat()
    found = IntakeFile(source, facts.st_size, facts.st_mtime_ns)
    library = tmp_path / "Library" / "Track.mp3"
    monkeypatch.setattr(intake_operations, "discover_intake_files", lambda *args, **kw: [found])
    monkeypatch.setattr(intake_operations, "settled_file", lambda *args: found)
    with service.session_factory.begin() as session:
        fingerprint = FingerprintModel(
            algorithm="chromaprint",
            algorithm_version="2",
            duration_ms=60_000,
            fingerprint_payload="synthetic",
            fingerprint_digest="a" * 64,
            generated_at=datetime.now(UTC),
        )
        session.add(fingerprint)
        record = InventoryRepository(session).upsert_discovered_file(
            path=library, size_bytes=10, modified_time_ns=50, status="ok"
        )
        existing = session.get(InventoryRecordModel, record.id)
        assert existing is not None
        existing.current_fingerprint_id = fingerprint.id
        existing.fingerprint_state = "ready"
        fingerprint_id = fingerprint.id

    def scan(*, selected_files: list[Path]) -> None:
        assert selected_files == [source]
        with service.session_factory.begin() as session:
            InventoryRepository(session).upsert_discovered_file(
                path=source,
                size_bytes=found.size_bytes,
                modified_time_ns=found.modified_time_ns,
                status="ok",
            )

    def process(paths: list[Path], **_: Any) -> dict[str, bool]:
        assert paths == [source]
        with service.session_factory.begin() as session:
            record = InventoryRepository(session).get_by_path(source)
            assert record is not None
            persisted = session.get(InventoryRecordModel, record.id)
            assert persisted is not None
            persisted.current_fingerprint_id = fingerprint_id
            persisted.fingerprint_state = "ready"
        return {"cancelled": False}

    monkeypatch.setattr(service, "scan", scan)
    monkeypatch.setattr(service, "process_library", process)
    outcome = service.run_intake_inbox()
    assert outcome["verdicts"] == {"better_copy": 1}
    assert outcome["media_changed"] is False
    listed = service.invoke("library.intake.list")["items"]
    assert [(row["verdict"], row["library_path"]) for row in listed] == [
        ("better_copy", str(library))
    ]
    assert service.run_intake_inbox()["scope_count"] == 0
    assert source.read_bytes() == b"synthetic source"


def test_scheduled_intake_submits_only_with_a_ready_writer_and_no_active_run(
    inbox_service: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _, _ = inbox_service
    submissions = []
    active = 1

    def submit(operation: str, arguments: dict[str, str], *, transport: str) -> dict[str, str]:
        submissions.append((operation, arguments, transport))
        return {"run_id": "intake-run"}

    monkeypatch.setattr(service.operation_runs, "list_runs", lambda **_: {"total": active})
    monkeypatch.setattr(service.operation_runs, "submit", submit)
    moment = datetime(2026, 10, 7, 3, tzinfo=UTC)
    assert intake_operations.submit_scheduled_intake(service, moment) is None
    monkeypatch.setattr(service, "_writes_accepted_for_runs", lambda: True)
    assert intake_operations.submit_scheduled_intake(service, moment) is None
    active = 0
    assert intake_operations.submit_scheduled_intake(service, moment) == "intake-run"
    assert submissions == [
        ("library.intake.run", {"scheduled_for": moment.isoformat()}, "schedule")
    ]
