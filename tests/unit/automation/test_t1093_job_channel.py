"""The private icon can control only the job and segment it showed the same person."""

from __future__ import annotations

import json
from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import pytest
from tests.unit.automation.test_v0778_operation_runs import (
    FakeOperations,
    _manager,
    _until,
    _wait_status,
)

from beatneat.application.local_peer import Channel, this_process
from beatneat.application.service_control import ServiceControl, present
from beatneat.automation import status_channel
from beatneat.automation.activity import ActivityRegistry
from beatneat.automation.status_channel import Client, Host
from beatneat.db.engine import create_database


@pytest.fixture
def pair(tmp_path):
    engine = create_database(tmp_path / "local.sqlite")
    operations = FakeOperations()
    paths = [str(tmp_path / f"private-{i}.mp3") for i in range(4)]
    for path in paths[1:]:
        operations.gate(path)
    activity = ActivityRegistry()
    manager = _manager(engine, operations, registry=activity)
    state = {"state": "ready"}
    service = SimpleNamespace(
        activity=activity,
        operation_runs=manager,
        writer_readiness=SimpleNamespace(document=lambda: state),
        writer_lease=None,
        derived_writes_allowed=lambda: state["state"] == "ready",
    )
    host = Host("c" * 64, 19341, "menu", check=lambda: None)
    host.attach(service)
    client = Client("c" * 64, 19341, channel=uuid4().hex)
    try:
        run = manager.submit("library.deep_research", {"paths": paths}, transport="http")
        run_id = run["run_id"]
        assert _until(lambda: manager.document(run_id)["items"][0]["state"] == "completed")
        yield host, client, manager, run_id, [operations.gates[p] for p in paths[1:]], state
    finally:
        for gate in operations.gates.values():
            gate.set()
        manager.stop()
        engine.dispose()


def _read(host, client):
    peer = this_process()
    data = client.request("read")
    answer = host.respond(peer, data)
    assert b"private-" not in answer and b"arguments" not in answer
    return client.decode(peer, answer, data)


@pytest.mark.allow_unix_ipc
def test_pause_continue_and_cancel_use_the_same_manager_and_exact_segment(pair):
    host, client, manager, run_id, gates, _ = pair
    control = ServiceControl(client)
    with Channel(client.channel, host.respond):
        view = control.refresh()
        assert view.permits("pause_job") and view.permits("cancel_job")
        assert not view.permits("continue_job")
        stale = client.request("cancel_job", view.observation)
        control.perform("pause_job", view)
        assert manager.document(run_id)["control"] == "pause"
        with pytest.raises(ValueError):
            host.respond(this_process(), stale)
        gates[0].set()
        _wait_status(manager, run_id, "paused")
        assert _until(lambda: control.refresh().permits("continue_job"))
        paused = control.refresh()
        assert not paused.permits("pause_job")
        assert paused.observation.status.work.paused == 1
        assert paused.observation.status.work.job == "Deep research"
        replay = client.request("continue_job", paused.observation)
        control.perform("continue_job", paused)
        assert _until(lambda: manager.document(run_id)["status"] == "running")
        assert manager.document(run_id)["segment"] == 2
        for request in (stale, replay):
            with pytest.raises(ValueError):
                host.respond(this_process(), request)
        with pytest.raises(ValueError):
            control.perform("cancel_job", view)
        assert manager.document(run_id)["control"] is None
        control.perform("cancel_job", control.refresh())
        gates[1].set()
        _wait_status(manager, run_id, "cancelled")
        assert not control.refresh().permits("cancel_job")


def test_paused_cancel_discards_only_this_segment_and_never_resumes_it(pair):
    host, client, manager, run_id, gates, _ = pair
    manager.pause(run_id)
    gates[0].set()
    assert _until(lambda: present(_read(host, client)).permits("continue_job"))
    request = client.request("cancel_job", _read(host, client))
    host.respond(this_process(), request)
    assert manager.document(run_id)["status"] == "cancelled"
    assert _read(host, client).status.work.paused == 0
    with pytest.raises(ValueError):
        host.respond(this_process(), request)


def test_legacy_reads_keep_the_exact_shape_both_ways_and_stop_rights(pair):
    host, client, _, _, _, _ = pair
    peer = this_process()
    offer = client.request("read")
    newer = json.loads(host.respond(peer, offer))
    assert newer["protocol"] == 2 and newer["since"] > 0
    old = json.dumps(dict(json.loads(offer), stop_id="")).encode()
    answer = host.respond(peer, old)
    assert set(json.loads(answer)) == {"instance", "status", "stop_id", "exiting", "request"}
    assert set(json.loads(answer)["status"]["work"]) == {
        "job",
        "running",
        "waiting",
        "paused",
        "done",
        "total",
        "eta_seconds",
    }
    legacy = present(client.decode(peer, answer, offer))
    assert legacy.observation.status.work.job == "Deep research"
    assert legacy.can_stop and not legacy.permits("pause_job")


