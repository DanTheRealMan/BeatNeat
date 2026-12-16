"""Where things live, and how the installer runs other programs, for real or in a sandbox.

:class:`Locations` names every per-user folder the installer reads or writes: the install root,
BeatNeat's data folders (platformdirs' rules, recomputed here without importing it), the
Start Menu, the desktop, the sign-in (Startup) folder and the user's PATH folder. On Windows the
real folders come from the shell's known-folder API (the environment variables can be stale or
redirected); in a **sandbox** (``--sandbox ROOT``, the tests) every one of them is a folder under
ROOT, every program the installer starts gets a home, app-data and temp folder under ROOT, a
``sitecustomize`` that points platformdirs at them and refuses network connections, and a fake
keyring. No path outside ROOT is written in a sandbox (:meth:`InstallerEnvironment.guard`).
"""

from __future__ import annotations

import contextlib
import ntpath
import os
import shutil
import subprocess  # nosec B404 # fixed argument lists, never a shell
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Final, Protocol

from beatneat import DATA_FOLDER_NAME, __version__
from beatneat.data_folders import FolderChoice, choose_data_folder
from beatneat.environment_names import BEATNEAT_PREFIX, LEGACY_PREFIX, environment_value

SelectFolder = Callable[[Path, Path], FolderChoice]

APP_AUTHOR: Final = "DanTheRealMan"
PATH_VERSION: Final = f"v{__version__.split('.')[0]}"
INSTALL_FOLDER_NAME: Final = "beatneat-app"
CURRENT_DATA_FOLDER_NAME: Final = "BeatNeat"
FAULTS_VARIABLE: Final = "BEATNEAT_SETUP_FAULTS"
SANDBOX_VARIABLE: Final = "BEATNEAT_SANDBOX_ROOT"
_CREATE_NO_WINDOW: Final = 0x08000000
# Environment variables a child process never inherits (they would point it elsewhere).
_CLEARED_VARIABLES: Final = (
    "PYTHONHOME",
    "PYTHONPATH",
    "PYTHONSTARTUP",
    "PYTHONSAFEPATH",
    "VIRTUAL_ENV",
    "CONDA_PREFIX",
    "UV_PROJECT_ENVIRONMENT",
    "PYTHON_KEYRING_BACKEND",
    SANDBOX_VARIABLE,
    "MP3_CLEANER_SANDBOX_ROOT",
)
# Known folders (shell32 SHGetKnownFolderPath).
_KNOWN_FOLDERS: Final = {
    "local": "{F1B32785-6FBA-4FCF-9D55-7B8E7F157091}",
    "roaming": "{3EB685DB-65F9-4CF6-A03A-E3EF65729F3D}",
    "programs": "{A77F5D77-2E2B-44C3-A6A2-ABA601054A51}",
    "desktop": "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}",
    "startup": "{B97D20BB-F46A-4C97-BA10-5E3608430854}",
    "profile": "{5E6C858F-0E22-4760-9AFE-EA3317B67173}",
}


class InjectedFault(RuntimeError):
    """A failure the tests asked for (``BEATNEAT_SETUP_FAULTS``; sandbox only)."""


class SandboxViolation(RuntimeError):
    """A sandboxed installer was about to touch a path outside its sandbox."""


@dataclass(frozen=True, slots=True)
class CommandResult:
    argv: tuple[str, ...]
    returncode: int
    stdout: str = ""
    stderr: str = ""

    @property
    def ok(self) -> bool:
        return self.returncode == 0

    def summary(self) -> str:
        text = (self.stderr or self.stdout).strip().splitlines()
        return text[-1] if text else f"exit code {self.returncode}"


class CommandRunner(Protocol):
    def __call__(
        self,
        argv: Sequence[str],
        *,
        cwd: Path | None = None,
        stdin: str | None = None,
        timeout: float | None = None,
        env: Mapping[str, str] | None = None,
        interactive: bool = False,
        on_stderr_line: Callable[[str], None] | None = None,
        keep_running: Callable[[], bool] | None = None,
    ) -> CommandResult: ...


class ProcessHandle(Protocol):
    pid: int

    def poll(self) -> int | None: ...

    def wait(self, timeout: float | None = None) -> int: ...

    def terminate(self) -> None: ...

    def kill(self) -> None: ...


