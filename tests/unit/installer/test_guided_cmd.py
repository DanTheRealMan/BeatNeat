"""Exercise the actual Windows command files against two synthetic versions."""

from __future__ import annotations

import json
import os
import subprocess
import venv
from pathlib import Path

import pytest
from tests.unit.installer.test_guided_commands import _context

from beatneat.installer.environment import run_command
from beatneat.installer.layout import Pointer
from beatneat.installer.steps import LaunchersWrite, PointerSwitch
from beatneat.installer.transaction import Context, StepFailed
from beatneat.installer.validation import ValidationPlan, Validator

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows cmd.exe")
_ACTIVE = "0.8.67-20261214T011111Z"
_PREVIOUS = "0.8.65-20261214T010000Z"


def _commands(tmp_path: Path) -> Context:
    ctx = _context(tmp_path, "win32")
    LaunchersWrite("write", {"python": str(ctx.env.python)}).apply(ctx, {})
    ctx.layout.write_pointer(Pointer(_ACTIVE, _PREVIOUS))
    return ctx


def _version(ctx: Context, version: str) -> None:
    folder = ctx.layout.version_dir(version)
    venv.EnvBuilder(with_pip=False).create(folder / ".venv")
    package = "mp3_cleaner" if version == _PREVIOUS else "beatneat"
    module = folder / ".venv/Lib/site-packages" / package
    module.mkdir()
    (module / "__init__.py").touch()
    report = f"import json, os, sys\nprint(json.dumps([{version!r}, os.getcwd(), sys.argv[1:]]))\n"
    (module / "__main__.py").write_text(report, encoding="utf-8")
    if version == _ACTIVE:
        alias = module.with_name("mp3_cleaner")
        alias.mkdir()
        (alias / "__init__.py").touch()
        (alias / "__main__.py").write_text(report, encoding="utf-8")
    setup = folder / "src" / package / "installer"
    setup.mkdir(parents=True)
    (setup.parent / "__init__.py").touch()
    (setup / "__init__.py").touch()
    (setup / "cli.py").write_text(report + "def main(argv): return 17\n", encoding="utf-8")


def _run(ctx: Context, name: str, *, fresh: bool = False) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ, PATH=str(ctx.layout.bin), ERRORLEVEL="41")
    return subprocess.run(
        [os.environ["COMSPEC"], "/d", "/v:off", "/c", name, "--version", "Music & sound"],
        cwd=ctx.layout.root.parent,
        env=env,
        creationflags=subprocess.CREATE_NO_WINDOW if fresh else 0,
        text=True,
        capture_output=True,
        timeout=30,
    )


@pytest.mark.parametrize("name", ["beatneat.cmd", "beatneat-setup.cmd"])
def test_real_command_follows_the_first_line_after_update_and_rollback(
    tmp_path: Path, name: str
) -> None:
    ctx = _commands(tmp_path)
    _version(ctx, _ACTIVE)
    _version(ctx, _PREVIOUS)
    args = ["--version", "Music & sound"]
    setup = name.endswith("-setup.cmd")
    if setup:
        args = ["--root", str(ctx.layout.root), *args]
    for active in (_ACTIVE, _PREVIOUS):
        if active == _PREVIOUS:
            ctx.layout.pointer_path.write_bytes(f"{_PREVIOUS}\nprevious={_ACTIVE}\n".encode())
        run = _run(ctx, name)
        assert run.returncode == (17 if setup else 0), run.stderr
        assert "0.8.68" not in run.stderr
        assert json.loads(run.stdout) == [active, str(ctx.layout.root.parent), args]


@pytest.mark.parametrize("name", ["beatneat.cmd", "beatneat-setup.cmd"])
def test_the_command_does_not_use_an_invalid_version_as_a_path(tmp_path: Path, name: str) -> None:
    ctx = _commands(tmp_path)
    for invalid in ("..\\outside", 'x" & echo BAD & rem "', "x:y", "", "A" * 97):
        ctx.layout.pointer_path.write_bytes(f"{invalid}\r\nprevious={_PREVIOUS}\r\n".encode())
        run = _run(ctx, name)
        assert run.returncode == 3, run.stderr
        assert "current.txt" in run.stderr and "BAD" not in run.stdout