def test_bad_job_targets_unsupported_commands_and_extra_payload_cannot_act(pair):
    host, client, manager, run_id, _, state = pair
    peer = this_process()
    observed = _read(host, client)
    data = json.loads(client.request("pause_job", observed))
    assert data["job"]["run_id"] == run_id
    for bad in (
        {"operation": "library.scan"},
        {"arguments": {}},
        {"command": "run"},
        {"command": "continue_job"},
        {"command": "stop"},
        {"protocol": True},
        {"protocol": 1},
        {"subscribe": True},
        {"job": None},
        {"target": dict(data["target"], generation=uuid4().hex)},
        {"target": dict(data["target"], birth=1)},
        {"job": dict(data["job"], run_id=uuid4().hex)},
        {"job": dict(data["job"], segment=True)},
        {"job": dict(data["job"], segment=2)},
        {"job": dict(data["job"], paused=True)},
        {"job": dict(data["job"], arguments={})},
    ):
        with pytest.raises(ValueError):
            host.respond(peer, json.dumps(dict(data, **bad)).encode())
    request = json.dumps(data).encode()
    with pytest.raises(PermissionError):
        host.respond(replace(peer, account="someone else"), request)
    for value in ("draining", "read_only", "recovering"):
        state["state"] = value
        with pytest.raises(ValueError):
            host.respond(peer, request)
    assert manager.document(run_id)["control"] is None


def test_authority_can_change_during_admission_and_lost_answer_is_never_retried(pair, monkeypatch):
    host, client, manager, run_id, _, state = pair
    shown = _read(host, client)
    host._check = lambda: state.update(state="draining")
    with pytest.raises(ValueError):
        host.respond(this_process(), client.request("cancel_job", shown))
    assert manager.document(run_id)["control"] is None
    state["state"] = "ready"
    host._check = lambda: None
    commands = []

    def lost(_channel, data):
        command = json.loads(data)["command"]
        result = host.respond(this_process(), data)
        if command != "read":
            commands.append(command)
            raise OSError("lost")
        return this_process(), result

    monkeypatch.setattr(status_channel, "exchange", lost)
    with pytest.raises(OSError):
        ServiceControl(client).perform("pause_job", present(shown))
    assert commands == ["pause_job"] and manager.document(run_id)["control"] == "pause"


def test_malformed_choice_never_becomes_a_button(pair):
    host, client, *_ = pair
    peer = this_process()
    request = client.request("read")
    reply = json.loads(host.respond(peer, request))
    for bad in (
        {"protocol": 2.0},
        {"since": False},
        {"job": {"run_id": "path"}},
        {"job": dict(reply["job"], segment=True)},
        {"job": dict(reply["job"], unit="private")},
        {"job": dict(reply["job"], paused=True)},
    ):
        with pytest.raises(ValueError):
            client.decode(peer, json.dumps(dict(reply, **bad)).encode(), request)


def test_queue_contains_bounded_plain_names_and_counts_only(pair):
    from tests.unit.automation.test_t1088_local_status import _state

    host, client, manager, _, _, _ = pair
    states = [_state("queued", "library.deep_research") for _ in range(5)]
    for i, state in enumerate(states):
        state.run_id = uuid4().hex
        state.local_counts = (0, 300000 + i, None)
    with manager._lock:
        manager._states.update({state.run_id: state for state in states})
    try:
        observed = _read(host, client)
        work = observed.status.work
        assert work.waiting == 5 and len(work.upcoming) == 2
        assert work.upcoming[0].name == "Deep research" and work.upcoming[1].total == 300001
        request = client.request("read")
        peer = this_process()
        reply = json.loads(host.respond(peer, request))
        assert all(state.run_id not in str(reply) for state in states)
        assert "upcoming" not in reply["status"]["work"]
        for bad in ({"name": "private title"}, {"total": True}, {"unit": "private path"}):
            forged = dict(reply, upcoming=[dict(reply["upcoming"][0], **bad)])
            with pytest.raises(ValueError):
                client.decode(peer, json.dumps(forged).encode(), request)
    finally:
        with manager._lock:
            for state in states:
                del manager._states[state.run_id]