class ProcessSpawner(Protocol):
    def __call__(
        self,
        argv: Sequence[str],
        *,
        cwd: Path | None = None,
        env: Mapping[str, str] | None = None,
        log_path: Path | None = None,
    ) -> ProcessHandle: ...


def run_command(
    argv: Sequence[str],
    *,
    cwd: Path | None = None,
    stdin: str | None = None,
    timeout: float | None = None,
    env: Mapping[str, str] | None = None,
    interactive: bool = False,
    on_stderr_line: Callable[[str], None] | None = None,
    keep_running: Callable[[], bool] | None = None,
) -> CommandResult:
    """Run a program (never through a shell) and capture its output.

    ``interactive`` lets the program use the terminal (a package manager's own progress or a
    ``sudo`` password prompt); its output is then not captured. ``on_stderr_line`` (0.8.59)
    hears each line the program writes to stderr while it runs, on this thread (a download's
    progress). A Ctrl+C (Stop) while it runs ends the program and every process it started
    before the installer rolls back: a download never goes on behind the rollback.
    ``keep_running`` (0.8.60) is asked while the program runs; when it answers no (Stop), the
    program's tree is ended and the result's exit code is 130.
    """

    command = tuple(str(part) for part in argv)
    windows = sys.platform == "win32"
    flags = _CREATE_NO_WINDOW if windows and not interactive else 0
    try:
        process = subprocess.Popen(  # nosec B603 # fixed argument list, no shell
            command,
            cwd=cwd,
            env=None if env is None else dict(env),
            stdin=None
            if interactive
            else (subprocess.PIPE if stdin is not None else subprocess.DEVNULL),
            stdout=None if interactive else subprocess.PIPE,
            stderr=None if interactive else subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=flags,
            start_new_session=not windows,
        )
    except FileNotFoundError:
        return CommandResult(command, 127, "", f"{command[0]}: not found")
    except OSError as exc:
        return CommandResult(command, 126, "", f"{Path(command[0]).name}: {exc.strerror or exc}")
    stdout: str | None
    stderr: str | None
    try:
        command_input = None if interactive else stdin
        if on_stderr_line is not None and not interactive:
            stdout, stderr = _communicate_streaming(
                process, command_input, timeout, on_stderr_line, keep_running
            )
        elif keep_running is None:
            stdout, stderr = process.communicate(command_input, timeout=timeout)
        else:
            stdout, stderr = _poll_command(process, command_input, timeout, keep_running)
    except KeyboardInterrupt:
        kill_process_tree(process)
        with contextlib.suppress(Exception):
            process.wait(timeout=30)
        raise
    except _StreamingTimeout as timed_out:
        note = f"{Path(command[0]).name}: timed out after {timeout:.0f} s"
        if timed_out.modules:
            note += f"\n{timed_out.modules}"
        return CommandResult(command, 124, timed_out.stdout, f"{timed_out.stderr}\n{note}".strip())
    except _CommandStopped as stopped:
        if stopped.output is None:
            stdout, stderr = _end_command(process)
        else:
            stdout, stderr = stopped.output
        note = "Setup was stopped by request."
        return CommandResult(command, 130, stdout, f"{stderr}\n{note}".strip())
    except subprocess.TimeoutExpired:
        # A venv's python.exe is a launcher that starts the real interpreter as its child:
        # ending only the launcher would leave that child running, holding the output pipes
        # (communicate would then wait for it) and the version folder's files. Before ending
        # the tree, note where its DLLs came from (a stuck Qt start is diagnosed by them).
        modules = describe_process_tree(process.pid)
        stdout, stderr = _end_command(process)
        note = f"{Path(command[0]).name}: timed out after {timeout:.0f} s"
        if modules:
            note += f"\n{modules}"
        return CommandResult(command, 124, stdout or "", f"{stderr or ''}\n{note}".strip())
    except BaseException:
        if keep_running is not None:
            _end_command(process)
        raise
    return CommandResult(command, process.returncode, stdout or "", stderr or "")


class _StreamingTimeout(Exception):
    """A streamed program ran past its time limit; it was ended with what it had written."""

    def __init__(self, stdout: str, stderr: str, modules: str) -> None:
        super().__init__("timed out")
        self.stdout, self.stderr, self.modules = stdout, stderr, modules


