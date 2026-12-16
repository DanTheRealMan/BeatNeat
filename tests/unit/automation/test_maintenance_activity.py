from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from beatneat import cli
from beatneat.application.activity_feed import read_activity
from beatneat.application.maintenance_activity import MaintenanceActivity
from beatneat.automation.api import create_api_app
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore


@pytest.mark.allow_loopback
def test_maintenance_outcomes_are_append_only_through_the_writer(tmp_path: Path) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path))
    try:
        client = TestClient(create_api_app(service, api_token="test-maintenance-token"))
        url = "/v1/operations/maintenance.activity.record"
        arguments = {
            "operation_id": uuid4().hex,
            "scope": "Application database",
            "event": "STARTED",
            "message": "Database backup",
        }
        assert client.post(url, json={"arguments": arguments}).status_code == 401
        client.headers["Authorization"] = "Bearer test-maintenance-token"

        def post(**changes: str) -> int:
            return client.post(url, json={"arguments": {**arguments, **changes}}).status_code

        assert post(event="REWRITTEN") == 400
        assert post(operation_id="invalid") == 400
        assert post() == 200
        assert post(event="COMPLETED", message="Verified 3 MiB") == 200
        assert post(event="FAILED", message="Contradict the terminal event") == 400
        completed, started = WorkflowActivityEventStore(service.session_factory).list_recent()
        assert completed.operation_id == started.operation_id
        assert completed.operation_kind == started.operation_kind == "tool_run"
        assert completed.source_path == started.source_path == "Maintenance · Application database"
        assert [started.event_type, completed.event_type] == ["STARTED", "COMPLETED"]
        assert completed.message == "Verified 3 MiB"
    finally:
        service.close()


def test_server_startup_settles_only_its_unfinished_maintenance(tmp_path: Path) -> None:
    paths = AppPaths.from_base(tmp_path)
    service = AutomationService.open(paths)
    try:
        orphan = uuid4().hex
        finished = uuid4().hex
        service.record_maintenance_activity(orphan, "Backup folder", "STARTED", "Database backup")
        service.record_maintenance_activity(finished, "Other folder", "STARTED", "Database backup")
        service.record_maintenance_activity(finished, "Other folder", "COMPLETED", "Verified copy")
        local = MaintenanceActivity(service.session_factory, "Database backup", "Local folder")
        assert local.record("STARTED")
    finally:
        service.close()

    restarted = AutomationService.open(paths)
    try:
        cli._run_startup_recovery(restarted, "test")
        cli._run_startup_recovery(restarted, "test")
        rows = WorkflowActivityEventStore(restarted.session_factory).list_recent()
        assert len(rows) == 5
        assert rows[0].message == "Interrupted - the result was not recorded; see Settings"
        assert rows[0].operation_id == rows[-1].operation_id
        assert rows[0].event_type == "FAILED"
        assert rows[1].operation_id == local.operation_id
        assert rows[1].event_type == "STARTED"
        entries = read_activity(restarted.session_factory).entries
        interrupted = next(item for item in entries if rows[0].operation_id in item.operation_ids)
        assert interrupted.outcome == "interrupted"
    finally:
        restarted.close()
