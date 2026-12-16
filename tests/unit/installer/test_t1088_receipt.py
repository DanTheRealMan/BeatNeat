"""A sign-in entry belongs to one guided install and account, even across a crash."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from tests.unit.installer.test_guided_commands import _context

from beatneat.installer.options import InstallOptions
from beatneat.installer.planner import shortcut_specs
from beatneat.installer.steps import StartupCreate, StartupRemove
from beatneat.installer.transaction import Context


def _step(ctx: Context) -> StartupCreate:
    _, startup = shortcut_specs(
        ctx.env, ctx.layout, ctx.system, InstallOptions(show_icon_at_sign_in=True), branded=True
    )
    assert startup
    ctx.manifest.startup = startup.to_json()
    return StartupCreate("create", {"shortcuts": [ctx.manifest.startup]})


@pytest.mark.parametrize("removing", [False, True])
def test_racing_file_is_left_alone(tmp_path: Path, removing: bool) -> None:
    ctx = _context(tmp_path, "win32")
    step = _step(ctx)
    path = Path(step.params["shortcuts"][0]["path"])
    path.parent.mkdir(parents=True, exist_ok=True)
    action: StartupCreate | StartupRemove = step
    if removing:
        step.apply(ctx, {})
        action = StartupRemove("remove", step.params)
    record: dict[str, Any] = {}
    with (
        patch.object(Context, "checkpoint", side_effect=lambda: path.write_bytes(b"other")),
        pytest.raises(OSError),
    ):
        action.apply(ctx, record)
    with pytest.raises(OSError):
        action.undo(ctx, record)
    assert path.read_bytes() == b"other"


@pytest.mark.parametrize("changed", ["path", "target", "arguments"])
def test_never_follow_an_untrusted_sign_in_receipt(tmp_path: Path, changed: str) -> None:
    ctx = _context(tmp_path, "win32")
    step = _step(ctx)
    step.params["shortcuts"][0][changed] = (
        ["tray", "--elsewhere"] if changed == "arguments" else str(tmp_path / "sandbox" / "other")
    )
    with pytest.raises(OSError):
        step.apply(ctx, {})


@pytest.mark.parametrize("platform", ["linux", "darwin", "win32"])
def test_non_command_edits_block_replace_and_undo(tmp_path: Path, platform: str) -> None:
    ctx = _context(tmp_path, platform)
    step = _step(ctx)
    record: dict[str, Any] = {}
    step.apply(ctx, record)
    assert ctx.manifest.startup_digest
    path = Path(step.params["shortcuts"][0]["path"])
    changed = path.read_bytes() + b" "
    path.write_bytes(changed)
    with pytest.raises(OSError):
        StartupRemove("remove", step.params).apply(ctx, {})
    with pytest.raises(OSError):
        step.undo(ctx, record)
    assert path.read_bytes() == changed


def test_no_implicit_repair_of_an_occupied_destination(tmp_path: Path) -> None:
    ctx = _context(tmp_path, "win32")
    step = _step(ctx)
    step.apply(ctx, {})
    with pytest.raises(OSError):
        step.apply(ctx, {})
    repair = StartupCreate("repair", {**step.params, "repair": True})
    path = Path(step.params["shortcuts"][0]["path"])
    before = path.read_bytes()
    repair.apply(ctx, {})
    assert path.read_bytes() == before
    path.unlink()
    repair.apply(ctx, {})
    assert path.exists()
