"""The guided PATH entries belong to this installation and publish one command."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from tests.installer_fixtures import FakeMachine, make_environment, make_session

from beatneat.installer.environment import CommandResult, InstallerEnvironment
from beatneat.installer.layout import Manifest, Pointer
from beatneat.installer.steps import LaunchersWrite, PathAdd, PathRemove, ShortcutsCreate
from beatneat.installer.system import RealSystemActions, ShortcutSpec
from beatneat.installer.transaction import Context
from beatneat.installer.validation import ValidationPlan, Validator


def _context(tmp_path: Path, platform: str) -> Context:
    sandbox = tmp_path / "sandbox"
    sandbox.mkdir()
    machine = FakeMachine(sandbox, platform=platform)
    env = make_environment(sandbox, machine, platform=platform)
    session = make_session(env, root=sandbox / "My apps" / "Beat's Music")
    manifest = Manifest(root=str(session.layout.root), python=str(env.python))
    return Context(env, session.layout, session.system, session.log, manifest)


@pytest.mark.parametrize("platform", ["win32", "linux", "darwin"])
def test_setup_checks_the_current_command_on_path_and_in_bin(tmp_path: Path, platform: str) -> None:
    ctx = _context(tmp_path, platform)
    folder = ctx.layout.bin
    LaunchersWrite("write", {"python": str(ctx.env.python)}).apply(ctx, {})
    ctx.layout.write_pointer(Pointer("0.8.66"))
    params = {"directory": str(folder)}
    PathAdd("add", params).apply(ctx, {})
    check = Validator(ctx, ValidationPlan("0.8.66", "0.8.66", path_entry=str(folder)))
    with patch.object(
        InstallerEnvironment, "run", return_value=CommandResult((), 0, "BeatNeat 0.8.66")
    ):
        assert check.launchers().status == "pass"
        assert check.path().status == "pass"
        new = folder / ("beatneat.cmd" if ctx.env.windows else "beatneat")
        new.unlink()
        assert check.launchers().status == "fail"
        new.write_bytes(b"foreign")
        assert check.launchers().status == "fail"
        with pytest.raises((OSError, RuntimeError)):
            LaunchersWrite("write", {"python": str(ctx.env.python)}).apply(ctx, {})
        assert new.read_bytes() == b"foreign"
    if platform != "win32":
        user_bin = ctx.env.locations.user_bin
        assert user_bin is not None
        assert not (user_bin / "mp3-cleaner").exists()
        path = user_bin / "beatneat"
        assert path.is_file()
        own = path.read_bytes()
        path.write_bytes(b"foreign")
        assert check.path().status == "fail"
        path.write_bytes(own)
    PathRemove("remove", params).apply(ctx, {})
    assert check.path().status == "fail"


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_undo_leaves_no_folder_that_setup_made_for_the_commands(
    tmp_path: Path, platform: str
) -> None:
    ctx = _context(tmp_path, platform)
    user_bin = ctx.env.locations.user_bin
    assert user_bin is not None and not user_bin.exists()
    home = next(parent for parent in user_bin.parents if parent.exists())
    before = sorted(home.iterdir())
    add = PathAdd("add", {"directory": str(ctx.layout.bin)})
    receipt: dict[str, Any] = {}
    add.apply(ctx, receipt)
    assert sorted(path.name for path in user_bin.iterdir()) == ["beatneat"]
    add.undo(ctx, receipt)
    assert sorted(home.iterdir()) == before

    # A folder with something of the user's in it stays.
    receipt = {}
    add.apply(ctx, receipt)
    (user_bin / "mine").write_bytes(b"mine")
    add.undo(ctx, receipt)
    assert [path.name for path in user_bin.iterdir()] == ["mine"]


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_a_deleted_shortcut_is_put_back(tmp_path: Path, platform: str) -> None:
    """Its description file stays beside it and was taken for somebody else's entry."""

    ctx = _context(tmp_path, platform)
    suffix = ".desktop" if platform == "linux" else ".command"
    path = tmp_path / "sandbox" / "apps" / f"mp3-cleaner{suffix}"
    spec = ShortcutSpec(str(path), "/usr/bin/python3", ("launcher.py", "desktop"))
    create = ShortcutsCreate("create", {"shortcuts": [spec.to_json()]})
    create.apply(ctx, {})
    path.unlink()
    receipt: dict[str, Any] = {}
    create.apply(ctx, receipt)
    assert ctx.system.read_shortcut(path) == spec
    create.undo(ctx, receipt)
    assert not path.exists()

    path.write_text("somebody else's entry", encoding="utf-8")
    with pytest.raises(OSError, match="occupies a setup destination"):
        create.apply(ctx, {})
    assert path.read_text(encoding="utf-8") == "somebody else's entry"


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_posix_commands_preserve_foreign_and_preexisting_entries(
    tmp_path: Path, platform: str
) -> None:
    import shlex

    ctx = _context(tmp_path, platform)
    folder = ctx.layout.bin
    user_bin = ctx.env.locations.user_bin
    assert user_bin is not None
    user_bin.mkdir(parents=True)
    old = user_bin / "mp3-cleaner"
    new = user_bin / "beatneat"
    previous = f'#!/bin/sh\n# MP3 Cleaner setup\nexec "{folder / "mp3-cleaner"}" "$@"\n'.encode()
    old.write_bytes(previous)
    old.chmod(0o755)
    params = {"directory": str(folder)}
    add = PathAdd("add", params)
    receipt = {}
    add.apply(ctx, receipt)
    assert old.read_bytes() == previous
    assert f'exec {shlex.quote(str(folder / "beatneat"))} "$@"' in new.read_text()
    assert RealSystemActions(ctx.env).path_contains(folder)
    add.undo(ctx, receipt)
    assert old.read_bytes() == previous and not new.exists()
    new.write_bytes(b"foreign")
    with pytest.raises((OSError, RuntimeError)):
        add.apply(ctx, {})
    assert new.read_bytes() == b"foreign"
    remove = PathRemove("remove", params)
    receipt = {}
    remove.apply(ctx, receipt)
    assert not old.exists() and new.read_bytes() == b"foreign"
    remove.undo(ctx, receipt)
    assert old.read_bytes() == previous and new.read_bytes() == b"foreign"
