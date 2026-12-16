"""System actions: shortcuts, the user's PATH, Claude Code's MCP list, package managers, the
Recycle Bin, running processes and the plugin sandbox.

Two implementations share one interface. :class:`RealSystemActions` performs them (PowerShell's
``WScript.Shell`` for a Windows shortcut, ``HKCU\\Environment`` for the PATH, ``claude mcp`` for
the AI apps, winget, apt, dnf, pacman or brew for a tool, ``SHFileOperationW`` with
undo for the Recycle Bin, ``DeleteAppContainerProfile`` for the plugin sandbox's profiles,
``application/plugin_sandbox_cleanup``). :class:`SandboxSystemActions` (the tests) writes each
of them as a record inside the sandbox instead, and never starts a package manager, ``claude``
or PowerShell, nor reads or deletes an AppContainer profile.

Text shortcuts (a Linux ``.desktop`` entry, a macOS ``.command`` or launch agent) are plain
files in the folders :class:`~beatneat.installer.environment.Locations` names, so both
implementations write them the same way.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Final, Protocol

from beatneat.installer.ai_apps import AiApps, Runner
from beatneat.installer.environment import (
    CommandResult,
    InstallerEnvironment,
    is_within,
    real_locations,
)
from beatneat.installer.logs import utc_stamp
from beatneat.installer.user_commands import change_commands, commands_present

# The plugin sandbox's AppContainer profiles (application/plugin_sandbox_windows.PROFILE_NAME):
# this name and one per plugin, "<name>.<digest>".
PLUGIN_PROFILE_NAME: Final = "MP3Cleaner.PluginHost"
_POWERSHELL: Final = Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / (
    r"System32\WindowsPowerShell\v1.0\powershell.exe"
)
# Package-manager command lines (``sudo`` is added on Linux when not running as root).
_MANAGERS: Final = ("winget", "apt", "dnf", "pacman", "brew")


@dataclass(frozen=True, slots=True)
class ShortcutSpec:
    """A shortcut file and what it starts."""

    path: str
    target: str
    arguments: tuple[str, ...] = ()
    working_dir: str = ""
    icon: str = ""
    description: str = ""
    name: str = "BeatNeat"
    app_user_model_id: str = ""

    def to_json(self) -> dict[str, object]:
        data = asdict(self)
        data["arguments"] = list(self.arguments)
        return data

    @classmethod
    def from_json(cls, data: dict[str, object]) -> ShortcutSpec:
        arguments = data.get("arguments", ())
        return cls(
            path=str(data["path"]),
            target=str(data["target"]),
            arguments=tuple(str(item) for item in arguments)
            if isinstance(arguments, (list, tuple))
            else (),
            working_dir=str(data.get("working_dir", "")),
            icon=str(data.get("icon", "")),
            description=str(data.get("description", "")),
            name=str(data.get("name", "MP3 Cleaner")),
            app_user_model_id=str(data.get("app_user_model_id", "")),
        )


@dataclass(frozen=True, slots=True)
class ProcessInfo:
    pid: int
    executable: str
    command_line: str
    parent: int | None = None


def _ai_apps(
    env: InstallerEnvironment,
    run: Runner,
    which: Callable[[str], str | None],
    *,
    environ: Mapping[str, str] | None = None,
) -> AiApps:
    places = env.locations
    return AiApps(
        home=places.home,
        roaming=places.roaming_app_data or places.home / "AppData" / "Roaming",
        local=places.local_app_data,
        platform=env.platform,
        run=run,
        which=which,
        environ=environ,
    )


class SystemActions(Protocol):
    def create_shortcut(self, spec: ShortcutSpec) -> None: ...

    def read_shortcut(self, path: Path) -> ShortcutSpec | None: ...

    def path_contains(self, directory: Path) -> bool: ...

    def add_to_path(self, directory: Path) -> bool: ...

    def remove_from_path(self, directory: Path) -> bool: ...

    def ai_apps(self) -> AiApps: ...

    def package_manager(self) -> str | None: ...

    def package_candidate_version(self, manager: str, package: str) -> str | None: ...

    def package_is_installed(self, manager: str, package: str) -> bool | None: ...

    def package_command(self, manager: str, action: str, package: str) -> CommandResult: ...

    def recycle(self, path: Path) -> None: ...

    def processes_under(self, roots: Sequence[Path]) -> list[ProcessInfo]: ...

    def request_close(self, pid: int) -> bool: ...

    def plugin_sandbox_profiles(self) -> list[str]: ...

    def remove_plugin_sandbox(self, runtime_folder: Path) -> dict[str, object]: ...


def desktop_entry(spec: ShortcutSpec) -> str:
    """A freedesktop ``.desktop`` entry for ``spec``."""

    def quote(value: str) -> str:
        if any(ch in value for ch in ' "\\$`'):
            escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$")
            return f'"{escaped}"'
        return value

    exec_line = " ".join(quote(part) for part in (spec.target, *spec.arguments))
    lines = [
        "[Desktop Entry]",
        "Type=Application",
        f"Name={spec.name}",
        f"Comment={spec.description}",
        f"Exec={exec_line}",
        "Terminal=false",
        "Categories=AudioVideo;Audio;",
        "X-MP3-Cleaner-Setup=1",
    ]
    if spec.icon:
        lines.append(f"Icon={spec.icon}")
    if spec.working_dir:
        lines.append(f"Path={spec.working_dir}")
    return "\n".join(lines) + "\n"


def launch_agent(spec: ShortcutSpec, label: str) -> str:
    """A macOS launch agent that starts ``spec`` at sign-in (per user; never a daemon)."""

    from xml.sax.saxutils import escape  # nosec B406 # escapes output; parses nothing

    arguments = "".join(
        f"    <string>{escape(part)}</string>\n" for part in (spec.target, *spec.arguments)
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
        '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
        '<plist version="1.0">\n<dict>\n'
        f"  <key>Label</key>\n  <string>{escape(label)}</string>\n"
        f"  <key>ProgramArguments</key>\n  <array>\n{arguments}  </array>\n"
        "  <key>RunAtLoad</key>\n  <true/>\n"
        "</dict>\n</plist>\n"
    )


def _text_shortcut_content(spec: ShortcutSpec) -> str:
    path = Path(spec.path)
    if path.suffix == ".desktop":
        return desktop_entry(spec)
    if path.suffix == ".plist":
        return launch_agent(spec, path.stem)
    command = shlex.join((spec.target, *spec.arguments))
    return f"#!/bin/sh\n# BeatNeat setup: {spec.description}\nexec {command}\n"


def write_text_shortcut(spec: ShortcutSpec) -> None:
    """A ``.desktop``, ``.command`` or ``.plist`` shortcut (any platform, plain text)."""
    path = Path(spec.path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_text_shortcut_content(spec), encoding="utf-8")
    if path.suffix in {".desktop", ".command"}:
        path.chmod(0o755)
    sidecar = _sidecar(path)
    sidecar.write_text(json.dumps(spec.to_json(), indent=2), encoding="utf-8")


def _shortcut_content_matches(path: Path, spec: ShortcutSpec) -> bool:
    actual = path.read_text(encoding="utf-8")
    expected = _text_shortcut_content(spec)
    if actual == expected:
        return True
    return path.name == "MP3 Cleaner.command" and actual == expected.replace(
        "# BeatNeat setup:", "# MP3 Cleaner setup:", 1
    )


def read_text_shortcut(path: Path) -> ShortcutSpec | None:
    sidecar = _sidecar(path)
    if not path.is_file() or not sidecar.is_file():
        return None
    try:
        data = json.loads(sidecar.read_text(encoding="utf-8"))
        spec = ShortcutSpec.from_json(data) if isinstance(data, dict) else None
        if spec is not None and spec.path == str(path) and _shortcut_content_matches(path, spec):
            return spec
    except (KeyError, OSError, ValueError):
        return None
    return None


def _sidecar(path: Path) -> Path:
    """Where a text shortcut's description is kept (validation reads it back)."""

    return path.with_name(f".{path.name}.mp3-cleaner-setup.json")


