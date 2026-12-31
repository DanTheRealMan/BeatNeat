"""Operation runs: Pause, Continue and Cancel with progress and an ETA (0.8.22, ruling ds, 0.8.61).

The run manager (``automation/runs.py``) over a real database with fake operations:

* ``progress`` names ``done``, ``total``, ``percent`` of the whole scope (the operation's own
  position, else its items) and ``eta_seconds`` (active elapsed time / fraction done x fraction
  left, paused time left out);
* ``controls.labels`` gives the user-facing words (Pause, Continue, Cancel) for the API's pause,
  resume and cancel (0.8.61: there is no Stop), and ``controls.note`` says why a run that cannot
  stop between items pauses or is cancelled only before it starts;
* a run asked to pause or stop whose operation saw the request ends paused or cancelled, never
  completed, even when its result carries no ``cancelled`` marker (before 0.8.22 thirteen
  handlers' early stops were stored ``completed`` with their pending items marked done), and a
  ``status`` ``stopped`` result counts as stopped;
* a request that came after the operation's last check leaves a complete run completed.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest

from beatneat.automation.activity import ActivityRegistry
from beatneat.automation.lanes import LanePolicy
from beatneat.automation.runs import (
    AT_END_NOTES,
    CONTROL_LABELS,
    OperationRunManager,
    spec_of,
    stop_note,
)
from beatneat.automation.runs_client import progress_line
from beatneat.db.engine import create_database

# 0.8.23: the bulk tools that write in chunks of 64 files and stop between them.
CHUNKED_TOOLS = (
    "library.duplicates.remove.execute",
    "library.artist_names.unify.execute",
    "library.release_ids.repair.execute",
    "library.credits.repair.execute",
    "library.joint_credit_ids.execute",
    "plex.artists.agent_mismatch.file_ids.execute",
)
# Operations with the result shapes the thirteen handlers returned when they stopped early.
SILENT = "library.approved_placeholders.audit"  # breaks out of its loop, no marker
STOPPED = "library.cover_facts.read"  # says status "stopped"
SKIPPED = "library.stale_frames.rewrite.execute"  # lists the files left as "cancelled" skips
POSITION = "library.manifest.verify"  # reports a position, no items
EFFECTS = {
    SILENT: "read-only",
    STOPPED: "writes database",
    SKIPPED: "writes media and database",
    POSITION: "read-only",
    "library.credits.repair.execute": "writes media and database",
    "operations.runs.submit": "writes media and database",
}


def _until(condition: Callable[[], bool], timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return bool(condition())


class Clock:
    def __init__(self) -> None:
        self.now = 10_000.0
        self.lock = threading.Lock()

    def __call__(self) -> float:
        with self.lock:
            return self.now

    def advance(self, seconds: float) -> None:
        with self.lock:
            self.now += seconds


class SlowOperations:
    """Operations over ``count`` items that wait at a gate before each item after the first."""

    def __init__(self, count: int = 10) -> None:
        self.count = count
        self.gate = threading.Semaphore(0)
        self.reached = threading.Event()
        self.done = 0
        # The last item whose progress the operation has reported.
        self.reported = 0
        self.free = False

    def step(self) -> None:
        self.gate.release()

    def invoke(
        self, operation: str, arguments: Mapping[str, Any], *, controls: Any = None
    ) -> dict[str, Any]:
        hooks = {} if controls is None else controls.hooks("items")
        cancelled = hooks.get("is_cancelled", lambda: False)
        progress = hooks.get("progress", lambda *_args: None)
        found: list[int] = []
        skipped: list[dict[str, Any]] = []
        for index in range(self.count):
            if index:
                self.reached.set()
                if not self.free:
                    assert self.gate.acquire(timeout=10)
            if cancelled():
                if operation == SKIPPED:
                    skipped.extend(
                        {"path": f"C:/Music/{item}.mp3", "reason": "cancelled"}
                        for item in range(index, self.count)
                    )
                break
            found.append(index)
            self.done = index + 1
            progress(index + 1, self.count, f"item {index + 1}")
            self.reported = index + 1
        if operation == STOPPED:
            return {"status": "stopped" if len(found) < self.count else "completed"}
        return {"items": found, "skipped": skipped, "summary": {"read": len(found)}}


@pytest.fixture
def engine(tmp_path: Path):  # type: ignore[no-untyped-def]
    created = create_database(tmp_path / "inventory.sqlite3")
    yield created
    created.dispose()


def _manager(engine: Any, operations: SlowOperations, clock: Clock) -> OperationRunManager:
    manager = OperationRunManager(
        engine=engine,
        activity=ActivityRegistry(effects=EFFECTS, lanes=LanePolicy()),
        invoke=operations.invoke,
        catalog=lambda: frozenset(EFFECTS),
        retention_days=lambda: 30,
        flush_seconds=0.02,
        clock=clock,
    )
    manager.serve()
    return manager


def _written(manager: OperationRunManager, run_id: str) -> bool:
    """The run's last progress has been written: the flusher reads it again only after the next
    step. Moving the clock before that lets it read the old count at the new time, an estimate
    the ETA then holds for a second of the clock (the Linux CI saw 270 s for 60 s)."""

    state = manager._states[run_id]
    with state.lock:
        return not state.progress_dirty and not state.dirty


def _wait_status(manager: OperationRunManager, run_id: str, *statuses: str) -> dict[str, Any]:
    assert _until(lambda: manager.document(run_id)["status"] in statuses), manager.document(run_id)
    return manager.document(run_id)


def test_progress_names_the_whole_scope_and_an_eta_from_its_percentage(engine) -> None:  # type: ignore[no-untyped-def]
    operations = SlowOperations(count=10)
    clock = Clock()
    manager = _manager(engine, operations, clock)
    run_id = manager.submit(POSITION, {}, transport="http")["run_id"]
    assert _until(lambda: operations.reported == 1 and _written(manager, run_id))
    document = manager.document(run_id)
    progress = document["progress"]
    assert (progress["done"], progress["total"], progress["percent"]) == (1, 10, 10.0)
    # One item in 0 s of the clock: the estimate waits for 10 seconds or 1 %... 10 % is past
    # 1 %, so the formula gives 0 s per item so far.
    for step in (2, 3, 4):
        # Each step 10 s after the one before, read only once it is reported (``_written``).
        clock.advance(10)
        operations.step()
        assert _until(lambda step=step: operations.reported == step and _written(manager, run_id))
    progress = manager.document(run_id)["progress"]
    assert progress["done"] == 4 and progress["percent"] == 40.0
    # 30 s for 40 %: the formula says 45 s left, but the steps after the first came one every
    # 10 s, and an estimate is never less than what is left at the fastest pace seen
    # (0.8.x unreleased): 6 steps x 10 s.
    assert progress["eta_seconds"] == pytest.approx(60, abs=1)
    line = progress_line(manager.document(run_id))
    # 0.8.61: "X of Y <unit> done · N%" in the run's plain unit, then the time left.
    assert "4 of 10 files done · 40% · about 1 min left" in line
    assert progress["unit_name"] == "files"
    assert progress["line"].startswith("Verifying a manifest · 4 of 10 files done · 40% · ")
    assert progress["estimating"] is False
    operations.free = True
    for _ in range(10):
        operations.step()
    done = _wait_status(manager, run_id, "completed")
    assert done["progress"]["percent"] == 100.0 and done["progress"]["eta_seconds"] is None
    manager.stop()


def test_controls_carry_the_control_words_and_why_a_run_stops_only_before_it_starts(engine) -> None:  # type: ignore[no-untyped-def]
    assert CONTROL_LABELS == {"pause": "Pause", "resume": "Continue", "cancel": "Cancel"}
    operations = SlowOperations(count=2)
    operations.free = True
    manager = _manager(engine, operations, Clock())
    run_id = manager.submit(POSITION, {}, transport="http")["run_id"]
    done = _wait_status(manager, run_id, "completed")
    assert done["controls"]["labels"] == CONTROL_LABELS
    assert done["controls"]["note"] is None  # it stops between items
    # 0.8.23: the bulk tools stop between chunks; the one left that stops only before
    # it starts says why.
    for operation in CHUNKED_TOOLS:
        assert spec_of(operation).stop == "between_items", operation
        assert spec_of(operation).hooks == "items" and stop_note(operation) is None
    for operation, note in AT_END_NOTES.items():
        assert spec_of(operation).stop == "at_end"
        assert stop_note(operation) == note and "can't pause or be cancelled part-way" in note
    manager.stop()


@pytest.mark.parametrize("operation", [SILENT, STOPPED, SKIPPED])
def test_a_paused_run_that_stopped_early_is_never_stored_completed(engine, operation: str) -> None:  # type: ignore[no-untyped-def]
    operations = SlowOperations(count=5)
    manager = _manager(engine, operations, Clock())
    run_id = manager.submit(operation, {}, transport="http")["run_id"]
    assert operations.reached.wait(10)
    manager.pause(run_id)
    operations.step()
    paused = _wait_status(manager, run_id, "paused", "completed")
    assert paused["status"] == "paused", paused["status"]
    assert paused["stop_reason"] == "paused"
    assert paused["progress"]["done"] == 1 and paused["progress"]["total"] == 5
    assert paused["controls"]["resume"] is True
    manager.stop()


@pytest.mark.parametrize("operation", [SILENT, SKIPPED])
def test_a_stopped_run_is_stored_cancelled(engine, operation: str) -> None:  # type: ignore[no-untyped-def]
    operations = SlowOperations(count=5)
    manager = _manager(engine, operations, Clock())
    run_id = manager.submit(operation, {}, transport="http")["run_id"]
    assert operations.reached.wait(10)
    manager.cancel(run_id)
    operations.step()
    stopped = _wait_status(manager, run_id, "cancelled", "completed")
    assert stopped["status"] == "cancelled"
    manager.stop()


def test_a_request_after_the_last_check_leaves_a_complete_run_completed(engine) -> None:  # type: ignore[no-untyped-def]
    operations = SlowOperations(count=2)
    gate_after = threading.Event()
    release = threading.Event()
    original = operations.invoke

    def invoke(operation: str, arguments: Mapping[str, Any], *, controls: Any = None) -> Any:
        result = original(operation, arguments, controls=controls)
        gate_after.set()
        assert release.wait(10)  # the work is done; the pause comes now
        return result

    operations.invoke = invoke  # type: ignore[method-assign]
    operations.free = True
    manager = _manager(engine, operations, Clock())
    run_id = manager.submit(SILENT, {}, transport="http")["run_id"]
    assert gate_after.wait(10)
    manager.pause(run_id)
    release.set()
    done = _wait_status(manager, run_id, "completed", "paused")
    assert done["status"] == "completed"
    manager.stop()


def test_the_cli_says_continue_for_resume_and_keeps_stop_as_an_alias_of_pause() -> None:
    from beatneat.cli import build_parser

    parser = build_parser()
    stop = parser.parse_args(["automation", "runs", "stop", "abc"])
    keep = parser.parse_args(["automation", "runs", "continue", "abc"])
    assert stop.runs_command == "stop" and keep.runs_command == "continue"
    # 0.8.61: stop is pause's deprecated alias (it has no paused segment, cancel's option).
    assert not hasattr(stop, "paused_segment")
    # The old names still work.
    assert parser.parse_args(["automation", "runs", "cancel", "abc"]).runs_command == "cancel"
    assert parser.parse_args(["automation", "runs", "resume", "abc"]).runs_command == "resume"


def test_every_interface_names_the_control_words_and_the_progress_fields() -> None:
    """Interface parity: the catalog, the HTTP routes, the MCP tools and the CLI say Continue for
    resume and Cancel for cancel, keep stop as a deprecated alias of pause (0.8.61), and name the
    run's progress fields."""

    import inspect

    from beatneat.automation import api, mcp_server
    from beatneat.automation.service import _CAPABILITIES
    from beatneat.cli import build_parser

    descriptions = {capability.name: capability.summary for capability in _CAPABILITIES}
    assert descriptions["operations.runs.cancel"].startswith("Cancel an operation run")
    assert descriptions["operations.runs.stop"].startswith("Deprecated: an alias of")
    assert descriptions["operations.runs.resume"].startswith("Continue (the API name is resume)")
    assert "(Continue)" in descriptions["operations.runs.pause"]
    for operation in CHUNKED_TOOLS:
        assert "chunks of 64 files" in descriptions[operation], operation
    assert "can't pause or be" in descriptions["plex.artists.various.consolidate.execute"]
    http = inspect.getsource(api)
    assert "Cancel a run: end it" in http and "Continue (resume) a paused run" in http
    assert "/v1/operations/runs/{run_id}/stop" in http and "deprecated=True" in http
    assert "eta_seconds" in http
    mcp = inspect.getsource(mcp_server)
    assert "Cancel an operation run" in mcp and "Continue (resume) a paused" in mcp
    assert "def operations_runs_stop" in mcp and "Deprecated: an alias" in mcp
    assert "eta_seconds" in mcp
    parser = build_parser()
    stop = parser.parse_args(["automation", "runs", "stop", "abc"])
    assert stop.run_id == "abc"


def test_the_genre_repair_runs_report_their_scope_and_stop_between_batches() -> None:
    """0.8.21's genre repair: its plan, preview and execute report a position through the
    "items" hooks, so their progress names done, total, percent and eta_seconds."""

    for operation in (
        "library.genres.repair.plan",
        "library.genres.repair.preview",
        "library.genres.repair.execute",
    ):
        spec = spec_of(operation)
        assert spec.hooks == "items" and spec.stop == "between_items", operation
        assert stop_note(operation) is None