def test_the_version_folder_cannot_redirect_commands(tmp_path: Path) -> None:
    import _winapi

    ctx = _commands(tmp_path)
    _version(ctx, _PREVIOUS)
    link = ctx.layout.version_dir(_ACTIVE)
    _winapi.CreateJunction(str(ctx.layout.version_dir(_PREVIOUS)), str(link))
    try:
        for name in ("beatneat.cmd", "beatneat-setup.cmd"):
            run = _run(ctx, name)
            assert run.returncode == 3, run.stderr
            assert "redirected" in run.stderr and not run.stdout
    finally:
        link.rmdir()


def _older_command() -> bytes:
    return (
        b"@echo off\r\nsetlocal\r\n"
        b'set "MP3C_ROOT=%~dp0.."\r\n'
        b'set "MP3C_ACTIVE="\r\n'
        b'set /p MP3C_ACTIVE=<"%MP3C_ROOT%\\current.txt"\r\n'
        b"if not defined MP3C_ACTIVE (echo BeatNeat: current.txt is missing; run "
        b"mp3-cleaner-setup repair 1>&2 & exit /b 3)\r\n"
        b'"%MP3C_ROOT%\\versions\\%MP3C_ACTIVE%\\.venv\\Scripts\\python.exe" '
        b"-m mp3_cleaner %*\r\n"
    )


def test_older_command_follows_the_new_pointer_after_update_and_undo(tmp_path: Path) -> None:
    ctx = _commands(tmp_path)
    (ctx.layout.bin / "beatneat.cmd").write_bytes(_older_command())
    _version(ctx, _ACTIVE)
    _version(ctx, _PREVIOUS)
    ctx.layout.write_pointer(Pointer(_PREVIOUS))
    switch = PointerSwitch("switch", {"active": _ACTIVE, "previous": _PREVIOUS})
    record = {}
    switch.apply(ctx, record)
    run = _run(ctx, "beatneat.cmd")
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout)[0] == _ACTIVE
    assert ctx.layout.pointer_path.read_bytes() == f"{_ACTIVE}\r\nprevious={_PREVIOUS}\r\n".encode()
    switch.undo(ctx, record)
    run = _run(ctx, "beatneat.cmd")
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout)[0] == _PREVIOUS
    assert ctx.layout.pointer_path.read_bytes() == f"{_PREVIOUS}\r\nprevious=\r\n".encode()


def test_setup_can_rewrite_its_older_command_and_switch_python(tmp_path: Path) -> None:
    ctx = _commands(tmp_path)
    ctx.layout.marker.touch()
    alias = ctx.layout.bin / "beatneat.cmd"
    previous = _older_command()
    original = LaunchersWrite("write", {"python": str(ctx.env.python)})
    alias.write_bytes(previous + b"rem foreign change\r\n")
    with pytest.raises(StepFailed, match="Another command"):
        original.apply(ctx, {})
    alias.write_bytes(previous)
    record = {}
    original.apply(ctx, record)
    assert alias.read_bytes() != previous
    original.undo(ctx, record)
    assert alias.read_bytes() == previous
    original.apply(ctx, {})
    _version(ctx, _ACTIVE)
    other = tmp_path / "Base %TEMP% & Tools!"
    venv.EnvBuilder(with_pip=False).create(other)
    python = other / "Scripts/python.exe"
    LaunchersWrite("repair", {"python": str(python)}).apply(ctx, {})
    assert _run(ctx, "beatneat.cmd").returncode == 0
    assert _run(ctx, "beatneat-setup.cmd").returncode == 17
    original.apply(ctx, {})
    assert _run(ctx, "beatneat.cmd").returncode == 0


