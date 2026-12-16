"""Evidence about old failures stays outside recovery, writer start and the status read."""

import json
import time
from threading import Event, current_thread

import pytest
from fastapi.testclient import TestClient
from tests.unit.application.test_earlier_conversion_failures import _failed_conversion
from tests.unit.automation.test_v0751_interrupted_apply_interfaces import _mcp_call

from beatneat.application import earlier_failures as check
from beatneat.automation.api import create_api_app
from beatneat.automation.service import _CAPABILITIES, AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths
from beatneat.db import earlier_failures as candidates

pytestmark = pytest.mark.allow_loopback


def _synthetic(tmp_path, monkeypatch):
    factory, item, _, entry = _failed_conversion(tmp_path, monkeypatch)
    factory.kw["bind"].dispose()
    paths = AppPaths(tmp_path, tmp_path / "cache", tmp_path / "logs", tmp_path / "test.sqlite")
    return paths, item, entry


def test_the_server_waits_for_listening_and_writer_readiness_and_counts_once(tmp_path, monkeypatch):
    paths, _, entry = _synthetic(tmp_path, monkeypatch)
    service = AutomationService.open(paths)
    listening = Event()
    writer = Event()
    polled = Event()
    checked = Event()
    original = candidates.count_earlier_failures
    calls = []

    def ready():
        polled.set()
        return listening.is_set()

    def observe(*args, **kwargs):
        calls.append((current_thread(), listening.is_set(), writer.is_set()))
        try:
            return original(*args, **kwargs)
        finally:
            checked.set()

    monkeypatch.setattr(service, "_writes_accepted_for_runs", writer.is_set)
    monkeypatch.setattr(candidates, "count_earlier_failures", observe)
    try:
        assert "earlier_failures" not in service.recovery_attention()
        assert service.system_activity()["earlier_failures"] is None
        service.start_earlier_failure_count(ready=ready)
        assert polled.wait(3)
        assert service.system_activity()["earlier_failures"]["state"] == "waiting"
        listening.set()
        assert not checked.wait(0.3)
        writer.set()
        assert checked.wait(5)
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            result = service.system_activity()["earlier_failures"]
            if result["state"] == "done":
                break
            time.sleep(0.01)
        assert result["state"] == "done"
        assert result["total"] == result["counts"]["conversion"] == 1
        assert result["status"] == "1 earlier failure. Check it in Activity."
        assert str(tmp_path) not in str(result) and entry.entry_id not in str(result)
        assert service.system_activity()["earlier_failures"] == result
        assert len(calls) == 1
        assert calls[0][0] != current_thread() and calls[0][1:] == (True, True)
    finally:
        service.close()


def test_limit_and_offset_bound_actual_file_checks_on_every_transport(
    tmp_path, monkeypatch, capsys
):
    paths, _, _ = _synthetic(tmp_path, monkeypatch)
    service = AutomationService.open(paths)
    options = {"earlier_failures": True, "offset": 1, "limit": 1}
    seen = []

    def probe(*args, **kwargs):
        seen.append(True)
        return False

    monkeypatch.setattr(check.availability, "accessible", probe)
    try:
        endpoint = "/v1/history/recovery-attention"
        with TestClient(create_api_app(service, api_token="test-token")) as client:
            headers = {"Authorization": "Bearer test-token"}
            report = client.get(endpoint, headers=headers, params=options).json()
            assert not seen
            assert client.get(endpoint, headers=headers, params={"offset": -1}).status_code == 422
        observed = report["earlier_failures"]
        assert observed["available"] == 1 and observed["checked"] == 0
        assert observed["items"] == [] and observed["next_offset"] is None
        mcp = _mcp_call(service, "history_recovery_attention", options)
        assert mcp["earlier_failures"] == observed
    finally:
        service.close()
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    args = ["automation", "call", "history.recovery_attention", "--input", json.dumps(options)]
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out)["earlier_failures"] == observed
    assert not seen


