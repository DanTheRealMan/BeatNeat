"""The planner: what is on this computer, and the steps each operation takes from it.

:func:`detect` looks (in parallel: each check is a separate program's wait or a disk read);
``plan_*`` turn the options and what was found into an ordered list of steps plus the manifest
the operation will write. Planning changes nothing; the summary screen shows the plan before
anything runs.
"""

from __future__ import annotations

import os
import platform as platform_module
import shutil
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any, Final
from uuid import uuid4

from beatneat.ai_app_choice import OFF, AiAppAccess, library_choice, starting_point
from beatneat.installer.ai_apps import APP, CommandRenewal, State
from beatneat.installer.data_safety import require_folder_support
from beatneat.installer.environment import InstallerEnvironment
from beatneat.installer.layout import (
    InstallLayout,
    Manifest,
    ToolRecord,
    VersionRecord,
    version_key,
)
from beatneat.installer.logs import Secrets, utc_iso, utc_stamp
from beatneat.installer.options import (
    CREDENTIALS,
    SHORTCUT_SETTINGS,
    AnswersError,
    InstallOptions,
)
from beatneat.installer.programs import (
    ProgramArchive,
    no_archive_message,
    program_archive,
    recorded_program_route,
)
from beatneat.installer.steps import (
    AiAppConnect,
    AiAppDisconnect,
    AiAppsMayApply,
    CredentialsStore,
    DatabaseBackup,
    DatabaseMigrate,
    DatabaseRestore,
    DesktopClose,
    FolderHold,
    LaunchersWrite,
    LayoutCreate,
    ManifestWrite,
    PathAdd,
    PathRemove,
    PointerSwitch,
    RepairCheck,
    ServerDrain,
    SettingsApply,
    ShortcutsCreate,
    ShortcutsRemove,
    SourceStage,
    SpeechModel,
    StartupCreate,
    StartupRemove,
    ToolArchive,
    ToolInstall,
    ToolUpgrade,
    Validate,
    ValidateStaged,
    ValidateWindowsCommand,
    VenvCreate,
    VenvResync,
)
from beatneat.installer.system import (
    ProcessCheckError,
    ShortcutSpec,
    SystemActions,
    program_label,
    shortcut_folder_redirected,
    system_actions_for,
)
from beatneat.installer.terminal import Status
from beatneat.installer.tools import TOOLS, TOOLS_BY_NAME, ToolSpec, ToolStatus, find_tool
from beatneat.installer.transaction import Step
from beatneat.installer.uninstall_data import check_program_folder
from beatneat.installer.validation import ValidationPlan
from beatneat.installer.windows_link import WINDOWS_APP_USER_MODEL_ID
from beatneat.optional_addons import addon_keys
from beatneat.providers.acoustid_keys import packaged_application_key_state

MIN_FREE_BYTES: Final = 1_500_000_000
SPEECH_EXTRA_BYTES: Final = 400_000_000
BEATNEAT_ICONS: Final = {"win32": "beatneat.ico", "posix": "beatneat-icon.svg"}


@dataclass(slots=True)
class CheckRow:
    title: str
    status: Status
    detail: str = ""
    blocking: bool = False


@dataclass(slots=True)
class Detected:
    """What the checks found."""

    rows: list[CheckRow] = field(default_factory=list)
    tools: dict[str, ToolStatus] = field(default_factory=dict)
    package_manager: str | None = None
    # 0.8.67: the AI apps on this computer, and what connected ones may do in this library.
    ai_apps: dict[str, State] = field(default_factory=dict)
    ai_app_access: AiAppAccess = OFF
    manifest: Manifest | None = None
    database_exists: bool = False
    running: list[str] = field(default_factory=list)
    free_bytes: int | None = None
    platform: str = ""
    machine: str = ""
    package_versions: dict[str, str] = field(default_factory=dict)
    earlier_commands: dict[str, CommandRenewal | None] = field(default_factory=dict, repr=False)

    @property
    def blocked(self) -> list[CheckRow]:
        return [row for row in self.rows if row.blocking]


@dataclass(frozen=True, slots=True)
class ToolPlan:
    name: str
    action: str  # use, install, archive, skip
    path: str | None = None
    manager: str | None = None
    package: str | None = None
    note: str = ""
    archive: ProgramArchive | None = None


def _free_bytes(path: Path) -> int | None:
    probe = path
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    try:
        return shutil.disk_usage(probe).free
    except OSError:
        return None


def _writable(path: Path) -> bool:
    probe = path
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    return os.access(probe, os.W_OK)


def _tool_finder(
    tool: ToolSpec, env: InstallerEnvironment, explicit: str | None
) -> Callable[[], ToolStatus]:
    return lambda: find_tool(tool, env, explicit=explicit)


