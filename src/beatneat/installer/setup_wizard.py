"""The five-step setup's choices and exact review, independent of its presentation."""

from __future__ import annotations

import os
from copy import deepcopy
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Final

from beatneat.installer.environment import InstallerEnvironment, is_within
from beatneat.installer.layout import InstallLayout
from beatneat.installer.logs import Secrets
from beatneat.installer.options import AnswersError, InstallOptions
from beatneat.installer.planner import (
    Detected,
    Plan,
    detect,
    package_candidate_problem,
    plan_install,
    unusable_tool_problem,
)
from beatneat.installer.programs import DOWNLOAD_PAGES, program_archive
from beatneat.installer.sources import PreparedSource
from beatneat.installer.system import SystemActions
from beatneat.installer.tools import TOOLS, ToolSpec, find_tool
from beatneat.ui import review_messages as words

STEP_LABELS: Final = (
    words.INSTALLER_MUSIC,
    words.INSTALLER_PROGRAMS,
    words.INSTALLER_EXTRAS,
    words.INSTALLER_AI_APPS,
    words.INSTALLER_REVIEW_INSTALL,
)
SETUP_STEPS: Final = tuple(message.text for message in STEP_LABELS)
NEVER_TOUCHED: Final = "Never touched: your music files and the recovery folder's contents."
OPTIONAL_PROGRAMS: Final = (
    ("ollama", "Ollama", "Runs the Assistant on this computer."),
    ("plex", "Plex Media Server", "Keeps Plex in step with your library fixes."),
    ("musicbrainz", "MusicBrainz mirror", "A local copy of MusicBrainz for faster lookups."),
)


@dataclass(slots=True)
class InstallSelection:
    layout: InstallLayout
    options: InstallOptions
    plan: Plan
    secrets: Secrets


@dataclass(slots=True)
class InstallDraft:
    env: InstallerEnvironment
    layout: InstallLayout
    system: SystemActions
    prepared: PreparedSource
    detected: Detected
    options: InstallOptions
    secrets: Secrets = field(default_factory=Secrets)
    program_root: Path | None = None

    def music_candidates(self) -> tuple[str, ...]:
        candidates = list(self.options.library_folders)
        home_music = self.env.locations.home / "Music"
        if home_music.is_dir():
            candidates.append(str(home_music))
        return tuple(dict.fromkeys(candidates))

    def review(self) -> InstallSelection:
        options = deepcopy(self.options)
        layout = (
            InstallLayout(self.env.guard(self.program_root)) if self.program_root else self.layout
        )
        root = Path(os.path.abspath(layout.root))
        if layout.root.is_symlink() or layout.root.is_junction():
            raise AnswersError("Choose a normal program folder.")
        if layout.root.is_dir() and any(layout.root.iterdir()):
            raise AnswersError("Choose an empty program folder.")
        locations = self.env.locations
        protected = [locations.app_data_dir, *locations.app_data_roots]
        folders = [
            Path(os.path.abspath(Path(value).expanduser())) for value in options.library_folders
        ]
        if any(not value.is_dir() for value in folders):
            raise AnswersError("One of the chosen music folders cannot be opened.")
        protected.extend(folders)
        if options.recovery_folder:
            recovery = Path(os.path.abspath(Path(options.recovery_folder).expanduser()))
            self.env.guard(recovery)
            if any(_overlap(recovery, music) for music in folders):
                raise AnswersError("Choose the recovery folder outside your music folders.")
            options.recovery_folder = str(recovery)
            protected.append(recovery)
        if any(_overlap(value, root) for value in protected):
            raise AnswersError(
                "Choose a program folder outside the library, recovery and app data."
            )
        options.library_folders = [str(self.env.guard(folder)) for folder in folders]
        options.install_root = str(layout.root)
        options.validate()
        detected = self.detected
        if layout.root != self.layout.root:
            detected = detect(self.env, layout, self.system)
        if detected.blocked:
            raise AnswersError(
                " ".join(f"{row.title}. {row.detail}".strip() for row in detected.blocked)
            )
        detected = replace(detected, tools=dict(detected.tools))
        for tool in TOOLS:
            choice = options.tools.get(tool.name)
            if choice is not None and choice.action == "path":
                detected.tools[tool.name] = find_tool(tool, self.env, explicit=choice.path)
        secrets = deepcopy(self.secrets)
        plan = plan_install(
            self.env,
            layout,
            self.system,
            options,
            detected,
            source=self.prepared.folder,
            version=self.prepared.version,
            source_description=self.prepared.description,
            secrets=secrets,
        )
        return InstallSelection(layout, options, plan, secrets)


