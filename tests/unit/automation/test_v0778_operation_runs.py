"""Durable asynchronous operation runs and the research lane (0.7.78), with fake operations.

The run manager (``automation/runs.py``) over a real database: a run answers at once and keeps
its result, its items and the per-track receipts server-side (they survive the client and a new
process), it stops between items when cancelled or paused and a resume runs only what is left,
an interrupted run is never reported as a success, retention prunes finished runs, and the
lanes (``automation/lanes.py``) queue a research run beside a write on the same files while a
disjoint one runs at once. The drain stops both lanes' runs at their next safe boundary.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from beatneat.automation.activity import ActivityRegistry
from beatneat.automation.lanes import LanePolicy, LaneUnavailableError
from beatneat.automation.runs import BROWSER_APPLY, BrowserApplyAdmission, OperationRunManager
from beatneat.automation.writer_readiness import WriterReadiness
from beatneat.db.browser_apply_repository import BrowserApplyScope
from beatneat.db.engine import create_database
from beatneat.db.operation_run_repository import OperationRunRepository
from beatneat.db.writer_lease import WriterDrainingError

EFFECTS = {
    "library.deep_research": "writes database",
    "library.process": "writes database",
    "library.full_auto.execute": "writes media and database",
    "library.duplicates.remove.execute": "writes media and database",
    "plex.artists.various.consolidate.execute": "writes Plex",
    "library.rename.execute": "writes media and database",
    "review.apply.execute": "writes media and database",
    "review.apply.bulk_execute": "writes media and database",
    "library.roots.list": "read-only",
    "operations.runs.submit": "writes media and database",
}


def _until(condition: Callable[[], bool], timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return bool(condition())


class FakeOperations:
    """Operations that report progress through a run's hooks and stop between items."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.gates: dict[str, threading.Event] = {}
        self.started = threading.Event()
        self.item_seconds = 0.0
        self.fail_with: Exception | None = None

    def gate(self, item: str) -> threading.Event:
        return self.gates.setdefault(item, threading.Event())

    def invoke(
        self, operation: str, arguments: Mapping[str, Any], *, controls: Any = None
    ) -> dict[str, Any]:
        self.calls.append((operation, dict(arguments)))
        self.started.set()
        if self.fail_with is not None:
            raise self.fail_with
        paths = [str(item) for item in arguments.get("paths", [])]
        if operation == "library.deep_research":
            hooks = {} if controls is None else controls.hooks("research")
            cancelled = hooks.get("is_cancelled", lambda: False)
            items, skipped = [], []
            for index, path in enumerate(paths):
                if cancelled():
                    skipped.append(path)
                    continue
                gate = self.gates.get(path)
                if gate is not None:
                    assert gate.wait(10)
                time.sleep(self.item_seconds)
                outcome = {"disposition": "review_required", "run_id": f"r{index}"}
                items.append(outcome)
                if "progress" in hooks:
                    hooks["progress"](index, Path(path), outcome)
            return {
                "items": items,
                "count": len(items),
                "cancelled": bool(skipped),
                "not_processed": skipped,
            }
        if operation == "library.full_auto.execute":
            hooks = {} if controls is None else controls.hooks("full_auto")
            cancelled = hooks.get("is_cancelled", lambda: False)
            event = hooks.get("event_callback", lambda _event: None)
            done = []
            stopped = False
            for index, path in enumerate(paths):
                if cancelled():
                    stopped = True
                    break
                event({"event": "track_started", "path": path, "completed": index})
                gate = self.gates.get(path)
                if gate is not None:
                    assert gate.wait(10)
                receipt = {
                    "event": "track_completed",
                    "path": path,
                    "outcome": "written",
                    "metadata_operation_id": f"meta-{index}",
                    "filename_operation_id": None,
                    "target_path": path + ".renamed",
                    "artwork_operation_ids": [f"art-{index}"],
                    "completed": index + 1,
                    "total": len(paths),
                }
                event(receipt)
                done.append({"path": path, "outcome": "written"})
            return {
                "items": done,
                "cancelled": stopped,
                "stop_reason": "requested" if stopped else None,
                "operation_id": "full-auto-batch",
            }
        if operation in {
            "library.duplicates.remove.execute",
            "plex.artists.various.consolidate.execute",
        }:
            gate = self.gates.get("duplicates")
            if gate is not None:
                assert gate.wait(10)
            return {"removed": len(paths)}
        return {"operation": operation, "ok": True}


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
    background: bool = True,
    retention: int = 30,
) -> OperationRunManager:
    activity = registry or ActivityRegistry(effects=EFFECTS, lanes=LanePolicy())
    manager = OperationRunManager(
        engine=engine,
        activity=activity,
        invoke=operations.invoke,
        catalog=lambda: frozenset(EFFECTS),
        retention_days=lambda: retention,
        flush_seconds=0.02,
    )
    if background:
        manager.serve()
    return manager