def shortcut_folder_redirected(folder: Path) -> bool:
    """Cloud file placeholders also carry the reparse flag. Only reject actual links."""
    return folder.is_symlink() or folder.is_junction()


def shortcut_sidecar(path: Path) -> Path:
    """Where a text shortcut's description is kept: a step that removes or replaces a shortcut
    saves and restores it with the shortcut, or validation no longer recognises the shortcut."""

    return _sidecar(path)


def remove_shortcut_file(path: Path) -> bool:
    removed = False
    for candidate in (path, _sidecar(path)):
        try:
            candidate.unlink()
            removed = True
        except FileNotFoundError:
            continue
    return removed


class RealSystemActions:
    """The system actions, performed."""

    def __init__(self, env: InstallerEnvironment) -> None:
        self.env = env

    # Shortcuts -------------------------------------------------------------------------------

    def create_shortcut(self, spec: ShortcutSpec) -> None:
        if Path(spec.path).suffix.lower() != ".lnk":
            write_text_shortcut(spec)
            return
        Path(spec.path).parent.mkdir(parents=True, exist_ok=True)
        script = (
            "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:MP3C_LNK);"
            "$s.TargetPath=$env:MP3C_TARGET;$s.Arguments=$env:MP3C_ARGS;"
            "$s.WorkingDirectory=$env:MP3C_DIR;$s.Description=$env:MP3C_DESC;"
            "if($env:MP3C_ICON){$s.IconLocation=$env:MP3C_ICON};$s.Save()"
        )
        result = self.env.run(
            [_POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", script],
            timeout=60,
            extra_env={
                "MP3C_LNK": spec.path,
                "MP3C_TARGET": spec.target,
                "MP3C_ARGS": _windows_arguments(spec.arguments),
                "MP3C_DIR": spec.working_dir,
                "MP3C_DESC": spec.description,
                "MP3C_ICON": spec.icon,
            },
        )
        if not result.ok or not Path(spec.path).is_file():
            raise OSError(f"the shortcut could not be created: {result.summary()}")
        if spec.app_user_model_id:
            from beatneat.installer.windows_link import (
                WINDOWS_APP_USER_MODEL_ID,
                set_shortcut_app_id,
            )

            if spec.app_user_model_id != WINDOWS_APP_USER_MODEL_ID:
                raise OSError("the shortcut carries an unexpected application identity")
            set_shortcut_app_id(Path(spec.path))

    def read_shortcut(self, path: Path) -> ShortcutSpec | None:
        if path.suffix.lower() != ".lnk":
            return read_text_shortcut(path)
        if not path.is_file():
            return None
        script = (
            "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:MP3C_LNK);"
            "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
            "ConvertTo-Json @{target=$s.TargetPath;arguments=$s.Arguments;"
            "dir=$s.WorkingDirectory;icon=$s.IconLocation;desc=$s.Description}"
        )
        result = self.env.run(
            [_POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", script],
            timeout=60,
            extra_env={"MP3C_LNK": str(path)},
        )
        if not result.ok:
            return None
        try:
            data = json.loads(result.stdout)
        except ValueError:
            return None
        return ShortcutSpec(
            path=str(path),
            target=str(data.get("target", "")),
            arguments=tuple(_split_windows_arguments(str(data.get("arguments", "")))),
            working_dir=str(data.get("dir", "")),
            icon=str(data.get("icon", "")),
            description=str(data.get("desc", "")),
        )

    # PATH ------------------------------------------------------------------------------------

    def _read_user_path(self) -> tuple[str, int]:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            try:
                value, kind = winreg.QueryValueEx(key, "Path")
            except FileNotFoundError:
                return "", winreg.REG_EXPAND_SZ
        return str(value), int(kind)

    def _write_user_path(self, value: str, kind: int) -> None:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE
        ) as key:
            winreg.SetValueEx(key, "Path", 0, kind, value)
        _broadcast_environment_change()

    def path_contains(self, directory: Path) -> bool:
        if self.env.platform != "win32":
            return commands_present(self.env, directory)
        value, _ = self._read_user_path()
        return _path_has(value, directory)

    def add_to_path(self, directory: Path) -> bool:
        if self.env.platform != "win32":
            return change_commands(self.env, directory, True)
        value, kind = self._read_user_path()
        if _path_has(value, directory):
            return False
        joined = f"{value.rstrip(';')};{directory}" if value else str(directory)
        self._write_user_path(joined, kind)
        return True

    def remove_from_path(self, directory: Path) -> bool:
        if self.env.platform != "win32":
            return change_commands(self.env, directory, False)
        value, kind = self._read_user_path()
        parts = [part for part in value.split(";") if part]
        kept = [part for part in parts if not _same_dir(part, directory)]
        if len(kept) == len(parts):
            return False
        self._write_user_path(";".join(kept), kind)
        return True

    # Claude Code -----------------------------------------------------------------------------

    def ai_apps(self) -> AiApps:
        return _ai_apps(self.env, lambda argv: self.env.run(argv, timeout=120), shutil.which)

    # Package managers ------------------------------------------------------------------------

    def package_manager(self) -> str | None:
        candidates = (
            ("winget",)
            if self.env.platform == "win32"
            else (("brew",) if self.env.platform == "darwin" else ("apt-get", "dnf", "pacman"))
        )
        for candidate in candidates:
            if shutil.which(candidate):
                return "apt" if candidate == "apt-get" else candidate
        return None

    def package_candidate_version(self, manager: str, package: str) -> str | None:
        """Read a candidate version without installing a package or refreshing Linux indexes."""
        if self.env.offline:
            return None
        commands = {
            "apt": ["apt-cache", "policy", "--", package],
            "dnf": [
                "dnf",
                "--cacheonly",
                "--quiet",
                "repoquery",
                "--latest-limit=1",
                "--queryformat",
                "%{version}",
                "--",
                package,
            ],
            "pacman": ["pacman", "-Si", "--", package],
            "winget": [
                "winget",
                "show",
                "--id",
                package,
                "--exact",
                "--source",
                "winget",
                "--versions",
                "--disable-interactivity",
            ],
            "brew": ["brew", "info", "--json=v2", "--formula", package],
        }
        argv = commands.get(manager)
        if argv is None or (program := shutil.which(argv[0])) is None:
            return None
        result = self.env.run(
            [program, *argv[1:]],
            timeout=15,
            extra_env={"LC_ALL": "C", "HOMEBREW_NO_AUTO_UPDATE": "1", "HOMEBREW_NO_ANALYTICS": "1"},
        )
        if not result.ok:
            return None
        raw = result.stdout
        if manager == "brew":
            try:
                stable = json.loads(raw)["formulae"][0]["versions"]["stable"]
            except (ValueError, KeyError, IndexError, TypeError):
                return None
            raw = stable if isinstance(stable, str) else ""
        prefix = {"apt": r"Candidate:\s+", "pacman": r"Version\s*:\s*"}.get(manager, "")
        match = re.search(rf"^\s*{prefix}(?:\d+:)?(\d+\.\d+\.\d+)(?!\d)", raw, re.MULTILINE)
        return match.group(1) if match else None

    def package_is_installed(self, manager: str, package: str) -> bool | None:
        """Read the manager's package identity even when its executable is missing."""
        commands = {
            "winget": [
                "winget",
                "list",
                "--id",
                package,
                "--exact",
                "--source",
                "winget",
                "--disable-interactivity",
                "--accept-source-agreements",
            ],
            "apt": ["dpkg-query", "-W", "-f", "${db:Status-Status}", package],
            "dnf": ["rpm", "-q", "--quiet", package],
            "brew": ["brew", "list", "--versions", package],
            "pacman": ["pacman", "-Q", "--", package],
        }
        argv = commands.get(manager)
        if argv is None or (program := shutil.which(argv[0])) is None:
            return None
        result = self.env.run([program, *argv[1:]], timeout=120)
        if manager == "winget":
            # APPINSTALLER_CLI_ERROR_NO_APPLICATIONS_FOUND (signed or unsigned HRESULT).
            return (
                True
                if result.ok
                else False
                if result.returncode & 0xFFFFFFFF == 0x8A150014
                else None
            )
        if result.ok:
            if manager == "apt":
                return result.stdout.strip() != "not-installed"
            return True
        return False if result.returncode == 1 else None

    def package_command(self, manager: str, action: str, package: str) -> CommandResult:
        argv = package_manager_argv(manager, action, package, root=_is_root())
        program = shutil.which(argv[0])
        if program is None:
            return CommandResult(tuple(argv), 127, "", f"{argv[0]} is not installed")
        return self.env.run([program, *argv[1:]], timeout=1800, interactive=manager != "winget")

    # Recycle Bin -----------------------------------------------------------------------------

    def recycle(self, path: Path) -> None:
        if not path.exists():
            return
        if self.env.platform == "win32":
            _windows_recycle(path)
        elif self.env.platform == "darwin":
            _move_to_trash(path, self.env.locations.home / ".Trash")
        else:
            gio = shutil.which("gio")
            if gio and self.env.run([gio, "trash", str(path)], timeout=300).ok:
                return
            data_home = self.env.locations.app_data_roots[0].parent
            _freedesktop_trash(path, data_home)
        if path.exists():
            raise OSError(f"{path} could not be moved to the Recycle Bin")

    # Processes -------------------------------------------------------------------------------

    def processes_under(self, roots: Sequence[Path]) -> list[ProcessInfo]:
        return [
            process
            for process in list_processes(self.env)
            if any(_mentions(process, root) for root in roots)
        ]

    def request_close(self, pid: int) -> bool:
        if self.env.platform == "win32":
            taskkill = (
                Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32" / "taskkill.exe"
            )
            return self.env.run([taskkill, "/PID", str(pid)], timeout=30).ok
        try:
            import signal

            os.kill(pid, signal.SIGTERM)
        except OSError:
            return False
        return True

    # The plugin sandbox (0.8.62) -----------------------------------------------------------

    def plugin_sandbox_profiles(self) -> list[str]:
        from beatneat.application import plugin_sandbox_cleanup as cleanup

        return list(cleanup.profiles(platform=self.env.platform))

    def remove_plugin_sandbox(self, runtime_folder: Path) -> dict[str, object]:
        """Every plugin AppContainer profile the app made for this user and the plugin-host
        runtime folder ``runtime_folder`` (``<data folder>/plugins/host``)."""

        from beatneat.application import plugin_sandbox_cleanup as cleanup

        return cleanup.remove(runtime_folder, confirmation_id=None, platform=self.env.platform)


class SandboxSystemActions:
    """The system actions recorded inside the sandbox (tests); nothing outside it changes.

    Records: ``<sandbox>/system/actions.jsonl`` (every action), ``user-path.json`` (the PATH),
    ``claude-present`` makes ``claude`` "installed" (its servers are in the sandbox's home),
    ``appcontainer-profiles.json`` (this user's AppContainer profiles, by name).
    A package installs only when ``<sandbox>/fake-packages/<package>`` holds its files, which are
    copied where winget (or the platform's manager) would put them; otherwise it fails.
    """

    def __init__(self, env: InstallerEnvironment) -> None:
        if env.sandbox is None:
            raise ValueError("SandboxSystemActions needs a sandbox")
        self.env = env
        self.root = env.sandbox
        self.folder = self.root / "system"
        self.folder.mkdir(parents=True, exist_ok=True)

    def _record(self, action: str, **details: object) -> None:
        with (self.folder / "actions.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"action": action, **details}, default=str) + "\n")

    def actions(self) -> list[dict[str, object]]:
        path = self.folder / "actions.jsonl"
        if not path.is_file():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]

    def _json(self, name: str, default: object) -> object:
        path = self.folder / name
        if not path.is_file():
            return default
        return json.loads(path.read_text(encoding="utf-8"))

    def _save(self, name: str, value: object) -> None:
        (self.folder / name).write_text(json.dumps(value, indent=2), encoding="utf-8")

    def create_shortcut(self, spec: ShortcutSpec) -> None:
        path = self.env.guard(Path(spec.path))
        self.env.fault("system:shortcut")
        if path.suffix.lower() == ".lnk":
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(spec.to_json(), indent=2), encoding="utf-8")
        else:
            write_text_shortcut(spec)
        self._record("shortcut.create", path=spec.path, target=spec.target)

    def read_shortcut(self, path: Path) -> ShortcutSpec | None:
        if path.suffix.lower() != ".lnk":
            return read_text_shortcut(path)
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            return None
        return ShortcutSpec.from_json(data) if isinstance(data, dict) else None

    def path_contains(self, directory: Path) -> bool:
        if not self.env.windows:
            return commands_present(self.env, directory)
        entries = self._json("user-path.json", [])
        return isinstance(entries, list) and any(_same_dir(str(e), directory) for e in entries)

    def add_to_path(self, directory: Path) -> bool:
        self.env.fault("system:path")
        if not self.env.windows:
            added = change_commands(self.env, directory, True)
            if added:
                self._record("path.add", directory=str(directory))
            return added
        entries = self._json("user-path.json", [])
        current = entries if isinstance(entries, list) else []
        if any(_same_dir(str(entry), directory) for entry in current):
            return False
        self._save("user-path.json", [*current, str(directory)])
        self._record("path.add", directory=str(directory))
        return True

    def remove_from_path(self, directory: Path) -> bool:
        if not self.env.windows:
            removed = change_commands(self.env, directory, False)
            if removed:
                self._record("path.remove", directory=str(directory))
            return removed
        entries = self._json("user-path.json", [])
        current = entries if isinstance(entries, list) else []
        kept = [entry for entry in current if not _same_dir(str(entry), directory)]
        if len(kept) == len(current):
            return False
        self._save("user-path.json", kept)
        self._record("path.remove", directory=str(directory))
        return True

    def ai_apps(self) -> AiApps:
        def which(name: str) -> str | None:
            marker = self.folder / f"{name}-present"
            return str(marker) if marker.is_file() else None

        return _ai_apps(self.env, self._app_command, which, environ={})

    def _app_command(self, argv: Sequence[str | Path]) -> CommandResult:
        """Stands in for ``claude mcp add`` and ``claude mcp remove`` on the sandbox's files."""

        parts = tuple(str(part) for part in argv)
        self.env.fault("system:mcp")
        rest = [part for part in parts[2:] if part not in {"--scope", "user"}]
        path = self.env.guard(self.env.locations.home / ".claude.json")
        document = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        servers = document.setdefault("mcpServers", {})
        if (rest[0] == "remove") is not (rest[1] in servers):
            return CommandResult(parts, 1, "", "not found" if rest[0] == "remove" else "exists")
        if rest[0] == "remove":
            del servers[rest[1]]
        else:
            servers[rest[1]] = {"command": rest[3], "args": rest[4:]}
        path.write_text(json.dumps(document, indent=2), encoding="utf-8")
        self._record(f"mcp.{rest[0]}", name=rest[1], command=rest[3:])
        return CommandResult(parts, 0, "done")

    def package_manager(self) -> str | None:
        marker = self.folder / "package-manager.txt"
        if marker.is_file():
            value = marker.read_text(encoding="utf-8").strip()
            return value or None
        return {"win32": "winget", "darwin": "brew"}.get(self.env.platform, "apt")

    def package_candidate_version(self, manager: str, package: str) -> str | None:
        return None

    def package_is_installed(self, manager: str, package: str) -> bool | None:
        return self._package_folder(package).is_dir()

    def package_command(self, manager: str, action: str, package: str) -> CommandResult:
        argv = tuple(package_manager_argv(manager, action, package, root=False))
        self._record("package." + action, manager=manager, package=package, argv=list(argv))
        try:
            self.env.fault(f"package:{action}:{package}")
        except RuntimeError as exc:
            return CommandResult(argv, 1, "", str(exc))
        installed = self._package_folder(package)
        if action == "uninstall":
            if installed.is_dir():
                shutil.rmtree(installed)
                return CommandResult(argv, 0, "removed")
            return CommandResult(argv, 1, "", "not installed")
        source = self.root / "fake-packages" / package
        if not source.is_dir():
            return CommandResult(argv, 1, "", f"{package}: no offline copy in the sandbox")
        if installed.exists():
            shutil.rmtree(installed)
        shutil.copytree(source, installed)
        return CommandResult(argv, 0, "installed")

    def _package_folder(self, package: str) -> Path:
        packages = self.env.locations.winget_packages
        if packages is not None:
            return packages / f"{package}_Microsoft.Winget.Source_8wekyb3d8bbwe"
        return self.root / "usr" / "packages" / package

    def recycle(self, path: Path) -> None:
        self.env.guard(path)
        self.env.fault("system:recycle")
        if not path.exists():
            return
        bin_folder = self.root / "recycle-bin"
        bin_folder.mkdir(parents=True, exist_ok=True)
        target = bin_folder / f"{utc_stamp()}-{path.name}"
        index = 0
        while target.exists():
            index += 1
            target = bin_folder / f"{utc_stamp()}-{index}-{path.name}"
        shutil.move(str(path), str(target))
        self._record("recycle", path=str(path), recycled_to=str(target))

    def processes_under(self, roots: Sequence[Path]) -> list[ProcessInfo]:
        inside = [root for root in roots if is_within(root, self.root)]
        if not inside:
            return []
        return [
            process
            for process in list_processes(self.env)
            if any(_mentions(process, root) for root in inside)
        ]

    def request_close(self, pid: int) -> bool:
        if not any(process.pid == pid for process in self.processes_under([self.root])):
            return False
        self._record("process.close", pid=pid)
        return RealSystemActions(self.env).request_close(pid)

    def _profiles(self) -> list[str]:
        names = self._json("appcontainer-profiles.json", [])
        return [str(name) for name in names] if isinstance(names, list) else []

    def plugin_sandbox_profiles(self) -> list[str]:
        prefix = PLUGIN_PROFILE_NAME.casefold()
        return sorted(
            name
            for name in self._profiles()
            if name.casefold() == prefix or name.casefold().startswith(prefix + ".")
        )

    def remove_plugin_sandbox(self, runtime_folder: Path) -> dict[str, object]:
        from beatneat.application.plugin_sandbox_cleanup import remove_tree

        self.env.fault("system:plugin_sandbox")
        ours = self.plugin_sandbox_profiles()
        self._save("appcontainer-profiles.json", [n for n in self._profiles() if n not in ours])
        folder = self.env.guard(runtime_folder)
        existed = folder.is_dir()
        error = remove_tree(folder) if existed else None
        self._record(
            "plugin_sandbox.remove",
            profiles=ours,
            runtime_folder=str(folder),
            runtime_removed=existed and error is None,
        )
        return {
            "removed": error is None,
            "removed_profiles": ours,
            "failed_profiles": [],
            "runtime_folder": str(folder),
            "runtime_removed": existed and error is None,
            "runtime_error": error,
        }


