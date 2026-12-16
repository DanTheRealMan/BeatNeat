"""Reinstate an interrupted setup's exact launch entry after a desktop confirmation."""

from __future__ import annotations

import base64
import hashlib
import json
import os
from collections.abc import Callable
from pathlib import Path
from uuid import uuid4

from beatneat.installer.native_receipt import NativeReceipt, plain_file


def sign_in_locations(scope: str) -> tuple[Path, Path]:
    import ctypes

    def folder(identifier: int) -> Path:
        path = ctypes.create_unicode_buffer(260)
        if ctypes.WinDLL("shell32").SHGetFolderPathW(None, identifier, None, 0, path):
            raise OSError("Windows could not find the sign-in folder.")
        return Path(path.value)

    # Common AppData and Startup for an all-users setup, Local AppData and Startup otherwise.
    data, startup = (35, 24) if scope == "Machine" else (28, 7)
    return folder(data) / "BeatNeat Setup", folder(startup)


def setup_active() -> bool:
    import ctypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenMutexW.restype = ctypes.c_void_p
    handle = kernel.OpenMutexW(0x00100000, False, "BeatNeat.Setup.DanTheRealMan")
    if handle:
        kernel.CloseHandle(ctypes.c_void_p(handle))
        return True
    return ctypes.get_last_error() != 2  # Only ERROR_FILE_NOT_FOUND means it is safe to proceed.


def _replacement(root: Path, state: Path, startup: Path) -> tuple[Path, bytes] | None:
    info = NativeReceipt.read(root)
    if not info or not info.sign_in:
        return None
    for folder in (root, state, startup):
        if folder.resolve(strict=True) != folder:
            raise ValueError(f"Setup cannot verify the sign-in folder at {folder}.")
    target = startup / "BeatNeat automation server.lnk"
    if os.path.lexists(target) or os.path.lexists(startup / "MP3 Cleaner automation server.lnk"):
        return None
    try:
        marker = plain_file(root / ".beatneat-upgrade", 32)
        receipt = json.loads(plain_file(state / f"upgrade-{info.scope}.json", 12 * 1024 * 1024))
    except FileNotFoundError:
        return None
    if (
        not isinstance(receipt, dict)
        or receipt.get("Version") != 1
        or receipt.get("Stage") not in ("prepared", "publishing", "published")
        or receipt.get("Nonce") != info.nonce
        or marker != info.nonce.encode("ascii")
        or not isinstance(receipt.get("New"), str)
        or Path(receipt["New"]) != root
        or not isinstance(receipt.get("Old"), str)
        or Path(receipt["Old"]) != info.old
        or not isinstance(receipt.get("StartupAfter"), str)
    ):
        raise ValueError("The sign-in receipt does not match this installation.")
    data = base64.b64decode(receipt["StartupAfter"], validate=True)
    if not 0 < len(data) <= 1048576 or hashlib.sha256(data).hexdigest() != info.sign_in_hash:
        raise ValueError("The saved sign-in entry has changed.")
    return target, data


def recover_sign_in(
    root: Path, state: Path, startup: Path, *, confirm: Callable[[Path], bool]
) -> bool:
    offered = _replacement(root, state, startup)
    if not offered or not confirm(offered[0]):
        return False
    target, data = offered
    temporary = target.with_name(f".{uuid4().hex}.tmp")
    opened = temporary.open("xb")
    try:
        with opened as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        if _replacement(root, state, startup) != offered:
            return False
        # Windows rename does not replace a file that appeared after the consent check.
        if os.name == "nt":
            os.rename(temporary, target)
        else:
            os.link(temporary, target)
        return True
    finally:
        temporary.unlink(missing_ok=True)
