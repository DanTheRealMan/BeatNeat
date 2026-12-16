"""Guard Windows program removal and offer the verified, retained previous version."""

from __future__ import annotations

import ctypes
import hashlib
import os
import stat
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from beatneat.audio.formats import SUPPORTED_MEDIA_SUFFIXES
from beatneat.audio.unsupported_audio import UNSUPPORTED_AUDIO
from beatneat.data_folders import inspect_data_folder
from beatneat.installer import system
from beatneat.installer.environment import InstallerEnvironment, Locations, real_locations
from beatneat.installer.layout import Manifest
from beatneat.installer.native_receipt import NativeReceipt
from beatneat.installer.system import RealSystemActions
from beatneat.installer.uninstall_data import check_program_folder
from beatneat.platform_paths import AppPaths, DataFolderStartupError


def _inventory(root: Path, *, hashes: bool) -> dict[str, str]:
    if root.resolve(strict=True) != root:
        raise ValueError(f"Setup cannot verify the program folder at {root}.")
    result: dict[str, str] = {}
    pending = [root]
    while pending:
        for path in pending.pop().iterdir():
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode) or (
                getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            ):
                raise ValueError(f"Setup found a link in the program folder at {path}.")
            relative = path.relative_to(root).as_posix()
            if stat.S_ISDIR(info.st_mode):
                pending.append(path)
                result[relative + "/"] = ""
                continue
            suffix = path.suffix.casefold()
            if suffix in SUPPORTED_MEDIA_SUFFIXES or suffix in UNSUPPORTED_AUDIO:
                raise ValueError(f"Setup found music in the program folder at {path}.")
            if not stat.S_ISREG(info.st_mode):
                raise ValueError(f"Setup cannot verify the program file at {path}.")
            if hashes:
                with path.open("rb") as source:
                    result[relative] = hashlib.file_digest(source, "sha256").hexdigest()
    return result


def check_active(root: Path, locations: Locations) -> None:
    """The same protected library folders are authoritative for either installer."""
    if (root / ".beatneat-upgrade").exists():
        raise ValueError("Reopen Windows setup to finish the interrupted upgrade first.")
    _inventory(root, hashes=False)
    manifest = Manifest(root=str(root), python="", data_dir=str(locations.app_data_dir))
    check_program_folder(root, locations, manifest)


def _check_previous(info: NativeReceipt, locations: Locations) -> None:
    held = info.held
    if held.is_relative_to(info.root) or info.root.is_relative_to(held):
        raise ValueError(f"The two program folders overlap at {held}.")
    # An old, custom program path might since have become a music or recovery folder.
    check_active(held, locations)
    if _inventory(held, hashes=True) != info.files:
        raise ValueError(f"The previous program at {held} changed. Keep it for review.")


def offer_previous(
    root: Path,
    locations: Locations,
    *,
    confirm: Callable[[Path], bool],
    recycle: Callable[[Path], None],
) -> None:
    info = NativeReceipt.read(root)
    if not info or not info.held.exists():
        return
    _check_previous(info, locations)
    if not confirm(info.held):
        return
    if NativeReceipt.read(root) != info:
        raise ValueError("The previous program receipt changed during uninstall.")
    _check_previous(info, locations)
    recycle(info.held)


def _ask(held: Path) -> bool:
    return bool(
        ctypes.WinDLL("user32").MessageBoxW(
            None,
            f"Also move the previous program to the Recycle Bin?\n\n{held}\n\n"
            "Choose No to keep it available for going back.",
            "Previous program",
            0x124,  # Yes / No, default No
        )
        == 6
    )


def check_uninstall(arguments: Sequence[str]) -> int:
    """Only the frozen entry point dispatches this after read-only folder admission."""
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return 1
    if tuple(arguments) not in ((), ("--offer-kept",)):
        return 1
    root = Path(sys.executable).parent
    try:
        locations = real_locations(select=inspect_data_folder)
        if locations.database_path != AppPaths.from_platform().database_path:
            raise ValueError("Setup and BeatNeat disagree about the library folder.")
        # Windows PowerShell needs SystemRoot even for a read-only process
        # query. Avoid passing the rest of the launcher's environment.
        environment = InstallerEnvironment(
            "win32",
            locations,
            Path(sys.executable),
            base_environ={"SYSTEMROOT": os.environ.get("SYSTEMROOT", r"C:\Windows")},
        )
        # The check itself runs from the console launcher. Only other images
        # from this installation can block removal, never the uninstaller.
        for process in system.list_processes(environment):
            if process.pid == os.getpid() or not process.executable:
                continue
            image = Path(process.executable)
            if image.parent == root and image.name.casefold() in {
                "beatneat desktop.exe",
                "beatneat.exe",
                "mp3-cleaner.exe",
            }:
                raise ValueError(
                    "Close BeatNeat, its status icon and its servers, then try uninstalling again."
                )
        check_active(root, locations)
        if arguments:
            actions = RealSystemActions(environment)
            offer_previous(root, locations, confirm=_ask, recycle=actions.recycle)
        elif NativeReceipt.read(root):
            print("verified-previous")
    except (OSError, ValueError, DataFolderStartupError, system.ProcessCheckError) as exc:
        if arguments:
            ctypes.WinDLL("user32").MessageBoxW(None, str(exc), "Check the previous program", 0x30)
        else:
            print(str(exc), file=sys.stderr)
        return 1
    return 0