def apps_on_this_computer() -> AiApps:
    """The AI apps of the person who runs BeatNeat, for its Settings (0.8.67)."""

    env = InstallerEnvironment(
        platform=sys.platform,
        locations=real_locations(),
        python=Path(sys.executable),
        base_environ=dict(os.environ),
    )
    return system_actions_for(env).ai_apps()


def system_actions_for(env: InstallerEnvironment) -> SystemActions:
    return SandboxSystemActions(env) if env.sandbox is not None else RealSystemActions(env)


def package_manager_argv(manager: str, action: str, package: str, *, root: bool) -> list[str]:
    """The command line that installs, upgrades or uninstalls ``package``."""

    if manager not in _MANAGERS:
        raise ValueError(f"unknown package manager: {manager}")
    if action not in {"install", "upgrade", "uninstall"}:
        raise ValueError(f"unknown package action: {action}")
    sudo = [] if root else ["sudo"]
    if manager == "winget":
        common = ["--exact", "--id", package, "--source", "winget", "--disable-interactivity"]
        agreements = ["--accept-package-agreements", "--accept-source-agreements"]
        if action == "uninstall":
            return ["winget", "uninstall", *common]
        return [
            "winget",
            action,
            *common,
            *agreements,
            *(["--no-upgrade"] if action == "install" else []),
        ]
    if manager == "brew":
        return [
            "brew",
            {"install": "install", "upgrade": "upgrade", "uninstall": "uninstall"}[action],
            package,
        ]
    if manager == "apt":
        apt_verb = {
            "install": ["install", "-y"],
            "upgrade": ["install", "--only-upgrade", "-y"],
            "uninstall": ["remove", "-y"],
        }[action]
        return [*sudo, "apt-get", *apt_verb, package]
    if manager == "dnf":
        dnf_verb = {"install": "install", "upgrade": "upgrade", "uninstall": "remove"}[action]
        return [*sudo, "dnf", dnf_verb, "-y", package]
    pacman_verb = {"install": "-S", "upgrade": "-S", "uninstall": "-R"}[action]
    return [*sudo, "pacman", pacman_verb, "--noconfirm", package]


