"""Only a verified desktop can receive foreground permission, before navigation."""

from __future__ import annotations

import sys
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from beatneat import desktop_pages, tray_runtime
from beatneat.application import local_peer
from beatneat.automation import server_restart
from beatneat.installer import sign_in_settings


@pytest.fixture
def tray(monkeypatch):
    session = uuid4().hex
    monkeypatch.setattr(tray_runtime, "_session", lambda: session)
    monkeypatch.setattr(tray_runtime, "installation_id", lambda _: "c" * 64)
    monkeypatch.setattr(tray_runtime, "program_command", lambda *_a, **_kw: ("synthetic",))
    monkeypatch.setattr(tray_runtime, "sys", SimpleNamespace(platform="win32", executable="x"))
    monkeypatch.setattr(sign_in_settings, "check_status_launch", Mock())
    start = Mock(return_value=SimpleNamespace(started=True))
    monkeypatch.setattr(server_restart, "start_detached", start)
    guard = Mock()
    return tray_runtime.LocalProgram("c" * 64, 19081, guard), guard, start


@pytest.mark.allow_unix_ipc
def test_foreground_passes_from_tray_to_verified_desktop_before_notification(tray, monkeypatch):
    program, guard, start = tray
    events = []
    monkeypatch.setattr(
        desktop_pages, "_allow_foreground", lambda peer: events.append(peer), raising=False
    )
    with (
        desktop_pages.listen(guard, backups=False),
        desktop_pages.receive(lambda: events.append("navigate")),
    ):
        program.open("backups")
        assert events == [local_peer.this_process(), "navigate"]
        start.assert_not_called()
    program.open("backups")
    start.assert_called_once()


@pytest.mark.parametrize("bad", [PermissionError(), TimeoutError(), (None, b"no")])
def test_uncertain_desktop_never_triggers_a_second_launch(tray, monkeypatch, bad):
    program, _, start = tray
    exchange = Mock(side_effect=bad) if isinstance(bad, Exception) else Mock(return_value=bad)
    monkeypatch.setattr(desktop_pages, "exchange", exchange)
    with pytest.raises(OSError):
        program.open("backups")
    start.assert_not_called()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows foreground permission")
def test_only_matching_live_process_in_this_session_can_receive_foreground(monkeypatch):
    from ctypes import wintypes

    own = local_peer.this_process()
    kernel, user = Mock(), Mock()
    kernel.OpenProcess.return_value = 12

    def session(pid, result):
        result._obj.value = 4 if pid.value == own.pid else 5
        return True

    kernel.ProcessIdToSessionId.side_effect = session
    monkeypatch.setattr(local_peer, "birth_of", lambda _: own.birth)
    monkeypatch.setattr(desktop_pages, "_windows_libraries", lambda: (kernel, user), raising=False)
    for hostile in (
        replace(own, account="other"),
        replace(own, image="other"),
        replace(own, birth=own.birth + 1),
        replace(own, pid=0xFFFFFFFF),
        replace(own, pid=0),
        replace(own, pid=own.pid + 4),
    ):
        with pytest.raises(PermissionError):
            desktop_pages._allow_foreground(hostile)
    user.AllowSetForegroundWindow.assert_not_called()
    desktop_pages._allow_foreground(own)
    user.AllowSetForegroundWindow.assert_called_once()
    target = user.AllowSetForegroundWindow.call_args.args[0]
    assert isinstance(target, wintypes.DWORD) and target.value == own.pid
    assert kernel.CloseHandle.called
