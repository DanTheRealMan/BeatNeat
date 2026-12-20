"""install.ps1 and install.sh: find uv (or ask before installing it), find Python 3.12, start the
installer. uv is a local stand-in here: nothing is downloaded."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from tests.installer_fixtures import REPOSITORY_ROOT

BASE_PYTHON = os.path.realpath(getattr(sys, "_base_executable", sys.executable))


def _windows_environment(tmp_path: Path, path: list[Path]) -> dict[str, str]:
    system_root = os.environ.get("SYSTEMROOT", r"C:\Windows")
    system = Path(system_root) / "System32"
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    return {
        "SYSTEMROOT": system_root,
        "SystemDrive": os.environ.get("SYSTEMDRIVE", "C:"),
        "PATH": os.pathsep.join(
            [*map(str, path), str(system), str(system / "WindowsPowerShell" / "v1.0")]
        ),
        "USERPROFILE": str(home),
        "TEMP": str(tmp_path),
        "TMP": str(tmp_path),
        "PSModulePath": os.environ.get("PSMODULEPATH", ""),
        "PATHEXT": os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD"),
    }


def _powershell(script_args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    powershell = (
        Path(env["SYSTEMROOT"]) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    )
    return subprocess.run(
        [
            str(powershell),
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(REPOSITORY_ROOT / "install.ps1"),
            *script_args,
        ],
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )


@pytest.mark.skipif(sys.platform != "win32", reason="install.ps1 is the Windows bootstrap")
def test_install_ps1_finds_uv_and_python_and_starts_the_installer(tmp_path: Path) -> None:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    (fake_bin / "uv.cmd").write_text(
        f'@echo off\r\nif "%1 %2"=="python find" (echo {BASE_PYTHON}& exit /b 0)\r\nexit /b 1\r\n',
        encoding="utf-8",
    )

    result = _powershell(
        ["--sandbox", str(tmp_path / "sandbox"), "--plain", "status"],
        _windows_environment(tmp_path, [fake_bin]),
    )

    assert result.returncode == 2, result.stdout + result.stderr
    assert "uv.cmd" in result.stdout and "Python:" in result.stdout
    assert "BeatNeat is not installed here" in result.stdout


@pytest.mark.skipif(sys.platform != "win32", reason="install.ps1 is the Windows bootstrap")
def test_install_ps1_never_downloads_uv_without_consent(tmp_path: Path) -> None:
    stand_in = tmp_path / "uv-installer.ps1"
    stand_in.write_text(
        "New-Item -ItemType File -Path $env:TEMP\\installer-ran | Out-Null\n", encoding="utf-8"
    )
    env = _windows_environment(tmp_path, [])
    env["BEATNEAT_SETUP_UV_INSTALLER"] = str(stand_in)

    result = _powershell(["status"], env)

    assert result.returncode == 2
    assert "uv is needed" in result.stdout
    assert not (tmp_path / "installer-ran").exists()


@pytest.mark.skipif(
    sys.platform != "win32" or shutil.which("uv") is None, reason="needs Windows and a uv to copy"
)
def test_install_ps1_runs_the_uv_installer_with_yes(tmp_path: Path) -> None:
    uv = os.path.realpath(str(shutil.which("uv")))
    stand_in = tmp_path / "uv-installer.ps1"
    stand_in.write_text(
        "$target = Join-Path $env:USERPROFILE '.local\\bin'\n"
        "New-Item -ItemType Directory -Force -Path $target | Out-Null\n"
        f"Copy-Item -LiteralPath '{uv}' -Destination (Join-Path $target 'uv.exe')\n",
        encoding="utf-8",
    )
    env = _windows_environment(tmp_path, [])
    env["BEATNEAT_SETUP_UV_INSTALLER"] = str(stand_in)
    env["APPDATA"] = os.environ.get("APPDATA", "")
    env["LOCALAPPDATA"] = os.environ.get("LOCALAPPDATA", "")

    result = _powershell(
        ["--yes", "--sandbox", str(tmp_path / "sandbox"), "--plain", "status"], env
    )

    assert (tmp_path / "home" / ".local" / "bin" / "uv.exe").is_file()
    assert "Python:" in result.stdout, result.stdout + result.stderr


def _posix_environment(tmp_path: Path, path: list[Path]) -> dict[str, str]:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    return {
        "PATH": os.pathsep.join([*map(str, path), "/usr/bin", "/bin"]),
        "HOME": str(home),
        "TMPDIR": str(tmp_path),
    }


def _fake_uv(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    uv = folder / "uv"
    uv.write_text(
        "#!/bin/sh\n"
        f'if [ "$1" = python ] && [ "$2" = find ]; then echo "{BASE_PYTHON}"; exit 0; fi\n'
        "exit 1\n",
        encoding="utf-8",
    )
    uv.chmod(0o755)
    return uv


def _sh(arguments: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["sh", str(REPOSITORY_ROOT / "install.sh"), *arguments],
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )


@pytest.mark.skipif(sys.platform == "win32", reason="install.sh is the Linux and macOS bootstrap")
def test_install_sh_finds_uv_and_python_and_starts_the_installer(tmp_path: Path) -> None:
    _fake_uv(tmp_path / "bin")

    result = _sh(
        ["--sandbox", str(tmp_path / "sandbox"), "--plain", "status"],
        _posix_environment(tmp_path, [tmp_path / "bin"]),
    )

    assert result.returncode == 2, result.stdout + result.stderr
    assert "BeatNeat is not installed here" in result.stdout


@pytest.mark.skipif(sys.platform == "win32", reason="install.sh is the Linux and macOS bootstrap")
def test_install_sh_asks_before_installing_uv(tmp_path: Path) -> None:
    stand_in = tmp_path / "uv-installer.sh"
    fake = _fake_uv(tmp_path / "source")
    stand_in.write_text(
        f'mkdir -p "$HOME/.local/bin"\ncp "{fake}" "$HOME/.local/bin/uv"\n', encoding="utf-8"
    )
    env = _posix_environment(tmp_path, [])
    env["BEATNEAT_SETUP_UV_INSTALLER"] = str(stand_in)

    declined = _sh(["status"], env)
    assert declined.returncode == 2 and "uv is needed" in declined.stdout
    assert not (tmp_path / "home" / ".local" / "bin" / "uv").exists()

    accepted = _sh(["--yes", "--sandbox", str(tmp_path / "sandbox"), "--plain", "status"], env)
    assert (tmp_path / "home" / ".local" / "bin" / "uv").is_file()
    assert "BeatNeat is not installed here" in accepted.stdout, accepted.stdout + accepted.stderr


def test_the_bootstraps_name_only_the_official_uv_source() -> None:
    for name in ("install.ps1", "install.sh"):
        text = (REPOSITORY_ROOT / name).read_text(encoding="utf-8")
        urls = {
            part.split("'")[0].split('"')[0] for part in text.split() if part.startswith("https://")
        }
        assert {url for url in urls if "install." in url} <= {
            "https://astral.sh/uv/install.ps1",
            "https://astral.sh/uv/install.sh",
        }
        assert "--yes" in text and "MP3_CLEANER_SETUP_UV_INSTALLER" in text
        assert "BEATNEAT_SETUP_UV_INSTALLER" in text


def test_old_uv_override_neither_runs_nor_downloads(tmp_path: Path) -> None:
    if sys.platform == "win32":
        env = _windows_environment(tmp_path, [])
        stand_in = tmp_path / "old.ps1"
        stand_in.write_text("exit 41", encoding="utf-8")
        run = _powershell
    else:
        env = _posix_environment(tmp_path, [])
        stand_in = tmp_path / "old.sh"
        stand_in.write_text("exit 41", encoding="utf-8")
        run = _sh
    env["MP3_CLEANER_SETUP_UV_INSTALLER"] = str(stand_in)
    result = run(["--yes", "--sandbox", str(tmp_path / "sandbox"), "status"], env)
    assert result.returncode == 2
    assert "BEATNEAT_SETUP_UV_INSTALLER" in result.stderr
    assert str(stand_in) not in result.stderr
