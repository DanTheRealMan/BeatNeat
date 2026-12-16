"""Publish the per-user POSIX command without replacing existing files."""

from __future__ import annotations

import os
import re
import shlex
from collections.abc import Callable
from pathlib import Path
from typing import Any, Final
from uuid import uuid4

from beatneat.installer.environment import (
    InstallerEnvironment,
    missing_parents,
    remove_empty,
)

COMMANDS: Final = ("beatneat",)
# Earlier journals and uninstalls may still own a command under the old name.
_PREVIOUS_COMMANDS: Final = ("mp3-cleaner", *COMMANDS)


def command_scripts(folder: Path, name: str) -> tuple[bytes, ...]:
    target = folder / name
    script = f'#!/bin/sh\n# BeatNeat setup\nexec {shlex.quote(str(target))} "$@"\n'.encode()
    # Setup used double quotes around this one command before the rename.
    if (
        name == "mp3-cleaner"
        and not any(char in str(target) for char in '"$\x60\n\r')
        and (os.name == "nt" or "\\" not in str(target))
    ):
        historical = tuple(
            f'#!/bin/sh\n# {product} setup\nexec "{target}" "$@"\n'.encode()
            for product in ("MP3 Cleaner", "BeatNeat")
        )
        return (script, *historical)
    return (script,)


def _owned(path: Path, scripts: tuple[bytes, ...]) -> int | None:
    if path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1:
        return None
    if path.stat().st_size not in {len(script) for script in scripts}:
        return None
    content = path.read_bytes()
    return scripts.index(content) if content in scripts else None


def commands_present(env: InstallerEnvironment, folder: Path) -> bool:
    user_bin = env.locations.user_bin
    if user_bin is None:
        return False
    for name in COMMANDS:
        path = env.guard(user_bin / name)
        if _owned(path, command_scripts(folder, name)) is None or not os.access(path, os.X_OK):
            return False
    return True


def _stage(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as handle:
        handle.write(content)
        path.chmod(0o755)
        handle.flush()
        os.fsync(handle.fileno())


def change_command(
    path: Path,
    folder: Path,
    enabled: bool,
    record: dict[str, Any],
    checkpoint: Callable[[], None],
) -> None:
    scripts = command_scripts(folder, path.name)
    owned = _owned(path, scripts)
    if enabled and (path.exists() or path.is_symlink()):
        if owned is None:
            raise FileExistsError(f"Another command already uses {path}.")
        return
    if not enabled and owned is None:
        return
    record.update(enabled=enabled, script=owned, stage=f".beatneat-{uuid4().hex}.part")
    if enabled:
        record["folders"] = missing_parents(path)
    checkpoint()
    if enabled:
        stage = path.with_name(record["stage"])
        _stage(stage, scripts[0])
        identity = stage.stat()
        record["added_identity"] = [identity.st_dev, identity.st_ino]
        checkpoint()
        os.link(stage, path)
        stage.unlink()
    else:
        path.unlink()


def undo_command(path: Path, folder: Path, record: dict[str, Any]) -> None:
    if "stage" not in record:
        return
    scripts = command_scripts(folder, path.name)
    stage_name = str(record["stage"])
    if not re.fullmatch(r"\.beatneat-[0-9a-f]{32}\.part", stage_name):
        raise ValueError("The BeatNeat command receipt has an invalid stage name.")
    stage = path.with_name(stage_name)
    if record["enabled"]:
        if _owned(path, scripts) == 0:
            current = path.stat()
            if record.get("added_identity") == [current.st_dev, current.st_ino]:
                path.unlink()
        stage.unlink(missing_ok=True)
        remove_empty(list(record.get("folders", [])))
    elif not path.exists() and not path.is_symlink():
        _stage(stage, scripts[record.get("script", 0)])
        os.link(stage, path)
        stage.unlink()


def change_commands(
    env: InstallerEnvironment,
    folder: Path,
    enabled: bool,
    record: dict[str, Any] | None = None,
    checkpoint: Callable[[], None] = lambda: None,
) -> bool:
    user_bin = env.locations.user_bin
    if user_bin is None:
        return False
    receipt: dict[str, Any] = {} if record is None else record
    try:
        names = COMMANDS if enabled else _PREVIOUS_COMMANDS
        for name in names:
            change_command(
                env.guard(user_bin / name),
                folder,
                enabled,
                receipt.setdefault(name, {}),
                checkpoint,
            )
    except OSError:
        if record is None:
            undo_commands(env, folder, receipt)
        raise
    return any(receipt[name] for name in names)


def undo_commands(env: InstallerEnvironment, folder: Path, record: dict[str, Any]) -> None:
    user_bin = env.locations.user_bin
    if user_bin is not None:
        for name in reversed(_PREVIOUS_COMMANDS):
            undo_command(env.guard(user_bin / name), folder, record.get(name, {}))
