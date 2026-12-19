"""Process-wide application path isolation for pytest, including collection."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from collections.abc import Generator
from functools import wraps
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import pytest
from platformdirs import PlatformDirs
from tests.temp_directory_guard import TempDirectoryGuard

_SESSION_ROOT = "MP3_CLEANER_PYTEST_APPDATA"
_APPLICATION_FOLDERS = frozenset(("mp3 cleaner", "beatneat"))
_ABSOLUTE = os.path.abspath
_GUARDED_EVENTS = {
    "open": (0,),
    "os.chdir": (0,),
    "os.listdir": (0,),
    "os.mkdir": (0,),
    "os.remove": (0,),
    "os.rename": (0, 1),
    "os.rmdir": (0,),
    "os.scandir": (0,),
    "sqlite3.connect": (0,),
}


def _uv_cache_directory() -> str | None:
    executable = shutil.which("uv")
    if executable is None:
        return None
    try:
        result = subprocess.run(
            [executable, "cache", "dir"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            check=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return None
    lines = result.stdout.strip().splitlines()
    cache = lines[-1].strip() if lines else ""
    return cache if cache and Path(cache).is_absolute() else None


def _directory_key(path: str) -> str:
    if os.name == "nt":
        path = path.replace("/", "\\")
        if path.casefold().startswith("\\\\?\\unc\\"):
            path = "\\\\" + path[8:]
        elif path.startswith("\\\\?\\"):
            path = path[4:]
    return os.path.normpath(_ABSOLUTE(path)).casefold()


def _user_app_data_bases() -> tuple[str, ...]:
    """Collect names only. A library, cache or configuration file is never opened here."""

    defaults = PlatformDirs()
    bases = {
        defaults.user_data_dir,
        defaults.user_config_dir,
        defaults.user_cache_dir,
        defaults.user_state_dir,
        defaults.user_log_dir,
    }
    if sys.platform == "win32":
        from platformdirs import windows

        # Bypass inherited overrides when identifying the Windows shell's real folders.
        bases.update(windows.get_win_folder_via_ctypes(folder) for folder in _WINDOWS_APP_DATA)
        bases.update(os.environ.get(name, "") for name in _WINDOWS_APP_DATA.values())
    elif sys.platform != "darwin":
        home = Path.home()
        bases.update(
            str(home / part) for part in (".local/share", ".config", ".cache", ".local/state")
        )
    parent_root = os.environ.get(_SESSION_ROOT)
    parent_key = _directory_key(parent_root) + os.sep if parent_root else None
    keys = {_directory_key(base) + os.sep for base in bases if base}
    return tuple(
        sorted(key for key in keys if parent_key is None or not key.startswith(parent_key))
    )


_WINDOWS_APP_DATA = {
    "CSIDL_LOCAL_APPDATA": "LOCALAPPDATA",
    "CSIDL_APPDATA": "APPDATA",
}


class AppDataIsolation:
    """Redirect platform defaults and fail before resolving or opening protected paths."""

    def __init__(
        self, *, extra_protected_bases: tuple[Path, ...] = (), track_temp_directories: bool = False
    ) -> None:
        self._temp_directories = TempDirectoryGuard() if track_temp_directories else None
        self._protected_bases = _user_app_data_bases() + tuple(
            _directory_key(str(base)) + os.sep for base in extra_protected_bases
        )
        self._patch = pytest.MonkeyPatch()
        self._patch.delenv("PYTEST_CURRENT_TEST", raising=False)
        self._active = True
        self.violations: dict[str, str] = {}
        sys.addaudithook(self._audit)
        for name in ("stat", "lstat"):
            self._patch.setattr(os, name, self._check_call(getattr(os, name)))
        for name in ("abspath", "realpath", "expanduser"):
            self._patch.setattr(
                os.path, name, self._check_call(getattr(os.path, name), check_result=True)
            )
        self._patch.setattr(Path, "absolute", self._check_call(Path.absolute, check_result=True))
        self._storage = TemporaryDirectory(prefix="mp3-cleaner-pytest-")
        self.root = Path(self._storage.name).resolve()
        self._redirect()

    def _redirect(self) -> None:
        # Offline installer sandboxes still need the dependency cache populated before pytest.
        # uv's default follows the same app-data variables the test suite redirects below.
        if "UV_CACHE_DIR" not in os.environ and (cache := _uv_cache_directory()):
            self._patch.setenv("UV_CACHE_DIR", cache)
        self._patch.setenv(_SESSION_ROOT, str(self.root))
        # 0.8.64: platformdirs' own override is named after the shell folder (CSIDL_LOCAL_APPDATA:
        # WIN_PD_OVERRIDE_LOCAL_APPDATA). The variable set here before was WIN_PD_OVERRIDE_
        # LOCALAPPDATA, which nothing reads, so a child process a test started still resolved
        # the real Local AppData; this process is redirected below either way.
        for name, override, folder in (
            ("LOCALAPPDATA", "LOCAL_APPDATA", "local"),
            ("APPDATA", "APPDATA", "roaming"),
        ):
            path = str(self.root / folder)
            self._patch.setenv(name, path)
            self._patch.setenv(f"WIN_PD_OVERRIDE_{override}", path)
        for key, folder in (
            ("XDG_DATA_HOME", "data"),
            ("XDG_CONFIG_HOME", "config"),
            ("XDG_CACHE_HOME", "cache"),
            ("XDG_STATE_HOME", "state"),
        ):
            self._patch.setenv(key, str(self.root / folder))
        if sys.platform == "win32":
            from platformdirs import windows

            get_known_folder = windows.get_win_folder

            def known_folder(name: str) -> str:
                if name in _WINDOWS_APP_DATA:
                    variable = _WINDOWS_APP_DATA[name]
                    default = self.root / ("local" if variable == "LOCALAPPDATA" else "roaming")
                    path = os.environ.get(variable, str(default))
                    for folder in _APPLICATION_FOLDERS:
                        self._check(Path(path) / folder)
                    return path
                return get_known_folder(name)

            # The Windows implementation otherwise asks the shell instead of reading APPDATA.
            self._patch.setattr(windows, "get_win_folder", known_folder)
        else:
            for name, folder in (
                ("data", "data"),
                ("config", "config"),
                ("cache", "cache"),
                ("state", "state"),
                ("log", "state/log"),
            ):
                self._patch.setattr(
                    PlatformDirs, f"user_{name}_dir", self._redirected_property(folder)
                )

    def _redirected_property(self, folder: str) -> property:
        def directory(instance: PlatformDirs) -> str:
            # As platformdirs joins them, without its private function (4.14 changed it).
            name = (instance.appname, instance.version) if instance.appname else ()
            path = (self.root / folder).joinpath(*(part for part in name if part))
            if instance.ensure_exists:
                path.mkdir(parents=True, exist_ok=True)
            return str(path)

        return property(directory)

    def _check(self, path: object) -> None:
        if not self._active or not isinstance(path, (str, bytes, os.PathLike)):
            return
        name = os.fsdecode(path)
        folded = name.casefold()
        if "mp3 cleaner" not in folded and "beatneat" not in folded:
            return
        candidate = _directory_key(name)
        for base in self._protected_bases:
            if candidate.startswith(base):
                # Accept synthetic libraries below a test temp folder in Local AppData. The
                # installed app's name is the first component, or follows its author on Windows.
                components = candidate[len(base) :].split(os.sep, 2)
                if not _APPLICATION_FOLDERS.isdisjoint(components[:2]):
                    active = os.environ.get("PYTEST_CURRENT_TEST", "")
                    test = active.rsplit(" (", 1)[0] if active else "pytest collection or setup"
                    message = f"{test}: attempted to use the real BeatNeat application folders"
                    self.violations[test] = message
                    pytest.fail(message, pytrace=False)

    def _check_call(self, function: Any, *, check_result: bool = False) -> Any:
        @wraps(function)
        def checked(path: object, *args: Any, **kwargs: Any) -> Any:
            self._check(path)
            result = function(path, *args, **kwargs)
            if check_result:
                self._check(result)
            return result

        return checked

    def _audit(self, event: str, arguments: tuple[Any, ...]) -> None:
        for index in _GUARDED_EVENTS.get(event, ()):
            self._check(arguments[index])

    def close(self) -> None:
        if not self._active:
            return
        self._active = False
        self._patch.undo()
        self._storage.cleanup()

    def configure(self, config: pytest.Config) -> None:
        config.pluginmanager.register(self)
        if self._temp_directories is not None:
            config.add_cleanup(self._temp_directories.close)
        config.add_cleanup(self.close)

    @pytest.hookimpl(trylast=True)
    def pytest_sessionfinish(self, session: pytest.Session) -> None:
        guard = self._temp_directories
        if guard is None:
            return
        issues = []
        try:
            self.close()
        except OSError as error:
            issues.append(f"Could not remove the private application-data folder: {error}")
        issues.extend(guard.survivors())
        try:
            guard.close()
        except OSError as error:
            issues.append(f"Could not remove the private process temp root: {error}")
        if issues:
            message = "Pytest left unowned temporary directories:\n" + "\n".join(issues)
            terminal = session.config.pluginmanager.get_plugin("terminalreporter")
            if terminal is None:
                print(message, file=sys.stderr)
            else:
                terminal.write_line(message)
            if session.exitstatus in (pytest.ExitCode.OK, pytest.ExitCode.NO_TESTS_COLLECTED):
                session.exitstatus = pytest.ExitCode.TESTS_FAILED

    @pytest.hookimpl(wrapper=True)
    def pytest_runtest_makereport(
        self, item: pytest.Item
    ) -> Generator[None, pytest.TestReport, pytest.TestReport]:
        report = yield
        violation = self.violations.pop(item.nodeid, None)
        if violation is not None and not report.failed:
            # A refused path still fails the test when a caller catches the exception.
            report.outcome = "failed"
            report.longrepr = violation
        return report


_isolation: AppDataIsolation | None = None


def isolate_app_data() -> AppDataIsolation:
    global _isolation
    # Some tests import tests.conftest in addition to pytest loading it as a plugin.
    if _isolation is None or not _isolation._active:
        _isolation = AppDataIsolation(track_temp_directories=True)
    return _isolation
