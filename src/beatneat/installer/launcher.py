"""BeatNeat's launcher, copied by the installer to ``<install root>/bin/launcher.py``.

Shortcuts, the sign-in start and connected AI apps start this file with the installer's
Python; it reads ``current.txt`` (the pointer) and starts the active version's own interpreter:

* ``desktop [args]``: the desktop app, windowless (``pythonw``), detached;
* ``tray [args]``: the small status menu, windowless and detached;
* ``server [args]``: the automation API server, windowless, its output in
  ``logs/automation-server.log``, detached;
* ``mcp [args]``: the MCP server on stdio (waits; the client owns it);
* ``cli [args]``: any ``beatneat`` command (waits in the calling folder);
* ``setup [args]``: the guided installer, even when the version's environment is missing.

Standard library only, and no import of BeatNeat: it must start even when a version is
broken, and say so (a message box on Windows when there is no console).
"""

from __future__ import annotations

import os
import re
import subprocess  # nosec B404 # fixed argument lists, never a shell
import sys
from pathlib import Path

ROOT = Path(os.path.abspath(__file__)).parent.parent
_VERSION_ID = re.compile(r"[0-9A-Za-z][0-9A-Za-z._-]{0,95}")
_DETACHED = 0x00000008
_NEW_GROUP = 0x00000200
_NO_WINDOW = 0x08000000
EXIT_BROKEN = 3
BOOTSTRAP_CODE = (
    "import sys;sys.path.insert(0,sys.argv[1]);del sys.argv[1];"
    "from beatneat.installer.cli import main;sys.exit(main(sys.argv[1:]))"
)


class LaunchError(RuntimeError):
    pass


def source_package(source: Path) -> Path:
    """Use the selected version's package, including on rollback before 0.8.68."""
    current = source / "beatneat"
    previous = source / "mp3_cleaner"
    if not os.path.lexists(current) and os.path.lexists(previous):
        return previous
    return current


def active_version(root: Path | None = None) -> str:
    root = ROOT if root is None else root
    try:
        text = (root / "current.txt").read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise LaunchError("current.txt (the installed version's pointer) is missing") from exc
    first = text.splitlines()[0].strip() if text.strip() else ""
    if not _VERSION_ID.fullmatch(first) or ".." in first:
        raise LaunchError("current.txt does not name an installed version")
    return first


def interpreter(root: Path, version: str, *, windowed: bool) -> Path:
    venv = root / "versions" / version / ".venv"
    if os.name == "nt":
        path = venv / "Scripts" / ("pythonw.exe" if windowed else "python.exe")
    else:
        path = venv / "bin" / "python"
    if not path.is_file():
        raise LaunchError(f"version {version} has no Python environment")
    return path


def command_for(mode: str, rest: list[str], root: Path | None = None) -> tuple[list[str], bool]:
    """The command a mode starts and whether it is started detached."""

    root = ROOT if root is None else root
    version = active_version(root)
    versions = root / "versions"
    if os.name == "nt" and any(
        path.is_symlink() or path.is_junction() for path in (versions, versions / version)
    ):
        raise LaunchError("the installed version folder was redirected")
    source = versions / version / "src"
    package = source_package(source)
    if any(path.is_symlink() or path.is_junction() for path in (source, package)):
        raise LaunchError("the installed package was redirected")
    if mode == "setup":
        if not (package / "installer" / "cli.py").is_file():
            raise LaunchError(f"version {version} has no setup")
        return [
            sys.executable,
            "-I",
            "-B",
            "-c",
            BOOTSTRAP_CODE.replace("from beatneat.", f"from {package.name}."),
            str(source),
            "--root",
            str(root),
            *rest,
        ], False
    if mode == "tray":
        if package.name != "beatneat" or not (package / "tray_runtime.py").is_file():
            raise LaunchError("this version has no BeatNeat status menu")
        program = str(interpreter(root, version, windowed=True))
        return [program, "-P", "-m", package.name, "tray", *rest], True
    if mode == "desktop":
        return [str(interpreter(root, version, windowed=True)), "-m", package.name, *rest], True
    python = str(interpreter(root, version, windowed=False))
    if mode == "server":
        return [python, "-m", package.name, "automation", "api", *rest], True
    if mode == "mcp":
        return [
            python,
            "-m",
            package.name,
            "automation",
            "mcp",
            "--transport",
            "stdio",
            *rest,
        ], False
    if mode == "cli":
        return [python, "-P", "-m", package.name, *rest], False
    raise LaunchError(f"unknown launcher mode: {mode}")


def _report(message: str) -> None:
    text = (
        f"BeatNeat cannot start: {message}.\n\n"
        "Run the BeatNeat setup's repair (beatneat-setup repair, in the install folder's "
        "bin folder) to fix it."
    )
    if sys.stderr is not None:
        print(text, file=sys.stderr)
        return
    if os.name == "nt":
        try:
            import ctypes

            ctypes.WinDLL("user32").MessageBoxW(None, text, "BeatNeat", 0x10)
        except (AttributeError, ImportError, OSError):
            pass