def _wait_status(manager: OperationRunManager, run_id: str, *statuses: str) -> dict[str, Any]:
    assert _until(lambda: manager.document(run_id)["status"] in statuses), manager.document(run_id)
    return manager.document(run_id)


def test_a_run_answers_at_once_and_keeps_its_result_after_the_process(engine) -> None:  # type: ignore[no-untyped-def]
    operations = FakeOperations()
    paths = ["C:/Music/a.mp3", "C:/Music/b.mp3"]
    operations.gate(paths[1])
    manager = _manager(engine, operations)
    submitted = manager.submit("library.deep_research", {"paths": paths}, transport="http")
    assert submitted["status"] == "running" and len(submitted["run_id"]) == 32
    assert submitted["lane"] == "research" and submitted["item_count"] == 2
    run_id = submitted["run_id"]
    # Progress per item, persisted while the run is still going.
    assert _until(
        lambda: (
            manager.document(run_id)["items"][0]["state"] == "completed"
            and _stored(engine, run_id)["items"][0] == "completed"
        )
    )
    middle = manager.document(run_id)
    assert middle["status"] == "running" and middle["progress"]["items_completed"] == 1
    operations.gates[paths[1]].set()
    done = _wait_status(manager, run_id, "completed")
    assert done["result"]["count"] == 2 and done["error"] is None
    assert [item["outcome"] for item in done["items"]] == ["review_required"] * 2
    manager.stop()
    # Another process (no client, a restarted server) reads the same run from the database.
    reader = _manager(engine, FakeOperations(), background=False)
    stored = reader.document(run_id)
    assert stored["status"] == "completed" and stored["result"]["count"] == 2
    assert stored["owner"]["this_process"] is False and stored["persisted"] is True
    assert [item["state"] for item in stored["items"]] == ["completed", "completed"]
    listed = reader.list_runs(status="completed")
    assert listed["total"] == 1 and listed["runs"][0]["has_result"] is True
    assert "items" not in listed["runs"][0] and "arguments" not in listed["runs"][0]


def _stored(engine: Any, run_id: str) -> dict[str, Any]:
    with engine.connect() as connection:
        repository = OperationRunRepository(connection)
        row = repository.get(run_id)
        items = repository.items(run_id)
    return {"status": None if row is None else row.status, "items": [i.state for i in items]}


def test_full_auto_items_carry_each_tracks_receipt(engine) -> None:  # type: ignore[no-untyped-def]
    operations = FakeOperations()
    manager = _manager(engine, operations)
    paths = ["C:/Music/a.mp3", "C:/Music/b.mp3"]
    run_id = manager.submit(
        "library.full_auto.execute",
        {"paths": paths, "confirmation_id": "c1"},
        transport="mcp",
    )["run_id"]
    done = _wait_status(manager, run_id, "completed")
    first = done["items"][0]
    assert first["state"] == "completed" and first["outcome"] == "written"
    assert first["detail"]["metadata_operation_id"] == "meta-0"
    assert first["detail"]["artwork_operation_ids"] == ["art-0"]
    assert first["detail"]["target_path"] == paths[0] + ".renamed"
    assert done["result"]["operation_id"] == "full-auto-batch"
    assert done["lane"] == "write" and done["transport"] == "mcp"
    manager.stop()


def test_delayed_companion_review_joins_the_saved_tag_receipt(engine, monkeypatch):
    operations = FakeOperations()
    invoke = operations.invoke
    path = "C:/Music/Song.mp3"
    pending = {"target_path": path + ".renamed", "companions": [{"target_path": "Song.lrc"}]}

    def delayed(*args, **kwargs):
        result = invoke(*args, **kwargs)
        result["items"][0].update(
            target_path=path,
            requires_attention=True,
            path_change_hold="Preview again.",
            companion_review=pending,
        )
        return result

    monkeypatch.setattr(operations, "invoke", delayed)
    manager = _manager(engine, operations)
    run_id = manager.submit(
        "library.full_auto.execute",
        {"paths": [path], "confirmation_id": "c1"},
        transport="mcp",
    )["run_id"]
    try:
        _wait_status(manager, run_id, "completed")
    finally:
        manager.stop()
    reader = _manager(engine, FakeOperations(), background=False)
    item = reader.document(run_id)["items"][0]
    assert item["state"] == "completed"
    assert item["detail"]["metadata_operation_id"] == "meta-0"
    assert item["detail"]["target_path"] == path
    assert item["detail"]["companion_review"] == pending


