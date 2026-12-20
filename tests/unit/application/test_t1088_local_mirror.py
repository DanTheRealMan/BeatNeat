"""Loopback probes and service manager calls are fakes. Never invoke a local service."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import Mock

import pytest

from beatneat.application.local_mirror import (
    Adapter,
    Health,
    Mirror,
    Store,
    Target,
    check_copy,
)
from beatneat.providers.http import HttpResponse

URL = "http://127.0.0.1:5100"


@pytest.mark.parametrize(
    "url",
    [
        "https://remote.invalid",
        "http://192.168.0.1",
        "https://127.0.0.1@remote.invalid",
        "http://localhost:5100/#x",
        "http://[::1]:5100?key=0",
        "http://127.0.0.1:0",
    ],
)
def test_only_an_explicit_loopback_origin(url: str) -> None:
    with pytest.raises(ValueError):
        Target(url)


@pytest.mark.parametrize(
    "unsafe", ["--shutdown", "-l", "one;stop", "a/b", "..", "other distro", "name\n--root"]
)
def test_helper_arguments_have_fixed_grammar(unsafe: str) -> None:
    with pytest.raises(ValueError):
        Target(URL, "wsl", unsafe, ("mb.service",))
    with pytest.raises(ValueError):
        Target(URL, "wsl", "Ubuntu", (unsafe,))


def test_wsl_only_on_authorized_actions_never_a_poll(tmp_path: Path) -> None:
    calls = []
    ids = ["distro-one"]
    backend = Adapter(
        lambda tool, args, timeout: calls.append((tool, args, timeout)) or "", lambda name: ids[0]
    )
    store = Store(tmp_path / "status.json", "account1")
    target = Target(URL, "wsl", "Ubuntu", ("musicbrainz.service",))
    binding = backend.identify(target)
    assert not calls
    store.save(target)
    with pytest.raises(PermissionError):
        backend.control(store, "start")
    store.save(target, binding)
    backend.control(store, "start")
    backend.control(store, "stop")
    assert len(calls) == 2
    assert calls[0] == (
        "wsl",
        (
            "--distribution",
            "Ubuntu",
            "--exec",
            "/usr/bin/systemctl",
            "start",
            "--",
            "musicbrainz.service",
        ),
        15,
    )
    assert calls[1][1][-3:] == ("stop", "--", "musicbrainz.service")
    assert not Store(store.path, "account2").read().allowed
    ids[0] = "distro-two"
    with pytest.raises(PermissionError):
        backend.control(store, "start")
    ids[0] = "distro-one"
    assert not store.read().allowed
    assert len(calls) == 2


def test_local_engine_and_each_existing_service_are_bound_before_control(tmp_path: Path) -> None:
    compose = tmp_path / "compose.yml"
    compose.write_text("synthetic")
    calls = []
    identity = ["a" * 64]

    def helper(tool, args, seconds):
        calls.append(args)
        assert tool == "docker" and args[0].startswith(
            ("--host=unix:///", "--host=npipe:////./pipe/")
        )
        if "info" in args:
            return "engine-one"
        if "ls" in args:
            return f"{identity[0]}|server|{compose}\n" + f"{'b' * 64}|db|{compose}\n"
        return ""

    adapter = Adapter(helper, lambda _: pytest.fail("WSL"))
    store = Store(tmp_path / "receipt", "account")
    target = Target(URL, "compose", "mb", ("db", "server"), str(compose))
    store.save(target, adapter.identify(target))
    adapter.control(store, "start")
    assert calls[-1][1:] == ("container", "start", "b" * 64, "a" * 64)
    adapter.control(store, "stop")
    assert calls[-1][1:] == ("container", "stop", "a" * 64, "b" * 64)
    identity[0] = "c" * 64
    with pytest.raises(PermissionError):
        adapter.control(store, "start")
    assert not store.read().allowed
    assert sum("start" in call for call in calls) == 1
    store.save(target, adapter.identify(target))
    compose.write_text("changed")
    with pytest.raises(PermissionError):
        adapter.control(store, "start")
    assert not store.read().allowed
    assert not any(
        {"up", "pull", "down", "rm", "build", "create", "exec"}.intersection(call) for call in calls
    )


def test_timeout_no_retry_and_forget(tmp_path: Path) -> None:
    helper = Mock(side_effect=TimeoutError)
    adapter = Adapter(helper, lambda _: "one")
    store = Store(tmp_path / "status", "account")
    target = Target(URL, "wsl", "Ubuntu", ("mb.service",))
    store.save(target, adapter.identify(target))
    with pytest.raises(TimeoutError):
        adapter.control(store, "start")
    assert helper.call_count == 1
    store.forget()
    assert store.read().target == target and not store.read().allowed
    with pytest.raises(PermissionError):
        adapter.control(store, "stop")
    assert helper.call_count == 1


def test_loopback_probe_never_uses_public_fallback_or_redirects() -> None:
    sent = []

    def send(request):
        assert request.url.startswith(URL + "/ws/2/") and request.deadline_seconds <= 3
        sent.append(request)
        if len(sent) == 1:
            return HttpResponse(
                200, {}, b'{"id":"89ad4ac3-39f7-470e-963a-56509c546377"}', request.url
            )
        return HttpResponse(200, {}, b'{"artists":[]}', "https://remote.invalid")

    result = check_copy(Target(URL), send)
    assert result.lookup and not result.search
    assert len(sent) == 2
    assert result.age is None


def test_warmup_expiry_without_wsl_or_disk_poll(tmp_path: Path) -> None:
    store = Store(tmp_path / "status", "account")
    store.save(Target(URL))
    clock = [0.0]

    def probe(_):
        return Health(True, False, None)

    mirror = Mirror(store, Adapter(Mock(), Mock()), probe, lambda: clock[0])
    mirror.refresh()
    assert "warming up" in mirror.summary()
    assert not mirror.allowed
    clock[0] = 600
    assert "search" in mirror.summary().lower() and "warming" not in mirror.summary()
    assert "checked" in mirror.summary().lower()


def test_missing_mirror_is_normal_and_never_contacted(tmp_path: Path) -> None:
    probe = Mock()
    model = Mirror(Store(tmp_path / "none", "me"), Adapter(Mock(), Mock()), probe)
    model.refresh()
    assert model.summary() == "" and not model.allowed
    probe.assert_not_called()