# Qt variables that point Qt at another installation's files (never meant for this app); the
# display settings a user sets on purpose (QT_SCALE_FACTOR, QT_FONT_DPI...) are kept.
_FOREIGN_QT_VARIABLES = (
    "QT_PLUGIN_PATH",
    "QT_QPA_PLATFORM_PLUGIN_PATH",
    "QT_QPA_FONTDIR",
    "QML_IMPORT_PATH",
    "QML2_IMPORT_PATH",
    "QT_CONF_PATH",
)
_FOREIGN_FOLDERS = (
    "\\mingw64\\",
    "\\mingw32\\",
    "\\ucrt64\\",
    "\\clang64\\",
    "\\msys64\\",
    "\\msys32\\",
    "\\git\\usr\\bin",
    "\\git\\bin",
)


def app_environment(command: list[str], environ: dict[str, str] | None = None) -> dict[str, str]:
    """The app's environment: no Qt variables pointing at another Qt installation, no MSYS or
    MinGW folders on PATH (Git Bash puts /mingw64/bin early), and the version's own Qt and
    Python folders first, so another copy of a DLL is never found before its own."""

    env = dict(os.environ if environ is None else environ)
    for key in list(env):
        if key.upper() in _FOREIGN_QT_VARIABLES:
            del env[key]
    path_key = next((key for key in env if key.upper() == "PATH"), "PATH")
    interpreter = Path(command[0])
    if os.name == "nt":
        venv = interpreter.parent.parent
        site = venv / "Lib" / "site-packages"
        first = [str(site / "PySide6"), str(site / "shiboken6"), str(interpreter.parent)]

        def foreign(entry: str) -> bool:
            text = entry.strip().strip('"')
            folded = text.replace("/", "\\").casefold().rstrip("\\") + "\\"
            return not text or text.startswith("/") or any(m in folded for m in _FOREIGN_FOLDERS)

        rest = [e for e in env.get(path_key, "").split(";") if e and not foreign(e)]
        env[path_key] = ";".join(first + [e for e in rest if e not in first])
    else:
        rest = [e for e in env.get(path_key, "").split(":") if e]
        first = [str(interpreter.parent)]
        env[path_key] = ":".join(first + [e for e in rest if e not in first])
    return env


def shell_started() -> bool:
    """A scheduler or console parent is no reason to adopt a Windows server."""
    if os.name != "nt":
        return False
    import ctypes

    try:
        shell = ctypes.WinDLL("user32")
        shell.GetShellWindow.restype = ctypes.c_void_p
        window = shell.GetShellWindow()
        parent = ctypes.c_ulong()
        if window:
            shell.GetWindowThreadProcessId(ctypes.c_void_p(window), ctypes.byref(parent))
        return bool(parent.value and parent.value == os.getppid())
    except OSError:
        return False


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    mode = arguments[0] if arguments else "desktop"
    rest = arguments[1:]
    try:
        command, detached = command_for(mode, rest)
    except LaunchError as exc:
        _report(str(exc))
        return EXIT_BROKEN
    if mode == "setup":
        return subprocess.call(command)  # nosec B603 # fixed argument list, caller's folder
    home = str(Path.home())
    if not detached:
        return subprocess.call(  # nosec B603 # fixed argument list
            command, cwd=None if mode == "cli" else home, env=app_environment(command)
        )
    environment = app_environment(command)
    environment.pop("BEATNEAT_LOGIN_LAUNCH", None)
    log = None
    if mode == "server":
        if os.name != "nt" or shell_started():
            # A hint only. The server verifies the receipt and exact command.
            environment["BEATNEAT_LOGIN_LAUNCH"] = "1"
        (ROOT / "logs").mkdir(parents=True, exist_ok=True)
        log = (ROOT / "logs" / "automation-server.log").open("ab")
    try:
        if os.name == "nt":
            flags = _NEW_GROUP | (_NO_WINDOW if mode == "server" else _DETACHED)
            subprocess.Popen(  # nosec B603 # fixed argument list
                command,
                cwd=home,
                env=environment,
                stdin=subprocess.DEVNULL,
                stdout=log or subprocess.DEVNULL,
                stderr=subprocess.STDOUT if log else subprocess.DEVNULL,
                creationflags=flags,
                close_fds=True,
            )
        else:
            subprocess.Popen(  # nosec B603 # fixed argument list
                command,
                cwd=home,
                env=environment,
                stdin=subprocess.DEVNULL,
                stdout=log or subprocess.DEVNULL,
                stderr=subprocess.STDOUT if log else subprocess.DEVNULL,
                start_new_session=True,
                close_fds=True,
            )
    except OSError as exc:
        _report(str(exc))
        return EXIT_BROKEN
    finally:
        if log is not None:
            log.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