def test_pause_stops_between_items_and_resume_runs_only_what_is_left(engine) -> None:  # type: ignore[no-untyped-def]
    operations = FakeOperations()
    paths = [f"C:/Music/{name}.mp3" for name in "abcd"]
    operations.gate(paths[1])
    manager = _manager(engine, operations)
    run_id = manager.submit("library.deep_research", {"paths": paths}, transport="http")["run_id"]
    assert _until(lambda: manager.document(run_id)["items"][0]["state"] == "completed")
    requested = manager.pause(run_id)
    assert requested["control"] == "pause" and requested["status"] == "running"
    operations.gates[paths[1]].set()
    paused = _wait_status(manager, run_id, "paused")
    assert paused["stop_reason"] == "paused" and paused["finished_at"] is None
    assert [item["state"] for item in paused["items"]] == [
        "completed",
        "completed",
        "pending",
        "pending",
    ]
    assert paused["controls"]["resume"] is True and paused["controls"]["pause"] is False
    with pytest.raises(ValueError, match="already paused"):
        manager.pause(run_id)
    resumed = manager.resume(run_id)
    assert resumed["segment"] == 2
    done = _wait_status(manager, run_id, "completed")
    assert operations.calls[-1][1]["paths"] == paths[2:]
    assert [item["state"] for item in done["items"]] == ["completed"] * 4
    assert done["segments"][0]["status"] == "paused"
    assert done["segments"][0]["result"]["count"] == 2  # the first segment's own result
    assert done["result"]["count"] == 2
    manager.stop()


def test_cancel_stops_a_run_and_a_finished_run_refuses_control(engine) -> None:  # type: ignore[no-untyped-def]
    operations = FakeOperations()
    paths = ["C:/Music/a.mp3", "C:/Music/b.mp3", "C:/Music/c.mp3"]
    operations.gate(paths[0])
    manager = _manager(engine, operations)
    run_id = manager.submit("library.deep_research", {"paths": paths}, transport="http")["run_id"]
    assert operations.started.wait(5)
    manager.cancel(run_id)
    operations.gates[paths[0]].set()
    cancelled = _wait_status(manager, run_id, "cancelled")
    assert cancelled["stop_reason"] == "cancelled" and cancelled["finished_at"]
    assert [item["state"] for item in cancelled["items"]] == ["completed", "pending", "pending"]
    for action in (manager.cancel, manager.pause):
        with pytest.raises(ValueError, match="already finished"):
            action(run_id)
    with pytest.raises(ValueError, match="paused or interrupted"):
        manager.resume(run_id)
    manager.stop()


def test_an_operation_that_cannot_stop_between_items_refuses_while_it_runs(engine) -> None:  # type: ignore[no-untyped-def]
    operations = FakeOperations()
    operations.gate("duplicates")
    manager = _manager(engine, operations)
    # 0.8.23: the duplicates removal stops between chunks now; the Various Artists
    # consolidation (one Plex merge request) still runs to its end once it started.
    run_id = manager.submit(
        "plex.artists.various.consolidate.execute",
        {"paths": ["C:/Music/a.mp3"], "confirmation_id": "c"},
        transport="http",
    )["run_id"]
    assert operations.started.wait(5)
    assert manager.document(run_id)["controls"]["pause"] is False
    with pytest.raises(ValueError, match="cannot pause or be cancelled between items"):
        manager.pause(run_id)
    with pytest.raises(ValueError, match="cannot pause or be cancelled between items"):
        manager.cancel(run_id)
    operations.gates["duplicates"].set()
    _wait_status(manager, run_id, "completed")
    manager.stop()


def test_a_failed_operation_keeps_its_error(engine) -> None:  # type: ignore[no-untyped-def]
    operations = FakeOperations()
    operations.fail_with = ValueError("Unknown inventory path: C:/Music/x.mp3")
    manager = _manager(engine, operations)
    run_id = manager.submit(
        "library.deep_research", {"paths": ["C:/Music/x.mp3"]}, transport="http"
    )["run_id"]
    # 0.8.61: refused before any work, so the run ends refused (test_v0861_refused_runs).
    failed = _wait_status(manager, run_id, "refused")
    assert failed["error"]["type"] == "ValueError" and failed["error"]["http_status"] == 400
    assert "Unknown inventory path" in failed["error"]["message"]
    assert failed["items"][0]["state"] == "skipped" or failed["items"][0]["state"] == "pending"
    manager.stop()


