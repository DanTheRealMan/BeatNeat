"""Guided setup must establish that the active Windows version can be switched."""

from __future__ import annotations

import io
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from tests.installer_fixtures import (
    FakeMachine,
    make_environment,
    make_minimal_source,
    make_session,
    snapshot,
)

from beatneat.installer.environment import CommandResult, InstallerEnvironment
from beatneat.installer.flows import (
    EXIT_OK,
    EXIT_REFUSED,
    EXIT_ROLLED_BACK,
    run_install,
    run_modify,
    run_repair,
    run_rollback,
    run_uninstall,
    run_update,
)
from beatneat.installer.options import InstallOptions, ToolChoice
from beatneat.installer.planner import detect

PROGRAMS = {
    "desktop": ("", "desktop app"),
    "server": ("automation api --port 18765", "server"),
    "tray": ("tray --port 18765", "status icon"),
    "mcp": ("automation mcp --transport stdio", "AI helper"),
    "command": ("doctor", "command"),
}


def _installed(sandbox: Path, machine: FakeMachine) -> InstallerEnvironment:
    env = make_environment(sandbox, machine, platform="win32")
    session = make_session(env)
    options = InstallOptions(use_server=True, start_server_at_sign_in=True, server_port=18765)
    for tool in options.tools:
        options.tools[tool] = ToolChoice("skip")
    old = make_minimal_source(sandbox / "older", "0.8.67")
    assert run_install(session, options, source=old) == EXIT_OK
    return env


def _process(venv: Path, role: str) -> str:
    image = "pythonw.exe" if role in {"desktop", "tray"} else "python.exe"
    exe = venv / "Scripts" / image
    assert exe.is_file()
    process = {
        "ProcessId": 1234567,
        "ExecutablePath": str(exe),
        "CommandLine": f'"{exe}" -m beatneat {PROGRAMS[role][0]}',
    }
    return json.dumps([process])


@pytest.mark.parametrize("interactive", [False, True])
@pytest.mark.parametrize(
    "role",
    [*PROGRAMS, "unavailable", "invalid", "empty", "partial"],
)
def test_guided_update_keeps_the_previous_program_while_busy(
    sandbox: Path, machine: FakeMachine, interactive: bool, role: str
) -> None:
    env = _installed(sandbox, machine)
    layout = make_session(env).layout
    original = layout.read_manifest()
    assert original and original.active and original.startup
    links = [Path(item["path"]) for item in (*original.shortcuts, original.startup)]
    link_bytes = {path: path.read_bytes() for path in links}
    program = snapshot(layout.root, ignore=("logs/", "journal/"))
    source = make_minimal_source(sandbox / "update", "0.8.68")
    (source / "src" / "beatneat" / "assets" / "beatneat.ico").write_bytes(b"fixture")
    venv = layout.venv(original.active)
    calls = 0
    lost = False
    closed = False

    def process_probe(argv: Sequence[str], **kwargs: Any) -> CommandResult:
        nonlocal calls
        if "Get-CimInstance Win32_Process" not in argv[-1]:
            return machine.runner(argv, **kwargs)
        calls += 1
        if closed:
            return CommandResult(tuple(argv), 0, "[]", "")
        if role == "unavailable" or (lost and calls > 1):
            return CommandResult(tuple(argv), 1, "", "unavailable")
        if role in {"invalid", "empty"}:
            return CommandResult(tuple(argv), 0, "{" if role == "invalid" else "", "")
        if role == "partial":
            return CommandResult(tuple(argv), 0, "[{}]", "")
        return CommandResult(tuple(argv), 0, _process(venv, role), "")

    env.runner = process_probe
    # Cover a program that remains visible, then a process check that fails
    # after finding it. Failure on the first listing is also inconclusive.
    for lost in [False, True] if role in PROGRAMS else [False]:
        calls = 0
        update = make_session(env)
        update.interactive = interactive
        update.assume_yes = not interactive
        update.console.inp = io.StringIO("\ny\n")
        code = run_update(update, source_spec=str(source))
        assert calls
        assert code == EXIT_ROLLED_BACK
        if lost or role not in PROGRAMS:
            assert "could not check" in update.console.out.getvalue()
        else:
            assert PROGRAMS[role][1] in update.console.out.getvalue()
        assert layout.read_manifest() == original
        assert snapshot(layout.root, ignore=("logs/", "journal/")) == program
        assert {path: path.read_bytes() for path in links} == link_bytes
        version = env.run([env.python, layout.bin / "launcher.py", "cli", "--version"])
        assert version.ok and "0.8.67" in version.stdout

    # A successful listing with no matching processes allows a fresh attempt.
    closed = True
    assert run_update(make_session(env), source_spec=str(source)) == EXIT_OK
    assert layout.read_pointer().previous == original.active


