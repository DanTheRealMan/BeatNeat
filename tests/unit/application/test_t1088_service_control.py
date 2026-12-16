"""Control a single verified local server. A port, stale menu or reused PID is insufficient."""

from __future__ import annotations

from dataclasses import replace

import pytest


class FakeLocal:
    def __init__(self):
        from beatneat.application.service_control import Instance, Observation, Snapshot

        self.identity = Instance(122, 700, "1" * 32, "c" * 64, 19013, "menu")
        self.reply = Observation(self.identity, Snapshot(1, writer="server"))
        self.live = True
        self.busy = False
        self.writes = []
        self.starts = 0
        self.accessible = True

    def read(self):
        if not self.accessible:
            raise TimeoutError
        return self.reply

    def command(self, command, target):
        if not self.reply or self.reply != target:
            raise ValueError("Replaced")
        self.writes.append(command)
        self.reply = replace(
            self.reply,
            status=replace(self.reply.status, stopping=command != "keep"),
            stop_id="2" * 32 if command != "keep" else "",
        )
        return self.reply

    def exited(self, instance):
        assert instance == self.identity
        return not self.live

    def port_free(self):
        return not self.busy

    def launch(self):
        self.starts += 1


def test_restart_waits_for_proof_of_exit_and_a_free_address_exactly_once():
    from beatneat.application.service_control import ServiceControl

    local = FakeLocal()
    service = ServiceControl(local)
    initial = service.refresh()
    assert initial.state == "ready"
    assert service.perform("restart", initial).state == "stopping"
    assert service.refresh().state == "stopping"
    local.accessible = False
    assert service.refresh().state == "unreachable"
    local.accessible = True
    local.reply = None
    assert service.refresh().state == "unreachable"
    assert local.starts == 0
    local.live = False
    assert service.refresh().state == "starting"
    assert local.starts == 1
    assert service.refresh().state == "starting"
    assert local.starts == 1
    assert local.writes == ["restart"]


def test_lost_restart_does_not_retry_or_replace_someone_else():
    from beatneat.application.service_control import ServiceControl

    local = FakeLocal()
    control = ServiceControl(local)
    control.perform("restart", control.refresh())
    local.reply = None
    local.live = False
    local.busy = True
    assert control.refresh().state == "occupied"
    local.busy = False
    assert control.refresh().state == "stopped"
    assert local.starts == 0


def test_keep_running_cancels_the_pending_launch_and_stop():
    from beatneat.application.service_control import ServiceControl

    local = FakeLocal()
    control = ServiceControl(local)
    pending = control.perform("pause_restart", control.refresh())
    assert pending.can_cancel
    assert control.perform("keep", pending).state == "ready"
    local.reply = None
    local.live = False
    assert control.refresh().state == "down"
    assert local.writes == ["pause_restart", "keep"]
    assert local.starts == 0


@pytest.mark.parametrize(
    "field,value",
    [
        ("pid", 123),
        ("birth", 777),
        ("generation", "2" * 32),
        ("installation", "d" * 64),
        ("port", 19020),
        ("origin", "terminal"),
    ],
)
def test_stale_choice_never_controls_a_replacement(field, value):
    from beatneat.application.service_control import ServiceControl

    local = FakeLocal()
    service = ServiceControl(local)
    stale = service.refresh()
    local.reply = replace(local.reply, instance=replace(local.identity, **{field: value}))
    with pytest.raises(ValueError):
        service.perform("pause_stop", stale)
    assert local.writes == []


def test_sign_in_does_not_compete_duplicate_or_restart_a_terminal_or_scheduled_job():
    from beatneat.application.service_control import ServiceControl

    local = FakeLocal()
    service = ServiceControl(local)
    local.reply = replace(local.reply, instance=replace(local.identity, origin="scheduler"))
    observed = service.refresh()
    assert not observed.can_stop and not observed.can_restart and not observed.can_start
    with pytest.raises(ValueError):
        service.perform("stop", observed)
    local.reply = replace(local.reply, instance=replace(local.identity, origin="terminal"))
    local.identity = local.reply.instance
    terminal = service.refresh()
    assert terminal.can_stop and not terminal.can_restart
    with pytest.raises(ValueError):
        service.perform("restart", terminal)
    assert local.writes == []
    local.reply = None
    local.live = False
    stopped = service.refresh()
    local.busy = True
    with pytest.raises(ValueError):
        service.perform("start", stopped)
    assert local.starts == 0


def test_new_work_or_new_stop_requires_a_fresh_choice():
    from beatneat.application.service_control import ServiceControl

    local = FakeLocal()
    service = ServiceControl(local)
    first = service.refresh()
    local.reply = replace(local.reply, status=replace(first.observation.status, writing=True))
    with pytest.raises(ValueError):
        service.perform("stop", first)
    stopping = service.perform("pause_stop", service.refresh())
    local.reply = replace(local.reply, stop_id="4" * 32)
    with pytest.raises(ValueError):
        service.perform("keep", stopping)
    assert local.writes == ["pause_stop"]


def test_new_or_untrusted_status_does_not_supply_an_action():
    from beatneat.application.service_control import ServiceControl

    local = FakeLocal()
    service = ServiceControl(local)
    local.accessible = False
    unavailable = service.refresh()
    assert unavailable.state == "unreachable"
    assert not unavailable.can_start and not unavailable.can_stop
    local.accessible = True
    local.reply = replace(local.reply, status=replace(local.reply.status, update=True))
    updating = service.refresh()
    assert updating.state == "update" and not updating.can_stop
    assert not updating.can_restart
    with pytest.raises(ValueError):
        service.perform("pause_stop", updating)
    assert local.writes == []
