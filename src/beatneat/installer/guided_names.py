"""Opt in to current guided launch entries after an update run by the previous setup."""

from __future__ import annotations

import io
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from beatneat.installer.layout import InstallLayout, Manifest

if TYPE_CHECKING:
    from beatneat.installer.flows import Session


def active_installation() -> tuple[InstallLayout, Manifest] | None:
    # The guided install imports from <root>/versions/<id>/src. A source checkout,
    # wheel or native bundle cannot opt in by finding a different installation.
    module = Path(__file__).resolve()
    if len(module.parents) < 6 or module.parents[4].name != "versions":
        return None
    layout = InstallLayout(module.parents[5])
    if not layout.is_install_root():
        return None
    pointer = layout.read_pointer()
    manifest = layout.read_manifest()
    if (
        pointer is None
        or manifest is None
        or manifest.active != pointer.active
        or pointer.active not in manifest.versions
        or Path(manifest.root) != layout.root
        or module
        != layout.version_dir(pointer.active) / "src" / "beatneat" / "installer" / "guided_names.py"
        or (manifest.path_entry and Path(manifest.path_entry) != layout.bin)
    ):
        return None
    return layout, manifest


def _active() -> tuple[InstallLayout, Manifest] | None:
    active = active_installation()
    if active is None:
        return None
    layout, manifest = active
    entries = [*manifest.shortcuts, *([manifest.startup] if manifest.startup else [])]
    for entry in entries:
        name = Path(entry["path"]).name.casefold()
        if "mp3 cleaner" in name or "mp3-cleaner" in name:
            return layout, manifest
    if manifest.path_entry and not any(
        (layout.bin / name).is_file() for name in ("beatneat", "beatneat.cmd")
    ):
        return layout, manifest
    # An update run by 0.8.68's already-loaded planner wrote both commands,
    # even though the active version and every shortcut now say BeatNeat.
    if any(
        (layout.bin / name).is_file()
        for name in (
            "mp3-cleaner",
            "mp3-cleaner.cmd",
            "mp3-cleaner-setup",
            "mp3-cleaner-setup.cmd",
            "mp3-cleaner-addons.command",
        )
    ):
        from beatneat.installer.steps import retired_commands
        from beatneat.installer.transaction import Context

        session = _session(layout)
        if retired_commands(Context(session.env, layout, session.system, session.log, manifest)):
            return layout, manifest
    return None


def guided_rename_pending() -> bool:
    """A cheap, read-only check for the desktop and Settings."""
    try:
        return _active() is not None
    except (KeyError, OSError, RuntimeError, TypeError, ValueError):
        return False


def _session(layout: InstallLayout) -> Session:
    from beatneat.installer.environment import InstallerEnvironment, base_python, real_locations
    from beatneat.installer.flows import Session
    from beatneat.installer.logs import OperationLog
    from beatneat.installer.system import system_actions_for
    from beatneat.installer.terminal import plain_caps
    from beatneat.installer.ui import Console

    python = base_python()
    if python.name.casefold() == "pythonw.exe":
        python = python.with_name("python.exe")
    # The desktop already holds its shared library lock throughout this operation.
    env = InstallerEnvironment(
        platform=sys.platform,
        locations=real_locations(),
        python=python,
        offline=True,
        base_environ=dict(os.environ),
    )
    return Session(
        env=env,
        layout=layout,
        system=system_actions_for(env),
        console=Console(plain_caps(), out=io.StringIO(), inp=io.StringIO()),
        interactive=False,
        assume_yes=True,
        log=OperationLog("rename"),
    )


def rename_guided_entries() -> tuple[str, ...]:
    """After explicit confirmation, run the reversible setup steps on a worker."""
    from beatneat.installer.flows import journal_dirs, run_plan
    from beatneat.installer.logs import Secrets
    from beatneat.installer.planner import plan_guided_names
    from beatneat.installer.transaction import pending_journal

    try:
        active = _active()
        if active is None:
            raise RuntimeError("The installation changed. Reopen BeatNeat before trying again.")
        layout, manifest = active
        if any(pending_journal(folder) for folder in journal_dirs(layout)):
            raise RuntimeError("Finish the interrupted setup before changing the shortcuts.")
        session = _session(layout)
        plan = plan_guided_names(session.env, layout, session.system, manifest)
        recheck = _active()
        if recheck is None or recheck[0].root != layout.root or recheck[1] != manifest:
            raise RuntimeError(
                "Setup changed the installation. Reopen BeatNeat before trying again."
            )
        result, _ = run_plan(session, plan, Secrets())
    except (KeyError, OSError, TypeError, ValueError) as exc:
        raise RuntimeError("Check the existing shortcuts and commands, then try again.") from exc
    if not result.committed:
        if result.rolled_back:
            raise RuntimeError("The name change failed. Setup restored your previous entries.")
        raise RuntimeError("The name change was interrupted. Run setup to restore your entries.")
    return tuple(plan.notes["changed_shortcuts"])
