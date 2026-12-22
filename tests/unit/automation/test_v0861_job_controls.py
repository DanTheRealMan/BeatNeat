"""Operation runs: Pause keeps a run's progress, Cancel discards it (0.8.61).

"It should have start / pause / stop / continue / cancel like all long-running operations", then
"pause, not stop": the run actions are pause, continue (``operations.runs.resume``) and cancel.
Over a real database, with a fake operation that saves its position after every item (the
``checkpoint`` hooks of ``library.accuracy_report.run``):

* Pause then Continue goes on after the last finished item, without repeating or skipping one,
  in the same process and after a restart (a new run manager on the same database);
* Cancel (running, paused, or interrupted) ends the run ``cancelled`` and discards its saved
  position, so the next submit begins at the first item and Continue is refused;
* ``operations.runs.stop`` is a deprecated alias of pause on every interface;
* the run's controls and progress speak plain words (Pause, Continue, Cancel; "X of Y done").
"""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest

from beatneat.automation.activity import ActivityRegistry
from beatneat.automation.lanes import LanePolicy
from beatneat.automation.runs import (
    CHECKPOINT_KEY,
    CONTROL_LABELS,
    OperationRunManager,
)
from beatneat.db.engine import create_database
from beatneat.db.operation_run_repository import OperationRunRepository

OPERATION = "library.accuracy_report.run"
EFFECTS = {OPERATION: "writes database", "operations.runs.submit": "writes media and database"}
ITEMS = 12