class _CommandStopped(Exception):
    """Stop was requested while a program ran; ``output`` is what a streamed one had written
    (``None``: the program is still to be ended and read)."""

    def __init__(self, output: tuple[str, str] | None = None) -> None:
        super().__init__("stopped")
        self.output = output


def _communicate_streaming(
    process: subprocess.Popen[str],
    stdin: str | None,
    timeout: float | None,
    on_line: Callable[[str], None],
    keep_running: Callable[[], bool] | None = None,
) -> tuple[str, str]:
    """``communicate`` that hands each stderr line to ``on_line`` as it arrives (on this
    thread, so a Ctrl+C reaches it here). Past ``timeout`` the program's tree is ended (its
    DLLs noted first, as for any program) and :class:`_StreamingTimeout` carries its output.
    When ``keep_running`` answers no (Stop), the tree is ended and :class:`_CommandStopped`
    carries what it wrote."""

    lines: list[str] = []
    output: list[str] = []
    arrived: list[str] = []
    lock = threading.Lock()

    def read_errors() -> None:
        stream = process.stderr
        if stream is None:
            return
        for line in stream:
            with lock:
                lines.append(line)
                arrived.append(line)

    def read_output() -> None:
        stream = process.stdout
        if stream is None:
            return
        output.append(stream.read())

    readers = [
        threading.Thread(target=read_errors, name="setup-stderr", daemon=True),
        threading.Thread(target=read_output, name="setup-stdout", daemon=True),
    ]
    for reader in readers:
        reader.start()
    if process.stdin is not None:
        with contextlib.suppress(OSError):
            if stdin:
                process.stdin.write(stdin)
            process.stdin.close()
    deadline = None if timeout is None else time.monotonic() + timeout

    def deliver() -> None:
        with lock:
            pending = list(arrived)
            arrived.clear()
        for line in pending:
            with contextlib.suppress(Exception):  # a listener never stops the program
                on_line(line.rstrip("\r\n"))

    def end_tree() -> None:
        kill_process_tree(process)
        for reader in readers:
            reader.join(timeout=30)
        deliver()

    while process.poll() is None:
        deliver()
        if keep_running is not None and not keep_running():
            end_tree()
            raise _CommandStopped(("".join(output), "".join(lines)))
        if deadline is not None and time.monotonic() >= deadline:
            modules = describe_process_tree(process.pid)
            end_tree()
            raise _StreamingTimeout("".join(output), "".join(lines), modules)
        time.sleep(0.1)
    for reader in readers:
        reader.join(timeout=30)
    deliver()
    return "".join(output), "".join(lines)


def _poll_command(
    process: subprocess.Popen[str],
    stdin: str | None,
    timeout: float | None,
    keep_running: Callable[[], bool],
) -> tuple[str | None, str | None]:
    """Poll while communicating so a setup step can report progress and stop its child."""

    deadline = None if timeout is None else time.monotonic() + timeout
    while keep_running():
        wait = 0.25 if deadline is None else max(0.0, min(0.25, deadline - time.monotonic()))
        try:
            return process.communicate(stdin, timeout=wait)
        except subprocess.TimeoutExpired:
            if deadline is not None and time.monotonic() >= deadline:
                raise
            stdin = None
    raise _CommandStopped


def _end_command(process: subprocess.Popen[str]) -> tuple[str, str]:
    kill_process_tree(process)
    try:
        stdout, stderr = process.communicate(timeout=30)
        return stdout or "", stderr or ""
    except subprocess.TimeoutExpired:
        process.kill()
        return "", ""


# Folders of MSYS2, MinGW and Git for Windows' Unix tools: their DLLs (zlib, ICU, OpenSSL,
# the GNU C++ runtime...) must never be found before an installed version's own.
_FOREIGN_PATH_MARKERS: Final = (
    "\\mingw64\\",
    "\\mingw32\\",
    "\\ucrt64\\",
    "\\clang64\\",
    "\\msys64\\",
    "\\msys32\\",
    "\\git\\usr\\bin",
    "\\git\\bin",
)
# Qt variables that point Qt at another installation's files, or change how it starts.
_QT_PREFIXES: Final = ("QT_", "QML_", "QML2_")