def test_submit_refuses_what_it_cannot_run(engine) -> None:  # type: ignore[no-untyped-def]
    manager = _manager(engine, FakeOperations(), background=False)
    with pytest.raises(ValueError, match="not available"):
        manager.submit("library.nothing", {}, transport="http")
    with pytest.raises(ValueError, match="not run as an operation run"):
        manager.submit("operations.runs.submit", {}, transport="http")
    with pytest.raises(ValueError, match="JSON object"):
        manager.submit("library.roots.list", ["x"], transport="http")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="Unknown operation run"):
        manager.document("0" * 32)
    with pytest.raises(ValueError, match="32-character"):
        manager.cancel("short")


def test_a_one_shot_process_runs_it_in_front(engine) -> None:  # type: ignore[no-untyped-def]
    manager = _manager(engine, FakeOperations(), background=False)
    document = manager.submit("library.roots.list", {}, transport="cli")
    assert document["status"] == "completed" and document["result"] == {
        "operation": "library.roots.list",
        "ok": True,
    }
    assert document["progress"]["foreground"] is True
    manager.stop()


def test_an_interrupted_run_is_reported_and_never_becomes_a_success(engine) -> None:  # type: ignore[no-untyped-def]
    operations = FakeOperations()
    paths = ["C:/Music/a.mp3", "C:/Music/b.mp3"]
    operations.gate(paths[0])
    first = _manager(engine, operations)
    run_id = first.submit("library.deep_research", {"paths": paths}, transport="http")["run_id"]
    assert operations.started.wait(5)
    # The process "ends": a reader on this host sees its owner gone; the next server records it.
    reader = OperationRunManager(
        engine=engine,
        activity=ActivityRegistry(effects=EFFECTS),
        invoke=FakeOperations().invoke,
        catalog=lambda: frozenset(EFFECTS),
        process_exists=lambda _pid: False,
    )
    seen = reader.document(run_id)
    assert seen["status"] == "interrupted" and seen["interrupted_reason"] == "process_ended"
    # 0.8.61: an interrupted run can't be paused; its Cancel is a cancelled record
    # (test_v0861_job_controls).
    with pytest.raises(ValueError, match="already finished"):
        reader.pause(run_id)
    server = OperationRunManager(
        engine=engine,
        activity=ActivityRegistry(effects=EFFECTS),
        invoke=FakeOperations().invoke,
        catalog=lambda: frozenset(EFFECTS),
    )
    assert server.recover_interrupted() == [run_id]
    stored = server.document(run_id)
    assert stored["status"] == "interrupted" and stored["stop_reason"] == "process_ended"
    # The old process's late ending is refused by the database: never a success.
    operations.gates[paths[0]].set()
    assert _until(lambda: run_id not in first._states or not first._states[run_id].persisted)
    assert server.document(run_id)["status"] == "interrupted"
    # Resumed as a new run with the items left.
    resumed = server.resume(run_id)
    assert resumed["run_id"] != run_id
    assert resumed["progress"]["resumed_from"] == run_id
    first.stop()
    server.stop()


def test_cancel_from_another_process_reaches_the_owner_through_the_database(engine) -> None:  # type: ignore[no-untyped-def]
    operations = FakeOperations()
    paths = ["C:/Music/a.mp3", "C:/Music/b.mp3"]
    operations.gate(paths[0])
    owner = _manager(engine, operations)
    run_id = owner.submit("library.deep_research", {"paths": paths}, transport="http")["run_id"]
    assert operations.started.wait(5)
    other = OperationRunManager(
        engine=engine,
        activity=ActivityRegistry(effects=EFFECTS),
        invoke=FakeOperations().invoke,
        catalog=lambda: frozenset(EFFECTS),
    )
    assert other.cancel(run_id)["control"] == "cancel"
    assert _until(lambda: owner.document(run_id)["control"] == "cancel", timeout=10)
    operations.gates[paths[0]].set()
    cancelled = _wait_status(owner, run_id, "cancelled")
    assert [item["state"] for item in cancelled["items"]] == ["completed", "pending"]
    owner.stop()


