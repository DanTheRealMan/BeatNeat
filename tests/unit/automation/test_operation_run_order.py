"""Continue claims and overnight recovery when the computer clock repeats or goes back."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from beatneat.application.overnight_measure import SCHEDULE_NAME
from beatneat.automation import runs
from beatneat.automation.overnight_measure_operations import state_store, tick
from beatneat.db import operation_run_repository
from beatneat.db.operation_run_repository import OperationRunRepository

from .test_overnight_measure import _WINDOW, TEMPO_OPERATION, _tracked, library
from .test_v0778_operation_runs import FakeOperations, _browser_consent
from .test_v0778_operation_runs import _manager as _browser_manager
from .test_v0861_continue_once import (
    OPERATION,
    CheckpointedWork,
    _manager,
    _successors,
    engine,
)

__all__ = ["engine", "library"]


def _insert(
    repository: OperationRunRepository,
    run_id: str,
    *,
    parent: str | None = None,
    operation: str = OPERATION,
    schedule: str | None = None,
) -> bool:
    return repository.insert(
        run_id=run_id,
        operation=operation,
        lane=None,
        status="queued",
        transport="http" if schedule is None else "schedule",
        arguments={} if schedule is None else {runs.SCHEDULED_BY: schedule},
        items=[],
        owner=None,
        owner_process_id=None,
        progress={} if parent is None else {"resumed_from": parent},
        continues=parent,
    )


@pytest.mark.parametrize("minutes", [0, -10], ids=["same", "backward"])
@pytest.mark.parametrize("cancel", [False, True], ids=["continue", "cancel"])
def test_interrupted_run_keeps_one_claim_across_a_clock_change(
    engine: Any, monkeypatch: pytest.MonkeyPatch, minutes: int, cancel: bool
) -> None:
    clock = datetime.now(UTC)
    monkeypatch.setattr(runs, "utc_now", lambda: clock.isoformat())
    monkeypatch.setattr(operation_run_repository, "utc_now", lambda: clock.isoformat())
    parent = "a" * 32
    work = CheckpointedWork()
    work.release()
    manager = _manager(engine, work)
    manager.background = False
    try:
        with engine.begin() as connection:
            repository = OperationRunRepository(connection)
            assert _insert(repository, parent)
            repository.update(
                parent,
                status="interrupted",
                finished_at=clock.isoformat(),
                result={runs.CHECKPOINT_KEY: {"next": 2}},
            )
            source = repository.get(parent)
            assert source is not None
            assert repository.home_run_cards(interrupted_since=source.updated_at)
        clock += timedelta(minutes=minutes)
        claim = manager.cancel(parent) if cancel else manager.resume(parent)
        assert claim["outcome"] == ("cancelled" if cancel else "continued")
        successor = claim["run_id"]
        with engine.begin() as connection:
            repository = OperationRunRepository(connection)
            assert not _insert(repository, "c" * 32, parent=parent)
            assert repository.continuation_of(source) == (successor, cancel)
            assert not repository.home_run_cards(interrupted_since=source.updated_at)
        if cancel:
            with pytest.raises(ValueError) as refused:
                manager.resume(parent)
            assert str(refused.value) == runs.CONTINUE_AFTER_CANCEL
        else:
            again = manager.resume(parent)
            assert (again["outcome"], again["run_id"]) == ("already_continued", successor)
        with pytest.raises(ValueError) as refused:
            manager.cancel(parent)
        assert str(refused.value) == (
            runs.ALREADY_CANCELLED if cancel else runs.CANCEL_AFTER_CONTINUE
        )
        assert _successors(engine, parent) == [successor]
        assert work.started_at == ([] if cancel else [2])
    finally:
        manager.stop()


def test_claim_requires_the_parent_to_still_exist_for_this_operation(engine: Any) -> None:
    with engine.begin() as connection:
        repository = OperationRunRepository(connection)
        assert _insert(repository, "a" * 32, operation=TEMPO_OPERATION)
        for parent in ("a" * 32, "b" * 32):
            assert not _insert(repository, "c" * 32, parent=parent)
            assert repository.get("c" * 32) is None


@pytest.mark.parametrize("missing", [True, False], ids=["removed", "different-operation"])
def test_browser_continue_cannot_report_an_unrelated_claim(engine: Any, missing: bool) -> None:
    parent = "a" * 32
    if not missing:
        with engine.begin() as connection:
            repository = OperationRunRepository(connection)
            assert _insert(repository, parent)
            assert _insert(repository, "b" * 32, parent=parent)
    operations = FakeOperations()
    manager = _browser_manager(engine, operations, background=False)
    dispatches: list[str] = []
    try:
        with pytest.raises(ValueError, match="changed while it was being continued"):
            manager.submit(
                "review.apply.execute",
                {
                    "path": "C:/Music/Synthetic/Track.mp3",
                    "candidate_id": "approved",
                    "confirmation_id": "exact",
                },
                transport=runs.BROWSER_APPLY,
                resumed_from=parent,
                browser_apply=runs.BrowserApplyAdmission(
                    lambda _: None, dispatches.append, _browser_consent(1), continuation_of=parent
                ),
            )
        assert dispatches == operations.calls == []
        assert _successors(engine, parent) == ([] if missing else ["b" * 32])
    finally:
        manager.stop()


@pytest.mark.parametrize("minutes", [0, -5], ids=["same", "backward"])
def test_overnight_recovers_the_last_start_without_restarting_it(
    library: Any, monkeypatch: pytest.MonkeyPatch, minutes: int
) -> None:
    service, _seeded, calls = library
    _tracked(service, monkeypatch)
    clock = _WINDOW
    monkeypatch.setattr(operation_run_repository, "utc_now", lambda: clock.isoformat())
    with service.session_factory.begin() as session:
        repository = OperationRunRepository(session.connection())

        def start(letter: str, schedule: str | None = SCHEDULE_NAME) -> str:
            run_id = letter * 32
            assert _insert(repository, run_id, operation=TEMPO_OPERATION, schedule=schedule)
            repository.update(run_id, status="cancelled", finished_at=clock.isoformat())
            return run_id

        tracked = start("a")
        start("b")
        clock += timedelta(minutes=minutes)
        latest = start("c")
        start("d", schedule=None)
        start("e", schedule="another_schedule")
        for prior in (tracked, None):
            assert repository.newer_scheduled_run(
                TEMPO_OPERATION, SCHEDULE_NAME, tracked=prior
            ) == (latest, clock.isoformat())
        assert (
            repository.newer_scheduled_run(TEMPO_OPERATION, SCHEDULE_NAME, tracked=latest) is None
        )

    assert tick(service, now=_WINDOW)["steps"] == []
    state = state_store(service).load()
    assert state["runs"]["tempo_key"] == latest
    assert state["started"]["tempo_key"] == "2026-12-05T02:00"
    assert calls == []

    # A refusal is still the latest attempt. It cannot bring an earlier run back.
    with service.session_factory.begin() as session:
        repository = OperationRunRepository(session.connection())
        failed = "f" * 32
        assert _insert(repository, failed, operation=TEMPO_OPERATION, schedule=SCHEDULE_NAME)
        repository.update(
            failed,
            status="failed",
            error={"message": "Refused before starting."},
            stop_reason="refused",
            finished_at=clock.isoformat(),
        )
        assert (
            repository.newer_scheduled_run(TEMPO_OPERATION, SCHEDULE_NAME, tracked=tracked) is None
        )
