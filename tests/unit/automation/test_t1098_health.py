"""The tray only asks its verified server. Music folders require a separate choice."""

import json
from dataclasses import replace
from datetime import UTC, datetime
from threading import Event
from types import SimpleNamespace

import pytest

from beatneat.application import database_maintenance
from beatneat.application.local_peer import this_process
from beatneat.application.service_control import ServiceControl, Snapshot, View
from beatneat.automation import status_channel
from beatneat.automation.status_channel import Client, Host
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import RootRepository
from beatneat.domain.scope import ScanRoot


@pytest.mark.parametrize("counts", [(None, None, None), (0, 0, 0), (2, 2, 1)])
def test_no_directory_access_outside_an_active_folder_check(tmp_path, monkeypatch, counts):
    from beatneat.application.tray_health import HealthFacts
    from beatneat.automation import tray_health

    total, checked, reached = counts
    facts = HealthFacts(7, 15, folders=total, checked=checked, reached=reached)
    monkeypatch.setattr(tray_health, "_folder", lambda path: pytest.fail("Unexpected read"))
    with pytest.raises(ValueError, match="folder check"):
        tray_health._check(facts, tmp_path, {})


def test_explicit_check_groups_shared_drives_without_releasing_identifiers(pair, monkeypatch):
    from beatneat.db.settings_repository import UserSettingsRepository

    client, _, _, _, root = pair
    read = UserSettingsRepository.read
    monkeypatch.setattr(
        UserSettingsRepository,
        "read",
        lambda self: read(self).model_copy(
            update={"backup_directory": str(root), "recovery_min_free_percent": 9}
        ),
    )
    target = client.read()
    _, initial = client.read_health(target, folders=False)
    assert initial.minimum_percent == 9
    assert initial.backup_required >= initial.database_bytes > 0
    assert initial.recovery_free is None
    _, checked = client.read_health(target, folders=True)
    assert len(checked.disks()) == 1
    assert checked.disks()[0][0] == "Data, Recovery, Music"
    assert checked.recovery_total == checked.library_total == checked.data_total


@pytest.mark.parametrize(
    ("folder", "chosen", "measured"),
    [(None, 0, False), ("Recovery/Undo", 1, True), ("off", 1, False)],
)
def test_a_recovery_folder_is_measured_before_the_first_change_makes_it(
    pair, monkeypatch, tmp_path, folder, chosen, measured
):
    from beatneat.automation import tray_health
    from beatneat.db.settings_repository import UserSettingsRepository

    client, _, _, _, _ = pair
    if folder == "off":
        # A drive that isn't connected: neither the folder nor anything above it is there.
        away = tmp_path / "away"
        monkeypatch.setattr(
            tray_health, "_first_there", lambda path: None if path.parent == away else path
        )
        wanted = str(away / "Undo")
    else:
        wanted = folder and str(tmp_path / folder)
    read = UserSettingsRepository.read
    monkeypatch.setattr(
        UserSettingsRepository,
        "read",
        lambda self: read(self).model_copy(update={"backup_directory": wanted}),
    )
    _, facts = client.read_health(client.read(), folders=True)
    assert facts.recovery_chosen == chosen
    assert (facts.recovery_free is not None) is measured
    if folder and folder != "off":
        assert not (tmp_path / folder).exists()


@pytest.mark.parametrize("free,level", [(90, 0), (14, 1), (4, 2)])
def test_panel_and_health_share_the_thresholds(pair, monkeypatch, free, level):
    from beatneat.automation import tray_health

    client, _, _, _, _ = pair
    monkeypatch.setattr(
        tray_health, "disk_usage", lambda _: SimpleNamespace(free=free * 2**30, total=100 * 2**30)
    )
    target = client.read()
    assert client.panel_facts(target).space_level == level
    assert client.read_health(target, folders=False)[1].space_level == level