def test_retention_deletes_finished_runs_after_their_days(engine) -> None:  # type: ignore[no-untyped-def]
    manager = _manager(engine, FakeOperations(), background=False, retention=7)
    old = manager.submit("library.roots.list", {}, transport="cli")["run_id"]
    assert manager.prune(now=datetime.now(UTC)) == 0
    assert manager.prune(now=datetime.now(UTC) + timedelta(days=8)) == 1
    with pytest.raises(ValueError, match="Unknown operation run"):
        manager.document(old)


# --- lanes ------------------------------------------------------------------------------------


def test_research_runs_beside_a_disjoint_write_and_waits_for_one_on_its_files(engine) -> None:  # type: ignore[no-untyped-def]
    registry = ActivityRegistry(effects=EFFECTS, lanes=LanePolicy())
    operations = FakeOperations()
    operations.gate("C:/Music/b.mp3")
    manager = _manager(engine, operations, registry=registry)
    write = registry.begin(
        "library.full_auto.execute",
        transport="http",
        arguments={"paths": ["C:/Music/a.mp3"], "confirmation_id": "c"},
    )
    # A synchronous call on the same file is refused (HTTP 409 lane_conflict) ...
    with pytest.raises(LaneUnavailableError) as refused:
        registry.begin(
            "library.deep_research", transport="http", arguments={"paths": ["C:/Music/a.mp3"]}
        )
    assert refused.value.code == "lane_conflict"
    assert refused.value.conflicts[0]["operation"] == "library.full_auto.execute"
    # ... a run waits queued, and a disjoint one runs at once beside the write.
    queued = manager.submit("library.deep_research", {"paths": ["C:/Music/a.mp3"]}, transport="h")
    disjoint = manager.submit("library.deep_research", {"paths": ["C:/Music/b.mp3"]}, transport="h")
    assert queued["status"] == "queued"
    assert queued["progress"]["waiting_for"]["error"] == "lane_conflict"
    assert disjoint["status"] == "running"
    lanes = registry.snapshot()["lanes"]
    assert lanes["write"]["busy"] is True and lanes["research"]["busy"] is True
    assert lanes["concurrent_now"] is True and lanes["research_lane_concurrent"] is True
    assert disjoint["run_id"] in lanes["research"]["runs"]
    operations.gates["C:/Music/b.mp3"].set()
    _wait_status(manager, disjoint["run_id"], "completed")
    assert manager.document(queued["run_id"])["status"] == "queued"
    registry.end(write)
    _wait_status(manager, queued["run_id"], "completed")
    manager.stop()


def test_with_the_setting_off_research_and_writes_take_turns(engine) -> None:  # type: ignore[no-untyped-def]
    policy = LanePolicy(concurrent=False)
    registry = ActivityRegistry(effects=EFFECTS, lanes=policy)
    operations = FakeOperations()
    manager = _manager(engine, operations, registry=registry)
    research = registry.begin(
        "library.process", transport="http", arguments={"paths": ["C:/Music/a.mp3"]}
    )
    with pytest.raises(LaneUnavailableError) as refused:
        registry.begin(
            "library.full_auto.execute", transport="http", arguments={"paths": ["C:/Music/z.mp3"]}
        )
    assert refused.value.code == "lane_busy"
    # Reads and two research operations are never held back.
    registry.end(registry.begin("library.roots.list", transport="http"))
    registry.end(
        registry.begin(
            "library.deep_research", transport="http", arguments={"paths": ["C:/Music/a.mp3"]}
        )
    )
    queued = manager.submit(
        "library.full_auto.execute",
        {"paths": ["C:/Music/z.mp3"], "confirmation_id": "c"},
        transport="http",
    )
    assert queued["status"] == "queued"
    assert registry.snapshot()["lanes"]["research_lane_concurrent"] is False
    registry.end(research)
    _wait_status(manager, queued["run_id"], "completed")
    manager.stop()


def test_a_queued_run_can_be_cancelled_or_paused_before_it_starts(engine) -> None:  # type: ignore[no-untyped-def]
    registry = ActivityRegistry(effects=EFFECTS, lanes=LanePolicy())
    manager = _manager(engine, FakeOperations(), registry=registry)
    write = registry.begin("library.rename.execute", transport="http", arguments={})
    first = manager.submit("library.deep_research", {"paths": ["C:/a.mp3"]}, transport="h")
    second = manager.submit("library.deep_research", {"paths": ["C:/b.mp3"]}, transport="h")
    assert first["status"] == second["status"] == "queued"  # an unbounded write overlaps all
    manager.cancel(first["run_id"])
    manager.pause(second["run_id"])
    assert _wait_status(manager, first["run_id"], "cancelled")["started_at"] is None
    assert _wait_status(manager, second["run_id"], "paused")["stop_reason"] == "paused"
    registry.end(write)
    manager.resume(second["run_id"])
    _wait_status(manager, second["run_id"], "completed")
    manager.stop()


