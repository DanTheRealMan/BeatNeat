"""Continue runs an interrupted segment once; Cancel wins over a pending Pause (0.8.61).

The review of the shared job controls found two races, both over a real database:

* two Continue requests for one interrupted run gave two runs that both started at its saved
  position, and a Continue and a Cancel could both claim it. Now one statement that holds
  SQLite's write lock stores the run that continues it, so a second Continue answers with
  that run (``already_continued``), and Continue after a Cancel is refused in plain words;
* a Cancel sent through another client while the owning process held a Pause was never read:
  the run ended paused with its saved position. Now Cancel wins: the owner reads it while it
  holds a Pause and checks again in the transaction that would write the pause.

A Pause or Cancel that reaches a run after its last item, while it finishes, says so
(``already_completed``), and the user-facing words name Pause, Continue and Cancel, not Stop.
"""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text

from beatneat.automation.activity import ActivityRegistry
from beatneat.automation.lanes import LanePolicy
from beatneat.automation.runs import (
    CANCEL_AFTER_CONTINUE,
    CHECKPOINT_KEY,
    CONTINUE_AFTER_CANCEL,
    OperationRunManager,
)
from beatneat.db.engine import create_database
from beatneat.db.operation_run_repository import OperationRunRepository

OPERATION = "library.accuracy_report.run"
EFFECTS = {OPERATION: "writes database", "operations.runs.submit": "writes media and database"}
ITEMS = 12
ROOT = Path(__file__).resolve().parents[3]


def _until(condition: Callable[[], bool], timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return bool(condition())


class CheckpointedWork:
    """ITEMS items; it saves its position after each one and, while ``gated``, waits at a gate
    before each item after the first. ``started_at`` records where every run began."""

    def __init__(self) -> None:
        self.gate = threading.Semaphore(0)
        self.reached = threading.Event()
        self.gated = True
        self.seen: list[int] = []
        self.started_at: list[int] = []

    def step(self, count: int = 1) -> None:
        for _ in range(count):
            self.gate.release()

    def release(self) -> None:
        self.gated = False
        self.step(ITEMS * 4)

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


def _successors(engine: Any, run_id: str) -> list[str]:
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT run_id FROM operation_runs "
                "WHERE json_extract(progress_document, '$.resumed_from') = :run_id"
            ),
            {"run_id": run_id},
        ).all()
    return [str(row[0]) for row in rows]


def _interrupted(engine: Any) -> tuple[CheckpointedWork, OperationRunManager, str]:
    """A run that saved its position after item 2 and whose process "ended": a reader on this
    host sees it interrupted (its first manager stays held at its gate)."""

    work = CheckpointedWork()
    first = _manager(engine, work)
    run_id = first.submit(OPERATION, {}, transport="http")["run_id"]
    assert work.reached.wait(10)
    work.step(1)
    assert _until(lambda: len(work.seen) >= 2)
    assert _until(lambda: (_stored(engine, run_id).result or {}).get(CHECKPOINT_KEY) == {"next": 2})
    first.stop()
    return work, first, run_id


def _hold_inserts(monkeypatch: pytest.MonkeyPatch) -> None:
    """Both racing requests reach the database insert before either stores its run."""

    barrier = threading.Barrier(2, timeout=10)
    original = OperationRunRepository.insert

    def held(self: OperationRunRepository, **values: Any) -> bool:
        if threading.current_thread().name.startswith("racer"):
            barrier.wait()
        return original(self, **values)  # type: ignore[no-any-return]

    monkeypatch.setattr(OperationRunRepository, "insert", held)