def detect(
    env: InstallerEnvironment,
    layout: InstallLayout,
    system: SystemActions,
    *,
    tool_paths: dict[str, str] | None = None,
) -> Detected:
    """The checks screen's facts (nothing changes)."""

    detected = Detected(platform=env.platform, machine=platform_module.machine())
    frozen_roots: list[Path] = []
    if (
        env.windows
        and env.locations.local_app_data is not None
        and not layout.manifest_path.exists()
    ):
        programs = env.locations.local_app_data / "Programs"
        frozen_roots = [programs / "MP3 Cleaner", programs / "BeatNeat"]
    tasks: dict[str, Callable[[], Any]] = {
        **{
            f"tool:{tool.name}": _tool_finder(tool, env, (tool_paths or {}).get(tool.name))
            for tool in TOOLS
        },
        "package_manager": system.package_manager,
        "ai_apps": lambda: system.ai_apps().look_for_review(),
        "ai_app_access": lambda: library_choice(env.locations.database_path),
        "processes": partial(system.processes_under, [layout.versions]),
        "free": lambda: _free_bytes(layout.root),
    }
    if frozen_roots:
        tasks["frozen"] = partial(system.processes_under, frozen_roots)
    results: dict[str, Any] = {}
    process_error = ""
    with ThreadPoolExecutor(max_workers=6, thread_name_prefix="setup-detect") as pool:
        futures = {name: pool.submit(task) for name, task in tasks.items()}
        for name, future in futures.items():
            try:
                results[name] = future.result()
            except ProcessCheckError as exc:
                process_error = str(exc)
    for tool in TOOLS:
        detected.tools[tool.name] = results[f"tool:{tool.name}"]
    detected.package_manager = results["package_manager"]
    detected.ai_apps, detected.earlier_commands = results["ai_apps"]
    detected.ai_app_access = results["ai_app_access"]
    detected.free_bytes = results["free"]
    detected.database_exists = env.locations.database_path.is_file()
    if detected.package_manager and not detected.database_exists:
        for tool in TOOLS:
            package = tool.packages.get(detected.package_manager)
            if tool.minimum_version is not None and package and not detected.tools[tool.name].found:
                candidate = system.package_candidate_version(detected.package_manager, package)
                if candidate:
                    detected.package_versions[tool.name] = candidate
    try:
        detected.manifest = layout.read_manifest()
        if detected.manifest is None:
            layout.require_empty_root()
        elif (
            not layout.is_install_root()
            or layout.root != Path(detected.manifest.root)
            or layout.root.is_symlink()
            or layout.root.is_junction()
            or layout.marker.is_symlink()
            or layout.manifest_path.is_symlink()
        ):
            raise RuntimeError("Setup cannot verify this program folder.")
    except (RuntimeError, OSError) as exc:
        detected.rows.append(CheckRow("Existing installation", "fail", str(exc), blocking=True))
    rows = detected.rows
    system_name = {"win32": "Windows", "darwin": "macOS"}.get(env.platform, "Linux")
    supported = env.platform in {"win32", "darwin"} or env.platform.startswith("linux")
    rows.append(
        CheckRow(
            "Operating system",
            "pass" if env.platform == "win32" else ("warn" if supported else "fail"),
            f"{system_name} {platform_module.release()}"
            + ("" if env.platform == "win32" else " (Windows is the validated platform)"),
            blocking=not supported,
        )
    )
    rows.append(CheckRow("Python", "pass", f"{platform_module.python_version()} at {env.python}"))
    rows.append(
        CheckRow(
            "uv",
            "pass" if env.uv else "fail",
            str(env.uv) if env.uv else "not found: run install.ps1 or install.sh",
            blocking=env.uv is None,
        )
    )
    free = detected.free_bytes
    rows.append(
        CheckRow(
            "Free disk space",
            "pass" if free is None or free >= MIN_FREE_BYTES else "fail",
            "unknown" if free is None else f"{free / 1e9:.1f} GB free where it installs",
            blocking=free is not None and free < MIN_FREE_BYTES,
        )
    )
    writable = _writable(layout.root)
    rows.append(
        CheckRow(
            "Write access",
            "pass" if writable else "fail",
            str(layout.root),
            blocking=not writable,
        )
    )
    if detected.manifest is not None:
        rows.append(
            CheckRow(
                "Existing installation",
                "info",
                f"version folder {detected.manifest.active} (use update, repair or uninstall)",
            )
        )
    else:
        rows.append(CheckRow("Existing installation", "pass", "none"))
    if process_error:
        rows.append(CheckRow("Running programs", "fail", process_error, blocking=True))
    else:
        running = results["processes"]
        detected.running = sorted({program_label(p.command_line) for p in running})
        rows.append(
            CheckRow(
                "Running programs",
                "warn" if running else "pass",
                ", ".join(detected.running) if running else "none",
            )
        )
    if results.get("frozen"):
        rows.append(
            CheckRow(
                "The Windows installer copy is running",
                "fail",
                "Close that copy of BeatNeat and stop its automation server before continuing.",
                blocking=True,
            )
        )
    rows.append(
        CheckRow(
            "Your library data",
            "info" if detected.database_exists else "pass",
            "an existing database will be kept, backed up and upgraded"
            if detected.database_exists
            else "a new database will be created",
        )
    )
    for tool in TOOLS:
        status = detected.tools[tool.name]
        candidate_problem = package_candidate_problem(tool, detected)
        rows.append(
            CheckRow(
                tool.title,
                "pass"
                if status.usable
                else ("warn" if status.found or candidate_problem else "info"),
                f"{status.version} at {status.path}"
                if status.usable
                else (status.problem or candidate_problem or "not found"),
            )
        )
    return detected


def package_candidate_problem(tool: ToolSpec, detected: Detected) -> str | None:
    version = detected.package_versions.get(tool.name)
    minimum = tool.minimum_version
    if version is None or minimum is None:
        return None
    if tuple(map(int, version.split("."))) >= minimum:
        return None
    floor = ".".join(map(str, minimum))
    return f"{detected.package_manager} offers {version}; {floor} or newer is needed."


def unusable_tool_problem(status: ToolStatus | None) -> str | None:
    if status is None or not status.found or status.usable:
        return None
    return status.problem or "The existing copy cannot be used."


def plan_tools(options: InstallOptions, detected: Detected) -> dict[str, ToolPlan]:
    plans: dict[str, ToolPlan] = {}
    manager = detected.package_manager
    for tool in TOOLS:
        choice = options.tools.get(tool.name)
        action = choice.action if choice else "auto"
        status = detected.tools.get(tool.name)
        package = tool.packages.get(manager or "")
        if action == "skip" or (action == "auto" and detected.database_exists):
            plans[tool.name] = ToolPlan(tool.name, "skip")
        elif action == "path":
            if status is None or not status.usable:
                detail = status.problem if status else "The chosen copy could not be checked."
                raise AnswersError(f"{tool.title} cannot use that copy. {detail or ''}".strip())
            plans[tool.name] = ToolPlan(tool.name, "use", status.path)
        elif action in {"auto", "use_found"} and status is not None and status.usable:
            plans[tool.name] = ToolPlan(tool.name, "use", status.path)
        elif action == "archive":
            if options.program_route != "auto":
                route = options.program_route.replace("-", " ")
                raise AnswersError(f"{tool.title} cannot use an archive with {route}.")
            archive = program_archive(tool.name, detected.platform, detected.machine)
            if archive is None:
                raise AnswersError(no_archive_message(detected.platform))
            plans[tool.name] = ToolPlan(tool.name, "archive", archive=archive)
        elif action in {"auto", "install"} and (
            problem := unusable_tool_problem(status) or package_candidate_problem(tool, detected)
        ):
            if options.program_route == "auto" and program_archive(
                tool.name, detected.platform, detected.machine
            ):
                problem += " Choose the verified archive or point at a newer copy."
            plans[tool.name] = ToolPlan(tool.name, "skip", note=problem)
        elif (
            action in {"auto", "install"}
            and options.program_route != "link-only"
            and manager
            and package
        ):
            plans[tool.name] = ToolPlan(tool.name, "install", None, manager, package)
        else:
            reason = "no package manager" if not manager or not package else "not found"
            plans[tool.name] = ToolPlan(tool.name, "skip", note=reason)
    return plans


def _base_pythonw(env: InstallerEnvironment) -> Path:
    if env.windows:
        windowed = env.python.with_name("pythonw.exe")
        if windowed.is_file():
            return windowed
    return env.python


def _shortcut_name(system: SystemActions, folder: Path, name: str, root: Path, suffix: str) -> Path:
    """``folder/name+suffix``, or a distinct name when a shortcut that is not ours is there."""

    path = folder / f"{name}{suffix}"
    existing = system.read_shortcut(path) if path.exists() else None
    if path.exists() and (
        existing is None or str(root) not in existing.target + " ".join(existing.arguments)
    ):
        return folder / f"{name} (guided install){suffix}"
    return path


