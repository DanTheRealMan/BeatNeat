"""0.8.61: a run its operation refuses before any work ends refused, not failed.

On 2026-11-27 a re-audit preview with nothing approved ("No swap proposal is approved") and two
re-audit executes whose approved swaps had changed ended as failed runs, though each refused
before it did anything and nothing changed. Such a run now ends ``refused``: its documents say so,
the refusal stays in ``error``, ``operations.runs.list`` lists it under ``refused`` (and not under
``failed``), and the activity registry names the outcome. A refusal after the work began, and
any other error, still fails the run. Fake operations over a real database.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0778_operation_runs import (
    EFFECTS,
    FakeOperations,
    _manager,
    _until,
    _wait_status,
)

from beatneat.automation.activity import ActivityRegistry
from beatneat.automation.desktop_server import DesktopServer, DesktopServerUnavailable
from beatneat.automation.lanes import LanePolicy
from beatneat.automation.runs import REFUSED, shown_status
from beatneat.automation.runs_client import TERMINAL
from beatneat.db.engine import create_database
from beatneat.db.operation_run_repository import OperationRunRepository

REFUSAL = "No swap proposal is approved; approve proposals first."


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Any]:
    created = create_database(tmp_path / "inventory.sqlite3")
    yield created
    created.dispose()


class _RefusesAfterWork(FakeOperations):
    """Reports its first item, then refuses: the work had begun."""

    def invoke(
        self, operation: str, arguments: Mapping[str, Any], *, controls: Any = None
    ) -> dict[str, Any]:
        hooks = {} if controls is None else controls.hooks("research")
        paths = [str(item) for item in arguments.get("paths", [])]
        hooks["progress"](0, Path(paths[0]), {"disposition": "review_required"})
        raise ValueError("The library changed while the second track was read.")


def _stored(engine: Any, run_id: str) -> tuple[str, str | None]:
    with engine.connect() as connection:
        row = OperationRunRepository(connection).get(run_id)
    assert row is not None
    return row.status, row.stop_reason


def test_a_refusal_before_any_work_ends_refused_and_keeps_the_reason(engine: Any) -> None:
    operations = FakeOperations()
    operations.fail_with = ValueError(REFUSAL)
    registry = ActivityRegistry(effects=EFFECTS, lanes=LanePolicy())
    manager = _manager(engine, operations, registry=registry)
    run_id = manager.submit(
        "library.deep_research", {"paths": ["C:/Music/a.mp3"]}, transport="http"
    )["run_id"]

    refused = _wait_status(manager, run_id, REFUSED, "failed")

    # Until 0.8.61 the run ended "failed".
    assert refused["status"] == "refused"
    assert refused["error"]["error"] == "refused" and refused["error"]["http_status"] == 400
    assert refused["error"]["message"] == REFUSAL
    assert refused["finished_at"] is not None and refused["controls"]["resume"] is False
    # The run leaves the activity registry just after its end is stored.
    assert _until(lambda: registry.snapshot()["last_finished"] is not None)
    assert registry.snapshot()["last_finished"]["outcome"] == "refused"
    manager.stop()
    # Stored as a failed run marked refused (the 0067 shape), read back as refused.
    assert _stored(engine, run_id) == ("failed", "refused")
    reader = _manager(engine, FakeOperations(), background=False)
    assert reader.document(run_id)["status"] == "refused"
    listed = reader.list_runs(status="refused")
    assert [run["run_id"] for run in listed["runs"]] == [run_id]
    assert listed["runs"][0]["status"] == "refused"
    assert listed["runs"][0]["error_message"] == REFUSAL
    assert reader.list_runs(status="failed")["total"] == 0
    assert reader.list_runs(status="failed,refused")["total"] == 1
    assert reader.list_runs()["runs"][0]["status"] == "refused"


def test_a_refusal_after_the_work_began_and_other_errors_still_fail(engine: Any) -> None:
    manager = _manager(engine, _RefusesAfterWork())
    began = manager.submit(
        "library.deep_research", {"paths": ["C:/Music/a.mp3", "C:/Music/b.mp3"]}, transport="http"
    )["run_id"]
    assert _wait_status(manager, began, REFUSED, "failed")["status"] == "failed"
    manager.stop()

    operations = FakeOperations()
    operations.fail_with = RuntimeError("The decoder stopped answering.")
    manager = _manager(engine, operations)
    broke = manager.submit(
        "library.deep_research", {"paths": ["C:/Music/c.mp3"]}, transport="http"
    )["run_id"]
    failed = _wait_status(manager, broke, REFUSED, "failed")
    assert failed["status"] == "failed" and failed["error"]["http_status"] == 500
    manager.stop()

    reader = _manager(engine, FakeOperations(), background=False)
    assert reader.list_runs(status="failed")["total"] == 2
    assert reader.list_runs(status="refused")["total"] == 0
    assert _stored(engine, began) == ("failed", None)


def test_the_shown_status_and_the_terminal_client_know_refused() -> None:
    assert shown_status("failed", "refused") == "refused"
    assert shown_status("failed", None) == "failed"
    assert shown_status("paused", "refused") == "paused"
    assert "refused" in TERMINAL


def _desktop_follows(run: Mapping[str, Any]) -> dict[str, Any]:
    """The desktop's bridge following a server run that has already ended as ``run``."""

    server = object.__new__(DesktopServer)
    server.submit = lambda _operation, _arguments: dict(run)  # type: ignore[method-assign]
    return server.run_operation("library.duplicates.reaudit.preview", {}, progress=lambda *_: None)