@pytest.mark.parametrize("role", PROGRAMS)
@pytest.mark.parametrize("resync", [False, True])
def test_repair_refuses_before_running_or_closing_any_program(
    sandbox: Path, machine: FakeMachine, role: str, resync: bool
) -> None:
    env = _installed(sandbox, machine)
    repair = make_session(env)
    layout = repair.layout
    active = layout.read_pointer().active
    if not resync:
        (layout.bin / "launcher.py").unlink()
    before = snapshot(layout.root)
    held = _process(layout.venv(active), role)

    def probe_only(argv: Sequence[str], **kwargs: Any) -> CommandResult:
        assert "Get-CimInstance Win32_Process" in argv[-1]
        return CommandResult(tuple(argv), 0, held, "")

    env.runner = probe_only
    assert run_repair(repair, resync=resync) == EXIT_REFUSED
    message = " ".join(repair.console.out.getvalue().split())
    assert PROGRAMS[role][1] in message and "repair again" in message.lower()
    if role == "tray":
        assert "Close this icon" in message
    assert snapshot(layout.root) == before


@pytest.mark.parametrize("failures", [1, 2])
def test_repair_check_failure_always_refuses_even_if_second_read_succeeds(
    sandbox: Path, machine: FakeMachine, failures: int
) -> None:
    env = _installed(sandbox, machine)
    repair = make_session(env)
    before = snapshot(repair.layout.root)
    calls = 0

    def probe_only(argv: Sequence[str], **kwargs: Any) -> CommandResult:
        nonlocal calls
        assert "Get-CimInstance Win32_Process" in argv[-1]
        calls += 1
        if calls <= failures:
            return CommandResult(tuple(argv), 1, "", "unavailable")
        return CommandResult(tuple(argv), 0, "[]", "")

    env.runner = probe_only
    assert run_repair(repair, resync=True) == EXIT_REFUSED
    message = " ".join(repair.console.out.getvalue().lower().split())
    assert calls == 2 and "could not check" in message and "try again" in message
    assert ("sign out and sign in again" in message) == (failures == 2)
    assert snapshot(repair.layout.root) == before


def test_repair_checks_again_after_validation(sandbox: Path, machine: FakeMachine) -> None:
    env = _installed(sandbox, machine)
    repair = make_session(env)
    layout = repair.layout
    held = _process(layout.venv(layout.read_pointer().active), "server")
    (layout.bin / "launcher.py").unlink()
    calls = 0

    def probe(argv: Sequence[str], **kwargs: Any) -> CommandResult:
        nonlocal calls
        if "Get-CimInstance Win32_Process" not in argv[-1]:
            return machine.runner(argv, **kwargs)
        calls += 1
        return CommandResult(tuple(argv), 0, "[]" if calls == 1 else held, "")

    env.runner = probe
    assert run_repair(repair) in {EXIT_REFUSED, EXIT_ROLLED_BACK}
    assert calls == 2 and "server" in repair.console.out.getvalue()
    assert not (layout.bin / "launcher.py").exists()


def test_repair_can_replace_a_missing_interpreter_and_launcher(
    sandbox: Path, machine: FakeMachine
) -> None:
    env = _installed(sandbox, machine)
    repair = make_session(env)
    layout = repair.layout
    python = layout.venv(layout.read_pointer().active) / "Scripts" / "python.exe"
    launcher = layout.bin / "launcher.py"
    python.unlink()
    launcher.unlink()
    machine.calls.clear()
    assert run_repair(repair, resync=True) == EXIT_OK
    assert "Get-CimInstance Win32_Process" in machine.calls[0][0][-1]
    assert python.is_file() and launcher.is_file()


@pytest.mark.parametrize("action", ["modify", "rollback", "uninstall"])
def test_other_transactions_refuse_on_a_failed_check(
    sandbox: Path, machine: FakeMachine, action: str
) -> None:
    env = _installed(sandbox, machine)
    if action == "rollback":
        source = make_minimal_source(sandbox / "update", "0.8.68")
        assert run_update(make_session(env), source_spec=str(source)) == EXIT_OK
    session = make_session(env)
    before = snapshot(session.layout.root, ignore=("logs/", "journal/"))

    def unavailable(argv: Sequence[str], **kwargs: Any) -> CommandResult:
        if "Get-CimInstance Win32_Process" in argv[-1]:
            return CommandResult(tuple(argv), 1, "", "unavailable")
        return machine.runner(argv, **kwargs)

    env.runner = unavailable
    if action == "modify":
        code = run_modify(session, include_addons=["speech"])
    elif action == "rollback":
        code = run_rollback(session)
    else:
        code = run_uninstall(session, remove_user_data=False, remove_tools=False)
    assert code in {EXIT_REFUSED, EXIT_ROLLED_BACK}
    text = " ".join(session.console.out.getvalue().lower().split())
    assert "could not check" in text and "sign out" in text and "try again" in text
    assert snapshot(session.layout.root, ignore=("logs/", "journal/")) == before


def test_setup_checks_do_not_show_a_failed_discovery_as_clear(
    sandbox: Path, machine: FakeMachine
) -> None:
    env = make_environment(sandbox, machine, platform="win32")
    session = make_session(env)

    def broken(argv: Sequence[str], **kwargs: Any) -> CommandResult:
        if "Get-CimInstance Win32_Process" in argv[-1]:
            return CommandResult(tuple(argv), 0, "not json", "")
        return machine.runner(argv, **kwargs)

    env.runner = broken
    checked = detect(env, session.layout, session.system)
    assert any("could not check" in row.detail for row in checked.blocked)
    assert not any("Running" in row.title and row.detail == "none" for row in checked.rows)
