"""Open the guided add-on step from the desktop."""

from __future__ import annotations

import shutil
import subprocess  # nosec B404 # explicit installed interpreter and fixed arguments
import sys
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices

from beatneat.installer.layout import InstallLayout, LayoutError
from beatneat.optional_addons import ADDON_SETUP_GUIDE


def guided_addon_command(source_file: Path, platform: str) -> list[str] | None:
    """Find the installed guide using the active version and its existing pointer."""
    try:
        source = source_file.resolve(strict=True)
        version = source.parents[3]
        if source.parents[2].name != "src" or version.parent.name != "versions":
            return None
        layout = InstallLayout(version.parent.parent)
        pointer = layout.read_pointer()
        manifest = layout.read_manifest()
        if (
            pointer is None
            or manifest is None
            or pointer.active != version.name
            or manifest.active != version.name
            or Path(manifest.root).resolve() != layout.root
        ):
            return None
        python = layout.venv_python(version.name, platform)
        if not python.is_file():
            return None
        if platform == "darwin":
            launcher = layout.bin / "beatneat-addons.command"
            if launcher.is_file():
                return ["/usr/bin/open", "-a", "Terminal", str(launcher)]
            return None
        return [
            str(python),
            "-I",
            "-m",
            "beatneat.installer.cli",
            "--root",
            str(layout.root),
            "modify",
        ]
    except (IndexError, OSError, LayoutError):
        return None


def open_addon_setup() -> None:
    command = (
        None
        if getattr(sys, "frozen", False)
        else guided_addon_command(Path(__file__), sys.platform)
    )
    if command is None or not _launch(command, sys.platform):
        QDesktopServices.openUrl(QUrl(ADDON_SETUP_GUIDE))


def _launch(command: list[str], platform: str) -> bool:
    try:
        if platform == "win32":
            subprocess.Popen(  # nosec B603 # installed interpreter, no shell, user clicked
                command,
                creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
                close_fds=True,
            )
            return True
        if platform == "darwin":
            subprocess.Popen(command, close_fds=True)  # nosec B603
            return True
        if terminal := shutil.which("xdg-terminal-exec"):
            subprocess.Popen([terminal, *command], close_fds=True)  # nosec B603
            return True
        if terminal := shutil.which("x-terminal-emulator"):
            subprocess.Popen([terminal, "-e", *command], close_fds=True)  # nosec B603
            return True
    except OSError:
        return False
    return False