class ProcessCheckError(RuntimeError):
    """Setup could not establish which programs are still running."""


def _windows_processes(result: CommandResult) -> list[ProcessInfo] | None:
    if not result.ok:
        return None
    try:
        data = json.loads(result.stdout)
    except ValueError:
        return None
    processes = []
    for row in data if isinstance(data, list) else [data]:
        if (
            not isinstance(row, dict)
            or type(row.get("ProcessId")) is not int
            or row["ProcessId"] < 0
            or (row.get("ParentProcessId") is not None and type(row["ParentProcessId"]) is not int)
            or any(
                field not in row or not isinstance(row[field], str | None)
                for field in ("ExecutablePath", "CommandLine")
            )
        ):
            return None
        # Windows omits the values for some protected system processes.
        processes.append(
            ProcessInfo(
                pid=row["ProcessId"],
                executable=row["ExecutablePath"] or "",
                command_line=row["CommandLine"] or "",
                parent=row.get("ParentProcessId") or None,
            )
        )
    return processes


def list_processes(env: InstallerEnvironment) -> list[ProcessInfo]:
    """Return the first listing or refuse. A second read only informs the advice."""

    reason = "BeatNeat could not check which programs are running."
    for attempt in range(2):
        try:
            processes = _read_processes(env)
        except (OSError, ValueError, RecursionError):
            processes = None
        if processes is not None:
            if attempt == 0:
                return processes
            raise ProcessCheckError(f"{reason} Try again.")
    raise ProcessCheckError(f"{reason} Sign out and sign in again. Try again.")


