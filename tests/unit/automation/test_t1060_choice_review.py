"""Policy consistency for the setup switch and for queued work. No real dispatch."""

from __future__ import annotations

from pathlib import Path
from threading import Event
from typing import Any
from uuid import uuid4

import pytest
from tests.unit.automation.test_ai_app_limits import _allow, library  # noqa: F401

from beatneat.ai_app_choice import starting_point
from beatneat.application.ai_app_access import restore_stored_choice
from beatneat.automation.ai_app_limits import REFUSED, looks_or_prepares
from beatneat.db.operation_run_repository import OperationRunRepository

pytestmark = pytest.mark.ai_apps_default


def test_an_updated_library_without_a_prior_connection_agrees_with_settings(
    library: Any,  # noqa: F811
) -> None:
    _, service = library
    with service.session_factory.begin() as session:
        restore_stored_choice(session, '{"state": "undecided"}')
    shown = starting_point(service.ai_app_access(), connected=False)
    assert not shown.may_apply
    assert service.capabilities()["ai_apps"]["may_apply"] == shown.may_apply
    assert service.ai_app_refusal("review.approve_all", {}) == REFUSED


def test_a_package_staged_for_the_next_start_is_more_than_looking() -> None:
    assert not looks_or_prepares("system.sqlite_update_check", {})


def _observe_dispatch(runs: Any, monkeypatch: pytest.MonkeyPatch) -> tuple[Event, list[str]]:
    finished = Event()
    dispatched: list[str] = []
    execute = runs._execute_run

    def observe(*args: Any, **kwargs: Any) -> None:
        try:
            execute(*args, **kwargs)
        finally:
            finished.set()

    monkeypatch.setattr(runs, "_execute_run", observe)
    monkeypatch.setattr(
        runs, "_invoke", lambda name, *_args, **_kwargs: dispatched.append(name) or {}
    )
    return finished, dispatched


def test_a_queued_cover_render_must_keep_its_no_output_condition(
    library: Any,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, service = library
    operation = "artwork.generated.render"
    arguments = {"output_path": str(tmp_path / "file.png"), "spec": {"album": "Sample"}}
    assert service.ai_app_refusal(operation, arguments) == REFUSED
    _allow(service, True)
    runs = service.operation_runs
    finished, dispatched = _observe_dispatch(runs, monkeypatch)
    admit = runs._admit

    def revoke_at_admission(state: Any) -> bool:
        _allow(service, False)
        return bool(admit(state))

    monkeypatch.setattr(runs, "_admit", revoke_at_admission)
    assert service.ai_app_refusal(operation, arguments) is None
    runs.submit(operation, arguments, transport="mcp")
    assert finished.wait(10)
    assert not service.ai_app_access().may_apply
    assert not dispatched


def test_recheck_after_an_automatic_continuation_waits_for_admission(
    library: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seeded, service = library
    runs = service.operation_runs
    _allow(service, True)
    run_id = uuid4().hex
    operation = "library.tranche.execute"
    with service.engine.begin() as connection:
        repo = OperationRunRepository(connection)
        repo.insert(
            run_id=run_id,
            operation=operation,
            lane="write",
            status="running",
            transport="mcp",
            arguments={
                "items": [{"path": str(seeded.source_path), "decision": "keep"}],
                "confirmation_id": "c",
            },
            items=[],
            owner="old-server:4242:deadbeef",
            owner_process_id=4242,
        )
        repo.update(
            run_id,
            status="paused",
            stop_reason="drain",
            segments=[{"segment": 1, "status": "paused", "stop_reason": "drain"}],
        )
    admitted: list[int] = []
    finished, dispatched = _observe_dispatch(runs, monkeypatch)
    admit = runs._admit

    def revoke_at_admission(state: Any) -> bool:
        _allow(service, False)
        admitted.append(state.segment)
        return bool(admit(state))

    monkeypatch.setattr(runs, "_admit", revoke_at_admission)
    runs.resume(run_id, automatic=True)
    assert finished.wait(10)
    assert admitted == [2]
    assert not service.ai_app_access().may_apply
    assert not dispatched
