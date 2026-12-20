"""No real port, database, login setting or server. Only an isolated Python child."""

from __future__ import annotations

import json
import subprocess
import sys
from types import SimpleNamespace
from uuid import uuid4

import pytest

from beatneat.application.service_control import View, Work


def test_commands_bypass_desktop_and_database_bootstrap(monkeypatch, capsys):
    from beatneat import __main__, tray_runtime
    from beatneat.application import update_bootstrap

    calls = []

    def reject(*_args, **_kwargs):
        pytest.fail("The status icon opened desktop startup")

    class Control:
        def refresh(self):
            return View("stopped")

        def perform(self, command, _view):
            calls.append(command)
            return View("starting")

    monkeypatch.setattr(update_bootstrap, "reader_for_launch", reject)
    monkeypatch.setattr(tray_runtime, "control_for", lambda *_: Control())
    monkeypatch.setattr(tray_runtime, "run_icon", lambda *_, **kw: calls.append(kw) or 0)
    assert __main__.main(["status", "--json", "--port", "19091"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["state"] == "stopped" and result["port"] == 19091
    assert __main__.main(["start", "--port", "19091"]) == 0
    assert __main__.main(["tray", "--port", "19091", "--start-server"]) == 0
    assert calls == ["start", {"port": 19091, "start_server": True}]


def test_the_start_command_says_what_the_person_has_to_do_first(monkeypatch, capsys):
    from beatneat import tray_runtime
    from beatneat.application.service_control import StartWaitsError
    from beatneat.installer.native_backup import OPEN_DESKTOP

    class Control:
        def refresh(self):
            return View("stopped")

        def perform(self, _command, _view):
            raise StartWaitsError(OPEN_DESKTOP)

    monkeypatch.setattr(tray_runtime, "control_for", lambda *_: Control())
    assert tray_runtime.run(["start"], SimpleNamespace()) == 1
    assert capsys.readouterr().err.strip() == OPEN_DESKTOP


def test_local_exceptions_do_not_turn_an_ai_command_into_a_process_launcher():
    from beatneat.automation.interface_map import TRANSPORT_EXCEPTIONS
    from beatneat.cli import build_parser

    assert "diagnostic" in TRANSPORT_EXCEPTIONS["server.local_control"]
    parser = build_parser()
    for command in ("status", "start", "stop", "restart", "tray"):
        assert parser.parse_args([command, "--port", "19410"]).port == 19410
        with pytest.raises(SystemExit):
            parser.parse_args([command, "--port", "65536"])


def test_guided_icon_uses_active_windowless_program_and_refuses_rollback_without_it(tmp_path):
    from beatneat.installer.launcher import LaunchError, command_for, interpreter

    (tmp_path / "current.txt").write_text("build", encoding="utf8")
    version = tmp_path / "versions" / "build"
    for name in ("Scripts/pythonw.exe", "bin/python"):
        file = version / ".venv" / name
        file.parent.mkdir(exist_ok=True, parents=True)
        file.touch()
    package = version / "src" / "beatneat"
    package.mkdir(parents=True)
    with pytest.raises(LaunchError):
        command_for("tray", [], tmp_path)
    (package / "tray_runtime.py").touch()
    args = ["--start-server", "--port", "19001"]
    assert command_for("tray", args, tmp_path) == (
        [str(interpreter(tmp_path, "build", windowed=True)), "-P", "-m", "beatneat", "tray", *args],
        True,
    )


@pytest.mark.parametrize("change", ["update", "rollback", "native"])
def test_already_running_icon_cannot_launch_from_retired_or_changing_installation(
    tmp_path, monkeypatch, change
):
    from unittest.mock import Mock

    from tests.unit.installer.test_guided_names import _legacy_setup

    from beatneat import tray_runtime
    from beatneat.automation import server_restart
    from beatneat.installer import guided_names, sign_in_settings
    from beatneat.installer.layout import Pointer
    from beatneat.installer.transaction import JOURNAL_NAME, Journal

    session, module, manifest = _legacy_setup(tmp_path, "win32")
    layout = session.layout
    monkeypatch.setattr(guided_names, "__file__", str(module))
    monkeypatch.setattr(sign_in_settings, "__file__", str(module.with_name("sign_in_settings.py")))
    monkeypatch.setattr(tray_runtime, "program_command", lambda *_a, **_kw: ("synthetic",))
    start = Mock(return_value=SimpleNamespace(started=True))
    monkeypatch.setattr(server_restart, "start_detached", start)
    program = tray_runtime.LocalProgram("a" * 64, 19724, Mock())
    program.open("desktop")
    start.assert_called_once()
    start.reset_mock()
    if change == "rollback":
        manifest.active, manifest.previous = manifest.previous, manifest.active
        layout.write_pointer(Pointer(manifest.active, manifest.previous))
        layout.write_manifest(manifest)
    elif change == "update":
        layout.journal_dir.mkdir(parents=True, exist_ok=True)
        Journal(layout.journal_dir / JOURNAL_NAME, "update", []).save()
    else:
        windows = SimpleNamespace(frozen=True, platform="win32", executable="synthetic")
        monkeypatch.setattr(tray_runtime, "sys", windows)
        monkeypatch.setattr(sign_in_settings, "sys", windows)
        monkeypatch.setattr(sign_in_settings, "setup_active", lambda: True)
    for action in ("server", "desktop", "review", "backups"):
        with pytest.raises(RuntimeError):
            program.open(action)
    start.assert_not_called()


@pytest.mark.parametrize("frozen", [False, True])
def test_launch_uses_same_guarded_entry_and_no_shell(frozen, tmp_path):
    from beatneat.tray_runtime import program_command

    program = tmp_path / ("BeatNeat Desktop.exe" if frozen else "pythonw.exe")
    program.touch()
    expected = tmp_path / ("beatneat.exe" if frozen else "python.exe")
    expected.touch()
    command = program_command("server", 19231, executable=program, frozen=frozen, windows=True)
    prefix = (str(expected),) if frozen else (str(expected), "-P", "-m", "beatneat")
    assert command == (*prefix, "automation", "api", "--port", "19231", "--status-origin", "menu")
    assert program_command("review", 19231, executable=program, frozen=frozen, windows=True) == (
        *prefix,
        "automation",
        "review-browser",
        "open",
    )


@pytest.mark.skipif(sys.platform != "win32", reason="Windows retains process creation times")
def test_restart_recognizes_exit_while_an_observer_keeps_the_windows_handle():
    from beatneat import tray_runtime
    from beatneat.application.service_control import Instance

    program = tray_runtime.LocalProgram("b" * 64, 19841, SimpleNamespace())
    with subprocess.Popen(
        [sys.executable, "-I", "-S", "-c", "import sys; sys.stdin.buffer.read()"],
        stdin=subprocess.PIPE,
        creationflags=subprocess.CREATE_NO_WINDOW,
    ) as child:
        try:
            birth = tray_runtime.birth_of(child.pid)
            assert birth
            peer = Instance(child.pid, birth, "test", program.installation, program.port, "menu")
            assert not program.exited(peer)
        finally:
            child.communicate(timeout=10)
        assert child.returncode == 0
        # Popen still owns the process handle, just like an external monitor.
        assert tray_runtime.birth_of(child.pid) == birth
        assert program.exited(peer)


@pytest.mark.parametrize(
    ("birth", "running", "exited"),
    [(7, True, False), (7, False, True), (None, True, False), (None, False, True), (8, True, True)],
)
def test_restart_respects_exit_evidence_pid_reuse_and_unknown_status(
    monkeypatch, birth, running, exited
):
    from beatneat import tray_runtime
    from beatneat.application.service_control import Instance

    program = tray_runtime.LocalProgram("b" * 64, 19841, SimpleNamespace())
    peer = Instance(1234, 7, "test", program.installation, program.port, "menu")
    monkeypatch.setattr(tray_runtime, "birth_of", lambda pid: birth)
    monkeypatch.setattr(tray_runtime, "process_is_running", lambda pid: running)
    assert program.exited(peer) is exited


def test_two_starts_or_update_under_the_menu_cannot_start_a_second_server(monkeypatch):
    from beatneat import tray_runtime
    from beatneat.application.local_peer import Channel

    starts = []
    guard = SimpleNamespace(check_entrypoint=lambda **_: None)
    program = tray_runtime.LocalProgram("b" * 64, 19841, guard)
    name = uuid4().hex
    monkeypatch.setattr(program, "lock_name", name)
    monkeypatch.setattr(program, "read", lambda: None)
    monkeypatch.setattr(program, "port_free", lambda: True)
    monkeypatch.setattr(program, "open", lambda action: starts.append(action))
    with Channel(name), pytest.raises(OSError):
        program.launch()
    monkeypatch.setattr(program, "read", lambda: object())
    with pytest.raises(OSError):
        program.launch()
    monkeypatch.setattr(program, "read", lambda: None)
    monkeypatch.setattr(program, "port_free", lambda: False)
    with pytest.raises(OSError):
        program.launch()
    monkeypatch.setattr(program, "port_free", lambda: True)

    def refuse(**_):
        raise RuntimeError("changed")

    guard.check_entrypoint = refuse
    with pytest.raises(RuntimeError):
        program.launch()
    assert not starts


def test_server_attaches_existing_recovery_progress_and_exit_control_before_serving(monkeypatch):
    from beatneat import cli
    from beatneat.application.startup_progress import StartupStep, observe_startup, startup_step
    from beatneat.automation import tray_server

    called = []

    class PrivateChannel:
        def __init__(self, name, respond):
            assert name == "server-19311"

        def __enter__(self):
            return self

        def __exit__(self, *args):
            called.append("closed")

    monkeypatch.setattr(tray_server, "Channel", PrivateChannel)
    monkeypatch.setattr(tray_server, "installation_id", lambda _guard: "f" * 64)
    with tray_server.serving(19311, "menu", SimpleNamespace()) as host:
        with (
            observe_startup(lambda event: cli._print_startup_step("automation api", event)),
            startup_step(StartupStep.RECOVERY),
        ):
            assert host.observe().status.starting == "Recover interrupted work"
        service = SimpleNamespace(
            writer_readiness=SimpleNamespace(document=lambda: {"state": "ready"}),
            writer_lease=None,
            activity=SimpleNamespace(
                activities_in_flight=lambda: 0, media_writes_in_flight=lambda: 0
            ),
            operation_runs=SimpleNamespace(local_progress=Work),
        )
        tray_server.ready(service, 19381)
        assert host.stop is not None and host.observe().status.review_port == 19381
        tray_server.updating()
        assert host.observe().status.update
    assert called == ["closed"]


def test_command_restart_waits_across_channel_close_before_verified_exit(monkeypatch, capsys):
    from beatneat import tray_runtime
    from beatneat.application.service_control import Instance, Observation, Snapshot

    instance = Instance(12, 100, "1" * 32, "d" * 64, 19841, "menu")
    answers = iter(
        [View("ready", Observation(instance, Snapshot())), View("unreachable"), View("starting")]
    )
    calls = []

    class Fake:
        def refresh(self):
            return next(answers)

        def perform(self, action, observed):
            calls.append(action)
            return View("stopping", Observation(instance, Snapshot(stopping=True), "f" * 32))

    monkeypatch.setattr(tray_runtime, "control_for", lambda *_: Fake())
    monkeypatch.setattr(tray_runtime.time, "sleep", lambda _seconds: None)
    assert tray_runtime.run(["restart", "--port", "19841", "--json"], None) == 0
    assert calls == ["restart"] and json.loads(capsys.readouterr().out)["state"] == "starting"


def test_adopt_only_the_verified_direct_server_command(monkeypatch, tmp_path):
    from tests.unit.installer.test_t1088_native_status import _legacy, _native

    from beatneat.installer import sign_in_settings

    app = _native(tmp_path)
    link = _legacy(app, True)
    monkeypatch.setattr(sign_in_settings, "native_app", lambda: app)
    assert sign_in_settings.direct_server(["automation", "api", "--port", "18882"], 18882)
    assert not sign_in_settings.direct_server(["automation", "api", "--port", "18883"], 18883)
    assert not sign_in_settings.direct_server(
        ["automation", "api", "--port", "18882", "--other"], 18882
    )
    link.write_bytes(link.read_bytes() + b" ")
    assert not sign_in_settings.direct_server(["automation", "api", "--port", "18882"], 18882)


def test_guided_direct_receipt_requires_correct_port_account_and_digest(monkeypatch, tmp_path):
    from tests.unit.installer.test_guided_names import _legacy_setup

    from beatneat.installer import sign_in_settings

    session, _, manifest = _legacy_setup(tmp_path, "win32")
    monkeypatch.setattr(
        sign_in_settings.guided_names, "active_installation", lambda: (session.layout, manifest)
    )
    monkeypatch.setattr(sign_in_settings.guided_names, "_session", lambda _: session)
    command = ["automation", "api", "--port", "18883"]
    assert sign_in_settings.direct_server(command, 18883)
    assert not sign_in_settings.direct_server(["automation", "api", "--port", "18882"], 18882)
    manifest.startup_digest = "a" * 64
    assert not sign_in_settings.direct_server(command, 18883)
    manifest.startup_digest = ""
    manifest.startup["target"] = str(tmp_path / "another")
    assert not sign_in_settings.direct_server(command, 18883)