def _until(condition: Callable[[], bool], timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return bool(condition())


class CheckpointedWork:
    """ITEMS items; it saves its position after each one, and waits at a gate before each item
    after the first while ``gated``. ``seen`` records every item it did, over every run."""

    def __init__(self) -> None:
        self.gate = threading.Semaphore(0)
        self.reached = threading.Event()
        self.gated = True
        self.seen: list[int] = []
        self.started_at: list[int] = []

    def step(self, count: int = 1) -> None:
        for _ in range(count):
            self.gate.release()

    def invoke(
        self, operation: str, arguments: Mapping[str, Any], *, controls: Any = None
    ) -> dict[str, Any]:
        hooks = controls.hooks("checkpoint")
        saved = hooks["checkpoint"] or {}
        start = int(saved.get("next", 0))
        self.started_at.append(start)
        for index in range(start, ITEMS):
            if index > start:
                self.reached.set()
                if self.gated:
                    assert self.gate.acquire(timeout=10)
            if hooks["is_cancelled"]():
                return {"stopped": True, "done": index}
            self.seen.append(index)
            hooks["save_checkpoint"]({"next": index + 1})
            hooks["progress"](index + 1, ITEMS, f"item {index + 1}")
        return {"done": ITEMS}


@pytest.fixture
def engine(tmp_path: Path):  # type: ignore[no-untyped-def]
    created = create_database(tmp_path / "inventory.sqlite3")
    yield created
    created.dispose()


def _manager(engine: Any, work: CheckpointedWork, **extra: Any) -> OperationRunManager:
    manager = OperationRunManager(
        engine=engine,
        activity=ActivityRegistry(effects=EFFECTS, lanes=LanePolicy()),
        invoke=work.invoke,
        catalog=lambda: frozenset(EFFECTS),
        retention_days=lambda: 30,
        flush_seconds=0.02,
        **extra,
    )
    manager.serve()
    return manager


def _wait(manager: OperationRunManager, run_id: str, *statuses: str) -> dict[str, Any]:
    assert _until(lambda: manager.document(run_id)["status"] in statuses), manager.document(run_id)
    return manager.document(run_id)


def _stored(engine: Any, run_id: str) -> Any:
    with engine.connect() as connection:
        return OperationRunRepository(connection).get(run_id)


def _pause_after(manager: OperationRunManager, work: CheckpointedWork, run_id: str, n: int) -> None:
    """Let ``n`` items finish, then Pause (the operation sees it before item ``n + 1``)."""

    assert work.reached.wait(10)
    work.step(n - 1)
    assert _until(lambda: len(work.seen) >= n)
    manager.pause(run_id)
    work.step()


def test_the_run_actions_are_pause_continue_and_cancel(engine) -> None:  # type: ignore[no-untyped-def]
    assert CONTROL_LABELS == {"pause": "Pause", "resume": "Continue", "cancel": "Cancel"}
    assert "Stop" not in CONTROL_LABELS.values()
    work = CheckpointedWork()
    manager = _manager(engine, work)
    run_id = manager.submit(OPERATION, {}, transport="http")["run_id"]
    assert work.reached.wait(10)
    controls = manager.document(run_id)["controls"]
    assert controls["pause"] and controls["cancel"] and not controls["resume"]
    assert controls["continue"] is controls["resume"]
    _pause_after(manager, work, run_id, 3)
    paused = _wait(manager, run_id, "paused")
    assert paused["stop_reason"] == "paused"
    controls = paused["controls"]
    assert controls["resume"] and controls["continue"] and controls["cancel"]
    assert not controls["pause"]
    # Progress speaks the run's plain unit and the shared line, never an internal name.
    progress = paused["progress"]
    assert progress["unit_name"] == "decisions" or progress["unit_name"].isalpha()
    assert " done · " in progress["line"] and "position" not in progress["line"]
    manager.stop()


def test_pause_then_continue_repeats_and_skips_nothing(engine) -> None:  # type: ignore[no-untyped-def]
    work = CheckpointedWork()
    manager = _manager(engine, work)
    run_id = manager.submit(OPERATION, {}, transport="http")["run_id"]
    _pause_after(manager, work, run_id, 4)
    paused = _wait(manager, run_id, "paused")
    assert work.seen == [0, 1, 2, 3]
    # The paused run keeps its saved position (never shown in its documents).
    assert _until(lambda: _stored(engine, run_id).status == "paused")
    assert _stored(engine, run_id).result[CHECKPOINT_KEY] == {"next": 4}
    assert CHECKPOINT_KEY not in (paused["result"] or {})
    work.gated = False
    manager.resume(run_id)
    done = _wait(manager, run_id, "completed")
    assert work.seen == list(range(ITEMS))  # every item once, in order
    assert work.started_at == [0, 4]
    assert done["progress"]["done"] == ITEMS
    manager.stop()


def test_pause_then_continue_after_a_restart(engine) -> None:  # type: ignore[no-untyped-def]
    work = CheckpointedWork()
    first = _manager(engine, work)
    run_id = first.submit(OPERATION, {}, transport="http")["run_id"]
    _pause_after(first, work, run_id, 5)
    _wait(first, run_id, "paused")
    first.stop()
    # The server restarts: a new manager over the same database continues the paused run.
    work.gated = False
    second = _manager(engine, work)
    assert second.document(run_id)["status"] == "paused"
    second.resume(run_id)
    _wait(second, run_id, "completed")
    assert work.seen == list(range(ITEMS))
    assert work.started_at == [0, 5]
    second.stop()


@pytest.mark.parametrize("slow_store", [False, True], ids=["store", "slow store"])
def test_cancel_while_running_discards_the_progress_and_the_next_start_is_fresh(  # type: ignore[no-untyped-def]
    engine, monkeypatch: pytest.MonkeyPatch, slow_store: bool
) -> None:
    storing = threading.Event()
    if slow_store:
        # The run's end is shown (in memory) inside the transaction that stores it, so a reader
        # of the database can come before its commit: Linux CI read "running" with the saved
        # position still there (46276042633). A slow store makes that order certain.
        store = OperationRunRepository.update

        def slow_update(self: OperationRunRepository, run_id: str, **fields: Any) -> Any:
            if fields.get("status") == "cancelled":
                storing.set()
                time.sleep(0.5)
            return store(self, run_id, **fields)

        monkeypatch.setattr(OperationRunRepository, "update", slow_update)
    work = CheckpointedWork()
    manager = _manager(engine, work)
    run_id = manager.submit(OPERATION, {}, transport="http")["run_id"]
    assert work.reached.wait(10)
    work.step(2)
    assert _until(lambda: len(work.seen) >= 3)
    manager.cancel(run_id)
    work.step()
    if slow_store:
        assert storing.wait(10)
    cancelled = _wait(manager, run_id, "cancelled")
    assert cancelled["stop_reason"] == "cancelled"
    assert not cancelled["controls"]["resume"] and not cancelled["controls"]["cancel"]
    # The end is stored in the transaction that shows it: read the row once it is committed.
    assert _until(lambda: _stored(engine, run_id).status == "cancelled"), _stored(engine, run_id)
    stored = _stored(engine, run_id)
    assert not isinstance(stored.result, Mapping) or CHECKPOINT_KEY not in stored.result
    with pytest.raises(ValueError, match="Only a paused or interrupted run"):
        manager.resume(run_id)
    # The next Start begins at the first item.
    work.gated = False
    again = manager.submit(OPERATION, {}, transport="http")["run_id"]
    _wait(manager, again, "completed")
    assert work.started_at == [0, 0]
    manager.stop()


def test_cancel_a_paused_run_discards_its_saved_position(engine) -> None:  # type: ignore[no-untyped-def]
    work = CheckpointedWork()
    manager = _manager(engine, work)
    run_id = manager.submit(OPERATION, {}, transport="http")["run_id"]
    _pause_after(manager, work, run_id, 3)
    _wait(manager, run_id, "paused")
    assert _until(lambda: _stored(engine, run_id).status == "paused")
    assert _stored(engine, run_id).result[CHECKPOINT_KEY] == {"next": 3}
    document = manager.cancel(run_id)
    assert document["status"] == "cancelled"
    stored = _stored(engine, run_id)
    assert stored.status == "cancelled"
    assert not isinstance(stored.result, Mapping) or CHECKPOINT_KEY not in stored.result
    with pytest.raises(ValueError):
        manager.resume(run_id)
    manager.stop()


def test_local_cancel_is_durable_before_the_next_safe_point(engine: Any, tmp_path: Path) -> None:
    """Take a snapshot while the worker is still in an item, then restart from that snapshot."""

    work = CheckpointedWork()
    owner = _manager(engine, work)
    other = _manager(engine, CheckpointedWork())
    snapshot = create_database(tmp_path / "at-cancel.sqlite3")
    restarted = None
    try:
        run_id = owner.submit(OPERATION, {}, transport="http")["run_id"]
        assert work.reached.wait(10)
        assert _until(lambda: _stored(engine, run_id).result == {CHECKPOINT_KEY: {"next": 1}})
        with pytest.raises(ValueError, match="displayed job has changed"):
            owner.cancel(run_id, running_segment=2)
        assert _stored(engine, run_id).control is None
        assert owner.cancel(run_id, running_segment=1)["outcome"] == "requested"
        pending = _stored(engine, run_id)
        assert pending.status == "running" and pending.control == "cancel"
        assert owner.cancel(run_id)["outcome"] == "requested"
        assert other.pause(run_id)["outcome"] == "already_cancelling"
        with engine.connect() as source, snapshot.connect() as target:
            source.connection.driver_connection.backup(target.connection.driver_connection)

        work.step()
        assert _until(lambda: _stored(engine, run_id).status == "cancelled")
        assert work.seen == [0]
        assert _stored(engine, run_id).result == {"stopped": True, "done": 1}

        restarted = _manager(snapshot, CheckpointedWork(), process_exists=lambda _pid: False)
        # The desktop can discover the dead owner before server startup recovery.
        for after_recovery in (False, True):
            if after_recovery:
                assert restarted.recover_interrupted() == []  # no interrupted runs to report
            seen = restarted.document(run_id)
            assert seen["status"] == seen["stop_reason"] == "cancelled"
            assert not seen["controls"]["continue"] and not seen["controls"]["resume"]
            with pytest.raises(ValueError, match="cancelled"):
                restarted.resume(run_id)
            with snapshot.connect() as connection:
                cards = OperationRunRepository(connection).home_run_cards(
                    interrupted_since="2000-01-01T00:00:00+00:00",
                    host=socket.gethostname(),
                    process_exists=lambda _pid: False,
                )
                assert run_id not in {card.run_id for card in cards}
        stored = _stored(snapshot, run_id)
        assert stored.status == "cancelled" and stored.control is None
        assert stored.result is None
    finally:
        work.gated = False
        work.step(ITEMS)
        owner.stop()
        other.stop()
        if restarted is not None:
            restarted.stop()
        snapshot.dispose()


@pytest.mark.parametrize("checkpoint_only", [False, True])
def test_recovering_an_abandoned_segment_honours_a_stored_cancel(
    engine: Any, checkpoint_only: bool
) -> None:
    run_id = "e" * 32
    stamp = "2026-01-01T00:00:00+00:00"
    with engine.begin() as connection:
        repository = OperationRunRepository(connection)
        assert repository.insert(
            run_id=run_id,
            operation="library.tempo_key.batch.measure" if checkpoint_only else OPERATION,
            lane=None,
            status="running" if checkpoint_only else "queued",
            transport="http",
            arguments={},
            items=[],
            owner="old",
            owner_process_id=123,
            now=stamp,
        )
        stale = repository.get(run_id)
        assert stale is not None
        assert repository.request_control(run_id, "cancel", segment=1, now=stamp)
        continuation = {
            "run_id": "f" * 32,
            "operation": stale.operation,
            "lane": None,
            "status": "queued",
            "transport": "http",
            "arguments": {},
            "items": [],
            "owner": "new",
            "owner_process_id": 456,
            "progress": {"resumed_from": run_id},
            "continues": run_id,
        }
        # Another client prepared Continue from a stale observation of that dead owner.
        assert not repository.insert(**continuation)
        if checkpoint_only:
            # The observation and Cancel can have exactly the same timestamp.
            assert not repository.persist_interrupted_checkpoint(stale)
            current = repository.get(run_id)
            assert current is not None
            assert repository.persist_interrupted_checkpoint(current)
        else:
            assert repository.mark_interrupted(keep_owner="new") == []
        stored = repository.get(run_id)
        assert stored is not None
        assert stored.status == stored.stop_reason == "cancelled"
        assert stored.control is None
        assert not repository.insert(**continuation)


def test_cancel_an_interrupted_run_is_a_record_and_continue_is_refused(engine) -> None:  # type: ignore[no-untyped-def]
    work = CheckpointedWork()
    first = _manager(engine, work)
    run_id = first.submit(OPERATION, {}, transport="http")["run_id"]
    assert work.reached.wait(10)
    work.step(1)
    assert _until(lambda: len(work.seen) >= 2)
    # The process "ends": a reader on this host sees its owner gone.
    reader = _manager(engine, CheckpointedWork(), process_exists=lambda _pid: False)
    seen = reader.document(run_id)
    assert seen["status"] == "interrupted" and seen["controls"]["cancel"]
    record = reader.cancel(run_id)
    assert record["status"] == "cancelled" and record["run_id"] != run_id
    assert record["progress"]["resumed_from"] == run_id
    with pytest.raises(ValueError, match="was cancelled"):
        reader.resume(run_id)
    with pytest.raises(ValueError, match="already cancelled"):
        reader.cancel(run_id)
    # Home no longer lists it for Continue.
    with engine.connect() as connection:
        cards = OperationRunRepository(connection).home_run_cards(
            interrupted_since="2000-01-01T00:00:00+00:00",
            process_exists=lambda _pid: False,
            host=__import__("socket").gethostname(),
        )
    assert run_id not in {card.run_id for card in cards}
    work.gated = False
    work.step(ITEMS)
    reader.stop()
    first.stop()


def test_stop_is_a_deprecated_alias_of_pause() -> None:
    from beatneat.automation.service import _CAPABILITIES, AutomationService

    calls: list[tuple[str, str]] = []

    class Runs:
        def pause(self, run_id: str) -> dict[str, Any]:
            calls.append(("pause", run_id))
            return {"status": "paused"}

    stub = type("Stub", (), {"operation_runs": Runs()})()
    assert AutomationService.stop_operation_run(stub, "r") == {"status": "paused"}  # type: ignore[arg-type]
    assert calls == [("pause", "r")]
    summaries = {capability.name: capability.summary for capability in _CAPABILITIES}
    assert summaries["operations.runs.stop"].startswith("Deprecated: an alias of")
    assert summaries["operations.runs.cancel"].startswith("Cancel an operation run")
