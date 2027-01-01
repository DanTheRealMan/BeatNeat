"""v0.7.69: a server that takes the writer lease late recovers before it writes; drain.

Example: the server was restarted before the old process had
exited, started read-only, took the lease from its heartbeat about 20 s later and never ran
startup recovery (``cli._start_writer_lease`` returned before it); the first
``library.full_auto.execute`` failed with HTTP 500 ``WriterLeaseUnavailableError``.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.error
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

import beatneat.application.transaction_recovery as recovery_module
from beatneat import cli
from beatneat.application.transaction_recovery import TransactionRecoverySummary
from beatneat.automation.activity import ActivityRegistry
from beatneat.automation.api import create_api_app
from beatneat.automation.drain_client import (
    DrainClient,
    DrainClientError,
    DrainTarget,
    resolve_target,
)
from beatneat.automation.service import _CAPABILITIES, AutomationService
from beatneat.automation.writer_readiness import WriterReadiness
from beatneat.config import AppPaths
from beatneat.db.writer_lease import (
    WriterDrainingError,
    WriterLease,
    WriterLeaseUnavailableError,
    WriterRecoveringError,
)

pytestmark = pytest.mark.allow_loopback

TOKEN = "test-token-v0769"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


class _BlockingRecovery:
    """A recovery that waits until released (it runs in the late lease's recovery thread)."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.started = threading.Event()
        self.release = threading.Event()

    def __call__(self, _session_factory: object, **options: Any) -> TransactionRecoverySummary:
        self.calls.append(options)
        self.started.set()
        assert self.release.wait(30)
        return TransactionRecoverySummary(0, 0, 0, 0)


def _pair(tmp_path: Path) -> tuple[AutomationService, AutomationService, WriterLease]:
    paths = AppPaths.from_base(tmp_path / "app")
    holder_service = AutomationService.open(paths)
    holder = WriterLease(holder_service.engine, kind="old API server", heartbeat_seconds=3600)
    assert holder.start()
    late = AutomationService.open(paths)
    return holder_service, late, holder


def test_a_lease_taken_late_recovers_and_refuses_writes_until_it_has(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    recovery = _BlockingRecovery()
    monkeypatch.setattr(recovery_module, "recover_media_transactions", recovery)
    holder_service, service, holder = _pair(tmp_path)
    lease = cli._start_writer_lease(service, "automation API server", "automation api")
    try:
        readiness = service.writer_readiness
        assert readiness is not None
        # Started read-only: no recovery, writes refused with a clear 503 (was a 500).
        assert not lease.held and recovery.calls == []
        assert readiness.state == "read_only"
        with TestClient(create_api_app(service, api_token=TOKEN)) as client:
            refused = client.post(
                "/v1/operations/library.roots.add",
                json={"arguments": {"path": str(tmp_path)}},
                headers=HEADERS,
            )
            busy = client.get("/v1/status/busy", headers=HEADERS).json()
        assert refused.status_code == 503
        assert refused.headers["Retry-After"] == "20"
        assert refused.json()["detail"]["error"] == "writer_lease_unavailable"
        assert busy["ready"]["writes"] is False
        assert busy["writer"]["state"] == "read_only"
        assert busy["writer"]["recovery"]["state"] == "not_run"

        # The holder stops; the heartbeat takes the lease and recovery starts in its thread.
        holder.stop()
        assert lease.acquire()  # what the heartbeat loop calls
        assert recovery.started.wait(10)
        assert readiness.state == "recovering"
        with TestClient(create_api_app(service, api_token=TOKEN)) as client:
            refused = client.post(
                "/v1/operations/library.roots.add",
                json={"arguments": {"path": str(tmp_path)}},
                headers=HEADERS,
            )
            busy = client.get("/v1/status/busy", headers=HEADERS).json()
            assert client.get("/v1/library/roots", headers=HEADERS).status_code == 200
        assert refused.status_code == 503
        assert refused.json()["detail"]["error"] == "writer_recovering"
        assert refused.json()["detail"]["writer"]["state"] == "recovering"
        assert busy["writer"]["state"] == "recovering" and busy["ready"]["writes"] is False
        assert busy["writer"]["recovery"]["late"] is True
        # A write statement outside the recovery's own thread is refused too.
        with pytest.raises(WriterRecoveringError), service.engine.begin() as connection:
            connection.execute(text("CREATE TABLE IF NOT EXISTS scratch (id INTEGER)"))
            connection.execute(text("INSERT INTO scratch (id) VALUES (1)"))

        recovery.release.set()
        assert readiness.wait_for_recovery(10)
        assert readiness.state == "ready"
        assert len(recovery.calls) == 1
        assert recovery.calls[0]["memo_path"].name == "recovery-judgments-v1.json"
        with TestClient(create_api_app(service, api_token=TOKEN)) as client:
            added = client.post(
                "/v1/operations/library.roots.add",
                json={"arguments": {"path": str(tmp_path)}},
                headers=HEADERS,
            )
            busy = client.get("/v1/status/busy", headers=HEADERS).json()
        assert added.status_code == 200
        assert busy["ready"]["writes"] is True and busy["writer"]["state"] == "ready"
        assert busy["writer"]["recovery"]["state"] == "completed"
        assert busy["writer"]["lease_acquisitions"] == 1
    finally:
        recovery.release.set()
        lease.stop()
        holder.stop()
        service.close()
        holder_service.close()
    err = capsys.readouterr().err
    assert "read-only - another BeatNeat writer holds the database" in err
    assert "took the database writer lease; running startup recovery now" in err
    assert "startup recovery finished; writes are accepted" in err


def test_a_write_retry_that_takes_the_lease_recovers_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The write guard's own retry (every 10 s) takes the lease the same way."""

    recovery = _BlockingRecovery()
    monkeypatch.setattr(recovery_module, "recover_media_transactions", recovery)
    holder_service, service, holder = _pair(tmp_path)
    lease = cli._start_writer_lease(service, "automation MCP server", "automation mcp")
    try:
        holder.stop()
        lease._last_attempt = 0.0  # the next write statement retries the lease at once
        with pytest.raises(WriterRecoveringError), service.engine.begin() as connection:
            connection.execute(text("CREATE TABLE IF NOT EXISTS scratch (id INTEGER)"))
            connection.execute(text("INSERT INTO scratch (id) VALUES (0)"))
        assert lease.held and recovery.started.wait(10)
        recovery.release.set()
        assert service.writer_readiness is not None
        assert service.writer_readiness.wait_for_recovery(10)
        with service.engine.begin() as connection:
            connection.execute(text("CREATE TABLE IF NOT EXISTS scratch (id INTEGER)"))
            connection.execute(text("INSERT INTO scratch (id) VALUES (1)"))
    finally:
        recovery.release.set()
        lease.stop()
        holder.stop()
        service.close()
        holder_service.close()


def test_the_lease_reports_each_acquisition(tmp_path: Path) -> None:
    paths = AppPaths.from_base(tmp_path / "app")
    service = AutomationService.open(paths)
    lease = WriterLease(service.engine, kind="test", heartbeat_seconds=3600)
    seen: list[bool] = []
    lease.on_acquired = seen.append
    try:
        assert lease.start()
        assert lease.renew() and lease.acquire()  # already held: no new acquisition
        lease.release()
        assert lease.acquire()
    finally:
        lease.stop()
        service.close()
    assert seen == [True, False]
    assert lease.acquired_count == 2


def test_recovery_that_raises_does_not_keep_writes_refused() -> None:
    def broken() -> dict[str, Any]:
        raise RuntimeError("boom")

    class Held:
        held = True
        other_holder = None

    readiness = WriterReadiness(recover=broken, writes_in_flight=lambda: 0, report=lambda _m: None)
    readiness.attach(Held())
    readiness._lease_acquired(True)
    assert readiness.state == "ready"
    document = readiness.document()
    assert document["recovery"]["state"] == "failed"
    assert document["recovery"]["error"] == "RuntimeError"


# --- drain ----------------------------------------------------------------------------------------


class _HeldLease:
    held = True
    other_holder = None
    acquired_count = 1


def _drain_setup(**options: Any) -> tuple[WriterReadiness, ActivityRegistry, list[str]]:
    registry = ActivityRegistry(
        effects={
            "library.full_auto.execute": "writes media and database",
            "library.inventory.list": "read-only",
        }
    )
    readiness = WriterReadiness(
        recover=lambda: {},
        writes_in_flight=registry.writes_in_flight,
        report=lambda _message: None,
        poll_seconds=0.02,
        exit_delay_seconds=0.0,
        **options,
    )
    readiness.attach(_HeldLease())
    registry.write_gate = readiness.admit_operation
    exits: list[str] = []
    readiness.exit_hook = lambda: exits.append("exit")
    return readiness, registry, exits


def _until(condition: Any, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return bool(condition())


def test_a_drain_refuses_new_writes_waits_for_those_in_flight_then_exits() -> None:
    readiness, registry, exits = _drain_setup()
    batch = registry.begin("library.full_auto.execute", transport="http")

    document = readiness.request_drain(exit_when_drained=True, reason="deploy 0.7.69")

    assert document["state"] == "draining" and document["writes_accepted"] is False
    assert document["drain"]["reason"] == "deploy 0.7.69"
    with pytest.raises(WriterDrainingError, match="writer_draining"):
        registry.begin("library.full_auto.execute", transport="http")
    reader = registry.begin("library.inventory.list", transport="http")  # reads still run
    registry.end(reader)
    time.sleep(0.2)
    assert exits == []  # the batch in flight finishes first
    assert readiness.document()["drain"]["writes_in_flight"] == 1

    registry.end(batch)
    assert _until(lambda: exits == ["exit"])
    drained = readiness.document()
    assert drained["state"] == "drained"
    assert drained["drain"]["drained"] is True and drained["drain"]["exiting"] is True
    with pytest.raises(ValueError, match="already exiting"):
        readiness.cancel_drain()


def test_a_drain_without_exit_can_be_cancelled() -> None:
    readiness, registry, exits = _drain_setup()
    document = readiness.request_drain(exit_when_drained=False, wait_seconds=5)
    assert document["state"] == "drained" and exits == []
    with pytest.raises(WriterDrainingError):
        registry.begin("library.full_auto.execute", transport="cli")

    cancelled = readiness.cancel_drain()

    assert cancelled["cancelled"] is True and cancelled["state"] == "ready"
    registry.end(registry.begin("library.full_auto.execute", transport="cli"))
    assert readiness.cancel_drain()["cancelled"] is False


def test_a_drain_waits_for_a_running_recovery() -> None:
    release = threading.Event()

    def slow() -> dict[str, Any]:
        assert release.wait(10)
        return {}

    readiness = WriterReadiness(
        recover=slow,
        writes_in_flight=lambda: 0,
        report=lambda _m: None,
        poll_seconds=0.02,
        exit_delay_seconds=0.0,
    )
    readiness.attach(_HeldLease())
    exits: list[str] = []
    readiness.exit_hook = lambda: exits.append("exit")
    readiness._lease_acquired(False)  # a late acquisition: recovery in its own thread
    readiness.request_drain(exit_when_drained=True)
    time.sleep(0.2)
    assert exits == []
    release.set()
    assert _until(lambda: exits == ["exit"])


def test_drain_arguments_are_validated() -> None:
    readiness, _registry, _exits = _drain_setup()
    with pytest.raises(ValueError, match="wait_seconds"):
        readiness.request_drain(wait_seconds=-1)
    with pytest.raises(ValueError, match="reason"):
        readiness.request_drain(reason="x" * 501)


@pytest.mark.parametrize("route", ["/v1/system/drain/cancel", "/v1/operations/system.drain.cancel"])
def test_only_a_started_exit_marks_a_refused_cancel(tmp_path: Path, route: str) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        with TestClient(create_api_app(service, api_token=TOKEN)) as client:
            body = {} if route == "/v1/system/drain/cancel" else {"arguments": {}}
            refused = client.post(route, json=body, headers=HEADERS)
            assert refused.status_code == 400
            assert "X-BeatNeat-Error" not in refused.headers

            readiness, _registry, exits = _drain_setup()
            service.writer_readiness = readiness
            service.activity.write_gate = readiness.admit_operation
            readiness.request_drain(exit_when_drained=True)
            assert _until(lambda: exits == ["exit"])
            exiting = client.post(route, json=body, headers=HEADERS)
            assert exiting.status_code == 400
            assert exiting.headers.get("X-BeatNeat-Error") == "writer_exiting"
            assert isinstance(exiting.json()["detail"], str)
            assert readiness.document()["drain"]["exiting"]
    finally:
        service.close()


def test_drain_on_every_interface(tmp_path: Path) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        catalog = {item.name: item for item in _CAPABILITIES}
        assert catalog["system.drain"].controls_server
        assert catalog["system.drain.cancel"].controls_server
        assert service.activity.effect_of("system.drain") == "controls the server"
        # No writer lease in this process: refused (a 400 on HTTP).
        with pytest.raises(ValueError, match="no writer lease"):
            service.invoke("system.drain", {})
        with TestClient(create_api_app(service, api_token=TOKEN)) as client:
            assert client.post("/v1/system/drain", json={}, headers=HEADERS).status_code == 400
            assert (
                client.post("/v1/system/drain", json={"bogus": 1}, headers=HEADERS).status_code
                == 422
            )

        readiness, _registry, exits = _drain_setup()
        service.writer_readiness = readiness
        service.activity.write_gate = readiness.admit_operation
        with TestClient(create_api_app(service, api_token=TOKEN)) as client:
            drained = client.post(
                "/v1/system/drain",
                json={"exit_when_drained": False, "wait_seconds": 5, "reason": "test"},
                headers=HEADERS,
            ).json()
            busy = client.get("/v1/status/busy", headers=HEADERS).json()
            refused = client.post(
                "/v1/operations/library.roots.add",
                json={"arguments": {"path": str(tmp_path)}},
                headers=HEADERS,
            )
            cancelled = client.post("/v1/system/drain/cancel", headers=HEADERS).json()
        assert drained["writer"]["state"] == "drained" and exits == []
        assert busy["writer"]["drain"]["reason"] == "test"
        assert refused.status_code == 503
        assert refused.json()["detail"]["error"] == "writer_draining"
        assert refused.headers["Retry-After"] == "30"
        assert cancelled["cancelled"] is True and cancelled["writer"]["state"] == "ready"

        assert service.invoke("system.drain", {"exit_when_drained": False})["writer"]["drain"]
        assert service.invoke("system.drain.cancel")["cancelled"] is True

        from beatneat.automation.mcp_server import create_mcp_server

        server = create_mcp_server(service)
        tools = {tool.name: tool for tool in server._tool_manager.list_tools()}
        assert {"system_drain", "system_drain_cancel"} <= set(tools)
        assert tools["system_drain"].annotations is not None
        assert tools["system_drain"].annotations.read_only_hint is False
        assert tools["system_drain"].annotations.destructive_hint is False
    finally:
        service.close()


def test_writer_errors_carry_codes_and_retry_hints() -> None:
    assert WriterLeaseUnavailableError.code == "writer_lease_unavailable"
    assert issubclass(WriterRecoveringError, WriterLeaseUnavailableError)
    assert issubclass(WriterDrainingError, WriterLeaseUnavailableError)
    assert WriterRecoveringError.code == "writer_recovering"
    assert WriterDrainingError.code == "writer_draining"


# --- the terminal client --------------------------------------------------------------------------


class _Response:
    def __init__(self, document: Any) -> None:
        self._body = json.dumps(document).encode()

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None


def test_the_drain_client_waits_for_the_drain_and_the_exit() -> None:
    requests: list[tuple[str, str, Any]] = []
    states = iter(
        [
            {
                "writes_in_flight": 1,
                "operations": [{"operation": "library.full_auto.execute", "writes": True}],
                "process": {"pid": 4242},
                "writer": {"drain": {"drained": False}},
            },
            {
                "writes_in_flight": 0,
                "operations": [],
                "process": {"pid": 4242},
                "writer": {"drain": {"drained": True}},
            },
            None,
        ]
    )
    alive = iter([True, False])

    def opener(request: Any, timeout: float) -> _Response:
        body = None if request.data is None else json.loads(request.data)
        requests.append((request.get_method(), request.full_url, body))
        assert request.headers["Authorization"] == "Bearer secret-token"
        if request.full_url.endswith("/v1/system/drain"):
            return _Response({"writer": {"state": "draining"}})
        document = next(states)
        if document is None:
            raise urllib.error.URLError("connection refused")
        return _Response(document)

    client = DrainClient(
        DrainTarget("http://127.0.0.1:8765", "secret-token", "argument"),
        opener=opener,
        sleep=lambda _s: None,
        process_exists=lambda _pid: next(alive),
    )
    progress: list[str] = []
    assert client.drain(exit_when_drained=True, reason="deploy")["writer"]["state"] == "draining"
    outcome = client.wait(exit_when_drained=True, wait_seconds=60, progress=progress.append)

    assert outcome == "exited"
    assert requests[0] == (
        "POST",
        "http://127.0.0.1:8765/v1/system/drain",
        {"exit_when_drained": True, "reason": "deploy"},
    )
    assert progress[0] == "draining: 1 write(s) in flight (library.full_auto.execute)"
    assert progress[1] == "drained; waiting for the server to exit"


def test_the_drain_client_times_out_and_reports_refusals() -> None:
    clock = {"now": 0.0}

    def opener(request: Any, timeout: float) -> _Response:
        if request.full_url.endswith("/cancel"):
            raise urllib.error.HTTPError(request.full_url, 400, "bad", {}, None)  # type: ignore[arg-type]
        return _Response({"writes_in_flight": 1, "operations": [], "writer": {"drain": {}}})

    def sleep(seconds: float) -> None:
        clock["now"] += seconds + 1

    client = DrainClient(
        DrainTarget("http://x", "token-123456", "argument"),
        opener=opener,
        sleep=sleep,
        clock=lambda: clock["now"],
        process_exists=lambda _pid: False,
    )
    assert client.wait(exit_when_drained=True, wait_seconds=5) == "timeout"
    with pytest.raises(DrainClientError, match="HTTP 400"):
        client.cancel()


def test_the_drain_client_finds_the_server_and_token_without_the_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    connection = tmp_path / "automation-api.json"
    token_file = tmp_path / "automation-api-token.txt"
    token_file.write_text("published-token\n", encoding="utf-8")
    connection.write_text(
        json.dumps({"url": "http://127.0.0.1:9911/", "token_file": str(token_file)}),
        encoding="utf-8",
    )
    target = resolve_target(connection_file=connection, environment={})
    assert target.url == "http://127.0.0.1:9911" and target.token == "published-token"
    assert target.token_source == "token_file"
    assert (
        resolve_target(
            connection_file=connection, environment={"BEATNEAT_API_TOKEN": "env-token-1"}
        ).token_source
        == "environment"
    )
    assert resolve_target(connection_file=connection, token="cli-token-1").token == "cli-token-1"

    import beatneat.automation.drain_client as drain_module

    class EmptyStore:
        def get(self, _key: str) -> None:
            return None

    monkeypatch.setattr(drain_module, "token_store_factory", EmptyStore)
    token_file.unlink()
    with pytest.raises(DrainClientError, match="No API token"):
        resolve_target(connection_file=connection, environment={})


def test_the_drain_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import beatneat.automation.drain_client as drain_module

    calls: list[str] = []

    def fake_drain(self: DrainClient, *, exit_when_drained: bool, reason: str | None = None) -> Any:
        calls.append(f"drain exit={exit_when_drained} reason={reason}")
        return {"writer": {"state": "draining"}}

    def fake_wait(self: DrainClient, **options: Any) -> str:
        calls.append(f"wait {options['wait_seconds']}")
        return "exited"

    monkeypatch.setattr(drain_module.DrainClient, "drain", fake_drain)
    monkeypatch.setattr(drain_module.DrainClient, "wait", fake_wait)
    monkeypatch.setattr(drain_module.DrainClient, "cancel", lambda self: {"cancelled": True})
    monkeypatch.setattr(
        AutomationService, "open", lambda *_a, **_k: pytest.fail("drain opened the database")
    )
    common = ["--url", "http://127.0.0.1:1", "--token", "secret-token-1"]

    assert cli.main(["automation", "drain", *common, "--reason", "deploy", "--wait", "90"]) == 0
    assert capsys.readouterr().out.strip() == "drain: exited"
    assert calls == ["drain exit=True reason=deploy", "wait 90.0"]
    assert cli.main(["automation", "drain", *common, "--no-exit", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["outcome"] == "exited"
    assert calls[-2] == "drain exit=False reason=None"
    assert cli.main(["automation", "drain", *common, "--cancel"]) == 0
    assert capsys.readouterr().out.strip() == "drain: cancelled"
    assert cli.main(["automation", "drain", *common, "--wait", "-1"]) == 2
    assert "secret-token-1" not in capsys.readouterr().err

    monkeypatch.setattr(drain_module.DrainClient, "wait", lambda self, **_o: "timeout")
    assert cli.main(["automation", "drain", *common]) == 1


def test_the_api_server_stops_gracefully_when_drained(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import uvicorn

    paths = AppPaths.from_base(tmp_path / "app")
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    monkeypatch.setenv("BEATNEAT_API_TOKEN", TOKEN)
    seen: dict[str, Any] = {}

    def fake_run(server: Any) -> None:
        with TestClient(server.config.app) as client:
            seen["drain"] = client.post(
                "/v1/system/drain", json={"exit_when_drained": True}, headers=HEADERS
            ).status_code
        assert _until(lambda: bool(server.should_exit))
        seen["should_exit"] = server.should_exit
        # 0.8.6: the shutdown wait is bounded (a drained server hung in wait_closed()).
        seen["grace"] = server.config.timeout_graceful_shutdown

    monkeypatch.setattr(uvicorn.Server, "run", fake_run)
    assert cli.main(["automation", "api", "--port", "8798"]) == 0
    assert seen == {"drain": 200, "should_exit": True, "grace": cli.API_SHUTDOWN_GRACE_SECONDS}
    assert 0 < cli.API_SHUTDOWN_GRACE_SECONDS <= 60