def shortcut_specs(
    env: InstallerEnvironment,
    layout: InstallLayout,
    system: SystemActions,
    options: InstallOptions,
    *,
    branded: bool,
) -> tuple[list[ShortcutSpec], ShortcutSpec | None]:
    """The shortcuts and the sign-in entry the options ask for."""

    locations = env.locations
    launcher = str(layout.bin / "launcher.py")
    windowed = str(_base_pythonw(env))
    home = str(locations.home)
    name = "BeatNeat" if branded else "MP3 Cleaner"
    command = "beatneat" if branded else "mp3-cleaner"
    startup_name = f"{name} automation server"
    title = f"{name} status" if options.show_icon_at_sign_in else startup_name
    description = (
        f"Shows {name} status when you sign in."
        if options.show_icon_at_sign_in
        else f"Starts {name}'s automation server when you sign in."
    )
    mode: tuple[str, ...] = ("server",)
    if options.show_icon_at_sign_in:
        mode = ("tray", "--start-server") if options.start_server_at_sign_in else ("tray",)
    startup_arguments = (launcher, *mode, "--port", str(options.server_port))
    specs: list[ShortcutSpec] = []
    startup: ShortcutSpec | None = None
    if (
        options.desktop
        and options.desktop_shortcut
        and env.platform != "darwin"
        and locations.desktop is not None
        and shortcut_folder_redirected(locations.desktop)
    ):
        raise AnswersError(
            f"The Desktop folder links elsewhere at {locations.desktop}. "
            "Turn off the desktop shortcut or choose another folder."
        )
    if env.windows:
        icon = str(layout.bin / (BEATNEAT_ICONS["win32"] if branded else "mp3-cleaner.ico"))
        if options.desktop and options.start_menu_shortcut and locations.start_menu is not None:
            folder = locations.start_menu / name
            specs.append(
                ShortcutSpec(
                    str(_shortcut_name(system, folder, name, layout.root, ".lnk")),
                    windowed,
                    (launcher, "desktop"),
                    home,
                    icon,
                    "Clean up your music library's tags, covers and names.",
                    name,
                    WINDOWS_APP_USER_MODEL_ID if branded else "",
                )
            )
            specs.append(
                ShortcutSpec(
                    str(folder / f"{name} setup.lnk"),
                    str(layout.bin / "beatneat-setup.cmd"),
                    (),
                    home,
                    icon,
                    f"Update, repair, roll back or uninstall {name}.",
                    f"{name} setup",
                )
            )
        if options.desktop and options.desktop_shortcut and locations.desktop is not None:
            specs.append(
                ShortcutSpec(
                    str(_shortcut_name(system, locations.desktop, name, layout.root, ".lnk")),
                    windowed,
                    (launcher, "desktop"),
                    home,
                    icon,
                    "Clean up your music library's tags, covers and names.",
                    name,
                    WINDOWS_APP_USER_MODEL_ID if branded else "",
                )
            )
        if options.has_sign_in and locations.startup is not None:
            startup = ShortcutSpec(
                str(locations.startup / f"{startup_name}.lnk"),
                windowed,
                startup_arguments,
                home,
                icon,
                description,
                title,
            )
        return specs, startup
    icon = str(layout.bin / (BEATNEAT_ICONS["posix"] if branded else "mp3-cleaner.svg"))
    python = str(env.python)
    if env.platform == "darwin":
        if options.desktop and options.start_menu_shortcut and locations.applications is not None:
            specs.append(
                ShortcutSpec(
                    str(locations.applications / f"{name}.command"),
                    python,
                    (launcher, "desktop"),
                    home,
                    "",
                    f"Start {name}",
                    name,
                )
            )
        if options.has_sign_in and locations.launch_agents is not None:
            startup = ShortcutSpec(
                str(locations.launch_agents / f"io.github.danthereaman.{command}.server.plist"),
                python,
                startup_arguments,
                home,
                "",
                title,
                title,
            )
        return specs, startup
    if options.desktop and options.start_menu_shortcut and locations.applications is not None:
        specs.append(
            ShortcutSpec(
                str(locations.applications / f"{command}.desktop"),
                python,
                (launcher, "desktop"),
                home,
                icon,
                "Clean up your music library's tags, covers and names.",
                name,
            )
        )
    if options.desktop and options.desktop_shortcut and locations.desktop is not None:
        specs.append(
            ShortcutSpec(
                str(locations.desktop / f"{command}.desktop"),
                python,
                (launcher, "desktop"),
                home,
                icon,
                "Clean up your music library's tags, covers and names.",
                name,
            )
        )
    if options.has_sign_in and locations.autostart is not None:
        startup = ShortcutSpec(
            str(locations.autostart / f"{command}-automation-server.desktop"),
            python,
            startup_arguments,
            home,
            icon,
            description,
            title,
        )
    return specs, startup


def mcp_command(env: InstallerEnvironment, layout: InstallLayout) -> list[str]:
    return [str(env.python), str(layout.bin / "launcher.py"), "mcp"]


def chosen_ai_apps(options: InstallOptions, detected: Detected) -> list[str] | None:
    """The AI apps that are connected after this setup; None when nobody chose."""

    if options.ai_apps is None and options.register_mcp:
        linked = [key for key, state in detected.ai_apps.items() if state == "connected"]
        return [key for key in APP if key == "claude_code" or key in linked]
    return options.ai_apps


def ai_app_changes(options: InstallOptions, detected: Detected) -> tuple[list[str], list[str]]:
    """The AI apps to connect and to disconnect (0.8.67). Without a choice, every app stays."""

    wanted = chosen_ai_apps(options, detected)
    if wanted is None:
        return [], []
    chosen = [key for key in APP if key in wanted]
    linked = [key for key, state in detected.ai_apps.items() if state == "connected"]
    return [key for key in chosen if key not in linked], [
        key for key in linked if key not in chosen
    ]


def ai_app_access(options: InstallOptions, detected: Detected) -> AiAppAccess:
    """What connected apps may do after this setup: the person's choice, else what it was."""

    chosen = options.ai_apps_may_apply
    if chosen is None:
        # Only the library upgrade can check for prior use, including past requests.
        return detected.ai_app_access
    linked = "connected" in detected.ai_apps.values()
    before = starting_point(detected.ai_app_access, connected=linked)
    kept = chosen and linked and before.why == "connected_before"
    return AiAppAccess(chosen, "connected_before" if kept else "chosen")


def ai_app_steps(
    env: InstallerEnvironment,
    layout: InstallLayout,
    options: InstallOptions,
    detected: Detected,
    version_id: str,
) -> list[Step]:
    connect, disconnect = ai_app_changes(options, detected)
    steps: list[Step] = []
    if options.ai_apps_may_apply is not None:
        access = ai_app_access(options, detected)
        steps.append(
            AiAppsMayApply(
                "Save what connected AI apps may do",
                {
                    "version_id": version_id,
                    "may_apply": access.may_apply,
                    "why": "connected_before" if access.why == "connected_before" else "chosen",
                },
            )
        )
    command = mcp_command(env, layout)
    steps += [
        AiAppConnect(f"Connect {APP[key].name}", {"app": key, "command": command})
        for key in connect
    ]
    steps += [AiAppDisconnect(f"Disconnect {APP[key].name}", {"app": key}) for key in disconnect]
    return steps


