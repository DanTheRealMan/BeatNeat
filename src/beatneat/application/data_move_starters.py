"""Name known launch entries before a move. Never start or change another app."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping, Sequence
from contextlib import suppress
from importlib import import_module
from pathlib import Path, PureWindowsPath
from typing import Never

from beatneat.data_folders import inspect_data_folder
from beatneat.installer.environment import Locations, real_locations
from beatneat.installer.layout import InstallLayout, LayoutError, default_guided_root


def _older(command: Sequence[str]) -> bool:
    for part in command:
        path = PureWindowsPath(part)
        if re.fullmatch(
            r"mp3[-_ ]cleaner(?: desktop)?(?:\.exe|\.cmd|\.bat|\.py)?", path.name, re.I
        ):
            return True
        if path.name.casefold() == "launcher.py" and any(
            re.fullmatch(r"mp3[-_ ]?cleaner(?:-app)?", name, re.I) for name in path.parts
        ):
            return True
    return False


def _legacy_entry(entries: object) -> bool:
    if not isinstance(entries, Mapping):
        return False
    for issuer in entries.values():
        if isinstance(issuer, list) and _older(issuer):
            return True
        if not isinstance(issuer, Mapping):
            continue
        # Setup now keeps the entries for each settings file separately.
        # Ignore everything except the program and its arguments.
        for record in issuer.values():
            if not isinstance(record, Mapping):
                continue
            program, args = record.get("command"), record.get("args") or []
            if isinstance(program, str) and isinstance(args, list) and _older([program, *args]):
                return True
    return False


def _never_run(*_: object) -> Never:
    raise RuntimeError("The move only checks saved connections.")


def known(locations: Locations, *, environ: Mapping[str, str]) -> tuple[str, ...]:
    """Inspect only shortcuts and sign-in names used by setup, plus known tool entries."""
    names: list[str] = []
    options = (
        (
            "Desktop",
            locations.desktop,
            ("MP3 Cleaner.lnk", "MP3 Cleaner (guided install).lnk", "mp3-cleaner.desktop"),
        ),
        (
            "Start menu",
            locations.start_menu,
            (
                "MP3 Cleaner.lnk",
                "MP3 Cleaner/MP3 Cleaner.lnk",
                "MP3 Cleaner/MP3 Cleaner (guided install).lnk",
            ),
        ),
        ("Applications", locations.applications, ("MP3 Cleaner.command", "mp3-cleaner.desktop")),
        ("Sign-in", locations.startup, ("MP3 Cleaner automation server.lnk",)),
        ("Sign-in", locations.autostart, ("mp3-cleaner-automation-server.desktop",)),
        ("Sign-in", locations.launch_agents, ("io.github.danthereaman.mp3-cleaner.server.plist",)),
    )
    for label, root, paths in options:
        if root is not None:
            names.extend(f"{label} — {item}" for item in paths if (root / item).is_file())

    # Previous versions registered Claude Code through guided setup. Its manifest
    # can still name the old launcher even when the AI settings page isn't installed.
    with suppress(LayoutError, OSError, ValueError, TypeError, KeyError):
        layout = InstallLayout(default_guided_root(locations.default_install_root))
        manifest = layout.read_manifest()
        if manifest and manifest.mcp:
            command = manifest.mcp.get("command")
            if (
                isinstance(command, list)
                and all(isinstance(arg, str) for arg in command)
                and (
                    _older(command)
                    or any(Path(arg).name.casefold() == "launcher.py" for arg in command)
                )
            ):
                names.append("Claude Code")

    with suppress(ModuleNotFoundError):
        module = import_module("beatneat.installer.ai_apps")
        apps = module.AiApps(
            home=locations.home,
            roaming=locations.roaming_app_data or locations.home,
            local=locations.local_app_data,
            platform=locations.platform,
            environ=environ,
            run=_never_run,
            which=lambda _: None,
        )
        for app in module.APPS:
            with suppress(OSError, ValueError, TypeError):
                if _legacy_entry(apps.entries(app.key)):
                    names.append(app.name)
    return tuple(dict.fromkeys(names))


def starters() -> tuple[str, ...]:
    return known(real_locations(select=inspect_data_folder), environ=os.environ)
