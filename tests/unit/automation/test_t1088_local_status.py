"""A status read has no reason to open the library or name anything in it."""

from __future__ import annotations

from dataclasses import asdict
from types import SimpleNamespace

from beatneat.application.startup_progress import StartupEvent, StartupStep
from beatneat.automation.activity import ActivityRegistry
from beatneat.automation.runs import RUN_SPECS, OperationRunManager, _RunState


def _unexpected(*_args, **_kwargs):
    raise AssertionError("No reader, database, network, settings, or item walk belongs here")


def _manager():
    activity = ActivityRegistry()
    activity.finished_note = _unexpected
    return OperationRunManager(
        engine=None, activity=activity, invoke=_unexpected, catalog=_unexpected
    )


def _state(status, name="library.process"):
    return _RunState(
        run_id="private",
        operation=name,
        spec=RUN_SPECS["library.process"],
        lane=None,
        transport="api",
        arguments={"path": "private"},
        items=["private"],
        segment=1,
        submitted_at="",
        status=status,
        stage="private",
        message="private",
    )


def test_local_fill_work_and_queue_use_the_exact_display_name_and_unit():
    from beatneat.automation.status_channel import _waiting

    manager = _manager()
    run = _state("running", "library.tags.batch.apply")
    queued = _state("queued", "library.tags.batch.apply")
    run.arguments["_release_fill"] = queued.arguments["_release_fill"] = True
    manager._states.update(current=run, queued=queued)
    assert run.progress_document()["unit_name"] == "songs"
    progress = manager.local_progress()
    assert progress.job == "Filling disc titles, sort names, artist lists and conductors"
    (next_job,) = progress.upcoming
    assert _waiting(asdict(next_job)) == next_job
    assert (next_job.name, next_job.unit) == (progress.job, "songs")
    run.arguments["_release_fill"] = "true"
    assert manager.local_progress().job == "Writing a tag edit"


def test_cached_whole_scope_ignores_paths_and_inactive_runs():
    manager = _manager()
    run = _state("running")
    run.position = {"done": 1240, "total": 8600}
    run.position_pace_done = 12
    run.progress_document()

    class NeverWalk(list):
        __iter__ = _unexpected

    run.item_states = NeverWalk(run.item_states)
    manager._states.update(
        queued=_state("queued"), paused=_state("paused"), done=_state("completed"), current=run
    )
    progress = manager.local_progress()
    assert (progress.running, progress.waiting, progress.paused) == (1, 1, 1)
    assert (progress.done, progress.total) == (1240, 8600)  # all items, not the measured subset
    assert progress.job == "Processing to approval"
    assert "private" not in str(asdict(progress))
    run.operation = "private"
    assert "private" not in str(asdict(manager.local_progress()))


def test_status_projects_only_known_facts_and_separates_writing_from_work():
    from beatneat.automation.local_status import LocalStatus

    manager = _manager()
    manager._states["a"] = _state("queued")
    writer = {"state": "read_only", "recovery": {"summary": {"private_error": "private"}}}
    service = SimpleNamespace(
        _settings=_unexpected,
        system_activity=_unexpected,
        database_restore_document=_unexpected,
        activity=SimpleNamespace(
            snapshot=_unexpected,
            activities_in_flight=lambda: 0,
            media_writes_in_flight=lambda: 0,
        ),
        operation_runs=manager,
        writer_readiness=SimpleNamespace(document=lambda: writer),
        writer_lease=SimpleNamespace(
            other_holder_record=SimpleNamespace(kind="desktop app", host="private")
        ),
    )
    status = LocalStatus()
    status.attach(service)
    first = status.snapshot()
    assert first.writer == "window" and first.attention and first.work.waiting == 1
    assert not first.writing
    assert "private" not in str(asdict(first))
    assert first == status.snapshot()
    writer.update(state="ready", recovery={"state": "completed"})
    service.activity.media_writes_in_flight = lambda: 1
    second = status.snapshot()
    assert second.writer == "server" and not second.attention and second.writing
    assert second.sequence > first.sequence
    writer.update(state="draining", drain={"reason": "private", "exiting": False})
    assert status.snapshot().stopping
    assert "private" not in str(asdict(status.snapshot()))


def test_startup_before_http_no_details_and_no_stale_callback_after_attach():
    from beatneat.automation.local_status import LocalStatus

    status = LocalStatus()
    event = StartupEvent(StartupStep.RECOVERY, "working", 0.0, detail="private")
    status.startup(event)
    opening = status.snapshot()
    assert opening.starting == "Recover interrupted work"
    assert "private" not in str(asdict(opening))
    service = SimpleNamespace(
        operation_runs=_manager(),
        writer_readiness=SimpleNamespace(document=lambda: {"state": "ready"}),
        writer_lease=None,
        activity=ActivityRegistry(),
    )
    status.attach(service)
    status.startup(event)
    assert not status.snapshot().starting
    assert status.snapshot().sequence > opening.sequence
    status.update_waiting()
    assert status.snapshot().update