@pytest.fixture
def pair(tmp_path, monkeypatch):
    path = tmp_path / "private-library.sqlite"
    root = tmp_path / "private-song"
    root.mkdir()
    engine = create_database(path)
    factory = create_session_factory(engine)
    with factory.begin() as session:
        for folder in (root, tmp_path / "private-away"):
            RootRepository(session).upsert_root(ScanRoot(folder, True), available=True)
    recovery = {
        "state": "completed",
        "finished_at": "2026-11-04T15:40:00+00:00",
        "summary": {
            "transactions": {
                "file_recovery_required": 2,
                "step_failures": [{"error": "private-error", "path": str(root)}],
            }
        },
    }
    service = SimpleNamespace(
        paths=SimpleNamespace(database_path=path),
        session_factory=factory,
        writer_readiness=SimpleNamespace(document=lambda: {"state": "ready", "recovery": recovery}),
        _earlier_failure_count=SimpleNamespace(document=lambda: {"state": "done", "total": 3}),
    )
    activity = Snapshot(7, writer="server")
    host = Host("d" * 64, 19540, "menu", check=lambda: None)
    host.stop = SimpleNamespace(cancellable=False)
    host.status.attach(service)
    monkeypatch.setattr(host.status, "snapshot", lambda: activity)
    client = Client("d" * 64, 19540)
    peer = this_process()
    replies = []

    def exchange(name, data):
        assert name == client.channel
        raw = host.respond(peer, data)
        assert b"private-" not in raw
        replies.append(json.loads(raw))
        return peer, raw

    monkeypatch.setattr(status_channel, "exchange", exchange)
    try:
        yield client, host, replies, service, root
    finally:
        engine.dispose()


def test_one_verified_read_checks_saved_facts_but_only_check_now_reaches_music(pair, monkeypatch):
    client, _, replies, service, root = pair
    original = RootRepository.list_roots
    looked = []

    def roots(self):
        looked.append(True)
        return original(self)

    def latest(directory):
        assert directory == service.paths.database_path.parent
        return database_maintenance.DatabaseBackupRecord(
            datetime(2026, 11, 4, tzinfo=UTC), 98, "private-record"
        )

    monkeypatch.setattr(RootRepository, "list_roots", roots)
    monkeypatch.setattr(database_maintenance, "latest_database_backup", latest)
    control = ServiceControl(client)
    displayed = control.refresh()
    assert "health" not in replies[-1]
    opened = control.read_health(displayed, folders=False)
    assert not looked and len(replies) == 2
    facts = opened.health
    assert facts.interrupted == 2 and facts.step_failures == 1 and facts.earlier == 3
    assert facts.recovery_time == int(datetime(2026, 11, 4, 15, 40, tzinfo=UTC).timestamp())
    assert facts.backup_bytes == 98 and facts.database_bytes > 0
    assert facts.backup_days == 7 and facts.warn_percent == 15
    assert facts.folders is facts.reached is None
    assert all(value is None or type(value) is int for value in replies[-1]["health"].values())
    checked = control.read_health(opened, folders=True)
    assert len(looked) == 1
    assert checked.health.folders == 2 and checked.health.reached == 1
    assert checked.health.library_total > 0
    assert not list(root.iterdir())
    with service.session_factory() as session:
        assert all(item.available for item in original(RootRepository(session)))
    assert client.read() == displayed.observation
    assert "health" not in replies[-1] and "facts" not in replies[-1]


@pytest.mark.parametrize(
    "change", ["generation", "target", "subscribe", "command", "folder", "mode"]
)
def test_bad_request_cannot_choose_a_folder_or_observe_another_instance(pair, change, monkeypatch):
    client, host, _, _, root = pair
    target = client.read()
    request = json.loads(client.request("read", target))
    request["health"] = True
    if change == "generation":
        request["target"]["generation"] = "b" * 32
    elif change == "target":
        request["target"] = None
    elif change == "subscribe":
        request["subscribe"] = True
    elif change == "command":
        request["command"] = "stop"
    elif change == "folder":
        request["folder"] = str(root)
    else:
        request["health"] = 1
    monkeypatch.setattr(host.status, "health_facts", lambda **kw: pytest.fail("Not admitted"))
    with pytest.raises(ValueError):
        host.respond(this_process(), json.dumps(request).encode())


@pytest.mark.parametrize(
    "field,value",
    [
        ("folders", "private-song"),
        ("reached", -1),
        ("reached", 3),
        ("step_failures", True),
        ("path", "private"),
        ("backup_time", 2**62),
        ("warn_percent", 100),
        ("minimum_percent", 51),
        ("backup_required", -1),
        ("recovery_total", 0),
        ("music_drive", 8),
        ("database_bytes", 2**65),
    ],
)
def test_malformed_health_is_not_a_result(pair, monkeypatch, field, value):
    client, _, _, _, _ = pair
    target = client.read()
    exchange = status_channel.exchange

    def bad(name, data):
        peer, reply = exchange(name, data)
        raw = json.loads(reply)
        raw["health"][field] = value
        return peer, json.dumps(raw).encode()

    monkeypatch.setattr(status_channel, "exchange", bad)
    with pytest.raises(ValueError):
        client.read_health(target, folders=True)