def settings_changes(options: InstallOptions, secrets: Secrets) -> dict[str, Any]:
    """The app settings the choices set (tool paths are added when the tools are known)."""

    changes: dict[str, Any] = {}
    if options.recovery_folder:
        changes["backup_directory"] = options.recovery_folder
    if options.online_lookups:
        changes["online_lookup_enabled"] = True
        changes["musicbrainz_enabled"] = True
        if secrets.get("acoustid") or packaged_application_key_state() == "built_in":
            changes["acoustid_enabled"] = True
    if options.musicbrainz_mirror_url:
        changes["musicbrainz_mirror_url"] = options.musicbrainz_mirror_url
    if options.plex_server_url:
        changes["plex_server_url"] = options.plex_server_url
    for spec in CREDENTIALS:
        if secrets.get(spec.name):
            changes[spec.setting] = spec.reference
    if secrets.get("plex"):
        changes["plex_enabled"] = True
    if options.speech:
        changes["content_speech_recognition"] = "local_whisper"
        changes["content_speech_model"] = options.speech_model
    return changes


@dataclass(slots=True)
class Plan:
    operation: str
    steps: list[Step]
    manifest: Manifest
    summary: list[tuple[str, str]] = field(default_factory=list)
    tools: dict[str, ToolPlan] = field(default_factory=dict)
    notes: dict[str, Any] = field(default_factory=dict)
    journal_dir: Path | None = None


def _icon_source(source: Path, platform: str) -> str:
    from beatneat.installer.launcher import source_package

    assets = source_package(source / "src") / "assets"
    branded = assets / BEATNEAT_ICONS["win32" if platform == "win32" else "posix"]
    if branded.is_file():
        return str(branded)
    return str(assets / ("mp3-cleaner.ico" if platform == "win32" else "mp3-cleaner.svg"))


def _validation(
    *,
    version_id: str,
    version: str,
    options: InstallOptions,
    tools: dict[str, str],
    shortcuts: list[ShortcutSpec],
    path_entry: str | None,
) -> dict[str, Any]:
    return ValidationPlan(
        version_id=version_id,
        version=version,
        desktop=options.desktop,
        speech=options.speech,
        speech_model=options.speech_model,
        speech_model_expected=options.speech and options.speech_model_download,
        tools=tools,
        shortcuts=[spec.to_json() for spec in shortcuts],
        path_entry=path_entry,
        recovery_folder=options.recovery_folder,
    ).to_json()


def backup_target(env: InstallerEnvironment, label: str) -> Path:
    """Where a database backup goes: beside the user data (kept by an uninstall)."""

    return (
        env.locations.token_directory
        / "setup-backups"
        / f"{utc_stamp()}-{label}"
        / ("inventory.sqlite3")
    )


def plan_install(
    env: InstallerEnvironment,
    layout: InstallLayout,
    system: SystemActions,
    options: InstallOptions,
    detected: Detected,
    *,
    source: Path,
    version: str,
    source_description: dict[str, str],
    secrets: Secrets,
) -> Plan:
    require_folder_support(env.locations, source, version)
    version_id = f"{version}-{utc_stamp()}"
    tools = plan_tools(options, detected)
    icon = _icon_source(source, env.platform)
    branded = Path(icon).name in BEATNEAT_ICONS.values()
    shortcuts, startup = shortcut_specs(env, layout, system, options, branded=branded)
    path_entry = str(layout.bin) if options.cli and options.add_to_path else None
    manifest = Manifest(
        root=str(layout.root),
        python=str(env.python),
        uv=str(env.uv) if env.uv else None,
        active=version_id,
        previous=None,
        versions={
            version_id: VersionRecord(
                version_id, version, utc_iso(), dict(source_description), options.extras()
            )
        },
        options=options.to_json(),
        tools={
            name: ToolRecord(
                name,
                path=plan.path,
                installed_by_setup=plan.action in {"install", "archive"},
                manager=plan.manager,
                package=plan.package,
                choice=plan.action,
            )
            for name, plan in tools.items()
        },
        shortcuts=[spec.to_json() for spec in shortcuts],
        startup=startup.to_json() if startup else None,
        path_entry=path_entry,
        data_dir=str(env.locations.app_data_dir),
        recovery_folder=options.recovery_folder,
        credentials=[spec.reference for spec in CREDENTIALS if secrets.get(spec.name)],
    )
    steps: list[Step] = [
        LayoutCreate("Create the install folder", {"root": str(layout.root)}),
        SourceStage(f"Copy BeatNeat {version}", {"version_id": version_id, "source": str(source)}),
        VenvCreate(
            "Install Python packages and selected add-ons"
            if options.extras()
            else "Install Python packages",
            {
                "version_id": version_id,
                "extras": options.extras(),
                "source_commit": source_description.get("commit"),
            },
        ),
        ValidateStaged(
            "Check the new version",
            {
                "version_id": version_id,
                "version": version,
                "desktop": options.desktop,
                "speech": options.speech,
                "speech_model": options.speech_model,
            },
        ),
    ]
    for name, tool_plan in tools.items():
        if tool_plan.action == "install":
            steps.append(
                ToolInstall(
                    f"Install {TOOLS_BY_NAME[name].title} ({tool_plan.package})",
                    {"tool": name, "manager": tool_plan.manager, "package": tool_plan.package},
                )
            )
        elif tool_plan.archive is not None:
            steps.append(
                ToolArchive(
                    f"Download {TOOLS_BY_NAME[name].title} ({tool_plan.archive.distributor})",
                    {
                        "tool": name,
                        "sha256": tool_plan.archive.sha256,
                        "slot": f"{name}-{uuid4().hex}",
                    },
                )
            )
    if detected.database_exists:
        steps.append(
            DatabaseBackup(
                "Back up your existing database",
                {
                    "version_id": version_id,
                    "target": str(backup_target(env, "before-install")),
                    "label": version_id,
                },
            )
        )
    steps += [
        LaunchersWrite(
            "Write the launchers",
            {"python": str(env.python), "icon": _icon_source(source, env.platform)},
        ),
        PointerSwitch("Make this version the active one", {"active": version_id}),
        DatabaseMigrate(
            "Open the database (created or upgraded)",
            {"version_id": version_id},
        ),
        SettingsApply(
            "Save the settings (tool paths and your choices)",
            {
                "version_id": version_id,
                "changes": settings_changes(options, secrets),
                "add_roots": list(options.library_folders),
            },
        ),
    ]
    items = [
        {"name": spec.name, "reference": spec.reference}
        for spec in CREDENTIALS
        if secrets.get(spec.name)
    ]
    if items:
        steps.append(
            CredentialsStore(
                "Store your credentials in the system's credential store",
                {"version_id": version_id, "items": items},
            )
        )
    if shortcuts:
        steps.append(
            ShortcutsCreate(
                "Create the shortcuts", {"shortcuts": [spec.to_json() for spec in shortcuts]}
            )
        )
    if startup is not None:
        steps.append(
            StartupCreate("Add the selected sign-in start", {"shortcuts": [startup.to_json()]})
        )
    if path_entry:
        steps.append(PathAdd("Put beatneat on your PATH", {"directory": path_entry}))
    steps += ai_app_steps(env, layout, options, detected, version_id)
    if options.speech and options.speech_model_download:
        steps.append(
            SpeechModel(
                f"Fetch the speech model ({options.speech_model})",
                {"version_id": version_id, "model": options.speech_model},
            )
        )
    steps += [
        ManifestWrite("Record the installation", {"operation": "install"}),
        Validate(
            "Validate the installation",
            _validation(
                version_id=version_id,
                version=version,
                options=options,
                tools={name: plan.path or "" for name, plan in tools.items() if plan.path},
                shortcuts=[*shortcuts, *([startup] if startup else [])],
                path_entry=path_entry,
            ),
        ),
    ]
    return Plan(
        "install",
        steps,
        manifest,
        tools=tools,
        notes={
            "version_id": version_id,
            "tools": {
                name: detected.tools[name]
                for name, plan in tools.items()
                if plan.action == "use" and plan.path and detected.tools.get(name) is not None
            },
        },
    )