def _read_processes(env: InstallerEnvironment) -> list[ProcessInfo] | None:
    if env.platform == "win32":
        script = (
            "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
            "$rows=@(Get-CimInstance Win32_Process -ErrorAction Stop | "
            "Select-Object ProcessId,ParentProcessId,ExecutablePath,CommandLine);"
            "if ($rows.ProcessId -notcontains $PID) { throw 'Incomplete process list' };"
            "ConvertTo-Json -InputObject $rows -Compress"
        )
        result = env.run(
            [_POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", script], timeout=60
        )
        return _windows_processes(result)
    proc = Path("/proc")
    if proc.is_dir():
        found: list[ProcessInfo] = []
        for entry in proc.iterdir():
            if not entry.name.isdigit():
                continue
            try:
                raw = (entry / "cmdline").read_bytes()
                executable = os.readlink(entry / "exe")
            except (FileNotFoundError, ProcessLookupError, PermissionError):
                # A process may exit during enumeration or belong to another user.
                continue
            command = raw.replace(b"\0", b" ").decode("utf-8", "replace").strip()
            found.append(ProcessInfo(int(entry.name), executable, command))
        return found or None
    result = env.run(["ps", "-axo", "pid=,ppid=,command="], timeout=60)
    if not result.ok:
        return None
    processes: list[ProcessInfo] = []
    for line in result.stdout.splitlines():
        parts = line.split(None, 2)
        if len(parts) != 3 or not parts[0].isdigit() or not parts[1].isdigit():
            return None
        processes.append(ProcessInfo(int(parts[0]), "", parts[2], int(parts[1])))
    return processes or None


def program_label(command_line: str) -> str:
    """Name the guided launcher mode without displaying arguments or paths."""

    words = _split_windows_arguments(command_line)
    if "-m" not in words:
        return "program"
    args = words[words.index("-m") + 2 :]
    if args[:2] == ["automation", "mcp"]:
        return "AI helper (MCP)"
    if args[:2] == ["automation", "api"]:
        return "server"
    if args[:1] == ["tray"]:
        return "status icon"
    if "-P" in words or (args and not args[0].startswith("-")):
        return "command"
    return "desktop app"


def _mentions(process: ProcessInfo, root: Path) -> bool:
    needle = os.path.normcase(str(root))
    return needle in os.path.normcase(process.executable) or needle in os.path.normcase(
        process.command_line
    )


def _same_dir(left: str, right: Path) -> bool:
    return os.path.normcase(os.path.normpath(left.strip().strip('"'))) == os.path.normcase(
        os.path.normpath(str(right))
    )


def _path_has(value: str, directory: Path) -> bool:
    return any(_same_dir(part, directory) for part in value.split(";") if part)


def _windows_arguments(arguments: Sequence[str]) -> str:
    import subprocess  # nosec B404 # list2cmdline only quotes; nothing is started

    return subprocess.list2cmdline(list(arguments))


def _split_windows_arguments(text: str) -> list[str]:
    """A shortcut's argument string split on spaces outside double quotes."""

    parts: list[str] = []
    current: list[str] = []
    quoted = False
    for character in text:
        if character == '"':
            quoted = not quoted
            continue
        if character.isspace() and not quoted:
            if current:
                parts.append("".join(current))
                current = []
            continue
        current.append(character)
    if current:
        parts.append("".join(current))
    return parts


def _broadcast_environment_change() -> None:
    try:
        import ctypes

        HWND_BROADCAST, WM_SETTINGCHANGE, SMTO_ABORTIFHUNG = 0xFFFF, 0x001A, 0x0002
        result = ctypes.c_ulong()
        ctypes.WinDLL("user32").SendMessageTimeoutW(
            HWND_BROADCAST,
            WM_SETTINGCHANGE,
            0,
            "Environment",
            SMTO_ABORTIFHUNG,
            5000,
            ctypes.byref(result),
        )
    except (AttributeError, ImportError, OSError):
        pass


def _is_root() -> bool:
    geteuid = getattr(os, "geteuid", None)
    return bool(geteuid is not None and geteuid() == 0)


def _windows_recycle(path: Path) -> None:
    """``SHFileOperationW`` with undo (the Recycle Bin), warning before anything too large for
    the bin would be deleted instead of recycled."""

    import ctypes
    from ctypes import wintypes

    class _FileOp(ctypes.Structure):
        _fields_ = (
            ("hwnd", wintypes.HWND),
            ("wFunc", wintypes.UINT),
            ("pFrom", wintypes.LPCWSTR),
            ("pTo", wintypes.LPCWSTR),
            ("fFlags", ctypes.c_uint16),
            ("fAnyOperationsAborted", wintypes.BOOL),
            ("hNameMappings", ctypes.c_void_p),
            ("lpszProgressTitle", wintypes.LPCWSTR),
        )

    fo_delete = 0x0003
    flags = 0x0040 | 0x0010 | 0x0004 | 0x0400 | 0x4000  # ALLOWUNDO NOCONFIRMATION SILENT
    # NOERRORUI WANTNUKEWARNING
    operation = _FileOp(None, fo_delete, str(path.resolve()) + "\0", None, flags, False, None, None)
    code = ctypes.WinDLL("shell32").SHFileOperationW(ctypes.byref(operation))
    if code != 0 or operation.fAnyOperationsAborted:
        raise OSError(f"the Recycle Bin refused {path} (code {code})")


def _move_to_trash(path: Path, trash: Path) -> None:
    trash.mkdir(parents=True, exist_ok=True)
    target = trash / path.name
    index = 0
    while target.exists():
        index += 1
        target = trash / f"{path.name} {index}"
    shutil.move(str(path), str(target))


def _freedesktop_trash(path: Path, data_home: Path) -> None:
    """The freedesktop.org trash in the user's data folder (same file system only)."""

    trash = data_home / "Trash"
    files, info = trash / "files", trash / "info"
    files.mkdir(parents=True, exist_ok=True)
    info.mkdir(parents=True, exist_ok=True)
    if os.stat(path).st_dev != os.stat(files).st_dev:
        raise OSError(f"{path} is on another file system than the Trash")
    name = path.name
    index = 0
    while (files / name).exists() or (info / f"{name}.trashinfo").exists():
        index += 1
        name = f"{path.name}.{index}"
    from datetime import datetime
    from urllib.parse import quote

    (info / f"{name}.trashinfo").write_text(
        "[Trash Info]\n"
        f"Path={quote(str(path.resolve()))}\n"
        f"DeletionDate={datetime.now().strftime('%Y-%m-%dT%H:%M:%S')}\n",
        encoding="utf-8",
    )
    os.rename(path, files / name)


__all__ = [
    "ProcessCheckError",
    "ProcessInfo",
    "RealSystemActions",
    "SandboxSystemActions",
    "ShortcutSpec",
    "SystemActions",
    "desktop_entry",
    "launch_agent",
    "list_processes",
    "package_manager_argv",
    "program_label",
    "read_text_shortcut",
    "remove_shortcut_file",
    "system_actions_for",
    "write_text_shortcut",
]
