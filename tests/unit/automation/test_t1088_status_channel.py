"""Local protocol tests use private, random names and a synthetic service."""

from __future__ import annotations

import json
from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import pytest


class Stop:
    def __init__(self):
        self.calls = []
        self.cancellable = False

    def request(self, *, restart, pause):
        self.calls.append((restart, pause))
        self.cancellable = True

    def keep_running(self):
        self.calls.append("keep")
        self.cancellable = False


def _pair():
    from beatneat.application.local_peer import this_process
    from beatneat.application.service_control import Snapshot
    from beatneat.automation.status_channel import Client, Host

    checks = []
    name = uuid4().hex
    host = Host("c" * 64, 19341, "menu", check=lambda: checks.append("checked"))
    stop = Stop()
    host.stop = stop
    host.status = SimpleNamespace(
        snapshot=lambda: Snapshot(1 + len(stop.calls), writer="server", stopping=stop.cancellable)
    )
    client = Client("c" * 64, 19341, channel=name)
    return host, stop, client, this_process(), checks


@pytest.mark.allow_unix_ipc
def test_local_client_verifies_status_then_reconnects_and_cancels_only_the_same_stop():
    from beatneat.application.local_peer import Channel
    from beatneat.automation.status_channel import Client

    host, stop, client, peer, checks = _pair()
    with Channel(client.channel, host.respond):
        status = client.read()
        assert status.instance.pid == peer.pid and status.instance.birth == peer.birth
        assert status.status.writer == "server" and not checks
        stopping = client.command("pause_stop", status)
        assert stop.calls == [(False, True)] and checks == ["checked"]
        assert stopping.stop_id and stopping.status.stopping
        reopened = Client("c" * 64, 19341, channel=client.channel)
        assert reopened.read() == stopping
        assert not reopened.command("keep", stopping).status.stopping
        with pytest.raises((ValueError, OSError)):
            client.command("keep", stopping)
        assert stop.calls == [(False, True), "keep"]


@pytest.mark.parametrize(
    "field,wrong",
    [
        ("pid", 19),
        ("birth", 91),
        ("installation", "d" * 64),
        ("generation", "a" * 32),
        ("origin", "desktop"),
        ("port", 19342),
        ("version", "0.0"),
    ],
)
def test_server_rejects_commands_to_any_other_target(field, wrong):
    host, stop, client, peer, checks = _pair()
    status = host.observe()
    fake = replace(status, instance=replace(status.instance, **{field: wrong}))
    data = client.request("restart", fake)
    with pytest.raises(ValueError):
        host.respond(peer, data)
    assert not stop.calls and not checks


@pytest.mark.parametrize(
    "change", ["no_account", "unknown", "malformed", "not_bool", "extra", "busy", "change"]
)
def test_invalid_or_outdated_requests_cannot_stop_work(change):
    from beatneat.application.service_control import Snapshot

    host, stop, client, peer, _ = _pair()
    raw = json.loads(client.request("pause_stop", host.observe()))
    if change == "no_account":
        peer = replace(peer, account="other")
    if change == "unknown":
        raw["command"] = "force"
    if change == "malformed":
        raw = []
    if change == "not_bool":
        raw["busy"] = 1
    if change == "extra":
        raw["kill"] = True
    if change == "busy":
        host.status = SimpleNamespace(snapshot=lambda: Snapshot(2, writer="server", writing=True))
    if change == "change":
        host.status = SimpleNamespace(snapshot=lambda: Snapshot(2, writer="server", update=True))
    with pytest.raises((ValueError, PermissionError)):
        host.respond(peer, json.dumps(raw).encode())
    assert not stop.calls


@pytest.mark.parametrize("bad", ["name", "bogus", "version", "birth", "pid", "request", "replayed"])
def test_replies_are_bound_to_a_private_request_and_never_show_peer_text(bad):
    host, _, client, peer, _ = _pair()
    request = client.request("read")
    data = json.loads(host.respond(peer, request))
    if bad == "name":
        data["status"]["work"]["job"] = "private example"
    if bad == "bogus":
        data["status"]["writing"] = 1
    if bad == "version":
        data["instance"]["version"] = "0.0"
    if bad == "pid":
        data["instance"]["pid"] += 1
    if bad == "birth":
        data["instance"]["birth"] += 1
    if bad == "request":
        request = client.request("read")
    if bad == "replayed":
        client.decode(peer, json.dumps(data).encode(), request)
        data["status"]["sequence"] = 0
    with pytest.raises((ValueError, PermissionError)):
        client.decode(peer, json.dumps(data).encode(), request)


@pytest.mark.allow_unix_ipc
def test_private_hint_wakes_only_the_subscriber_and_carries_no_work(monkeypatch):
    from threading import Event

    from beatneat.application.local_peer import Channel
    from beatneat.automation import status_channel

    host, stop, client, _, _ = _pair()
    notified = Event()
    calls = []
    original = status_channel.exchange

    def record(name, request):
        if name != client.channel:
            calls.append(json.loads(request))
        return original(name, request)

    monkeypatch.setattr(status_channel, "exchange", record)
    with Channel(client.channel, host.respond), host.publishing():
        first = client.read()
        assert not host.subscribed
        with client.listening(notified.set):
            assert client.read() == first
            assert host.subscribed
            stop.calls.append("state changed")
            for _ in range(100):
                host.changed.set()
            assert notified.wait(5)
            assert calls == [{"generation": first.instance.generation, "sequence": 2}]
            assert client.read().status.sequence == 2


def test_changed_hint_rejects_substituted_process_generation_and_replayed_messages():
    host, _, client, peer, _ = _pair()
    request = client.request("read")
    first = client.decode(peer, host.respond(peer, request), request)
    update = {"generation": first.instance.generation, "sequence": 2}
    assert client.changed(peer, json.dumps(update).encode())
    for other, data in [
        (replace(peer, birth=peer.birth + 1), update),
        (replace(peer, account="other"), update),
        (peer, dict(update, sequence=1)),
        (peer, dict(update, command="start")),
        (peer, dict(update, generation="0" * 32)),
    ]:
        with pytest.raises((ValueError, PermissionError)):
            client.changed(other, json.dumps(data).encode())


def test_activity_sets_a_hint_on_both_edges_without_asking_for_details():
    from threading import Event

    from beatneat.automation.activity import ActivityRegistry

    activity = ActivityRegistry()
    activity.status_changed = Event()
    identifier = activity.begin("example", transport="http")
    assert activity.status_changed.is_set()
    activity.status_changed.clear()
    activity.end(identifier)
    assert activity.status_changed.is_set()
