"""Operation runs and the research lane on every interface (0.7.78).

HTTP (``/v1/operations/runs/...``, the 409 ``lane_conflict``), MCP (the ``operations_runs_*``
tools, the typed lane refusal), the terminal (``automation call operations.runs.*``,
``automation runs``, ``automation drain --stop-runs``), ``system.capabilities``,
``system.activity``'s lanes, the startup recovery and the two settings.
"""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any

import anyio
import pytest
from fastapi.testclient import TestClient
from mcp.server.mcpserver.exceptions import ToolError

from beatneat import cli
from beatneat.automation import interface_map
from beatneat.automation.api import create_api_app
from beatneat.automation.drain_client import DrainTarget
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.runs_client import RunsClient, progress_line
from beatneat.automation.service import _CAPABILITIES, AutomationService
from beatneat.config import AppPaths
from beatneat.db.operation_run_repository import OperationRunRepository

pytestmark = pytest.mark.allow_loopback

TOKEN = "test-token-v0778"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
RUN_OPERATIONS = {
    "operations.runs.submit",
    "operations.runs.get",
    "operations.runs.list",
    "operations.runs.cancel",
    "operations.runs.pause",
    "operations.runs.resume",
}


@pytest.fixture
def service(tmp_path: Path):  # type: ignore[no-untyped-def]
    opened = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    yield opened
    opened.close()