def test_setup_refuses_an_unsafe_interpreter_name(tmp_path: Path) -> None:
    ctx = _commands(tmp_path)
    alias = ctx.layout.bin / "beatneat.cmd"
    before = alias.read_bytes()
    with pytest.raises(StepFailed, match="Python path"):
        LaunchersWrite("repair", {"python": 'bad" & echo BAD & rem "'}).apply(ctx, {})
    assert alias.read_bytes() == before


def test_commands_use_python_in_a_shared_unicode_profile_without_a_console(tmp_path: Path) -> None:
    profile = tmp_path / "Base é日本"
    profile.mkdir()
    ctx = _commands(profile)
    ctx.layout.marker.touch()
    _version(ctx, _ACTIVE)
    other = profile / "Base %TEMP% & Tools!"
    venv.EnvBuilder(with_pip=False).create(other)
    python = other / "Scripts/python.exe"
    LaunchersWrite("repair", {"python": str(python)}).apply(ctx, {})
    alias = ctx.layout.bin / "beatneat.cmd"
    command = alias.read_bytes()
    assert command.isascii()
    for name in ("beatneat.cmd", "beatneat-setup.cmd"):
        setup = name.endswith("-setup.cmd")
        run = _run(ctx, name, fresh=True)
        assert run.returncode == (17 if setup else 0), run.stderr
        args = ["--version", "Music & sound"]
        if setup:
            args = ["--root", str(ctx.layout.root), *args]
        assert json.loads(run.stdout) == [_ACTIVE, str(ctx.layout.root.parent), args]
    ctx.layout.pointer_path.write_bytes(b"..\\outside\r\n")
    refused = _run(ctx, "beatneat.cmd", fresh=True)
    assert refused.returncode == 3
    assert "current.txt" in refused.stderr and not refused.stdout

    # Only the previous exact command for this installation's Python can be replaced.
    relative = "%~dp0" + os.path.relpath(python, ctx.layout.bin).replace("%", "%%")
    previous = command.replace(relative.encode(), str(python).replace("%", "%%").encode())
    assert previous != command
    alias.write_bytes(previous + b"rem foreign change\r\n")
    repair = LaunchersWrite("repair", {"python": str(python)})
    with pytest.raises(StepFailed, match="Another command"):
        repair.apply(ctx, {})
    alias.write_bytes(previous)
    repair.apply(ctx, {})
    assert alias.read_bytes() == command


def test_setup_keeps_the_full_path_when_the_unicode_folder_is_not_shared(tmp_path: Path) -> None:
    ctx = _commands(tmp_path)
    ctx.layout.marker.touch()
    python = tmp_path / "Base é日本 %TEMP%" / "Scripts/python.exe"
    LaunchersWrite("repair", {"python": str(python)}).apply(ctx, {})
    alias = ctx.layout.bin / "beatneat.cmd"
    assert f'"{str(python).replace("%", "%%")}"'.encode() in alias.read_bytes()


def test_final_check_runs_the_owned_windows_command_and_requires_a_clean_exit(
    tmp_path: Path,
) -> None:
    ctx = _commands(tmp_path)
    _version(ctx, _ACTIVE)
    ctx.env.runner = run_command
    ctx.env.base_environ = {"SYSTEMROOT": os.environ["SYSTEMROOT"]}
    main = ctx.layout.version_dir(_ACTIVE) / ".venv/Lib/site-packages/beatneat/__main__.py"
    report = 'import sys\nassert sys.argv[1:] == ["--version"]\nprint("BeatNeat 0.8.67")\n'
    main.write_text(report, encoding="utf-8")
    check = Validator(ctx, ValidationPlan(_ACTIVE, "0.8.67"))
    assert check.windows_command().status == "pass"
    main.write_text(report + "sys.exit(1)\n", encoding="utf-8")
    assert check.windows_command().status == "fail"
    changed = ctx.layout.bin / "beatneat.cmd"
    changed.write_bytes(b"@echo BeatNeat 0.8.67\r\n")
    assert check.windows_command().status == "fail"
