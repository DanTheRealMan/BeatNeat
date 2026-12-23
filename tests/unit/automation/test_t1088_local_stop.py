"""Stopping from the local menu shares the server's real write admission and exit gate."""

from __future__ import annotations

from threading import Event
from types import SimpleNamespace

import pytest

from beatneat.automation.activity import ActivityRegistry
from beatneat.automation.runs import RUN_SPECS, OperationRunManager, _RunState
from beatneat.automation.writer_readiness import WriterReadiness
from beatneat.db.writer_lease import WriterDrainingError


class Handoff:
    waiting = False
    reserved = False

    def reserve_restart(self):
        self.reserved = True
        return "held"

    def cancel_restart(self):
        self.reserved = False


def _server():
    from beatneat.automation.local_stop import LocalStopController

    activity = ActivityRegistry(effects={"library.full_auto.execute": "writes media and database"})
    runs = OperationRunManager(engine=None, activity=activity, invoke=None, catalog=frozenset)
    exit_requested = Event()
    handoff = Handoff()
    writer = WriterReadiness(
        recover=dict,
        writes_in_flight=activity.writes_in_flight,
        poll_seconds=0.01,
        exit_delay_seconds=0.0,
        upgrade_handoff=handoff,
        report=lambda _: None,
    )
    writer.attach(SimpleNamespace(held=True))
    activity.write_gate = writer.admit_operation
    writer.exit_hook = exit_requested.set
    return SimpleNamespace(
        activity=activity,
        writer=writer,
        runs=runs,
        exited=exit_requested,
        handoff=handoff,
        stop=LocalStopController(writer, runs),
    )


def _run(name, *, control=None, operation="library.process", scheduled=False):
    return _RunState(
        run_id=name,
        operation=operation,
        spec=RUN_SPECS[operation],
        lane=None,
        transport="api",
        arguments={"_scheduled_by": "night"} if scheduled else {},
        items=["file"],
        segment=7,
        submitted_at="",
        status="running",
        activity_id="active",
        control=control,
    )


@pytest.mark.parametrize("restart", [True, False])
def test_stop_refuses_new_writes_and_waits_for_in_flight_files_and_runs(restart):
    server = _server()
    batch = server.activity.begin("library.full_auto.execute", transport="http")
    run = _run("one")
    server.runs._states["one"] = run
    try:
        server.stop.request(restart=restart, pause=False)
        assert server.handoff.reserved == restart  # a plain Stop leaves no update reservation
        assert not server.exited.wait(0.05)
        with pytest.raises(WriterDrainingError):
            server.activity.begin("library.full_auto.execute", transport="http")
        assert run.control is None
        server.activity.end(batch)
        assert not server.exited.wait(0.05)
        server.runs._states.clear()
        assert server.exited.wait(2)
        with pytest.raises(ValueError):
            server.stop.keep_running()
    finally:
        server.writer.stop_drain_monitor()


def test_cancel_continues_only_this_stop_and_only_this_segment(monkeypatch):
    server = _server()
    calls = []
    resumed = Event()

    def resume(run_id, **kwargs):
        calls.append((run_id, kwargs))
        resumed.set()

    monkeypatch.setattr(server.runs, "resume", resume)
    server.runs._states.update(
        one=_run("one"),
        user=_run("user", control="pause"),
        cancelled=_run("cancelled", control="cancel"),
        previous=_run("previous", control="drain"),
        scheduled=_run("scheduled", scheduled=True),
        confirm=_run("confirm", operation="review.apply.execute"),
    )
    batch = server.activity.begin("library.full_auto.execute", transport="http")
    try:
        server.stop.request(restart=True, pause=True)
        assert server.runs._states["one"].control == "drain"
        assert server.runs._states["user"].control == "pause"
        assert server.runs._states["cancelled"].control == "cancel"
        assert server.runs._states["confirm"].control is None
        assert server.stop.cancellable
        server.runs._states.clear()
        server.stop.keep_running()
        assert resumed.wait(2)
        assert calls == [("one", {"automatic": True, "segment": 7, "stop_reasons": {"drain"}})]
        assert not server.stop.cancellable and not server.handoff.reserved
        assert not server.writer.draining
        server.activity.end(batch)
        assert not server.exited.wait(0.05)
    finally:
        server.writer.stop_drain_monitor()


def test_other_local_and_deployment_drains_are_never_taken_over_or_cancelled():
    server = _server()
    try:
        server.writer.request_drain(exit_when_drained=False)
        with pytest.raises(ValueError):
            server.stop.request(restart=False, pause=True)
        with pytest.raises(ValueError):
            server.stop.keep_running()
        assert server.writer.draining and server.handoff.reserved
        assert not server.stop.cancellable
        server.writer.cancel_drain()
        server.activity.begin("library.full_auto.execute", transport="http")
        server.stop.request(restart=False, pause=True)
        with pytest.raises(ValueError):
            server.writer.request_drain()
        with pytest.raises(ValueError):
            server.writer.cancel_drain()
        assert not server.handoff.reserved
        server.stop.keep_running()
        assert not server.writer.draining
    finally:
        server.writer.stop_drain_monitor()


def test_stop_without_pause_still_pauses_the_background_read():
    """0.9.7 review: Stop or Restart from the status menu never waits for the background BPM,
    key and mood tag read: it pauses at its next chunk, the other runs finish as before."""

    server = _server()
    background = _RunState(
        run_id="tags",
        operation="plex.playlists.tags.read",
        spec=RUN_SPECS["plex.playlists.tags.read"],
        lane=None,
        transport="schedule",
        arguments={"_scheduled_by": "playlist_tag_catch_up"},
        items=[],
        segment=3,
        submitted_at="",
        status="running",
        activity_id="active",
    )
    run = _run("one")
    server.runs._states.update(tags=background, one=run)
    try:
        server.stop.request(restart=False, pause=False)
        assert background.control == "drain" and run.control is None
    finally:
        server.runs._states.clear()
        server.writer.stop_drain_monitor()