def test_a_lost_writer_stops_the_background_check(tmp_path, monkeypatch):
    service = AutomationService.open(AppPaths.from_base(tmp_path))
    writer, entered, stopped = Event(), Event(), Event()
    writer.set()

    def slow(_factory, *, cancelled):
        entered.set()
        while not cancelled():
            time.sleep(0.01)
        stopped.set()
        raise InterruptedError("Private file")

    monkeypatch.setattr(service, "_writes_accepted_for_runs", writer.is_set)
    monkeypatch.setattr(candidates, "count_earlier_failures", slow)
    try:
        service.start_earlier_failure_count(ready=lambda: True)
        assert entered.wait(3)
        writer.clear()
        assert stopped.wait(3)
    finally:
        service.close()


def test_a_public_status_read_never_rechecks_files(tmp_path, monkeypatch):
    service = AutomationService.open(AppPaths.from_base(tmp_path))
    calls = []

    def unexpected(*args, **kwargs):
        calls.append(1)
        raise RuntimeError("private")

    monkeypatch.setattr(check, "check_earlier_failures", unexpected)
    try:
        assert "earlier_failures" not in service.invoke("history.recovery_attention", {})
        with pytest.raises(ValueError, match="earlier_failures"):
            service.invoke("history.recovery_attention", {"earlier_failures": "false"})
        assert calls == []
    finally:
        service.close()


def test_http_mcp_and_cli_recheck_only_on_request_without_giving_authority(
    tmp_path, monkeypatch, capsys
):
    paths, item, entry = _synthetic(tmp_path, monkeypatch)
    service = AutomationService.open(paths)
    options = {"limit": 1, "earlier_failures": True}
    try:
        with TestClient(create_api_app(service, api_token="test-token")) as client:
            endpoint = "/v1/history/recovery-attention"
            assert client.get(endpoint, params=options).status_code in (401, 403)
            headers = {"Authorization": "Bearer test-token"}
            usual = client.get(endpoint, headers=headers).json()
            assert "earlier_failures" not in usual
            report = client.get(endpoint, headers=headers, params=options).json()
            evidence = report.pop("earlier_failures")
            assert report == usual
            assert evidence["total"] == evidence["counts"]["output"] == 1
            assert evidence["truncated"] is False
            (row,) = evidence["items"]
            assert row["operation_id"] == entry.entry_id
            assert row["planned"] == "Convert to FLAC."
            assert row["outcome"] == "Recovery was needed."
            assert row["recorded_at"]
            assert "facts_token" not in row
        item.target.write_bytes(b"A later file")
        mcp = _mcp_call(service, "history_recovery_attention", options)
        assert mcp["earlier_failures"]["counts"]["uncertain"] == 1
        assert mcp["media_changed"] is False
    finally:
        service.close()
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    args = ["automation", "call", "history.recovery_attention", "--input", json.dumps(options)]
    assert main(args) == 0
    cli = json.loads(capsys.readouterr().out)
    assert cli["earlier_failures"] == mcp["earlier_failures"]
    assert item.target.read_bytes() == b"A later file"


def test_both_operations_describe_the_check_as_read_only():
    capabilities = {cap.name: cap for cap in _CAPABILITIES}
    for name in ("system.activity", "history.recovery_attention"):
        cap = capabilities[name]
        assert "earlier_failures" in cap.summary
        assert not cap.mutates_database and not cap.mutates_media


def test_only_counts_reach_the_run_record_even_after_a_restart(tmp_path, monkeypatch):
    paths, item, entry = _synthetic(tmp_path, monkeypatch)
    service = AutomationService.open(paths)
    operation = "history.recovery_attention"
    options = {"earlier_failures": True, "limit": 1}
    try:
        run_id = service.submit_operation_run(operation, options)["run_id"]
        service.operation_runs.wait(run_id, 15)
        completed = service.get_operation_run(run_id)
        assert completed["status"] == "completed"
        assert completed["progress"]["percent"] == 100
        assert completed["result"]["counts"]["output"] == 1
        assert completed["result"]["checked"] == 1
    finally:
        service.close()
    service = AutomationService.open(paths)
    try:
        stored = service.get_operation_run(run_id)
        assert stored["status"] == "completed"
        for document in (completed, stored):
            text = json.dumps(document)
            assert item.source.name not in text and item.target.name not in text
            assert entry.entry_id not in text
        with pytest.raises(ValueError):
            service.submit_operation_run(operation, {**options, "paths": [str(item.source)]})
        with pytest.raises(ValueError):
            service.submit_operation_run(operation, {**options, "limit": str(item.source)})
    finally:
        service.close()