# --- the drain ----------------------------------------------------------------------------------


class _HeldLease:
    held = True
    kind = "automation API server"
    other_holder = None
    acquired_count = 1
    on_acquired = None
    admit = None


def test_the_drain_stops_both_lanes_runs_at_their_next_boundary(engine) -> None:  # type: ignore[no-untyped-def]
    registry = ActivityRegistry(effects=EFFECTS, lanes=LanePolicy())
    readiness = WriterReadiness(
        recover=lambda: {},
        writes_in_flight=registry.writes_in_flight,
        report=lambda _m: None,
        poll_seconds=0.02,
        exit_delay_seconds=0.0,
    )
    readiness.attach(_HeldLease())
    registry.write_gate = readiness.admit_operation
    exits: list[str] = []
    readiness.exit_hook = lambda: exits.append("exit")
    operations = FakeOperations()
    research_paths = ["C:/Music/r1.mp3", "C:/Music/r2.mp3"]
    write_paths = ["C:/Music/w1.mp3", "C:/Music/w2.mp3"]
    operations.gate(research_paths[0])
    operations.gate(write_paths[0])
    manager = _manager(engine, operations, registry=registry)
    research = manager.submit("library.deep_research", {"paths": research_paths}, transport="h")
    write = manager.submit(
        "library.full_auto.execute", {"paths": write_paths, "confirmation_id": "c"}, transport="h"
    )
    assert research["status"] == write["status"] == "running"
    assert _until(lambda: registry.snapshot()["lanes"]["concurrent_now"] is True)
    readiness.request_drain(exit_when_drained=True, wait_seconds=0.0)
    stopped = manager.stop_all_for_drain()
    assert set(stopped) == {research["run_id"], write["run_id"]}
    with pytest.raises(WriterDrainingError):
        manager.submit("library.deep_research", {"paths": ["C:/Music/x.mp3"]}, transport="h")
    time.sleep(0.1)
    assert exits == []  # both are still on their first item
    operations.gates[research_paths[0]].set()
    operations.gates[write_paths[0]].set()
    for run in (research, write):
        paused = _wait_status(manager, run["run_id"], "paused")
        assert paused["stop_reason"] == "drain"
        assert [item["state"] for item in paused["items"]] == ["completed", "pending"]
    assert _until(lambda: exits == ["exit"])
    # After the restart the paused runs continue; Full Auto needs its new preview.
    with pytest.raises(ValueError, match="confirm the new preview"):
        manager.resume(write["run_id"])
    manager.stop()


def test_a_run_queued_when_the_drain_starts_pauses_for_it(engine) -> None:  # type: ignore[no-untyped-def]
    registry = ActivityRegistry(effects=EFFECTS, lanes=LanePolicy())
    readiness = WriterReadiness(
        recover=lambda: {},
        writes_in_flight=registry.writes_in_flight,
        report=lambda _m: None,
        poll_seconds=0.02,
        exit_delay_seconds=0.0,
    )
    readiness.attach(_HeldLease())
    registry.write_gate = readiness.admit_operation
    manager = _manager(engine, FakeOperations(), registry=registry)
    write = registry.begin("library.rename.execute", transport="http", arguments={})
    queued = manager.submit("library.deep_research", {"paths": ["C:/a.mp3"]}, transport="h")
    assert queued["status"] == "queued"
    try:
        readiness.request_drain(exit_when_drained=False)
        registry.end(write)  # its lane frees, but the drain refuses it: it pauses instead
        paused = _wait_status(manager, queued["run_id"], "paused")
        assert paused["stop_reason"] == "drain"
    finally:
        readiness.stop_drain_monitor()
        manager.stop()
    monitor = readiness._drain_thread
    assert monitor is not None and not monitor.is_alive()


def _browser_consent(count: int) -> BrowserApplyScope:
    return BrowserApplyScope(
        "http://127.0.0.1:34567", "a" * 24, 1, "b" * 64, "c" * 64, tuple(range(1, count + 1))
    )


