"""0.7.92 (finding 7): the restarted server resumes the runs a drain paused, with fake operations.

The run manager (``automation/runs.py``) over a real database: after a startup recovery
(``request_restart_resume``) a server started with ``resume_after_restart`` resumes, once it
accepts writes, exactly the runs a previous process's drain paused whose resume needs no new
preview (``operation_runs_resume_after_restart`` ``automatic``); never while it is read-only,
recovering or draining, never twice (a resume claims the paused segment in the database), and a
resumed write shares the lanes with research as a submitted one does.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0778_operation_runs import EFFECTS as V0778_EFFECTS
from tests.unit.automation.test_v0778_operation_runs import FakeOperations, _HeldLease

from beatneat.automation.activity import ActivityRegistry
from beatneat.automation.lanes import LanePolicy
from beatneat.automation.runs import OperationRunManager
from beatneat.automation.service import AutomationService
from beatneat.automation.writer_readiness import WriterReadiness
from beatneat.cli import main
from beatneat.config import AppPaths
from beatneat.db.engine import create_database
from beatneat.db.operation_run_repository import OperationRunRepository

EFFECTS = {**V0778_EFFECTS, "library.tranche.execute": "writes media and database"}


def _until(condition: Callable[[], bool], timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return bool(condition())


class Operations(FakeOperations):
    """The 0.7.78 fakes and a tranche job that holds at a gate and stops between items."""

    def invoke(
        self, operation: str, arguments: Mapping[str, Any], *, controls: Any = None
    ) -> dict[str, Any]:
        if operation != "library.tranche.execute":
            return super().invoke(operation, arguments, controls=controls)
        self.calls.append((operation, dict(arguments)))
        self.started.set()
        gate = self.gates.get("tranche")
        if gate is not None:
            assert gate.wait(10)
        return {"status": "completed", "tranche_id": "t" * 32}


@pytest.fixture
def engine(tmp_path: Path):  # type: ignore[no-untyped-def]
    created = create_database(tmp_path / "inventory.sqlite3")
    yield created
    created.dispose()


def _manager(
    engine: Any,
    operations: FakeOperations,
    *,
    registry: ActivityRegistry | None = None,
    writes_accepted: Callable[[], bool] = lambda: True,
    policy: Callable[[], str] = lambda: "automatic",
    serve: bool = True,
) -> OperationRunManager:
    manager = OperationRunManager(
        engine=engine,
        activity=registry or ActivityRegistry(effects=EFFECTS, lanes=LanePolicy()),
        invoke=operations.invoke,
        catalog=lambda: frozenset(EFFECTS),
        flush_seconds=0.02,
        writes_accepted=writes_accepted,
        resume_policy=policy,
    )
    if serve:
        manager.serve(resume_after_restart=True)
    return manager


def _status(manager: OperationRunManager, run_id: str) -> str:
    return str(manager.document(run_id)["status"])


def _paused_by_a_drain(
    engine: Any, operation: str, arguments: dict[str, Any], *, stop_reason: str = "drain"
) -> str:
    """A run another (ended) server paused at a drain, as the database keeps it."""

    run_id = uuid.uuid4().hex
    with engine.begin() as connection:
        repository = OperationRunRepository(connection)
        repository.insert(
            run_id=run_id,
            operation=operation,
            lane="write" if EFFECTS[operation].startswith("writes media") else "research",
            status="running",
            transport="http",
            arguments=arguments,
            items=[str(path) for path in arguments.get("paths") or []],
            owner="old-server:4242:deadbeef",
            owner_process_id=4242,
        )
        repository.update(
            run_id,
            status="paused",
            stop_reason=stop_reason,
            segments=[{"segment": 1, "status": "paused", "stop_reason": stop_reason}],
        )
    return run_id


def test_a_drain_pauses_runs_and_the_next_server_resumes_them_once_it_accepts_writes(
    engine: Any,
) -> None:
    operations = Operations()
    research_paths = ["C:/Music/r1.mp3", "C:/Music/r2.mp3", "C:/Music/r3.mp3"]
    for gated in (research_paths[0], "C:/Music/w1.mp3", "C:/Music/h1.mp3"):
        operations.gate(gated)
    first = _manager(engine, operations)
    research = first.submit("library.deep_research", {"paths": research_paths}, transport="h")
    full_auto = first.submit(
        "library.full_auto.execute",
        {"paths": ["C:/Music/w1.mp3", "C:/Music/w2.mp3"], "confirmation_id": "c"},
        transport="h",
    )
    held = first.submit(
        "library.deep_research", {"paths": ["C:/Music/h1.mp3", "C:/Music/h2.mp3"]}, transport="h"
    )
    # An operator's pause requested before the drain stays the operator's (never resumed on its
    # own): the drain does not turn it into a drain pause.
    first.pause(held["run_id"])
    stopped = first.stop_all_for_drain()
    assert set(stopped) == {research["run_id"], full_auto["run_id"], held["run_id"]}
    for gate in operations.gates.values():
        gate.set()
    for run in (research, full_auto):
        assert _until(lambda run=run: _status(first, run["run_id"]) == "paused")
        assert first.document(run["run_id"])["stop_reason"] == "drain"
    assert _until(lambda: _status(first, held["run_id"]) == "paused")
    assert first.document(held["run_id"])["stop_reason"] == "paused"
    left = [
        item["item"]
        for item in first.document(research["run_id"])["items"]
        if item["state"] == "pending"
    ]
    assert left
    first.stop()  # the drained process ends

    accepting = threading.Event()
    second_operations = Operations()
    second = _manager(engine, second_operations, writes_accepted=accepting.is_set)
    second.request_restart_resume()  # what the startup recovery does
    time.sleep(0.2)
    # Read-only, recovering or draining: nothing is resumed yet.
    assert _status(second, research["run_id"]) == "paused"
    assert second.activity_document()["restart_resume"] is None

    accepting.set()

    assert _until(lambda: _status(second, research["run_id"]) == "completed")
    done = second.document(research["run_id"])
    assert done["segment"] == 2 and done["segments"][0]["resumed_after_restart"] is True
    assert second_operations.calls == [("library.deep_research", {"paths": left})], (
        "only the items the drain left"
    )
    # The pass stores its report after it resumed every run, and a short resumed run can finish
    # first (seen under the release matrix's load), so wait for the report too.
    assert _until(lambda: second.activity_document()["restart_resume"] is not None)
    report = second.activity_document()["restart_resume"]
    assert [(item["run_id"], item["operation"]) for item in report["resumed"]] == [
        (research["run_id"], "library.deep_research")
    ]
    assert report["resumed"][0]["status"] in {"running", "completed"}
    assert report["left_paused"] == [
        {
            "run_id": full_auto["run_id"],
            "operation": "library.full_auto.execute",
            "reason": "needs_confirmation",
            "preview": "library.full_auto.preview",
        }
    ]
    # A run bound to its preview and an operator's pause stay paused.
    assert _status(second, full_auto["run_id"]) == "paused"
    assert second.document(held["run_id"])["stop_reason"] == "paused"
    assert _status(second, held["run_id"]) == "paused"
    # Idempotent: another pass (another recovery) finds nothing left to resume.
    again = second.resume_drained_runs()
    assert again["resumed"] == [] and [item["run_id"] for item in again["left_paused"]] == [
        full_auto["run_id"]
    ]
    assert len(second_operations.calls) == 1
    second.stop()


def test_a_server_without_resume_after_restart_never_resumes(engine: Any) -> None:
    run_id = _paused_by_a_drain(engine, "library.deep_research", {"paths": ["C:/Music/a.mp3"]})
    operations = Operations()
    mcp_like = _manager(engine, operations, serve=False)
    mcp_like.serve()  # the MCP server: resume_after_restart off
    mcp_like.request_restart_resume()
    time.sleep(0.2)
    assert _status(mcp_like, run_id) == "paused" and operations.calls == []
    mcp_like.stop()


def test_the_manual_setting_leaves_them_paused_for_the_operator(engine: Any) -> None:
    run_id = _paused_by_a_drain(engine, "library.deep_research", {"paths": ["C:/Music/a.mp3"]})
    operations = Operations()
    manager = _manager(engine, operations, policy=lambda: "manual")
    manager.request_restart_resume()
    assert _until(lambda: manager.activity_document()["restart_resume"] is not None)
    report = manager.activity_document()["restart_resume"]
    assert report["policy"] == "manual" and report["resumed"] == []
    assert report["left_paused"] == [
        {"run_id": run_id, "operation": "library.deep_research", "reason": "manual"}
    ]
    assert _status(manager, run_id) == "paused" and operations.calls == []
    manager.resume(run_id)  # the operator's own resume, as before 0.7.92
    assert _until(lambda: _status(manager, run_id) == "completed")
    manager.stop()


def test_never_while_the_server_drains(engine: Any) -> None:
    registry = ActivityRegistry(effects=EFFECTS, lanes=LanePolicy())
    readiness = WriterReadiness(
        recover=lambda: {},
        writes_in_flight=registry.writes_in_flight,
        report=lambda _message: None,
        poll_seconds=0.02,
        exit_delay_seconds=0.0,
    )
    readiness.attach(_HeldLease())
    registry.write_gate = readiness.admit_operation
    readiness.request_drain(exit_when_drained=False)
    run_id = _paused_by_a_drain(engine, "library.deep_research", {"paths": ["C:/Music/a.mp3"]})
    operations = Operations()
    manager = _manager(
        engine,
        operations,
        registry=registry,
        writes_accepted=lambda: bool(readiness.writes_accepted),
    )
    manager.request_restart_resume()
    time.sleep(0.2)
    assert _status(manager, run_id) == "paused"
    # Called directly while draining, the pass refuses too (and the write gate would as well).
    direct = manager.resume_drained_runs()
    assert direct["left_paused"][0]["reason"] == "writes_not_accepted"
    readiness.cancel_drain()
    assert _until(lambda: _status(manager, run_id) == "completed")
    assert len(operations.calls) == 1
    manager.stop()


def test_two_resumes_at_once_run_the_paused_run_once(engine: Any) -> None:
    run_id = _paused_by_a_drain(engine, "library.deep_research", {"paths": ["C:/Music/a.mp3"]})
    operations = Operations()
    operations.gate("C:/Music/a.mp3")
    registries = [ActivityRegistry(effects=EFFECTS, lanes=LanePolicy()) for _ in range(2)]
    manager = _manager(engine, operations, registry=registries[0])
    other = _manager(engine, operations, registry=registries[1], serve=False)
    other.serve()  # another process's operator resumes it at the same moment
    # Both resumes have read the run as paused before either writes: the claim decides.
    both_read = threading.Barrier(2)
    for registry in registries:
        begin = registry.begin

        def admitted(*args: Any, begin: Any = begin, **kwargs: Any) -> str:
            if kwargs.get("run_id") == run_id:
                both_read.wait(10)
            return str(begin(*args, **kwargs))

        registry.begin = admitted  # type: ignore[method-assign]
    outcomes: list[object] = []

    def resume(by: OperationRunManager, automatic: bool) -> None:
        try:
            outcomes.append(by.resume(run_id, automatic=automatic)["status"])
        except ValueError as error:
            outcomes.append(error)

    threads = [
        threading.Thread(target=resume, args=(manager, True)),
        threading.Thread(target=resume, args=(other, False)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    refused = [item for item in outcomes if isinstance(item, ValueError)]
    assert len(outcomes) == 2 and len(refused) == 1, outcomes
    assert "no longer paused" in str(refused[0])
    operations.gates["C:/Music/a.mp3"].set()
    assert _until(lambda: _status(manager, run_id) == "completed")
    assert len(operations.calls) == 1
    assert manager.document(run_id)["segment"] == 2
    manager.stop()
    other.stop()


def test_a_resumed_write_shares_the_lanes_as_a_submitted_one(engine: Any) -> None:
    """The resumed job keeps its arguments, so its lane scope: research of its files waits for
    it (and it waits for research already on them), research of other files runs beside it, and
    the write lane holds it once."""

    run_id = _paused_by_a_drain(
        engine,
        "library.tranche.execute",
        {"items": [{"path": "C:/Music/a.mp3", "decision": "keep"}], "confirmation_id": "c"},
    )
    registry = ActivityRegistry(effects=EFFECTS, lanes=LanePolicy())
    operations = Operations()
    operations.gate("tranche")
    operations.gate("C:/Music/b.mp3")
    manager = _manager(engine, operations, registry=registry, serve=False)
    # Research on the job's file is running when the server starts: the resume waits for it.
    research = registry.begin(
        "library.deep_research", transport="http", arguments={"paths": ["C:/Music/a.mp3"]}
    )
    manager.serve(resume_after_restart=True)
    manager.request_restart_resume()
    assert _until(lambda: manager.activity_document()["restart_resume"] is not None)
    waiting = manager.document(run_id)
    assert waiting["status"] == "queued" and waiting["segment"] == 2
    assert waiting["progress"]["waiting_for"]["error"] == "lane_conflict"
    assert registry.snapshot()["lanes"]["write"]["runs"] == []
    registry.end(research)
    assert _until(lambda: _status(manager, run_id) == "running")
    # 0.7.95: the run is "running" just before its thread calls the job; wait for the call, or
    # the research submitted next can be recorded first (it was, once, in the jammy chroot).
    assert operations.started.wait(30)
    lanes = registry.snapshot()["lanes"]
    assert lanes["write"]["runs"] == [run_id]
    beside = manager.submit("library.deep_research", {"paths": ["C:/Music/b.mp3"]}, transport="h")
    same = manager.submit("library.deep_research", {"paths": ["C:/Music/a.mp3"]}, transport="h")
    assert beside["status"] == "running" and same["status"] == "queued"
    assert same["progress"]["waiting_for"]["conflicts"][0]["run_id"] == run_id
    assert registry.snapshot()["lanes"]["concurrent_now"] is True
    assert registry.snapshot()["lanes"]["write"]["runs"] == [run_id]
    operations.gates["tranche"].set()
    operations.gates["C:/Music/b.mp3"].set()
    for run in (run_id, beside["run_id"], same["run_id"]):
        assert _until(lambda run=run: _status(manager, run) == "completed")
    assert operations.calls[0] == (
        "library.tranche.execute",
        {"items": [{"path": "C:/Music/a.mp3", "decision": "keep"}], "confirmation_id": "c"},
    )
    manager.stop()


def test_with_no_server_a_one_shot_call_ends_a_drained_run_before_the_start(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Starting without resuming: `automation call operations.runs.cancel` (or the setting) in a
    one-shot process, before `automation api` starts."""

    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    service = AutomationService.open(paths)
    try:
        run_id = _paused_by_a_drain(
            service.engine, "library.deep_research", {"paths": ["C:/Music/a.mp3"]}
        )
    finally:
        service.close()

    request = tmp_path / "cancel.json"
    request.write_text(json.dumps({"run_id": run_id}), encoding="utf-8")
    assert main(["automation", "call", "operations.runs.cancel", "--input-file", str(request)]) == 0
    cancelled = json.loads(capsys.readouterr().out)
    assert cancelled["status"] == "cancelled" and cancelled["stop_reason"] == "cancelled"
    manual = tmp_path / "manual.json"
    manual.write_text(
        json.dumps({"changes": {"operation_runs_resume_after_restart": "manual"}}),
        encoding="utf-8",
    )
    assert main(["automation", "call", "settings.update", "--input-file", str(manual)]) == 0
    assert json.loads(capsys.readouterr().out)["operation_runs_resume_after_restart"] == "manual"