def tools_from_manifest(manifest: Manifest, env: InstallerEnvironment) -> dict[str, ToolStatus]:
    return {
        name: ToolStatus(name, True, path=record.path, version=record.version)
        for name, record in manifest.tools.items()
        if record.path
    }


def validation_from_manifest(manifest: Manifest, version_id: str, version: str) -> dict[str, Any]:
    options = InstallOptions()
    data = dict(manifest.options)
    options.desktop = bool(data.get("desktop", True))
    options.set_extras(manifest.versions[version_id].extras)
    options.speech_model = str(data.get("speech_model", "large-v3"))
    options.speech_model_download = bool(data.get("speech_model_download", False))
    options.recovery_folder = manifest.recovery_folder
    shortcuts = [ShortcutSpec.from_json(item) for item in manifest.shortcuts]
    if manifest.startup:
        shortcuts.append(ShortcutSpec.from_json(manifest.startup))
    return _validation(
        version_id=version_id,
        version=version,
        options=options,
        tools={name: record.path for name, record in manifest.tools.items() if record.path},
        shortcuts=shortcuts,
        path_entry=manifest.path_entry,
    )


def plan_update(
    env: InstallerEnvironment,
    layout: InstallLayout,
    manifest: Manifest,
    *,
    source: Path,
    version: str,
    source_description: dict[str, str],
    update_tools: bool = False,
    allow_downgrade: bool = False,
    extras: list[str] | None = None,
    modifying: bool = False,
    system: SystemActions | None = None,
) -> Plan:
    current = manifest.active
    if current is None or current not in manifest.versions:
        raise ValueError("the manifest names no active version; run repair first")
    require_folder_support(env.locations, source, version)
    current_version = manifest.versions[current].version
    if version_key(version) < version_key(current_version) and not allow_downgrade:
        raise ValueError(
            f"{version} is older than the installed {current_version} (use rollback, or "
            "--allow-downgrade)"
        )
    operation = "modify" if modifying else "update"
    version_id = f"{version}-{utc_stamp()}"
    if modifying:
        version_id += f"-addons-{uuid4().hex[:8]}"
    options = dict(manifest.options)
    extras = addon_keys(manifest.versions[current].extras if extras is None else extras)
    options.update(addons=extras, speech="speech" in extras)
    new_manifest = manifest.copy()
    new_manifest.previous = current
    new_manifest.data_dir = str(env.locations.app_data_dir)
    new_manifest.active = version_id
    new_manifest.options = options
    new_manifest.versions[version_id] = VersionRecord(
        version_id, version, utc_iso(), dict(source_description), extras
    )
    icon = _icon_source(source, env.platform)
    changed: list[str] = []
    registration_steps: list[Step] = []
    pause: list[Step] = []
    if not modifying and system is not None and Path(icon).name in BEATNEAT_ICONS.values():
        existing = [*manifest.shortcuts, *([manifest.startup] if manifest.startup else [])]
        old_names = any("beatneat" not in Path(entry["path"]).name.lower() for entry in existing)
        registration_steps = _name_registration_steps(
            env,
            layout,
            system,
            manifest,
            new_manifest,
            branded=True,
            changed=changed,
            source_branded=not old_names,
        )
        pause = [step for step in registration_steps if isinstance(step, StartupRemove)]
        registration_steps = [
            step for step in registration_steps if not isinstance(step, StartupRemove)
        ]
    steps: list[Step] = [
        *pause,
        DesktopClose("Close BeatNeat's windows", {"wait": 60}),
        ServerDrain("Drain the automation server", {"version_id": current, "operation": operation}),
    ]
    if modifying:
        steps.reverse()
    if not modifying:
        steps.append(
            DatabaseBackup(
                "Back up the database",
                {
                    "version_id": current,
                    "target": str(backup_target(env, f"before-{version}")),
                    "label": current,
                },
            )
        )
    steps += [
        SourceStage(f"Copy BeatNeat {version}", {"version_id": version_id, "source": str(source)}),
        VenvCreate(
            "Install its Python packages",
            {
                "version_id": version_id,
                "extras": extras,
                "source_commit": source_description.get("commit"),
            },
        ),
        ValidateStaged(
            "Check the new version before switching",
            {
                "version_id": version_id,
                "version": version,
                "desktop": bool(options.get("desktop", True)),
                "speech": bool(options.get("speech", False)),
                "speech_model": options.get("speech_model", "large-v3"),
            },
        ),
    ]
    if update_tools and recorded_program_route(manifest.options) != "link-only":
        for name, record in manifest.tools.items():
            if record.installed_by_setup and record.manager and record.package:
                steps.append(
                    ToolUpgrade(
                        f"Update {TOOLS_BY_NAME[name].title}",
                        {"tool": name, "manager": record.manager, "package": record.package},
                    )
                )
    steps += [
        LaunchersWrite(
            "Update the launchers",
            {"python": str(env.python), "icon": icon},
        ),
        PointerSwitch(f"Switch to {version}", {"active": version_id, "previous": current}),
    ]
    if not modifying:
        steps += [
            DatabaseMigrate(
                "Upgrade the database (first start of the new version)",
                {"version_id": version_id},
            ),
            SettingsApply(
                "Check the recorded tool paths",
                {"version_id": version_id, "changes": {}, "add_roots": []},
            ),
        ]
    steps += registration_steps
    if not env.windows and manifest.path_entry and Path(icon).name in BEATNEAT_ICONS.values():
        steps.append(
            PathAdd("Check the beatneat command on PATH", {"directory": manifest.path_entry})
        )
    steps += [
        ManifestWrite(f"Record the {operation}", {"operation": operation}),
        Validate(
            "Validate the update",
            validation_from_manifest(new_manifest, version_id, version),
        ),
    ]
    return Plan(
        operation,
        steps,
        new_manifest,
        notes={
            "version_id": version_id,
            "tools": tools_from_manifest(manifest, env),
            "changed_shortcuts": changed,
        },
    )