def test_browser_apply_spends_authority_only_in_a_free_writer_lane(engine) -> None:
    operations = FakeOperations()
    registry = ActivityRegistry(effects=EFFECTS, lanes=LanePolicy())
    manager = _manager(engine, operations, registry=registry, background=False)
    path = "C:/Music/Synthetic/Track.mp3"
    arguments = {"path": path, "candidate_id": "approved", "confirmation_id": "exact"}
    admitted: list[str] = []
    observed: list[str] = []

    def before_dispatch(run_id: str) -> None:
        with engine.connect() as connection:
            row = OperationRunRepository(connection).get(run_id)
        assert row is not None and row.status == "running"
        assert registry.writes_in_flight() == 1
        observed.append(run_id)

    admission = BrowserApplyAdmission(admitted.append, before_dispatch, _browser_consent(1))
    with (
        registry.track("library.rename.execute", transport="http", arguments={"path": path}),
        pytest.raises(LaneUnavailableError),
    ):
        manager.submit(
            "review.apply.execute", arguments, transport=BROWSER_APPLY, browser_apply=admission
        )
    assert not admitted
    assert manager.list_runs()["runs"] == []

    run = manager.submit(
        "review.apply.execute", arguments, transport=BROWSER_APPLY, browser_apply=admission
    )
    assert admitted == observed == [run["run_id"]]
    assert run["status"] == "completed"
    assert run["item_count"] == 1
    assert operations.calls == [("review.apply.execute", arguments)]


def test_browser_apply_refused_at_dispatch_cannot_reach_writer(engine) -> None:
    operations = FakeOperations()
    manager = _manager(engine, operations, background=False)

    def revoked(_run_id: str) -> None:
        raise ValueError("Apply permission changed before writing.")

    run = manager.submit(
        "review.apply.bulk_execute",
        {
            "selections": [
                {"path": f"C:/Music/{index}.mp3", "candidate_id": f"approved-{index}"}
                for index in range(2)
            ],
            "confirmation_id": "exact",
        },
        transport=BROWSER_APPLY,
        browser_apply=BrowserApplyAdmission(lambda _: None, revoked, _browser_consent(2)),
    )
    # 0.8.61: refused before any work shows as ``refused`` (stored failed).
    assert run["status"] == "refused"
    assert run["item_count"] == 2
    assert operations.calls == []


def test_browser_apply_transport_cannot_dispatch_without_authority(engine) -> None:
    operations = FakeOperations()
    manager = _manager(engine, operations, background=False)
    with pytest.raises(ValueError, match="admission"):
        manager.submit(
            "review.apply.execute", {"path": "C:/Music/Track.mp3"}, transport=BROWSER_APPLY
        )
    assert operations.calls == []


def test_desktop_request_is_kept_before_dispatch_and_replay_does_not_repeat_it(
    engine, monkeypatch
) -> None:
    request_id = "1" * 32
    operation = "review.apply.execute"
    arguments = {"path": "C:/Synthetic/track.mp3", "candidate_id": "selected"}
    operations = FakeOperations()
    invoke = operations.invoke

    def verify_admission(operation, arguments, **kwargs):
        with engine.connect() as connection:
            row = OperationRunRepository(connection).get(request_id)
            assert row is not None and row.transport == "desktop_review"
        return invoke(operation, arguments, **kwargs)

    monkeypatch.setattr(operations, "invoke", verify_admission)
    manager = _manager(engine, operations, background=False)
    first = manager.submit_identified(
        operation, arguments, transport="desktop_review", request_id=request_id
    )
    assert first["status"] == "completed" and first["run_id"] == request_id
    with engine.connect() as connection:
        recorded = OperationRunRepository(connection).get(request_id)
        assert recorded is not None and recorded.status == "completed"
        assert recorded.started_at and recorded.finished_at
    assert (
        manager.submit_identified(
            operation, arguments, transport="desktop_review", request_id=request_id
        )["run_id"]
        == request_id
    )
    with pytest.raises(ValueError, match="different request"):
        manager.submit_identified(
            operation,
            {**arguments, "path": "C:/Synthetic/different.mp3"},
            transport="desktop_review",
            request_id=request_id,
        )
    assert operations.calls == [(operation, arguments)]


