"""The test suite routes platform defaults to a private directory at collection."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from platformdirs import PlatformDirs

from beatneat.config import AppPaths

_COLLECTED_ROOT = os.environ.get("MP3_CLEANER_PYTEST_APPDATA")
_COLLECTED_APP_PATHS = AppPaths.from_platform()


def test_platform_defaults_resolve_inside_the_pytest_session(isolated_app_data: Path) -> None:
    assert str(isolated_app_data) == _COLLECTED_ROOT
    directories = PlatformDirs("Test Application", version="v1")
    for path in (
        directories.user_data_path,
        directories.user_cache_path,
        directories.user_config_path,
        directories.user_log_path,
        _COLLECTED_APP_PATHS.data_dir,
        _COLLECTED_APP_PATHS.cache_dir,
        _COLLECTED_APP_PATHS.log_dir,
        Path(os.environ["LOCALAPPDATA"]),
        Path(os.environ["APPDATA"]),
    ):
        assert path.is_relative_to(isolated_app_data)


def test_the_redirect_outside_windows_needs_no_private_function_of_platformdirs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Runs on Windows too: platformdirs 4.14 changed the function the redirect called, and only
    the Linux lanes noticed."""

    from platformdirs.api import PlatformDirsABC
    from platformdirs.unix import Unix
    from tests.platform_path_isolation import AppDataIsolation

    isolation = object.__new__(AppDataIsolation)
    isolation.root = tmp_path
    monkeypatch.setattr(Unix, "user_data_dir", isolation._redirected_property("data"))
    for name in [name for name in vars(PlatformDirsABC) if name.startswith("_append")]:
        monkeypatch.delattr(PlatformDirsABC, name)
    assert Unix().user_data_dir == str(tmp_path / "data")
    assert Unix("App", "Author").user_data_dir == str(tmp_path / "data" / "App")
    versioned = Unix("App", "Author", version="v1", ensure_exists=True)
    assert versioned.user_data_path == tmp_path / "data" / "App" / "v1"
    assert versioned.user_data_path.is_dir()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows shell folders")
def test_inherited_overrides_cannot_hide_shell_folders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from platformdirs import windows
    from tests.platform_path_isolation import _directory_key, _user_app_data_bases

    shell = {
        "CSIDL_LOCAL_APPDATA": str(tmp_path / "shell-local"),
        "CSIDL_APPDATA": str(tmp_path / "shell-roaming"),
    }
    monkeypatch.setattr(windows, "get_win_folder_via_ctypes", shell.__getitem__)
    monkeypatch.setenv("MP3_CLEANER_PYTEST_APPDATA", str(tmp_path / "parent"))
    for folder in ("LOCAL_APPDATA", "APPDATA"):
        monkeypatch.setenv(f"WIN_PD_OVERRIDE_{folder}", str(tmp_path / "parent" / folder))
    protected = _user_app_data_bases()
    for path in shell.values():
        assert _directory_key(path) + os.sep in protected


@pytest.mark.skipif(sys.platform != "win32", reason="platformdirs reads XDG_* elsewhere")
def test_a_child_process_resolves_the_application_folders_inside_the_session(
    isolated_app_data: Path,
) -> None:
    """0.8.64: a child process gets only the environment, and platformdirs on Windows asks the
    shell, not LOCALAPPDATA: its own override (WIN_PD_OVERRIDE_LOCAL_APPDATA) must be set. The
    child only names the folders; it creates nothing."""

    script = (
        "from beatneat.platform_paths import platform_cache_dir, platform_data_dir\n"
        "print(platform_data_dir()); print(platform_cache_dir())\n"
    )
    completed = subprocess.run(  # nosec B603 - this interpreter, fixed code
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )
    folders = [Path(line) for line in completed.stdout.splitlines() if line.strip()]
    assert len(folders) == 2
    assert all(folder.is_relative_to(isolated_app_data) for folder in folders), folders


_CHILD_CONFTEST = """\
import os
from pathlib import Path
from tests.platform_path_isolation import AppDataIsolation

isolation = AppDataIsolation(extra_protected_bases=(Path(os.environ["CXT_PROTECTED_BASE"]),))

def pytest_configure(config):
    isolation.configure(config)
"""
_CHILD_TEST = """\
import os
from pathlib import Path

import pytest
from platformdirs import PlatformDirs

ROOT = Path(os.environ["MP3_CLEANER_PYTEST_APPDATA"])
TARGET = Path(os.environ["CXT_PROTECTED_BASE"]) / "Example Author" / "MP3 Cleaner" / "probe.txt"

def test_collection_starts_with_a_fresh_root():
    assert ROOT != Path(os.environ["CXT_PARENT_ROOT"])
    assert PlatformDirs("Example Application").user_cache_path.is_relative_to(ROOT)

@pytest.mark.parametrize("operation", ("absolute", "resolve", "open", "stat", "caught"))
def test_protected_path(operation):
    if operation == "caught":
        with pytest.raises(pytest.fail.Exception):
            TARGET.resolve()
    elif operation == "open":
        TARGET.open("w", encoding="utf-8").close()
    else:
        getattr(TARGET, operation)()
"""