def is_foreign_tool_folder(entry: str) -> bool:
    """Whether a PATH entry is an MSYS2, MinGW or Git-for-Windows Unix-tools folder."""

    text = entry.strip().strip('"')
    if not text:
        return True
    if text.startswith("/"):  # an unconverted POSIX path from an MSYS shell
        return True
    folded = text.replace("/", "\\").casefold().rstrip("\\") + "\\"
    return any(marker in folded for marker in _FOREIGN_PATH_MARKERS)


def app_environment(
    env: Mapping[str, str], venv: Path, *, platform: str = sys.platform
) -> dict[str, str]:
    """The environment for a program of an installed version: no inherited ``QT_*``/``QML*``
    variables, no MSYS/MinGW folders on PATH, and the version's own Qt and Python folders first,
    so no other copy of a DLL is ever found before its own (a shell such as Git Bash puts
    ``/mingw64/bin`` early on PATH)."""

    cleaned = {key: value for key, value in env.items() if not key.upper().startswith(_QT_PREFIXES)}
    path_key = next((key for key in cleaned if key.upper() == "PATH"), "PATH")
    separator = ";" if platform == "win32" else ":"
    entries = [entry for entry in cleaned.get(path_key, "").split(separator) if entry]
    if platform == "win32":
        site = venv / "Lib" / "site-packages"
        first = [site / "PySide6", site / "shiboken6", venv / "Scripts"]
        entries = [entry for entry in entries if not is_foreign_tool_folder(entry)]
    else:
        first = [venv / "bin"]
    kept = [str(folder) for folder in first] + [
        entry for entry in entries if entry not in {str(folder) for folder in first}
    ]
    cleaned[path_key] = separator.join(kept)
    return cleaned