@pytest.mark.parametrize("control", ["pause", "cancel", "drain"])
def test_run_stops_at_a_file_keeps_counts_and_continues_from_the_next_file(
    tmp_path, monkeypatch, control
):
    paths, _, _ = _synthetic(tmp_path, monkeypatch)
    factory, *_ = _failed_conversion(tmp_path, monkeypatch, name="Next.wav")
    factory.kw["bind"].dispose()
    service = AutomationService.open(paths)
    service.operation_runs.serve()
    pending, release = Event(), Event()
    calls = []
    original = check._read_plan

    def slow(plan):
        name = paths.database_path.with_name("Next.wav")
        if plan.row.path == str(name) and not release.is_set():
            pending.set()
            assert release.wait(10)
        calls.append(plan.row.path)
        return original(plan)

    monkeypatch.setattr(check.parallel_work, "file_read_processes", lambda settings: 1)
    monkeypatch.setattr(check, "_read_plan", slow)
    try:
        run_id = service.submit_operation_run(
            "history.recovery_attention", {"earlier_failures": True, "limit": 2}
        )["run_id"]
        assert pending.wait(10)
        progress = service.get_operation_run(run_id)["progress"]
        assert progress["percent"] == 50
        assert "Track.wav" not in str(progress)
        if control == "drain":
            service.operation_runs.stop_all_for_drain()
        else:
            getattr(service.operation_runs, control)(run_id)
        release.set()
        service.operation_runs.wait(run_id, 15)
        result = service.get_operation_run(run_id)
        assert result["status"] == ("cancelled" if control == "cancel" else "paused")
        assert "Track.wav" not in str(result)
        assert result["result"]["counts"]["output"] == 1
        if control == "drain":
            assert result["stop_reason"] == "drain"
            service.close()
            service = AutomationService.open(paths)
            monkeypatch.setattr(service.operation_runs, "_writes_accepted", lambda: True)
            monkeypatch.setattr(service.operation_runs, "_resume_policy", lambda: "automatic")
            before = list(calls)
            restart = service.operation_runs.resume_drained_runs()
            assert restart["resumed"] == []
            assert restart["left_paused"][0]["reason"] == "manual"
            assert calls == before
        if control == "pause":
            with pytest.raises(ValueError):
                service.operation_runs.resume(run_id, {"paths": [str(tmp_path / "private.wav")]})
            service.operation_runs.resume(run_id)
            service.operation_runs.wait(run_id, 15)
            done = service.get_operation_run(run_id)
            assert done["status"] == "completed"
            assert done["result"]["counts"]["output"] == 2
            assert sum(name.endswith("Track.wav") for name in calls) == 1
    finally:
        release.set()
        service.close()


def test_no_drive_or_media_access_for_the_background_count(tmp_path, monkeypatch):
    paths, _, _ = _synthetic(tmp_path, monkeypatch)
    service = AutomationService.open(paths)
    touched = []

    def forbidden(*args, **kwargs):
        touched.append(True)
        raise RuntimeError("No file or drive on startup")

    monkeypatch.setattr(check.availability, "accessible", forbidden)
    monkeypatch.setattr(check.conversion, "_matches_bytes", forbidden)
    monkeypatch.setattr(service, "_writes_accepted_for_runs", lambda: True)
    try:
        service.start_earlier_failure_count(ready=lambda: True)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            status = service.system_activity()["earlier_failures"]
            if status["state"] in {"done", "failed"}:
                break
            time.sleep(0.03)
        assert not touched
        assert status["state"] == "done"
        assert status["counts"] == {"conversion": 1, "companion": 0, "removal": 0}
        assert status["total"] == 1
    finally:
        service.close()