def program_choices(tool: ToolSpec, draft: InstallDraft) -> tuple[list[tuple[str, str, str]], str]:
    detected = draft.detected
    options = draft.options
    status = detected.tools.get(tool.name)
    manager = detected.package_manager
    package = tool.packages.get(manager or "")
    choices: list[tuple[str, str, str]] = []
    if status is not None and status.usable:
        choices.append(("use_found", f"Use this copy ({status.version})", status.path or ""))
    candidate_problem = package_candidate_problem(tool, detected)
    existing_problem = unusable_tool_problem(status)
    if (
        manager
        and package
        and options.program_route != "link-only"
        and not (candidate_problem or existing_problem)
    ):
        choices.append(("install", f"Install with {manager}", f"{package} · accepts its licence"))
    default = choices[0][0] if choices and not detected.database_exists else "skip"
    pin = program_archive(tool.name, detected.platform, detected.machine)
    if pin is not None and not draft.env.offline and options.program_route == "auto":
        label = "Verified third-party build" if tool.name == "ffmpeg" else "Verified AcoustID build"
        choices.append(("archive", label, pin.description))
        if (
            candidate_problem
            and not existing_problem
            and default == "skip"
            and not detected.database_exists
        ):
            default = "archive"
    choices.extend(
        [
            ("path", "Point at a copy", "Choose the program file."),
            (
                "skip",
                "Skip",
                existing_problem or candidate_problem or "Configure it later in Settings.",
            ),
        ]
    )
    current = options.tools.get(tool.name)
    if current is not None and any(key == current.action for key, _, _ in choices):
        default = current.action
    return choices, default


def _overlap(first: Path, second: Path) -> bool:
    """Check containment without replacing the selected drive or folder spelling."""
    left, right = _without_folder_links(first), _without_folder_links(second)
    return _under(left, right) or _under(right, left)


def _under(path: Path, root: Path) -> bool:
    if is_within(path, root):
        return True
    anchor = _existing_anchor(root)
    if anchor is None:
        return False
    identity, tail = anchor
    for ancestor in (path, *path.parents):
        other = _existing_anchor(ancestor)
        if other is not None and other[1] == tail and os.path.samestat(other[0], identity):
            return True
    return False


def _existing_anchor(path: Path) -> tuple[os.stat_result, Path] | None:
    """The existing directory identity and any trailing components that are still missing."""
    for ancestor in (path, *path.parents):
        try:
            return ancestor.stat(), path.relative_to(ancestor)
        except OSError:
            continue
    return None


def _without_folder_links(path: Path) -> Path:
    # Follow only explicit folder links for the overlap check. Compare mapped drives by identity.
    seen: set[Path] = set()
    while path not in seen:
        seen.add(path)
        for ancestor in reversed((path, *path.parents)):
            try:
                target = ancestor.readlink()
            except OSError:
                continue
            path = Path(os.path.abspath(ancestor.parent / target / path.relative_to(ancestor)))
            break
        else:
            return path
    raise AnswersError("A chosen folder contains a circular link.")


def program_links() -> tuple[tuple[str, str, str], ...]:
    return tuple((title, detail, DOWNLOAD_PAGES[key]) for key, title, detail in OPTIONAL_PROGRAMS)
