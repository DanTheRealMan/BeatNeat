"""A panel can request bounded facts from its own server. Idle status stays in memory."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from beatneat.application.local_peer import this_process
from beatneat.application.service_control import Snapshot
from beatneat.automation.status_channel import Client, Host


@pytest.fixture
def pair(monkeypatch, tmp_path):
    from contextlib import nullcontext

    from beatneat.application import database_maintenance
    from beatneat.automation import status_channel
    from beatneat.config import UserSettings
    from beatneat.db.settings_repository import UserSettingsRepository

    reads = []
    database = tmp_path / "synthetic-name"
    database.write_bytes(b"fixture")
    installed = "a" * 64
    host = Host(installed, 18391, "menu", check=lambda: None)
    client = Client(installed, 18391)
    service = SimpleNamespace(
        paths=SimpleNamespace(database_path=database),
        session_factory=nullcontext,
        writer_readiness=None,
        _earlier_failure_count=None,
    )
    monkeypatch.setattr(UserSettingsRepository, "read", lambda self: UserSettings())
    host.status.attach(service)
    host.stop = SimpleNamespace(cancellable=False)
    monkeypatch.setattr(host.status, "snapshot", lambda: Snapshot(1, writer="server"))

    def read(folder):
        reads.append(folder)
        return database_maintenance.DatabaseBackupRecord(
            datetime(2026, 11, 1, tzinfo=UTC), 99, "private-revision"
        )

    monkeypatch.setattr(database_maintenance, "latest_database_backup", read)
    peer = this_process()

    def exchange(name, data):
        assert name == client.channel
        reply = host.respond(peer, data)
        assert b"synthetic-name" not in reply and b"private-revision" not in reply
        return peer, reply

    monkeypatch.setattr(status_channel, "exchange", exchange)
    return client, host, reads


def test_only_explicit_panel_read_checks_storage(pair, tmp_path):
    client, host, reads = pair
    target = client.read()
    assert not reads
    details = client.panel_facts(target)
    assert reads == [tmp_path]
    assert details.backup_time == int(datetime(2026, 11, 1, tzinfo=UTC).timestamp())
    assert details.database_bytes == 7 and details.free_bytes > 0
    assert target == client.read()
    assert len(reads) == 1
    assert not host.stop.cancellable


def test_wrong_generation_cannot_request_storage_details(pair):
    client, host, reads = pair
    target = client.read()
    host.instance = replace(host.instance, generation="b" * 32)
    with pytest.raises(ValueError):
        client.panel_facts(target)
    assert not reads


@pytest.mark.parametrize(
    ("field", "bad"),
    [
        ("backup_time", "path"),
        ("backup_time", -1),
        ("backup_time", True),
        ("backup_time", 2**65),
        ("space_level", 3),
        ("space_level", False),
        ("space_level", None),
    ],
)
def test_reject_untrusted_panel_fields(pair, monkeypatch, field, bad):
    from beatneat.automation import status_channel

    client, _, _ = pair
    target = client.read()
    original = status_channel.exchange

    def substitute(name, data):
        peer, reply = original(name, data)
        raw = json.loads(reply)
        raw["facts"][field] = bad
        return peer, json.dumps(raw).encode()

    monkeypatch.setattr(status_channel, "exchange", substitute)
    with pytest.raises(ValueError):
        client.panel_facts(target)


def test_old_host_can_return_ordinary_status_without_details(pair, monkeypatch):
    from beatneat.automation import status_channel

    client, _, _ = pair
    target = client.read()
    original = status_channel.exchange

    def old(name, data):
        raw = json.loads(data)
        raw["target"] = None
        return original(name, json.dumps(raw).encode())

    monkeypatch.setattr(status_channel, "exchange", old)
    assert client.panel_facts(target) is None
    assert client.read() == target


def test_replacement_during_read_drops_the_previous_servers_facts(pair):
    from beatneat.application.service_control import ServiceControl

    client, host, _ = pair

    def changing(target):
        facts = client.panel_facts(target)
        host.instance = replace(host.instance, generation="b" * 32)
        return facts

    control = ServiceControl(SimpleNamespace(read=client.read, panel_facts=changing))
    first = control.refresh()
    current = control.with_panel_facts(first)
    assert current.observation.instance != first.observation.instance
    assert current.facts is None
