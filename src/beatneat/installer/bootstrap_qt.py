"""Select a graphical setup without writing to the planned installation."""

from __future__ import annotations

import importlib.util
import re
import sys
import tomllib
from collections.abc import Mapping, Sequence
from pathlib import Path
from tempfile import TemporaryDirectory

from beatneat.installer.environment import InstallerEnvironment, is_within
from beatneat.installer.layout import InstallLayout
from beatneat.installer.steps import BOOTSTRAP_CODE
from beatneat.installer.ui import Console

_BOOTSTRAP_PREFIX = "mp3-cleaner-setup-window-"
_DEPS = frozenset({"pyside6-essentials", "shiboken6"})


def graphical_session_available(platform: str, environ: Mapping[str, str]) -> bool:
    if environ.get("QT_QPA_PLATFORM", "").casefold() in {"offscreen", "minimal", "vnc"}:
        return False
    if platform == "win32":
        return environ.get("SESSIONNAME", "").casefold() != "services"
    return platform == "darwin" or (
        platform.startswith("linux")
        and bool(environ.get("DISPLAY") or environ.get("WAYLAND_DISPLAY"))
    )


def _qt_requirements(lock: Path) -> str:
    packages = tomllib.loads(lock.read_text(encoding="utf-8"))["package"]
    requirements: dict[str, str] = {}
    for package in packages:
        name = package.get("name")
        if name not in _DEPS:
            continue
        version = package.get("version", "")
        if name in requirements or not re.fullmatch(r"\d+(?:\.\d+)+", version):
            raise ValueError("The locked setup runtime has an invalid package version.")
        if package.get("source") != {"registry": "https://pypi.org/simple"}:
            raise ValueError("The locked setup runtime must come from the public package index.")
        hashes = [item.get("hash", "") for item in package.get("wheels", [])]
        if not hashes or not all(re.fullmatch(r"sha256:[0-9a-f]{64}", value) for value in hashes):
            raise ValueError("The locked setup runtime is missing its wheel hashes.")
        requirements[name] = f"{name}=={version} " + " ".join(
            f"--hash={value}" for value in sorted(set(hashes))
        )
    if set(requirements) != _DEPS:
        raise ValueError("The locked setup runtime is incomplete.")
    return "\n".join(requirements[key] for key in sorted(requirements)) + "\n"


def _python_for_window(
    env: InstallerEnvironment, layout: InstallLayout, source: Path, scratch: Path, console: Console
) -> tuple[Path, Path | None] | None:
    current = Path(sys.executable)
    if not is_within(current, layout.root) and importlib.util.find_spec("PySide6") is not None:
        return current, Path(sys.prefix)
    if env.uv is None:
        return None
    requirements = scratch / "qt-requirements.txt"
    requirements.write_text(_qt_requirements(source / "uv.lock"), encoding="utf-8")
    venv = scratch / "runtime"
    created = env.run(
        [
            env.uv,
            "--no-config",
            "venv",
            "--no-project",
            "--no-python-downloads",
            "--python",
            env.python,
            venv,
        ],
        cwd=scratch,
        timeout=60,
    )
    if not created.ok:
        return None
    python = venv / ("Scripts/python.exe" if env.windows else "bin/python")
    command: list[str | Path] = [
        env.uv,
        "--no-config",
        "pip",
        "install",
        "--python",
        python,
        "--no-deps",
        "--no-build",
        "--require-hashes",
        "--index-url",
        "https://pypi.org/simple",
        "-r",
        requirements,
    ]
    if not env.run([*command, "--offline"], cwd=scratch, timeout=300).ok:
        if env.offline or not console.confirm(
            "Download the pinned, temporary window runtime? You can continue in the terminal.",
            False,
        ):
            return None
        if not env.run(command, cwd=scratch, timeout=900).ok:
            return None
    return python, venv


def _safe_handoff(path: Path, env: InstallerEnvironment) -> bool:
    return (
        path.name == "ready"
        and path.parent.name.startswith(_BOOTSTRAP_PREFIX)
        and path.parent.parent.resolve() == env.locations.temp.resolve()
        and not path.parent.is_symlink()
        and not path.parent.is_junction()
    )


def mark_graphical_ready(path: Path, env: InstallerEnvironment) -> None:
    """The parent falls back only if the graphical child never reached a usable window."""
    if not _safe_handoff(path, env):
        raise ValueError("The setup window's handoff directory is invalid.")
    with path.open("x", encoding="utf-8") as handle:
        handle.write("ready\n")


def launch_graphical(
    env: InstallerEnvironment,
    layout: InstallLayout,
    source: Path,
    arguments: Sequence[str],
    console: Console,
) -> int | None:
    """Run Qt separately so an unavailable platform plugin can fall back to text."""
    try:
        directory = TemporaryDirectory(
            prefix=_BOOTSTRAP_PREFIX, dir=env.locations.temp, ignore_cleanup_errors=True
        )
    except OSError:
        return None
    with directory as name:
        scratch = Path(name)
        try:
            runtime = _python_for_window(env, layout, source, scratch, console)
        except (OSError, ValueError, KeyError):
            return None
        if runtime is None:
            return None
        python, venv = runtime
        ready = scratch / "ready"
        result = env.run(
            [
                python,
                "-I",
                "-B",
                "-c",
                BOOTSTRAP_CODE,
                source / "src",
                "--graphical-handoff",
                ready,
                *arguments,
            ],
            cwd=env.locations.home,
            timeout=None,
            interactive=True,
            app_venv=venv,
        )
        return result.returncode if ready.is_file() else None