def plan_modify(
    env: InstallerEnvironment, layout: InstallLayout, manifest: Manifest, *, extras: list[str]
) -> Plan:
    active = manifest.active
    if active is None or active not in manifest.versions:
        raise ValueError("the manifest names no active version; run repair first")
    record = manifest.versions[active]
    source = layout.version_dir(active)
    env.guard(source)
    if not source.is_dir() or source.is_symlink() or source.is_junction():
        raise ValueError("the active source folder is unavailable; run repair first")
    return plan_update(
        env,
        layout,
        manifest,
        source=source,
        version=record.version,
        source_description=record.source,
        extras=extras,
        modifying=True,
    )


def _shortcut_registration_steps(
    system: SystemActions,
    manifest: Manifest,
    target: Manifest,
    shortcuts: list[ShortcutSpec],
    startup: ShortcutSpec | None,
) -> list[Step]:
    current = {item["path"]: ShortcutSpec.from_json(item) for item in manifest.shortcuts}
    wanted = {spec.path: spec for spec in shortcuts}
    target.shortcuts = [spec.to_json() for spec in shortcuts]
    remove = [spec.to_json() for path, spec in current.items() if wanted.get(path) != spec]
    create = [spec.to_json() for path, spec in wanted.items() if current.get(path) != spec]
    target.startup = startup.to_json() if startup is not None else None
    if target.startup is None:
        target.startup_digest = ""
    steps: list[Step] = []
    if remove:
        steps.append(ShortcutsRemove("Remove selected setup shortcuts", {"shortcuts": remove}))
    if create:
        for item in create:
            candidate = Path(str(item["path"]))
            expected = current.get(str(item["path"]))
            bound = system.read_shortcut(candidate) if candidate.exists() else None
            if candidate.exists() and (
                expected is None
                or bound is None
                or (bound.target, bound.arguments) != (expected.target, expected.arguments)
            ):
                raise AnswersError("An existing shortcut occupies a setup destination.")
        steps.append(ShortcutsCreate("Create selected setup shortcuts", {"shortcuts": create}))
    if manifest.startup != target.startup:
        if manifest.startup is not None:
            steps.append(
                StartupRemove(
                    "Remove the setup sign-in entry",
                    {"shortcuts": [manifest.startup], "digest": manifest.startup_digest},
                )
            )
        if target.startup is not None:
            candidate = Path(str(target.startup["path"]))
            if candidate.exists():
                expected = ShortcutSpec.from_json(manifest.startup) if manifest.startup else None
                bound = system.read_shortcut(candidate)
                if (
                    expected is None
                    or bound is None
                    or (bound.target, bound.arguments) != (expected.target, expected.arguments)
                ):
                    raise AnswersError("An existing sign-in entry occupies the setup destination.")
            steps.append(
                StartupCreate("Add the setup sign-in entry", {"shortcuts": [target.startup]})
            )
    return steps


def _name_registration_steps(
    env: InstallerEnvironment,
    layout: InstallLayout,
    system: SystemActions,
    manifest: Manifest,
    target: Manifest,
    *,
    branded: bool,
    changed: list[str],
    source_branded: bool | None = None,
) -> list[Step]:
    # Only rename the entries this installation already manages. In particular,
    # never infer a sign-in opt-in from a default option or an untracked file.
    options = manifest.options
    selected = InstallOptions(
        desktop=bool(manifest.shortcuts),
        start_menu_shortcut=bool(options.get("start_menu_shortcut", True)),
        desktop_shortcut=bool(options.get("desktop_shortcut", True)),
        show_icon_at_sign_in=bool(manifest.startup) and options.get("show_icon_at_sign_in") is True,
        start_server_at_sign_in=bool(manifest.startup)
        and options.get("start_server_at_sign_in", True) is True,
        server_port=int(options.get("server_port", InstallOptions().server_port)),
    )
    old, old_start = shortcut_specs(
        env,
        layout,
        system,
        selected,
        branded=not branded if source_branded is None else source_branded,
    )
    new, new_start = shortcut_specs(env, layout, system, selected, branded=branded)

    # Match each recorded entry to its role, including the alternate Windows
    # name used beside the native app. Never follow a path supplied by a manifest.
    def candidates(spec: ShortcutSpec) -> set[Path]:
        path = Path(spec.path)
        paths = {path}
        if env.windows and spec.arguments == (str(layout.bin / "launcher.py"), "desktop"):
            base = path.stem.removesuffix(" (guided install)")
            paths.update(
                path.with_name(f"{base}{suffix}.lnk") for suffix in ("", " (guided install)")
            )
        return paths

    managed = manifest.copy()
    managed.shortcuts = []
    managed.startup = None
    wanted: list[ShortcutSpec] = []
    pairs = list(zip(old, new, strict=True))
    if old_start and new_start:
        pairs.append((old_start, new_start))
    startup = None
    for entry in [*manifest.shortcuts, *([manifest.startup] if manifest.startup else [])]:
        path = Path(entry["path"])
        match = next((pair for pair in pairs if path in candidates(pair[0])), None)
        if match is None:
            raise AnswersError(
                "The setup shortcuts have changed. Check the shortcut choices in setup."
            )
        pairs.remove(match)
        previous, replacement = match
        expected = (previous.target, previous.arguments)
        if (
            env.windows
            and Path(previous.path).name == "MP3 Cleaner setup.lnk"
            and entry["target"] == str(layout.bin / "mp3-cleaner-setup.cmd")
        ):
            # The name on the old shortcut and the command it starts changed separately.
            expected = (entry["target"], previous.arguments)
        if (entry["target"], tuple(entry["arguments"])) != expected:
            raise AnswersError("A shortcut no longer starts this installation. Check it in setup.")
        if not path.exists() and not path.is_symlink():
            continue
        actual = None if path.is_symlink() or path.is_junction() else system.read_shortcut(path)
        if actual is None or (actual.target, actual.arguments) != expected:
            changed.append(str(path))
            continue
        if previous is old_start:
            managed.startup = entry
            startup = replacement
        else:
            managed.shortcuts.append(entry)
            wanted.append(replacement)
    return _shortcut_registration_steps(system, managed, target, wanted, startup)