@pytest.mark.parametrize("operation", ["review.apply.execute", "review.apply.bulk_execute"])
def test_another_request_cannot_consume_a_completed_confirmation_after_restart(
    engine, monkeypatch, operation
) -> None:
    operations = FakeOperations()
    invoke = operations.invoke

    def write(operation, arguments, **kwargs):
        invoke(operation, arguments, **kwargs)
        return {"operation_id": "written-once"}

    monkeypatch.setattr(operations, "invoke", write)

    def submit(request: str, confirmation: str = "a"):
        # A new run manager each time, with only the durable record in common.
        return _manager(engine, operations, background=False).submit_identified(
            operation,
            {"confirmation_id": confirmation * 64},
            transport="desktop_review",
            request_id=request * 32,
        )

    operations.fail_with = ValueError("The server could not verify enough recovery space.")
    assert submit("1")["status"] == "refused"
    operations.fail_with = None
    assert submit("2")["result"]["operation_id"] == "written-once"
    assert submit("2")["result"]["operation_id"] == "written-once"
    refused = submit("3")
    assert refused["status"] == "refused"
    assert refused["error"]["message"] == "This confirmation was already used."
    assert len(operations.calls) == 2
    assert submit("4", "b")["status"] == "completed"


@pytest.mark.parametrize("first_retains", [True, False])
def test_one_apply_at_a_time_for_the_same_scope_with_different_backup_choices(
    engine, monkeypatch, first_retains
) -> None:
    from beatneat.application.backup_policy import backup_confirmation

    operations = FakeOperations()
    gate = threading.Event()
    invoke = operations.invoke

    def write(operation, arguments, **kwargs):
        invoke(operation, arguments, **kwargs)
        if arguments["path"].endswith("track.mp3"):
            assert gate.wait(15)
        return {"operation_id": arguments["path"]}

    monkeypatch.setattr(operations, "invoke", write)
    manager = _manager(engine, operations)

    def submit(request, digest, retained, name="track.mp3"):
        arguments = {
            "path": f"C:/Synthetic/{name}",
            "confirmation_id": backup_confirmation(digest * 64, retained),
        }
        return manager.submit_identified(
            "review.apply.execute", arguments, transport="desktop_review", request_id=request * 32
        )["run_id"]

    try:
        winner = submit("1", "a", first_retains)
        assert operations.started.wait(10)
        loser = submit("2", "a", not first_retains)
        assert _until(lambda: manager.document(loser)["progress"]["waiting_for"] is not None)
        other = submit("3", "b", True, "other.mp3")
        _wait_status(manager, other, "completed")
        gate.set()
        _wait_status(manager, winner, "completed")
        refused = _wait_status(manager, loser, "refused")
        assert refused["error"]["message"] == "This confirmation was already used."
        assert len(operations.calls) == 2
    finally:
        gate.set()
        manager.stop()


def test_request_status_which_answers_never_arrived_closes_late_admission(engine) -> None:
    request_id = "2" * 32
    operations = FakeOperations()
    manager = _manager(engine, operations, background=False)
    assert manager.desktop_request(request_id) == {"request_state": "never_arrived"}
    with pytest.raises(ValueError, match="never arrived"):
        manager.submit_identified(
            "review.apply.execute",
            {"path": "C:/Synthetic/track.mp3", "candidate_id": "selected"},
            transport="desktop_review",
            request_id=request_id,
        )
    assert not operations.calls


@pytest.mark.parametrize("before_dispatch", [True, False], ids=["dispatch", "write"])
def test_desktop_request_does_not_write_under_a_reacquired_writer(
    engine, monkeypatch, before_dispatch: bool
) -> None:
    operations = FakeOperations()
    request_id = "4" * 32

    class Permit:
        holder = "synthetic:42:writer"
        acquired_count = 1
        acquired_at = "first acquisition"
        acquired = True

        def __call__(self) -> bool:
            return self.acquired

        def holds_lease_in(self, _connection) -> bool:
            return self.acquired

    permit = Permit()
    invoke = operations.invoke

    def lose_lease_before_write(operation, arguments, *, controls):
        permit.acquired = False
        controls.begin_playlist_write("Writing the synthetic file.")
        return invoke(operation, arguments, controls=controls)

    if not before_dispatch:
        monkeypatch.setattr(operations, "invoke", lose_lease_before_write)
    manager = _manager(engine, operations, background=False)
    execute = manager._execute

    def under_replacement(state, browser_apply):
        permit.acquired = False
        return execute(state, browser_apply)

    if before_dispatch:
        monkeypatch.setattr(manager, "_execute", under_replacement)
    run = manager.submit_identified(
        "review.apply.execute",
        {"path": "C:/Synthetic/track.mp3", "candidate_id": "selected"},
        transport="desktop_review",
        request_id=request_id,
        writer_permit=permit,
    )
    assert run["status"] == "interrupted"
    assert run["run_id"] == request_id
    assert not operations.calls