def test_a_child_pytest_refuses_a_protected_path_and_names_the_test(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    protected = tmp_path / "simulated-user-app-data"
    (tmp_path / "conftest.py").write_text(_CHILD_CONFTEST, encoding="utf-8")
    (tmp_path / "test_probe.py").write_text(_CHILD_TEST, encoding="utf-8")
    environment = dict(os.environ)
    environment["PYTHONPATH"] = str(root)
    environment["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    environment["CXT_PROTECTED_BASE"] = str(protected)
    environment["CXT_PARENT_ROOT"] = os.environ["MP3_CLEANER_PYTEST_APPDATA"]
    environment.pop("PYTEST_ADDOPTS", None)
    completed = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "test_probe.py"],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert completed.returncode == 1, completed.stdout + completed.stderr
    assert "5 failed, 1 passed" in completed.stdout
    for operation in ("absolute", "resolve", "open", "stat", "caught"):
        assert (
            f"test_probe.py::test_protected_path[{operation}]: attempted to use the real "
            "BeatNeat application folders"
        ) in completed.stdout
    assert not protected.exists()


_UV_CHILD = """\
import os
import subprocess
from pathlib import Path
from unittest.mock import patch

from tests.platform_path_isolation import AppDataIsolation

root = Path(os.environ["CXT_UV_ROOT"])
expected = str(root / "package cache")
override = "UV_CACHE_DIR" in os.environ
before = {key: os.environ[key] for key in ("LOCALAPPDATA", "APPDATA", "XDG_CACHE_HOME")}

def cache_dir(arguments, **_options):
    assert arguments == ["synthetic-uv", "cache", "dir"]
    assert {key: os.environ[key] for key in before} == before
    return subprocess.CompletedProcess(arguments, 0, stdout=expected + "\\n", stderr="")

with patch("shutil.which", return_value="synthetic-uv"), patch(
    "subprocess.run", side_effect=cache_dir
) as probe:
    isolation = AppDataIsolation()

try:
    assert os.environ.get("UV_CACHE_DIR") == expected
    assert probe.call_count == int(not override)
    assert Path(os.environ["LOCALAPPDATA"]).is_relative_to(isolation.root)
    assert Path(os.environ["XDG_CACHE_HOME"]).is_relative_to(isolation.root)

    from beatneat.installer.cli import build_environment, build_parser

    args = build_parser().parse_args(["--sandbox", str(root / "installer"), "status"])
    with patch(
        "beatneat.installer.cli._uv_cache_dir",
        side_effect=AssertionError("Installer must inherit the cache selected before isolation."),
    ):
        installer = build_environment(args)
    child = installer.child_env()
    assert child["UV_CACHE_DIR"] == expected
    assert Path(child["XDG_CACHE_HOME"]).is_relative_to(installer.locations.home)
finally:
    isolation.close()
"""


def test_isolation_keeps_the_package_cache_for_offline_installers(tmp_path: Path) -> None:
    checkout = Path(__file__).resolve().parents[2]
    for scenario in ("inherited", "discovered"):
        root = tmp_path / scenario
        root.mkdir()
        environment = dict(os.environ)
        environment["PYTHONPATH"] = str(checkout)
        environment["CXT_UV_ROOT"] = str(root)
        environment["LOCALAPPDATA"] = str(root / "prior-local")
        environment["APPDATA"] = str(root / "prior-roaming")
        environment["XDG_CACHE_HOME"] = str(root / "prior-xdg")
        environment.pop("MP3_CLEANER_PYTEST_APPDATA", None)
        if scenario == "inherited":
            environment["UV_CACHE_DIR"] = str(root / "package cache")
        else:
            environment.pop("UV_CACHE_DIR", None)
        completed = subprocess.run(
            [sys.executable, "-c", _UV_CHILD],
            cwd=root,
            env=environment,
            capture_output=True,
            encoding="utf-8",
            check=False,
            timeout=120,
        )
        assert completed.returncode == 0, scenario + "\n" + completed.stdout + completed.stderr
        assert not (root / "package cache").exists()


@pytest.mark.parametrize("folder", ["MP3 Cleaner", "BeatNeat", "beatneat"])
def test_both_data_families_are_protected(tmp_path: Path, folder: str) -> None:
    from tests.platform_path_isolation import AppDataIsolation, _directory_key

    guard = AppDataIsolation.__new__(AppDataIsolation)
    guard._active = True
    guard._protected_bases = (_directory_key(str(tmp_path)) + os.sep,)
    guard.violations = {}
    with pytest.raises(pytest.fail.Exception, match="real BeatNeat application folders"):
        guard._check(tmp_path / "Example Author" / folder / "v0")
    guard._check(tmp_path / "sandbox" / "Example Author" / folder / "v0")