def test_an_unreachable_peer_cannot_keep_the_previous_measurements(pair):
    client, host, replies, _, _ = pair
    control = ServiceControl(client)
    first = control.read_health(control.refresh(), folders=False)
    assert first.health is not None
    host.instance = replace(host.instance, generation="2" * 32)
    fresh = control.read_health(first, folders=True)
    assert fresh.health is None
    assert len(replies) <= 3


def test_no_read_while_stopping_and_no_health_data_without_a_server(pair, monkeypatch):
    client, host, replies, _, _ = pair
    control = ServiceControl(client)
    monkeypatch.setattr(host.status, "snapshot", lambda: Snapshot(8, stopping=True))
    assert control.read_health(control.refresh(), folders=True).health is None
    assert len(replies) == 1
    monkeypatch.setattr(client, "read", lambda: (_ for _ in ()).throw(PermissionError()))
    assert control.read_health(View("unreachable"), folders=True) == View("unreachable")


def test_slow_folder_check_cannot_hold_the_private_channel_or_start_overlapping_probes(
    pair, monkeypatch
):
    from beatneat.automation import tray_health

    client, _, _, _, _ = pair
    entered, release = Event(), Event()
    calls = []

    def slow(folder):
        calls.append(folder)
        entered.set()
        assert release.wait(8)
        return None

    monkeypatch.setattr(tray_health, "_folder", slow)
    monkeypatch.setattr(tray_health, "_WAIT", 0.3)
    control = ServiceControl(client)
    try:
        first = control.read_health(control.refresh(), folders=True)
        assert entered.is_set() and first.health.folders == 2
        assert first.health.checked == 0
        second = control.read_health(first, folders=True)
        assert second.health is None and len(calls) == 1
        assert client.read() == first.observation
    finally:
        release.set()


@pytest.mark.parametrize("state", ["unknown", "ok", "unavailable"])
def test_plex_uses_an_existing_answer_or_nothing_and_never_fetches_status(pair, monkeypatch, state):
    from beatneat.application import plex_health
    from beatneat.db.settings_repository import UserSettingsRepository

    client, _, _, service, _ = pair
    stamp = "2026-11-04T15:40:00+00:00"
    read = UserSettingsRepository.read
    monkeypatch.setattr(
        UserSettingsRepository,
        "read",
        lambda self: read(self).model_copy(update={"plex_enabled": True}),
    )
    monkeypatch.setattr(
        plex_health.TRACKER,
        "snapshot",
        lambda **_kw: {
            "state": state,
            "last_ok_at": stamp,
            "last_failure_at": stamp,
            "last_message": "private-old-message",
        },
    )
    service.system_status = lambda: pytest.fail("No probe")
    control = ServiceControl(client)
    facts = control.read_health(control.refresh(), folders=False).health
    expected = int(datetime.fromisoformat(stamp).timestamp())
    assert facts.plex_answered == (expected if state == "ok" else None)
    assert facts.plex_failed == (expected if state == "unavailable" else None)


def test_health_cannot_complete_an_unrelated_pending_restart():
    client = SimpleNamespace(
        read=lambda: None, port_free=lambda: True, launch=lambda: pytest.fail("started")
    )
    control = ServiceControl(client)
    control._restart = (object(), "unrelated")
    assert control.read_health(View("stopped"), folders=True).state == "stopped"


def test_only_explicit_health_returns_a_numeric_bad_application_flag(pair, packaged_acoustid):
    from dataclasses import asdict

    from beatneat.application.tray_health import decode_facts

    client, _, _, _, _ = pair
    for data, expected in ((b"", 0), (b"A1b2C3d4E5", 0), (b"broken-file", 1)):
        packaged_acoustid.write_bytes(data)
        target = client.read()
        assert "invalid_acoustid_application" not in repr(client.panel_facts(target))
        _, health = client.read_health(target, folders=False)
        assert health.invalid_acoustid_application == expected
        assert type(health.invalid_acoustid_application) is int
        assert "broken-file" not in repr(health) and "A1b2C3d4E5" not in repr(health)
        for bad in (True, None, -1, 2, "broken-file"):
            with pytest.raises(ValueError):
                decode_facts(dict(asdict(health), invalid_acoustid_application=bad), folders=False)