def plan_guided_names(
    env: InstallerEnvironment, layout: InstallLayout, system: SystemActions, manifest: Manifest
) -> Plan:
    """Give an active guided installation its new entry names without changing its options."""
    if not manifest.active or manifest.active not in manifest.versions:
        raise AnswersError("Setup cannot verify the active version.")
    icon = _icon_source(layout.version_dir(manifest.active), env.platform)
    if Path(icon).name not in BEATNEAT_ICONS.values():
        raise AnswersError("The active version does not include the new shortcuts.")
    target = manifest.copy()
    changed: list[str] = []
    entries = [*manifest.shortcuts, *([manifest.startup] if manifest.startup else [])]
    registrations = []
    if any("beatneat" not in Path(entry["path"]).name.lower() for entry in entries):
        registrations = _name_registration_steps(
            env, layout, system, manifest, target, branded=True, changed=changed
        )
    steps: list[Step] = [
        LaunchersWrite("Prepare the launchers", {"python": str(env.python), "icon": icon})
    ]
    if manifest.path_entry:
        steps.append(PathAdd("Add the BeatNeat command", {"directory": str(layout.bin)}))
    steps.extend(registrations)
    steps.append(ManifestWrite("Record the new names", {"operation": "rename"}))
    if env.windows:
        steps.append(
            ValidateWindowsCommand(
                "Check the BeatNeat command",
                {
                    "version_id": manifest.active,
                    "version": manifest.versions[manifest.active].version,
                },
            )
        )
    return Plan("rename", steps, target, notes={"changed_shortcuts": changed})


def plan_sign_in(
    env: InstallerEnvironment,
    layout: InstallLayout,
    system: SystemActions,
    manifest: Manifest,
    options: InstallOptions,
) -> Plan:
    """Settings reviews only sign-in. Preserve PATH, other shortcuts and app connections."""
    options.validate()
    target = manifest.copy()
    values = options.to_json()
    for key in ("use_server", "show_icon_at_sign_in", "start_server_at_sign_in", "server_port"):
        target.options[key] = values[key]
    _, startup = shortcut_specs(env, layout, system, options, branded=True)
    if options.has_sign_in and startup is None:
        raise AnswersError("This account has no sign-in folder. Check your desktop settings.")
    existing = [ShortcutSpec.from_json(item) for item in manifest.shortcuts]
    steps = _shortcut_registration_steps(system, manifest, target, existing, startup)
    target.shortcuts = manifest.shortcuts.copy()
    if startup and manifest.startup == target.startup:
        steps.append(
            StartupCreate(
                "Check or repair the sign-in start",
                {"shortcuts": [startup.to_json()], "repair": True},
            )
        )
    steps.append(ManifestWrite("Save the sign-in choices", {"operation": "shortcuts"}))
    return Plan("shortcuts", steps, target)


def plan_shortcuts(
    env: InstallerEnvironment,
    layout: InstallLayout,
    system: SystemActions,
    manifest: Manifest,
    options: InstallOptions,
) -> Plan:
    """Review changes to this installation's owned shortcuts and registrations."""
    target = manifest.copy()
    values = options.to_json()
    target.options.update({key: values[key] for key in SHORTCUT_SETTINGS})
    branded = any((layout.bin / icon).is_file() for icon in BEATNEAT_ICONS.values())
    shortcuts, startup = shortcut_specs(env, layout, system, options, branded=branded)
    steps = _shortcut_registration_steps(system, manifest, target, shortcuts, startup)
    if options.cli and options.add_to_path and manifest.path_entry is None:
        if not system.path_contains(layout.bin):
            target.path_entry = str(layout.bin)
            steps.append(PathAdd("Add the command to PATH", {"directory": str(layout.bin)}))
    elif (not options.cli or not options.add_to_path) and manifest.path_entry == str(layout.bin):
        target.path_entry = None
        steps.append(PathRemove("Remove setup's PATH entry", {"directory": str(layout.bin)}))
    if steps or target.options != manifest.options:
        steps.append(ManifestWrite("Save the setup preferences", {"operation": "shortcuts"}))
    return Plan("shortcuts", steps, target)


def plan_repair(
    env: InstallerEnvironment,
    layout: InstallLayout,
    manifest: Manifest,
    *,
    resync: bool,
    system: SystemActions | None = None,
) -> Plan:
    active = manifest.active
    if active is None or active not in manifest.versions:
        raise ValueError("the manifest names no active version")
    record = manifest.versions[active]
    source = layout.version_dir(active)
    steps: list[Step] = [RepairCheck("Check that BeatNeat is closed")]
    if resync:
        steps.append(
            VenvResync(
                "Reinstall the Python packages",
                {
                    "version_id": active,
                    "extras": record.extras,
                    "source_commit": record.source.get("commit"),
                },
            )
        )
    steps.append(
        LaunchersWrite(
            "Rewrite the launchers",
            {"python": str(env.python), "icon": _icon_source(source, env.platform)},
        )
    )
    steps.append(
        PointerSwitch(
            "Point at the active version", {"active": active, "previous": manifest.previous}
        )
    )
    manifest = manifest.copy()
    menu = env.locations.start_menu
    if env.windows and menu:
        # A repair can precede the optional shortcut rename. Update only our
        # exact old setup link and verify it again before removing it.
        for index, entry in enumerate(manifest.shortcuts):
            if (
                Path(entry["path"]) == menu / "MP3 Cleaner" / "MP3 Cleaner setup.lnk"
                and entry["target"] == str(layout.bin / "mp3-cleaner-setup.cmd")
                and not entry["arguments"]
            ):
                steps.append(ShortcutsRemove("Update the setup command", {"shortcuts": [entry]}))
                manifest.shortcuts[index] = {
                    **entry,
                    "target": str(layout.bin / "beatneat-setup.cmd"),
                }
    if manifest.shortcuts:
        steps.append(ShortcutsCreate("Recreate the shortcuts", {"shortcuts": manifest.shortcuts}))
    if manifest.startup:
        steps.append(
            StartupCreate(
                "Recreate the sign-in start", {"shortcuts": [manifest.startup], "repair": True}
            )
        )
    if manifest.path_entry:
        steps.append(PathAdd("Put beatneat on your PATH", {"directory": manifest.path_entry}))
    if system is not None:
        # The apps that start this installation start it again after a moved Python, too.
        steps += [
            AiAppConnect(
                f"Connect {APP[key].name} again",
                {"app": key, "command": mcp_command(env, layout), "this_installation": True},
            )
            for key in system.ai_apps().connected_to(layout.root)
        ]
    steps += [
        DatabaseMigrate("Open the database", {"version_id": active}),
        SettingsApply(
            "Record the tool paths again", {"version_id": active, "changes": {}, "add_roots": []}
        ),
        ManifestWrite("Record the repair", {"operation": "repair"}),
        Validate("Validate", validation_from_manifest(manifest, active, record.version)),
    ]
    return Plan("repair", steps, manifest.copy(), notes={"version_id": active})