def _server_run(engine: Any, operations: FakeOperations, paths: list[str]) -> dict[str, Any]:
    manager = _manager(engine, operations)
    run_id = manager.submit("library.deep_research", {"paths": paths}, transport="http")["run_id"]
    document = _wait_status(manager, run_id, REFUSED, "failed")
    manager.stop()
    return document


def test_the_desktop_raises_the_servers_refusal_itself(engine: Any) -> None:
    operations = FakeOperations()
    operations.fail_with = ValueError(REFUSAL)
    refused = _server_run(engine, operations, ["C:/Music/a.mp3"])
    assert refused["status"] == "refused"
    # A server before 0.8.61 stored the same refusal as failed, with nothing done.
    older = {**refused, "status": "failed", "stop_reason": None}

    for run in (refused, older):
        with pytest.raises(ValueError, match="No swap proposal is approved"):
            _desktop_follows(run)


def test_the_desktop_keeps_a_refusal_after_work_failed(engine: Any) -> None:
    """T0971: a current server's failed run with a refusal-shaped error refused after work."""

    began = _server_run(engine, _RefusesAfterWork(), ["C:/Music/a.mp3", "C:/Music/b.mp3"])
    assert began["status"] == "failed" and began["error"]["error"] == "refused"
    assert began["progress"]["events"] > 0 and began["progress"]["items_completed"] == 1

    # Until T0971 the desktop raised it as a refusal before any work.
    with pytest.raises(DesktopServerUnavailable, match="ended with status failed"):
        _desktop_follows(began)
    # A continued run, a saved position or a missing progress document is no evidence either.
    quiet = {**began, "progress": {**began["progress"], "events": 0, "items_completed": 0}}
    for run in (
        {**quiet, "segment": 2},
        {**quiet, "progress": {**quiet["progress"], "position": {"done": 1, "total": 2}}},
        {**quiet, "progress": {**quiet["progress"], "resumed_from": "p" * 32}},
        {key: value for key, value in quiet.items() if key != "progress"},
    ):
        with pytest.raises(DesktopServerUnavailable, match="ended with status failed"):
            _desktop_follows(run)


def test_the_desktop_still_names_a_failed_server_run() -> None:
    with pytest.raises(DesktopServerUnavailable, match="ended with status failed"):
        _desktop_follows(
            {
                "run_id": "r" * 32,
                "status": "failed",
                "error": {"type": "RuntimeError", "message": "decoder", "http_status": 500},
            }
        )