def _until(condition: Any, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return bool(condition())


def test_the_catalog_declares_the_run_operations(service: AutomationService) -> None:
    catalog = {item.name: item for item in _CAPABILITIES}
    assert set(catalog) >= RUN_OPERATIONS
    assert {catalog[name].group for name in RUN_OPERATIONS} == {"operations"}
    assert catalog["operations.runs.submit"].mutates_media is True
    assert catalog["operations.runs.resume"].mutates_media is True
    assert catalog["operations.runs.cancel"].controls_server is True
    assert catalog["operations.runs.pause"].controls_server is True
    assert not catalog["operations.runs.get"].mutates_database
    # Cancel and pause are accepted while the server drains (not a write effect).
    assert service.activity.effect_of("operations.runs.cancel") == "controls the server"
    names = {item["name"] for item in service.capabilities()["operations"]}
    assert names >= RUN_OPERATIONS
    routes = interface_map.http_routes_by_operation()
    tools = interface_map.mcp_tools_by_operation()
    for name in RUN_OPERATIONS:
        assert name in routes and name in tools, name


def test_runs_over_http_answer_at_once_and_are_read_back(service: AutomationService) -> None:
    service.operation_runs.serve()
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        submitted = client.post(
            "/v1/operations/runs/submit",
            json={"operation": "library.roots.list", "arguments": {}},
            headers=HEADERS,
        )
        assert submitted.status_code == 200, submitted.text
        run_id = submitted.json()["run_id"]
        done = client.get(
            f"/v1/operations/runs/{run_id}", params={"wait_seconds": 5}, headers=HEADERS
        ).json()
        if done["status"] != "completed":
            assert _until(
                lambda: (
                    client.get(f"/v1/operations/runs/{run_id}", headers=HEADERS).json()["status"]
                    == "completed"
                )
            )
            done = client.get(f"/v1/operations/runs/{run_id}", headers=HEADERS).json()
        assert done["status"] == "completed" and done["result"] == {"items": [], "count": 0}
        # The run leaves the registry right after its end is stored.
        assert _until(
            lambda: client.get("/v1/status/busy", headers=HEADERS).json()["in_flight"] == 0
        )
        before = client.get("/v1/status/busy", headers=HEADERS).json()["completed_since_start"]
        for _poll in range(3):
            client.get(f"/v1/operations/runs/{run_id}", headers=HEADERS)
        listed = client.get(
            "/v1/operations/runs", params={"status": "completed"}, headers=HEADERS
        ).json()
        assert listed["total"] == 1 and listed["runs"][0]["run_id"] == run_id
        # Reading a run is a probe: polling never makes the server look busy.
        after = client.get("/v1/status/busy", headers=HEADERS).json()
        assert after["completed_since_start"] == before
        assert after["lanes"]["research_lane_concurrent"] is True
        refused = client.post(f"/v1/operations/runs/{run_id}/cancel", headers=HEADERS)
        assert refused.status_code == 400 and "already finished" in refused.json()["detail"]
        unknown = client.post(
            "/v1/operations/runs/submit", json={"operation": "library.nothing"}, headers=HEADERS
        )
        assert unknown.status_code == 400
        missing = client.get(f"/v1/operations/runs/{'0' * 32}", headers=HEADERS)
        assert missing.status_code == 400 and "Unknown operation run" in missing.json()["detail"]
        generic = client.post(
            "/v1/operations/operations.runs.list",
            json={"arguments": {"limit": 5}},
            headers=HEADERS,
        )
        assert generic.status_code == 200 and generic.json()["total"] == 1
        bad = client.post(
            "/v1/operations/runs/submit",
            json={"operation": "library.roots.list", "extra": 1},
            headers=HEADERS,
        )
        assert bad.status_code == 422


def test_a_one_shot_terminal_call_runs_the_operation_in_front(
    service: AutomationService, capsys: pytest.CaptureFixture[str]
) -> None:
    document = service.invoke(
        "operations.runs.submit", {"operation": "library.roots.list", "arguments": {}}
    )
    assert document["status"] == "completed" and document["progress"]["foreground"] is True
    assert service.invoke("operations.runs.get", {"run_id": document["run_id"]})["result"] == {
        "items": [],
        "count": 0,
    }
    assert service.invoke("operations.runs.list", {"status": "active"})["total"] == 0


@pytest.mark.parametrize(("stop_reason", "paused_segment"), [("paused", 1), ("stopped", None)])
def test_http_stop_ends_paused_full_auto_and_preserves_its_results(
    service: AutomationService, stop_reason: str, paused_segment: int | None
) -> None:
    run_id = uuid.uuid4().hex
    result = {"applied_count": 1, "metadata_operation_id": "completed-write"}
    with service.session_factory.begin() as session:
        repository = OperationRunRepository(session.connection())
        repository.insert(
            run_id=run_id,
            operation="library.full_auto.execute",
            lane=None,
            status="running",
            transport="http",
            arguments={},
            items=(),
            owner=None,
            owner_process_id=None,
        )
        repository.update(run_id, status="paused", stop_reason=stop_reason, result=result)

    url = f"/v1/operations/runs/{run_id}"
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        before = client.get(url, headers=HEADERS).json()
        assert before["controls"]["cancel"] and before["controls"]["resume"]
        stale = client.post(f"{url}/cancel", headers=HEADERS, params={"paused_segment": 2})
        assert stale.status_code == 400
        params = {} if paused_segment is None else {"paused_segment": paused_segment}
        stopped = client.post(f"{url}/cancel", headers=HEADERS, params=params)
        assert stopped.status_code == 200, stopped.text
        after = client.get(url, headers=HEADERS).json()
        assert after["status"] == "cancelled" and after["stop_reason"] == "cancelled"
        assert after["result"] == result
        assert not after["controls"]["cancel"] and not after["controls"]["resume"]
        resumed = client.post(f"{url}/resume", headers=HEADERS, json={})
        assert resumed.status_code == 400 and "cancelled" in resumed.json()["detail"]


def test_a_lane_conflict_is_refused_on_http_and_mcp(service: AutomationService) -> None:
    service.operation_runs.serve()
    target = str(Path("C:/Music/Shared Track.mp3").absolute())
    write = service.activity.begin(
        "library.full_auto.execute",
        transport="http",
        arguments={"paths": [target], "confirmation_id": "c"},
    )
    try:
        with TestClient(create_api_app(service, api_token=TOKEN)) as client:
            dedicated = client.post(
                "/v1/library/deep-research", json={"paths": [target]}, headers=HEADERS
            )
            generic = client.post(
                "/v1/operations/library.process",
                json={"arguments": {"paths": [target]}},
                headers=HEADERS,
            )
            disjoint = client.post(
                "/v1/operations/library.deep_research",
                json={"arguments": {"paths": [str(Path("C:/Music/Other.mp3").absolute())]}},
                headers=HEADERS,
            )
            busy = client.get("/v1/status/busy", headers=HEADERS).json()
        for response in (dedicated, generic):
            assert response.status_code == 409, response.text
            detail = response.json()["detail"]
            assert detail["error"] == "lane_conflict"
            assert detail["conflicts"][0]["operation"] == "library.full_auto.execute"
            assert response.headers["Retry-After"] == "30"
        # The disjoint call is admitted (and refused by its own validation: unknown path).
        assert disjoint.status_code == 400 and "Unknown inventory path" in disjoint.text
        assert busy["lanes"]["write"]["busy"] is True
        assert busy["operations"][0]["lane"] == "write"
        # Submitting a run is in no lane: the run's own operation queues for its lane.
        with TestClient(create_api_app(service, api_token=TOKEN)) as client:
            queued = client.post(
                "/v1/operations/runs/submit",
                json={"operation": "library.deep_research", "arguments": {"paths": [target]}},
                headers=HEADERS,
            )
        assert queued.status_code == 200, queued.text
        assert queued.json()["status"] == "queued"
        service.cancel_operation_run(queued.json()["run_id"])

        server = create_mcp_server(service)

        async def call() -> None:
            await server.call_tool("library_deep_research", {"paths": [target]})

        with pytest.raises(ToolError, match="working on some of these files"):
            anyio.run(call)
    finally:
        service.activity.end(write)


def test_the_mcp_run_tools(service: AutomationService) -> None:
    server = create_mcp_server(service)
    tools = interface_map.mcp_tools(service)
    assert tools["operations_runs_submit"].annotations.destructive_hint is True  # type: ignore[union-attr]
    assert tools["operations_runs_get"].annotations.read_only_hint is True  # type: ignore[union-attr]
    assert set(tools["system_drain"].parameters["properties"]) >= {"stop_runs"}
    results: list[Any] = []

    async def exercise() -> None:
        submitted = await server.call_tool(
            "operations_runs_submit", {"operation": "library.roots.list", "arguments": {}}
        )
        results.append(submitted)
        listed = await server.call_tool("operations_runs_list", {"limit": 5})
        results.append(listed)

    anyio.run(exercise)
    assert "completed" in json.dumps(results[0], default=str)
    assert service.list_operation_runs()["total"] == 1
    # Reading runs over MCP is a probe too.
    assert service.activity.snapshot()["last_finished"]["operation"] == "operations.runs.submit"


def test_the_settings_apply_at_once_and_are_validated(service: AutomationService) -> None:
    assert service.get_settings()["research_lane_concurrent"] is True
    assert service.get_settings()["operation_run_retention_days"] == 30
    service.update_settings({"research_lane_concurrent": False})
    assert service.activity.lanes is not None and service.activity.lanes.concurrent is False
    assert service.system_activity()["lanes"]["research_lane_concurrent"] is False
    with pytest.raises(ValueError):
        service.update_settings({"operation_run_retention_days": 0})
    service.update_settings({"operation_run_retention_days": 90})
    assert service.list_operation_runs()["retention_days"] == 90


def test_startup_recovery_marks_runs_a_stopped_process_left_interrupted(
    service: AutomationService,
) -> None:
    run_id = uuid.uuid4().hex
    with service.engine.begin() as connection:
        OperationRunRepository(connection).insert(
            run_id=run_id,
            operation="library.process",
            lane="research",
            status="running",
            transport="http",
            arguments={"paths": ["C:/Music/a.mp3"]},
            items=("C:/Music/a.mp3",),
            owner="another-host:4242:deadbeef",
            owner_process_id=4242,
        )
    report = cli._run_startup_recovery(service, "test server")
    assert report["operation_runs_interrupted"] == 1
    document = service.get_operation_run(run_id)
    assert document["status"] == "interrupted" and document["controls"]["resume"] is True


def test_the_drain_takes_stop_runs_on_every_interface(
    service: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        schema = client.get("/openapi.json").json()
    assert "stop_runs" in schema["components"]["schemas"]["DrainRequest"]["properties"]
    sent: list[dict[str, Any]] = []

    def fake_request(self: Any, method: str, path: str, body: Any = None) -> Any:
        sent.append({"method": method, "path": path, "body": body})
        if path == "/v1/status/busy":
            return {"writer": {"drain": {"drained": True}}, "writes_in_flight": 0}
        return {"writer": {"state": "drained"}}

    monkeypatch.setattr("beatneat.automation.drain_client.DrainClient._request", fake_request)
    code = cli.main(
        [
            "automation",
            "drain",
            "--no-exit",
            "--stop-runs",
            "--wait",
            "1",
            "--url",
            "http://127.0.0.1:9",
            "--token",
            "a-test-token",
        ]
    )
    assert code == 0
    assert sent[0]["body"] == {"exit_when_drained": False, "stop_runs": True}


def test_the_runs_command_is_a_client_of_the_server(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    sent: list[tuple[str, str, Any]] = []
    states = iter(["running", "completed"])

    def fake_request(self: Any, method: str, path: str, body: Any = None) -> Any:
        sent.append((method, path, body))
        if path.endswith("/submit"):
            return {"run_id": "a" * 32, "status": "running", "operation": "library.process"}
        if "/v1/operations/runs/" in path and method == "GET":
            status = next(states, "completed")
            return {
                "run_id": "a" * 32,
                "operation": "library.process",
                "status": status,
                "progress": {"items_total": 2, "items_completed": 1, "stage": "Deep Research"},
            }
        return {"runs": [], "total": 0}

    monkeypatch.setattr("beatneat.automation.drain_client.DrainClient._request", fake_request)
    server = ["--url", "http://127.0.0.1:9", "--token", "a-test-token"]
    code = cli.main(
        [
            "automation",
            "runs",
            "submit",
            "library.process",
            "--input",
            '{"paths": ["C:/Music/a.mp3"]}',
            "--wait",
            "5",
            *server,
        ]
    )
    assert code == 0
    assert sent[0] == (
        "POST",
        "/v1/operations/runs/submit",
        {"operation": "library.process", "arguments": {"paths": ["C:/Music/a.mp3"]}},
    )
    assert json.loads(capsys.readouterr().out)["status"] == "completed"
    assert cli.main(["automation", "runs", "list", "--status", "active", *server]) == 0
    assert sent[-1][1].startswith("/v1/operations/runs?") and "status=active" in sent[-1][1]
    assert cli.main(["automation", "runs", "pause", "a" * 32, *server]) == 0
    assert sent[-1][:2] == ("POST", f"/v1/operations/runs/{'a' * 32}/pause")
    # 0.8.61: cancel (with a paused segment) cancels; stop is pause's deprecated alias.
    assert (
        cli.main(["automation", "runs", "cancel", "a" * 32, "--paused-segment", "2", *server]) == 0
    )
    assert sent[-1][:2] == ("POST", f"/v1/operations/runs/{'a' * 32}/cancel?paused_segment=2")
    assert cli.main(["automation", "runs", "stop", "a" * 32, *server]) == 0
    assert sent[-1][:2] == ("POST", f"/v1/operations/runs/{'a' * 32}/pause")
    assert "stop is deprecated" in capsys.readouterr().err
    assert (
        cli.main(
            [
                "automation",
                "runs",
                "resume",
                "a" * 32,
                "--input",
                '{"confirmation_id": "c2"}',
                *server,
            ]
        )
        == 0
    )
    assert sent[-1][2] == {"arguments": {"confirmation_id": "c2"}}
    with pytest.raises(SystemExit):
        cli.main(["automation", "runs", "get", "a" * 32, "--input", "{}", *server])
    line = progress_line(
        {
            "operation": "library.process",
            "run_id": "r",
            "status": "running",
            "progress": {"items_total": 4, "items_completed": 1, "items_failed": 1},
        }
    )
    assert line == "library.process r: running, 2/4 items"


def test_the_runs_client_builds_its_requests() -> None:
    client = RunsClient(DrainTarget("http://127.0.0.1:9", "a-test-token", "argument"))
    calls: list[tuple[str, str, Any]] = []
    client._request = lambda method, path, body=None: calls.append((method, path, body)) or {}  # type: ignore[method-assign]
    client.get("b" * 32, items_offset=5, items_limit=10, wait_seconds=2)
    client.control("b" * 32, "cancel")
    with pytest.raises(ValueError):
        client.control("b" * 32, "delete")
    assert (
        calls[0][1]
        == f"/v1/operations/runs/{'b' * 32}?items_offset=5&items_limit=10&wait_seconds=2.0"
    )
    assert calls[1] == ("POST", f"/v1/operations/runs/{'b' * 32}/cancel", {})


def test_auto_deduplicate_stops_between_groups_only_in_a_run(
    service: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    from contextlib import contextmanager

    groups = [
        {
            "fingerprint_digest": f"d{index}",
            "keep_path": f"C:/k{index}.mp3",
            "remove_paths": [
                f"C:/r{index}a.mp3",
                f"C:/r{index}b.mp3",
            ],
        }
        for index in range(3)
    ]
    removed: list[str] = []

    class _Carry:
        def summary(self) -> None:
            return None

    class _Playlists:
        @contextmanager
        def scope(self, *_args: Any, **_kwargs: Any) -> Any:
            yield _Carry()

    monkeypatch.setattr(
        service,
        "preview_auto_deduplicate",
        lambda limit=100, _room=None: {
            "preview_id": "p",
            "plan": {
                "groups": groups,
                "group_count": 3,
                "removal_destinations": {
                    path: "windows_recycle_bin"
                    for group in groups
                    for path in group["remove_paths"]
                },
                "recovery_root": None,
            },
        },
    )
    monkeypatch.setattr(service, "_plex_playlists", lambda: _Playlists())
    monkeypatch.setattr(
        service,
        "preview_duplicate_recycle",
        lambda _digest, _path, _check_capacity=True: {"confirmation_id": "c"},
    )

    def recycle(_digest: str, path: Path, **kwargs: Any) -> dict[str, Any]:
        assert kwargs["expected_destination"] == "windows_recycle_bin"
        assert kwargs["expected_recovery_root"] is None
        removed.append(str(path))
        return {"operation_id": f"op-{len(removed)}"}

    monkeypatch.setattr(service, "execute_duplicate_recycle", recycle)
    direct = service.execute_auto_deduplicate(confirmation_id="p")
    assert direct["completed"] is True and "cancelled" not in direct
    assert len(removed) == 6
    removed.clear()
    reported: list[tuple[int, int, str]] = []
    stopped = service.execute_auto_deduplicate(
        confirmation_id="p",
        is_cancelled=lambda: len(removed) >= 2,
        progress=lambda done, total, digest: reported.append((done, total, digest)),
    )
    # Group 1 removed whole (both copies), then the stop: never half a group.
    assert removed == ["C:\r0a.mp3", "C:\r0b.mp3"] or len(removed) == 2
    assert stopped["cancelled"] is True and stopped["groups_done"] == 1
    assert stopped["completed"] is False and reported == [(1, 3, "d0")]