def describe_process_tree(pid: int) -> str:
    """Where the DLLs of a (stuck) process tree come from: each folder outside Windows' own and
    how many modules it supplied (Windows only; empty elsewhere or when it cannot be read)."""

    if sys.platform != "win32":
        return ""
    powershell = Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / (
        r"System32\WindowsPowerShell\v1.0\powershell.exe"
    )
    script = (
        "$all=Get-CimInstance Win32_Process;$ids=@(" + str(pid) + ");$queue=@(" + str(pid) + ");"
        "while($queue.Count){$p=$queue[0];$queue=@($queue|Select-Object -Skip 1);"
        "$kids=@($all|Where-Object{$_.ParentProcessId -eq $p}|ForEach-Object{$_.ProcessId});"
        "$ids+=$kids;$queue+=$kids};"
        "foreach($i in $ids){try{(Get-Process -Id $i -ErrorAction Stop).Modules|"
        "ForEach-Object{$_.FileName}}catch{}}"
    )
    try:
        completed = subprocess.run(  # nosec B603 # a fixed program and a fixed script
            [str(powershell), "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            check=False,
            creationflags=_CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return summarize_modules(
        completed.stdout.splitlines(), os.environ.get("SYSTEMROOT", r"C:\Windows")
    )


def summarize_modules(paths: Sequence[str], system_root: str) -> str:
    """``folder (count)`` for every module folder outside ``system_root``, most used first.

    The paths are a Windows process's modules, so they are read as Windows paths whatever runs
    this (``ntpath``: a POSIX ``os.path`` finds no folder in a Windows path)."""

    root = ntpath.normcase(system_root.rstrip("\\")) + "\\"
    counts: dict[str, int] = {}
    for line in paths:
        path = line.strip()
        if not path or ntpath.normcase(path).startswith(root):
            continue
        folder = ntpath.dirname(path)
        counts[folder] = counts.get(folder, 0) + 1
    if not counts:
        return ""
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return "DLLs loaded from: " + "; ".join(f"{folder} ({count})" for folder, count in ranked)


def kill_process_tree(process: subprocess.Popen[str]) -> None:
    """End ``process`` and every process it started (taskkill /T on Windows, the session's
    process group elsewhere)."""

    if sys.platform == "win32":
        taskkill = Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32" / "taskkill.exe"
        subprocess.run(  # nosec B603 # a fixed program and the child's own process id
            [str(taskkill), "/T", "/F", "/PID", str(process.pid)],
            capture_output=True,
            check=False,
            creationflags=_CREATE_NO_WINDOW,
        )
    else:
        import signal

        with contextlib.suppress(OSError):
            os.killpg(process.pid, signal.SIGKILL)
    with contextlib.suppress(OSError):
        process.kill()


def spawn_process(
    argv: Sequence[str],
    *,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
    log_path: Path | None = None,
) -> ProcessHandle:
    """Start a background program, its output to ``log_path`` (or discarded)."""

    flags = _CREATE_NO_WINDOW if sys.platform == "win32" else 0
    if log_path is not None:
        log_path.parent.mkdir(parents=True, exist_ok=True)
    handle = log_path.open("ab") if log_path is not None else subprocess.DEVNULL
    try:
        process = subprocess.Popen(  # nosec B603 # fixed argument list, no shell
            [str(part) for part in argv],
            cwd=cwd,
            env=None if env is None else dict(env),
            stdin=subprocess.DEVNULL,
            stdout=handle,
            stderr=subprocess.STDOUT,
            creationflags=flags,
        )
    finally:
        if log_path is not None and not isinstance(handle, int):
            handle.close()
    return process


@dataclass(frozen=True, slots=True)
class Locations:
    """Every per-user folder the installer uses."""

    platform: str
    home: Path
    temp: Path
    default_install_root: Path
    # BeatNeat's data folders (platformdirs' rules for DATA_FOLDER_NAME, APP_AUTHOR, PATH_VERSION).
    app_data_dir: Path
    # The unversioned folders an uninstall's "remove my data" moves to the Recycle Bin.
    app_data_roots: tuple[Path, ...]
    local_app_data: Path | None = None
    roaming_app_data: Path | None = None
    start_menu: Path | None = None
    desktop: Path | None = None
    startup: Path | None = None
    applications: Path | None = None
    autostart: Path | None = None
    launch_agents: Path | None = None
    user_bin: Path | None = None
    winget_links: Path | None = None
    winget_packages: Path | None = None
    huggingface_cache: Path | None = None
    data_notice: str = ""

    @property
    def data_families(self) -> tuple[Path, Path]:
        return _data_families(self.app_data_dir.parent.parent)

    @property
    def database_path(self) -> Path:
        return self.app_data_dir / "inventory.sqlite3"

    @property
    def token_directory(self) -> Path:
        """platformdirs' unversioned data folder (the API server's published files)."""

        return self.app_data_dir.parent


def _windows_known_folder(name: str) -> Path | None:
    try:
        import ctypes
        import uuid
        from ctypes import wintypes

        class _Guid(ctypes.Structure):
            _fields_ = (
                ("data1", wintypes.DWORD),
                ("data2", wintypes.WORD),
                ("data3", wintypes.WORD),
                ("data4", ctypes.c_ubyte * 8),
            )

        value = uuid.UUID(_KNOWN_FOLDERS[name])
        guid = _Guid()
        guid.data1, guid.data2, guid.data3 = value.fields[0], value.fields[1], value.fields[2]
        for index, byte in enumerate(value.bytes[8:]):
            guid.data4[index] = byte
        pointer = ctypes.c_wchar_p()
        shell32 = ctypes.WinDLL("shell32")
        ole32 = ctypes.WinDLL("ole32")
        if shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(pointer)) != 0:
            return None
        try:
            return Path(pointer.value) if pointer.value else None
        finally:
            ole32.CoTaskMemFree(pointer)
    except (AttributeError, ImportError, OSError, ValueError):
        return None


def _data_families(parent: Path) -> tuple[Path, Path]:
    """Match platform_paths without importing platformdirs into standalone setup."""
    return (
        parent / DATA_FOLDER_NAME / PATH_VERSION,
        parent / CURRENT_DATA_FOLDER_NAME / PATH_VERSION,
    )


def windows_locations(
    *,
    home: Path,
    local: Path,
    roaming: Path,
    programs: Path,
    desktop: Path,
    startup: Path,
    temp: Path,
    select: SelectFolder = choose_data_folder,
) -> Locations:
    choice = select(*_data_families(local / APP_AUTHOR))
    return Locations(
        platform="win32",
        home=home,
        temp=temp,
        default_install_root=local / "Programs" / INSTALL_FOLDER_NAME,
        app_data_dir=choice.path,
        app_data_roots=(choice.path.parent,),
        data_notice=choice.notice,
        local_app_data=local,
        roaming_app_data=roaming,
        start_menu=programs,
        desktop=desktop,
        startup=startup,
        winget_links=local / "Microsoft" / "WinGet" / "Links",
        winget_packages=local / "Microsoft" / "WinGet" / "Packages",
        huggingface_cache=home / ".cache" / "huggingface" / "hub",
    )


def posix_locations(
    *,
    platform: str,
    home: Path,
    temp: Path,
    environ: Mapping[str, str] | None = None,
    select: SelectFolder = choose_data_folder,
) -> Locations:
    env = environ or {}

    def xdg(variable: str, default: Path) -> Path:
        value = env.get(variable, "")
        return Path(value) if value and Path(value).is_absolute() else default

    if platform == "darwin":
        support = home / "Library" / "Application Support"
        choice = select(*_data_families(support))
        return Locations(
            platform=platform,
            home=home,
            temp=temp,
            default_install_root=support / INSTALL_FOLDER_NAME,
            app_data_dir=choice.path,
            data_notice=choice.notice,
            app_data_roots=(
                choice.path.parent,
                home / "Library" / "Caches" / choice.path.parent.name,
                home / "Library" / "Logs" / choice.path.parent.name,
            ),
            applications=home / "Applications",
            launch_agents=home / "Library" / "LaunchAgents",
            desktop=home / "Desktop",
            user_bin=home / ".local" / "bin",
            huggingface_cache=home / ".cache" / "huggingface" / "hub",
        )
    data_home = xdg("XDG_DATA_HOME", home / ".local" / "share")
    config_home = xdg("XDG_CONFIG_HOME", home / ".config")
    cache_home = xdg("XDG_CACHE_HOME", home / ".cache")
    state_home = xdg("XDG_STATE_HOME", home / ".local" / "state")
    choice = select(*_data_families(data_home))
    return Locations(
        platform=platform,
        home=home,
        temp=temp,
        default_install_root=data_home / INSTALL_FOLDER_NAME,
        app_data_dir=choice.path,
        data_notice=choice.notice,
        app_data_roots=(
            choice.path.parent,
            cache_home / choice.path.parent.name,
            state_home / choice.path.parent.name,
        ),
        applications=data_home / "applications",
        autostart=config_home / "autostart",
        desktop=home / "Desktop",
        user_bin=home / ".local" / "bin",
        huggingface_cache=cache_home / "huggingface" / "hub",
    )


def real_locations(
    platform: str = sys.platform,
    environ: Mapping[str, str] | None = None,
    *,
    select: SelectFolder = choose_data_folder,
) -> Locations:
    """This user's real folders (the shell's known folders on Windows)."""

    env = os.environ if environ is None else environ
    home = Path.home()
    temp = Path(env.get("TEMP") or env.get("TMPDIR") or tempfile.gettempdir())
    if platform == "win32":
        local = _windows_known_folder("local") or Path(
            env.get("LOCALAPPDATA", home / "AppData/Local")
        )
        roaming = _windows_known_folder("roaming") or Path(
            env.get("APPDATA", home / "AppData/Roaming")
        )
        programs = _windows_known_folder("programs") or (
            roaming / "Microsoft" / "Windows" / "Start Menu" / "Programs"
        )
        return windows_locations(
            home=_windows_known_folder("profile") or home,
            local=local,
            roaming=roaming,
            programs=programs,
            desktop=_windows_known_folder("desktop") or home / "Desktop",
            startup=_windows_known_folder("startup") or programs / "Startup",
            temp=temp,
            select=select,
        )
    return posix_locations(platform=platform, home=home, temp=temp, select=select, environ=env)


def sandbox_locations(
    root: Path, platform: str = sys.platform, *, select: SelectFolder = choose_data_folder
) -> Locations:
    """Every folder under ``root`` (the tests' sandbox)."""

    home = root / "home"
    temp = root / "temp"
    if platform == "win32":
        local = home / "AppData" / "Local"
        roaming = home / "AppData" / "Roaming"
        programs = roaming / "Microsoft" / "Windows" / "Start Menu" / "Programs"
        return windows_locations(
            home=home,
            local=local,
            roaming=roaming,
            programs=programs,
            desktop=home / "Desktop",
            startup=programs / "Startup",
            temp=temp,
            select=select,
        )
    return posix_locations(platform=platform, home=home, temp=temp, select=select, environ={})


def sandbox_environment(
    root: Path, locations: Locations, base: Mapping[str, str]
) -> dict[str, str]:
    """The environment every program started in a sandbox gets."""

    xdg_folders = {
        "XDG_DATA_HOME": locations.home / ".local" / "share",
        "XDG_CONFIG_HOME": locations.home / ".config",
        "XDG_CACHE_HOME": locations.home / ".cache",
        "XDG_STATE_HOME": locations.home / ".local" / "state",
    }
    env = {
        key: value
        for key, value in base.items()
        if key not in _CLEARED_VARIABLES
        and key not in xdg_folders
        and not key.upper().startswith((BEATNEAT_PREFIX, LEGACY_PREFIX))
    }
    # On macOS the synthetic home already redirects the native Library folders.
    if locations.platform != "darwin":
        env.update({key: str(folder) for key, folder in xdg_folders.items()})
    hooks = root / "hooks"
    env.update(
        {
            "HOME": str(locations.home),
            "USERPROFILE": str(locations.home),
            "TEMP": str(locations.temp),
            "TMP": str(locations.temp),
            "TMPDIR": str(locations.temp),
            "HF_HOME": str(locations.home / ".cache" / "huggingface"),
            "PYTHONPATH": str(hooks),
            "PYTHON_KEYRING_BACKEND": "sandbox_keyring.SandboxKeyring",
            SANDBOX_VARIABLE: str(root),
            "UV_PYTHON_DOWNLOADS": "never",
            "UV_OFFLINE": "1",
            "UV_NO_CONFIG": "1",
            "BEATNEAT_WORKER_PROCESSES_CAP": "2",
        }
    )
    if locations.local_app_data is not None:
        env["LOCALAPPDATA"] = str(locations.local_app_data)
    if locations.roaming_app_data is not None:
        env["APPDATA"] = str(locations.roaming_app_data)
    return env


def install_sandbox_hooks(root: Path) -> Path:
    """Copy the sandbox's ``sitecustomize`` and fake keyring into ``root/hooks``."""

    from beatneat.installer import sandbox as sandbox_package

    source = Path(sandbox_package.__file__).parent
    hooks = root / "hooks"
    hooks.mkdir(parents=True, exist_ok=True)
    for name in ("sitecustomize.py", "sandbox_keyring.py"):
        shutil.copyfile(source / name, hooks / name)
    return hooks


def base_python(executable: str | None = None, platform: str = sys.platform) -> Path:
    """The real interpreter behind this one (a venv's base; links and junctions followed)."""

    candidate = executable or getattr(sys, "_base_executable", None) or sys.executable
    path = Path(candidate)
    if platform == "win32":
        try:
            return Path(os.path.realpath(path))
        except (OSError, ValueError):
            return path
    return path


def missing_parents(path: Path) -> list[str]:
    """The folders above ``path`` that do not exist yet, deepest first."""

    missing: list[str] = []
    parent = path.parent
    while not parent.exists() and parent.parent != parent:
        missing.append(str(parent))
        parent = parent.parent
    return missing


def remove_empty(folders: list[str]) -> None:
    for folder in folders:
        with contextlib.suppress(OSError):
            Path(folder).rmdir()


def is_within(path: Path, root: Path) -> bool:
    try:
        Path(os.path.abspath(path)).relative_to(Path(os.path.abspath(root)))
    except ValueError:
        return False
    return True


@dataclass(slots=True)
class InstallerEnvironment:
    """The installer's view of the machine (or of its sandbox)."""

    platform: str
    locations: Locations
    python: Path
    uv: Path | None = None
    sandbox: Path | None = None
    offline: bool = False
    base_environ: dict[str, str] = field(default_factory=dict)
    faults: frozenset[str] = frozenset()
    runner: CommandRunner = run_command
    spawner: ProcessSpawner = spawn_process
    # Where tools are looked up (PATH); tests give a controlled value.
    tool_search_path: str | None = None
    uv_cache_dir: str | None = None
    sleep: Callable[[float], None] = time.sleep

    @property
    def windows(self) -> bool:
        return self.platform == "win32"

    def child_env(
        self, extra: Mapping[str, str] | None = None, *, app_venv: Path | None = None
    ) -> dict[str, str]:
        """The environment of a program the installer starts; ``app_venv`` (a program of an
        installed version) cleans it for that version (:func:`app_environment`)."""

        if self.sandbox is not None:
            env = sandbox_environment(self.sandbox, self.locations, self.base_environ)
            if self.uv_cache_dir:
                env["UV_CACHE_DIR"] = self.uv_cache_dir
        else:
            env = {k: v for k, v in self.base_environ.items() if k not in _CLEARED_VARIABLES}
            if self.offline:
                env["UV_OFFLINE"] = "1"
        if app_venv is not None:
            # An unattended sandbox can explicitly select its own bundled offscreen plugin.
            offscreen = self.sandbox is not None and env.get("QT_QPA_PLATFORM") == "offscreen"
            env = app_environment(env, app_venv, platform=self.platform)
            if offscreen:
                env["QT_QPA_PLATFORM"] = "offscreen"
        if extra:
            env.update(extra)
        return env

    def run(
        self,
        argv: Sequence[str | Path],
        *,
        cwd: Path | None = None,
        stdin: str | None = None,
        timeout: float | None = 600.0,
        extra_env: Mapping[str, str] | None = None,
        interactive: bool = False,
        app_venv: Path | None = None,
        on_stderr_line: Callable[[str], None] | None = None,
        keep_running: Callable[[], bool] | None = None,
    ) -> CommandResult:
        # Only the listeners a caller gives are passed on, so a runner that knows neither works.
        listeners: dict[str, Any] = {}
        if on_stderr_line is not None:
            listeners["on_stderr_line"] = on_stderr_line
        if keep_running is not None:
            listeners["keep_running"] = keep_running
        return self.runner(
            [str(part) for part in argv],
            cwd=cwd,
            stdin=stdin,
            timeout=timeout,
            env=self.child_env(extra_env, app_venv=app_venv),
            interactive=interactive,
            **listeners,
        )

    def spawn(
        self,
        argv: Sequence[str | Path],
        *,
        cwd: Path | None = None,
        log_path: Path | None = None,
        extra_env: Mapping[str, str] | None = None,
        app_venv: Path | None = None,
    ) -> ProcessHandle:
        return self.spawner(
            [str(part) for part in argv],
            cwd=cwd,
            env=self.child_env(extra_env, app_venv=app_venv),
            log_path=log_path,
        )

    def fault(self, name: str) -> None:
        """Raise the failure a sandboxed test injected under ``name``."""

        if self.sandbox is not None and name in self.faults:
            raise InjectedFault(f"injected failure: {name}")

    def guard(self, path: Path) -> Path:
        """``path``, refused in a sandbox when it is outside the sandbox."""

        if self.sandbox is not None and not is_within(path, self.sandbox):
            raise SandboxViolation(f"refused outside the sandbox: {path}")
        return path

    def with_runner(self, runner: CommandRunner) -> InstallerEnvironment:
        return replace(self, runner=runner)


def parse_faults(environ: Mapping[str, str]) -> frozenset[str]:
    raw = environment_value(FAULTS_VARIABLE, environment=environ) or ""
    return frozenset(part.strip() for part in raw.split(",") if part.strip())


def find_uv(explicit: str | None, environ: Mapping[str, str], home: Path) -> Path | None:
    """The uv executable: the one named, then PATH, then uv's usual install folders."""

    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    found = shutil.which("uv", path=environ.get("PATH"))
    if found:
        candidates.append(Path(found))
    exe = "uv.exe" if os.name == "nt" else "uv"
    candidates.extend((home / ".local" / "bin" / exe, home / ".cargo" / "bin" / exe))
    for candidate in candidates:
        if candidate.is_file():
            try:
                return Path(os.path.realpath(candidate))
            except (OSError, ValueError):
                return candidate
    return None


__all__ = [
    "APP_AUTHOR",
    "FAULTS_VARIABLE",
    "PATH_VERSION",
    "SANDBOX_VARIABLE",
    "CommandResult",
    "CommandRunner",
    "InjectedFault",
    "InstallerEnvironment",
    "Locations",
    "ProcessHandle",
    "ProcessSpawner",
    "SandboxViolation",
    "base_python",
    "find_uv",
    "install_sandbox_hooks",
    "is_within",
    "parse_faults",
    "posix_locations",
    "real_locations",
    "run_command",
    "sandbox_environment",
    "sandbox_locations",
    "spawn_process",
    "windows_locations",
]