def plan_rollback(
    env: InstallerEnvironment,
    layout: InstallLayout,
    manifest: Manifest,
    *,
    restore_database: bool,
    system: SystemActions | None = None,
) -> Plan:
    active, previous = manifest.active, manifest.previous
    if not active or not previous or previous not in manifest.versions:
        raise ValueError("there is no previous version to roll back to")
    if not layout.venv_python(previous, env.platform).is_file():
        raise ValueError(f"the previous version {previous} is no longer complete")
    record = manifest.versions[previous]
    require_folder_support(env.locations, layout.version_dir(previous), record.version)
    new_manifest = manifest.copy()
    new_manifest.data_dir = str(env.locations.app_data_dir)
    new_manifest.active, new_manifest.previous = previous, active
    icon = _icon_source(layout.version_dir(previous), env.platform)
    branded = Path(icon).name in BEATNEAT_ICONS.values()
    entries = [*manifest.shortcuts, *([manifest.startup] if manifest.startup else [])]
    changed: list[str] = []
    restore_entries: list[Step] = []
    if entries:
        restore_entries = _name_registration_steps(
            env,
            layout,
            system or system_actions_for(env),
            manifest,
            new_manifest,
            branded=branded,
            changed=changed,
            source_branded="beatneat" in Path(entries[0]["path"]).name.lower(),
        )
    steps: list[Step] = [
        DesktopClose("Close BeatNeat's windows", {"wait": 60}),
        ServerDrain("Drain the automation server", {"version_id": active, "operation": "rollback"}),
    ]
    backup = next(
        (
            item
            for item in reversed(manifest.database_backups)
            if item.get("before") == previous and item.get("path")
        ),
        None,
    )
    if restore_database and backup is not None:
        steps += [
            DatabaseBackup(
                "Back up the current database first",
                {
                    "version_id": active,
                    "target": str(backup_target(env, f"before-rollback-to-{record.version}")),
                    "label": active,
                },
            ),
            DatabaseRestore(
                "Restore the database from before the update",
                {"backup": backup},
            ),
        ]
    steps += [
        ValidateStaged(
            f"Check {record.version} before switching",
            {
                "version_id": previous,
                "version": record.version,
                "desktop": bool(manifest.options.get("desktop", True)),
                "speech": "speech" in record.extras,
                "speech_model": manifest.options.get("speech_model", "large-v3"),
            },
        ),
        LaunchersWrite("Restore the launchers", {"python": str(env.python), "icon": icon}),
        PointerSwitch(f"Switch back to {record.version}", {"active": previous, "previous": active}),
        *restore_entries,
        *(
            [PathAdd("Check the beatneat command on PATH", {"directory": manifest.path_entry})]
            if manifest.path_entry and not env.windows
            else []
        ),
        ManifestWrite("Record the rollback", {"operation": "rollback"}),
        Validate("Validate", validation_from_manifest(new_manifest, previous, record.version)),
    ]
    return Plan(
        "rollback",
        steps,
        new_manifest,
        notes={
            "version_id": previous,
            "tools": tools_from_manifest(manifest, env),
            "backup": None,
            "changed_shortcuts": changed,
        },
    )


def user_data_items(
    env: InstallerEnvironment, recovery_folder: str | None
) -> tuple[list[Path], list[Path]]:
    """The user-data folders an uninstall may move to the Recycle Bin, and the ones it keeps
    because the recovery folder is inside them (the recovery folder is never touched)."""

    recovery = Path(os.path.abspath(recovery_folder)) if recovery_folder else None
    remove: list[Path] = []
    keep: list[Path] = []
    for root in env.locations.app_data_roots:
        if not root.exists():
            continue
        if recovery is not None and _contains(root, recovery):
            for child in sorted(root.iterdir()):
                if _contains(child, recovery) or child == recovery:
                    keep.append(child)
                else:
                    remove.append(child)
        elif recovery is not None and _contains(recovery, root):
            keep.append(root)
        else:
            remove.append(root)
    return remove, keep


def _contains(folder: Path, path: Path) -> bool:
    try:
        Path(os.path.abspath(path)).relative_to(Path(os.path.abspath(folder)))
    except ValueError:
        return False
    return True


def plan_uninstall(
    env: InstallerEnvironment,
    layout: InstallLayout,
    manifest: Manifest,
    *,
    system: SystemActions,
    remove_user_data: bool,
) -> Plan:
    check_program_folder(layout.root, env.locations, manifest)
    stamp = utc_stamp()
    hold_parent = layout.root.parent
    journal_dir = hold_parent / ".mp3-cleaner-setup-journal"
    steps: list[Step] = [
        DesktopClose("Close BeatNeat's windows", {"wait": 60}),
    ]
    if manifest.active:
        steps.append(
            ServerDrain(
                "Stop the automation server",
                {"version_id": manifest.active, "operation": "uninstall"},
            )
        )
    steps += [
        AiAppDisconnect(f"Disconnect {APP[key].name}", {"app": key, "this_installation": True})
        for key in system.ai_apps().connected_to(layout.root)
    ]
    if manifest.startup:
        steps.append(
            StartupRemove(
                "Remove the sign-in start",
                {"shortcuts": [manifest.startup], "digest": manifest.startup_digest},
            )
        )
    if manifest.shortcuts:
        steps.append(ShortcutsRemove("Remove the shortcuts", {"shortcuts": manifest.shortcuts}))
    if manifest.path_entry:
        steps.append(
            PathRemove(
                "Take both BeatNeat commands off your PATH", {"directory": manifest.path_entry}
            )
        )
    held_data: list[str] = []
    kept: list[Path] = []
    if remove_user_data:
        remove, kept = user_data_items(env, manifest.recovery_folder)
        for index, item in enumerate(remove):
            hold = item.parent / f".mp3-cleaner-removed-{stamp}-{index}"
            held_data.append(str(hold))
            steps.append(FolderHold(f"Set aside {item}", {"source": str(item), "hold": str(hold)}))
    program_hold = hold_parent / f".mp3-cleaner-removing-{stamp}"
    steps.append(
        FolderHold(
            "Set aside the program files",
            {"source": str(layout.root), "hold": str(program_hold), "program": True},
        )
    )
    return Plan(
        "uninstall",
        steps,
        manifest.copy(),
        notes={
            "program_hold": str(program_hold),
            "held_data": held_data,
            "kept_data": [str(path) for path in kept],
        },
        journal_dir=journal_dir,
    )


__all__ = [
    "CheckRow",
    "Detected",
    "Plan",
    "ToolPlan",
    "backup_target",
    "detect",
    "mcp_command",
    "plan_guided_names",
    "plan_install",
    "plan_repair",
    "plan_rollback",
    "plan_tools",
    "plan_uninstall",
    "plan_update",
    "settings_changes",
    "shortcut_specs",
    "tools_from_manifest",
    "user_data_items",
    "validation_from_manifest",
]