def _race(*calls: Callable[[], dict[str, Any]]) -> list[Any]:
    results: list[Any] = [None] * len(calls)

    def run(index: int, call: Callable[[], dict[str, Any]]) -> None:
        try:
            results[index] = call()
        except ValueError as error:
            results[index] = error

    threads = [
        threading.Thread(target=run, args=(index, call), name=f"racer-{index}")
        for index, call in enumerate(calls)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
        assert not thread.is_alive()
    return results


# ---- Continue runs an interrupted segment once ---------------------------------------------------


def test_a_second_continue_returns_the_run_that_continues_it(engine) -> None:  # type: ignore[no-untyped-def]
    work, _first, run_id = _interrupted(engine)
    later = CheckpointedWork()
    reader = _manager(engine, later, process_exists=lambda _pid: False)
    assert reader.document(run_id)["status"] == "interrupted"
    continued = reader.resume(run_id)
    assert continued["outcome"] == "continued" and continued["run_id"] != run_id
    again = reader.resume(run_id)
    assert again["run_id"] == continued["run_id"]
    assert again["outcome"] == "already_continued"
    assert "already continued" in again["message"] and "_" not in again["message"]
    assert _successors(engine, run_id) == [continued["run_id"]]
    later.release()
    _wait(reader, continued["run_id"], "completed")
    assert later.started_at == [2]  # the interrupted segment ran once, from its saved position
    # Once it has finished, Continue still answers with it.
    assert reader.resume(run_id)["run_id"] == continued["run_id"]
    work.release()
    reader.stop()


def test_the_run_that_continues_it_keeps_its_claim_after_its_own_pause(engine) -> None:  # type: ignore[no-untyped-def]
    work, _first, run_id = _interrupted(engine)
    later = CheckpointedWork()
    reader = _manager(engine, later, process_exists=lambda _pid: False)
    successor = reader.resume(run_id)["run_id"]
    assert later.reached.wait(10)
    reader.pause(successor)
    later.step()
    _wait(reader, successor, "paused")
    later.release()
    reader.resume(successor)  # its own next segment
    _wait(reader, successor, "completed")
    assert _stored(engine, successor).progress["resumed_from"] == run_id
    again = reader.resume(run_id)
    assert again["run_id"] == successor and again["outcome"] == "already_continued"
    assert _successors(engine, run_id) == [successor]
    work.release()
    reader.stop()


def test_two_concurrent_continues_store_one_run(engine, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    work, _first, run_id = _interrupted(engine)
    later = CheckpointedWork()
    reader = _manager(engine, later, process_exists=lambda _pid: False)
    other = _manager(engine, later, process_exists=lambda _pid: False)
    _hold_inserts(monkeypatch)
    results = _race(lambda: reader.resume(run_id), lambda: other.resume(run_id))
    assert all(isinstance(result, dict) for result in results), results
    assert {result["run_id"] for result in results} == set(_successors(engine, run_id))
    assert len(_successors(engine, run_id)) == 1
    assert sorted(result["outcome"] for result in results) == ["already_continued", "continued"]
    later.release()
    assert _until(lambda: later.started_at == [2])
    time.sleep(0.2)
    assert later.started_at == [2]
    work.release()
    reader.stop()
    other.stop()


def test_a_concurrent_continue_and_cancel_have_one_winner(engine, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    work, _first, run_id = _interrupted(engine)
    later = CheckpointedWork()
    reader = _manager(engine, later, process_exists=lambda _pid: False)
    other = _manager(engine, CheckpointedWork(), process_exists=lambda _pid: False)
    _hold_inserts(monkeypatch)
    continued, cancelled = _race(lambda: reader.resume(run_id), lambda: other.cancel(run_id))
    successors = _successors(engine, run_id)
    assert len(successors) == 1
    winner = _stored(engine, successors[0])
    if isinstance(continued, dict):
        # Continue came first: the Cancel of the interrupted run is refused in plain words.
        assert continued["run_id"] == winner.run_id and continued["outcome"] == "continued"
        assert isinstance(cancelled, ValueError) and str(cancelled) == CANCEL_AFTER_CONTINUE
        assert "cancelled_from" not in winner.progress
    else:
        # Cancel came first: Continue is refused, nothing runs from the saved position.
        assert isinstance(continued, ValueError) and str(continued) == CONTINUE_AFTER_CANCEL
        assert cancelled["run_id"] == winner.run_id and cancelled["outcome"] == "cancelled"
        assert winner.status == "cancelled" and winner.progress["cancelled_from"] == run_id
        time.sleep(0.2)
        assert later.started_at == []
    later.release()
    work.release()
    reader.stop()
    other.stop()


def test_continue_after_a_cancel_is_refused_in_plain_words(engine) -> None:  # type: ignore[no-untyped-def]
    work, _first, run_id = _interrupted(engine)
    reader = _manager(engine, CheckpointedWork(), process_exists=lambda _pid: False)
    assert reader.cancel(run_id)["outcome"] == "cancelled"
    with pytest.raises(ValueError) as refused:
        reader.resume(run_id)
    assert str(refused.value) == CONTINUE_AFTER_CANCEL
    assert "was cancelled" in CONTINUE_AFTER_CANCEL and "_" not in CONTINUE_AFTER_CANCEL
    work.release()
    reader.stop()


# ---- Cancel wins over a pending Pause ------------------------------------------------------------


def _held_run(engine: Any, **extra: Any) -> tuple[CheckpointedWork, OperationRunManager, str]:
    work = CheckpointedWork()
    owner = _manager(engine, work, **extra)
    run_id = owner.submit(OPERATION, {}, transport="http")["run_id"]
    assert work.reached.wait(10)
    work.step(2)
    assert _until(lambda: len(work.seen) >= 3)
    return work, owner, run_id


def test_a_cancel_from_another_client_ends_a_held_pause_cancelled(engine, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    work, owner, run_id = _held_run(engine)
    # The owner never polls here: its end has to find the Cancel on its own.
    monkeypatch.setattr(owner, "_poll_controls", lambda: None)
    paused = owner.pause(run_id)
    other = _manager(engine, CheckpointedWork())
    answer = other.cancel(run_id)
    assert _stored(engine, run_id).control == "cancel"
    work.step()  # the operation reaches its safe point and stops
    done = _wait(owner, run_id, "cancelled", "paused")
    assert done["status"] == "cancelled" and done["stop_reason"] == "cancelled"
    assert paused["outcome"] == "requested"
    assert answer["outcome"] == "requested" and "discarded" in answer["message"]
    # The live document turns cancelled inside the end's transaction, a moment before the row
    # is committed (runs.py ``_finish``): wait for the stored end before reading it.
    assert _until(lambda: _stored(engine, run_id).status == "cancelled"), _stored(engine, run_id)
    stored = _stored(engine, run_id)
    assert stored.status == "cancelled" and stored.control is None
    assert not isinstance(stored.result, Mapping) or CHECKPOINT_KEY not in stored.result
    assert [segment["status"] for segment in stored.segments] == ["cancelled"]
    with pytest.raises(ValueError):
        owner.resume(run_id)
    owner.stop()
    other.stop()


def test_the_owner_reads_a_cancel_while_it_holds_a_pause(engine) -> None:  # type: ignore[no-untyped-def]
    work, owner, run_id = _held_run(engine)
    owner.pause(run_id)
    other = _manager(engine, CheckpointedWork())
    other.cancel(run_id)
    live = owner._live(run_id)
    assert live is not None
    assert _until(lambda: live.control == "cancel", timeout=10)
    work.step()
    assert _wait(owner, run_id, "cancelled", "paused")["status"] == "cancelled"
    owner.stop()
    other.stop()


def test_a_pause_never_replaces_a_stored_cancel(engine) -> None:  # type: ignore[no-untyped-def]
    work, owner, run_id = _held_run(engine)
    first = _manager(engine, CheckpointedWork())
    second = _manager(engine, CheckpointedWork())
    assert first.cancel(run_id)["outcome"] == "requested"
    answer = second.pause(run_id)
    assert answer["outcome"] == "already_cancelling"
    assert "Cancel was already asked for" in answer["message"]
    assert _stored(engine, run_id).control == "cancel"
    live = owner._live(run_id)
    assert live is not None
    assert _until(lambda: live.control == "cancel", timeout=10)  # the owner reads it
    work.step()
    assert _wait(owner, run_id, "cancelled", "paused")["status"] == "cancelled"
    owner.stop()
    first.stop()
    second.stop()


# ---- A request after the last item says it came too late -----------------------------------------


def test_a_cancel_or_pause_after_the_last_item_says_it_was_too_late(engine, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    work = CheckpointedWork()
    work.gated = False
    manager = _manager(engine, work)
    entered = threading.Event()
    hold = threading.Event()
    original = manager._finish

    def held_finish(state: Any, status: str, **values: Any) -> None:
        if status == "completed":
            entered.set()  # the last item finished; its end is not written yet
            assert hold.wait(10)
        original(state, status, **values)

    monkeypatch.setattr(manager, "_finish", held_finish)
    run_id = manager.submit(OPERATION, {}, transport="http")["run_id"]
    assert entered.wait(10)
    for action, verb in ((manager.cancel, "cancel"), (manager.pause, "pause")):
        answer = action(run_id)
        assert answer["outcome"] == "already_completed"
        assert answer["message"].startswith(f"Too late to {verb}")
        assert "finished all its work" in answer["message"]
    hold.set()
    done = _wait(manager, run_id, "completed")
    assert done["progress"]["done"] == ITEMS and work.seen == list(range(ITEMS))
    assert _stored(engine, run_id).control is None
    # Once its end is stored, the request is refused in plain words.
    with pytest.raises(ValueError, match="had done all its work"):
        manager.cancel(run_id)
    manager.stop()


# ---- The words name Pause, Continue and Cancel ---------------------------------------------------


def test_the_chunked_tag_edit_and_the_guides_never_offer_stop() -> None:
    settings = (ROOT / "src/beatneat/ui/write_safety_settings.py").read_text(encoding="utf-8")
    assert "with Pause, Continue and Cancel, one confirmation" in settings
    assert "Pause, Stop and Continue" not in settings
    stop_words = re.compile(r"pause,\s+stop|stop\s+(?:and|or)\s+continue", re.IGNORECASE)
    for page in (
        "docs/automation.md",
        "docs/automation/plex.md",
        "docs/automation/duplicates.md",
        "docs/user-guide/duplicates.md",
        "docs/user-guide/scanning-and-the-library.md",
    ):
        words = (ROOT / page).read_text(encoding="utf-8")
        assert not stop_words.search(words), page
