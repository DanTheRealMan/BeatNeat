"""Setup must test the installed command, even when the Python launcher itself works."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.installer_fixtures import (
    FakeMachine,
    make_environment,
    make_minimal_source,
    make_session,
    snapshot,
)
from tests.unit.installer.test_guided_names import _legacy_setup

from beatneat.installer.flows import (
    EXIT_OK,
    EXIT_ROLLED_BACK,
    Session,
    run_install,
    run_plan,
    run_repair,
    run_update,
)
from beatneat.installer.logs import Secrets
from beatneat.installer.options import InstallOptions, ToolChoice
from beatneat.installer.planner import plan_guided_names


def _installation(sandbox: Path, machine: FakeMachine) -> Session:
    env = make_environment(sandbox, machine, platform="win32")
    env.python = sandbox / "Base é日本" / "python.exe"
    env.python.parent.mkdir()
    env.python.touch()
    session = make_session(env)
    options = InstallOptions(tools={"fpcalc": ToolChoice("skip"), "ffmpeg": ToolChoice("skip")})
    source = make_minimal_source(sandbox / "source", "0.8.65")
    assert run_install(session, options, source=source) == EXIT_OK, session.console.out.getvalue()
    return session


def _command_calls(machine: FakeMachine) -> list[tuple[str, ...]]:
    return [args for args, _ in machine.calls if Path(args[0]).name.lower() == "cmd.exe"]


def test_first_install_warns_in_the_window_and_terminal_if_cmd_cannot_start_python(
    sandbox: Path, machine: FakeMachine
) -> None:
    machine.fail.add("windows-command")
    session = _installation(sandbox, machine)
    assert session.layout.read_pointer() is not None
    assert len(_command_calls(machine)) == 1
    assert machine.calls[-1][0] == _command_calls(machine)[0]
    output = " ".join(session.console.out.getvalue().split())
    for text in (output, " ".join(session.results["install_review"])):
        assert "window works" in text and "typed command" in text
        assert "special characters" in text and "Python 3.12" in text
        assert r".\install.cmd repair" in text and "unpacked BeatNeat" in text
    assert "beatneat --help" not in output and "is installed and validated" not in output

    machine.fail.clear()
    session.env.python = sandbox / "Python312" / "python.exe"
    session.env.python.parent.mkdir()
    session.env.python.touch()
    assert run_repair(make_session(session.env)) == EXIT_OK
    command = (session.layout.bin / "beatneat.cmd").read_bytes()
    assert b"Python312" in command and len(_command_calls(machine)) == 2


@pytest.mark.parametrize("failure", ["windows-command", "wrong-command-version"])
def test_an_update_restores_the_previous_installation_if_the_final_command_fails(
    sandbox: Path, machine: FakeMachine, failure: str
) -> None:
    session = _installation(sandbox, machine)
    layout = session.layout
    # Installations from an older setup can still have LF here.
    layout.pointer_path.write_bytes(layout.pointer_path.read_text(encoding="utf-8").encode())
    before = snapshot(layout.root, ignore=("logs/", "journal/"))
    machine.calls.clear()
    machine.fail.add(failure)
    update = make_session(session.env)
    source = make_minimal_source(sandbox / "update", "0.8.67")
    assert run_update(update, source_spec=str(source)) == EXIT_ROLLED_BACK
    assert len(_command_calls(machine)) == 1
    assert "beatneat --version" in " ".join(update.console.out.getvalue().split())
    assert snapshot(layout.root, ignore=("logs/", "journal/")) == before


def test_rename_only_undoes_its_changes_if_the_new_command_fails(tmp_path: Path) -> None:
    session, _, manifest = _legacy_setup(tmp_path, "win32")
    machine = FakeMachine(tmp_path / "sandbox", platform="win32")
    session.env.runner = machine.runner
    machine.fail.add("windows-command")
    before = snapshot(session.layout.root, ignore=("logs/", "journal/"))
    plan = plan_guided_names(session.env, session.layout, session.system, manifest)
    result, _ = run_plan(session, plan, Secrets())
    assert result.rolled_back
    assert len(machine.calls) == len(_command_calls(machine)) == 1
    assert snapshot(session.layout.root, ignore=("logs/", "journal/")) == before
