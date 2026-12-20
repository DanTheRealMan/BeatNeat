"""Sandbox start-up hook: folders inside the sandbox, no network (installer tests only).

Python imports ``sitecustomize`` at start-up from the first ``sys.path`` folder that has one; the
sandboxed installer puts ``<sandbox>/hooks`` on ``PYTHONPATH`` for every program it starts. With
both spellings of ``BEATNEAT_SANDBOX_ROOT`` unset this module does nothing.
"""

from __future__ import annotations

import os
import socket
import sys
from typing import Any

_ROOT = os.environ.get("BEATNEAT_SANDBOX_ROOT") or os.environ.get("MP3_CLEANER_SANDBOX_ROOT", "")
_LOOPBACK = ("127.", "::1", "localhost")


def _inside(path: str) -> bool:
    root = os.path.normcase(os.path.abspath(_ROOT))
    candidate = os.path.normcase(os.path.abspath(path))
    return candidate == root or candidate.startswith(root + os.sep)


def _patch_platformdirs() -> None:
    try:
        import platformdirs.windows as windows
    except ImportError:  # the installer's own interpreter has no platformdirs
        return
    home = os.environ.get("USERPROFILE", "")
    folders = {
        "CSIDL_LOCAL_APPDATA": os.environ.get("LOCALAPPDATA", ""),
        "CSIDL_APPDATA": os.environ.get("APPDATA", ""),
        "CSIDL_COMMON_APPDATA": os.path.join(_ROOT, "programdata"),
        "CSIDL_PERSONAL": os.path.join(home, "Documents"),
        "CSIDL_MYMUSIC": os.path.join(home, "Music"),
        "CSIDL_MYPICTURES": os.path.join(home, "Pictures"),
        "CSIDL_MYVIDEO": os.path.join(home, "Videos"),
        "CSIDL_DOWNLOADS": os.path.join(home, "Downloads"),
        "CSIDL_DESKTOPDIRECTORY": os.path.join(home, "Desktop"),
    }
    for value in folders.values():
        if not value or not _inside(value):
            raise RuntimeError("sandbox: a platform folder is outside the sandbox")

    def sandbox_folder(csidl_name: str) -> str:
        if csidl_name in folders:
            return folders[csidl_name]
        raise RuntimeError(f"sandbox: platform folder {csidl_name} refused")

    windows.get_win_folder = sandbox_folder


def _refuse_network() -> None:
    original_connect = socket.socket.connect
    original_connect_ex = socket.socket.connect_ex

    def allowed(address: Any) -> bool:
        if not isinstance(address, tuple) or not address:
            return True  # a Unix socket or a socket pair
        host = str(address[0])
        return host.startswith(_LOOPBACK)

    def connect(self: socket.socket, address: Any) -> None:
        if not allowed(address):
            raise OSError("sandbox: network connections are refused")
        original_connect(self, address)

    def connect_ex(self: socket.socket, address: Any) -> int:
        if not allowed(address):
            raise OSError("sandbox: network connections are refused")
        return original_connect_ex(self, address)

    socket.socket.connect = connect  # type: ignore[assignment]
    socket.socket.connect_ex = connect_ex  # type: ignore[assignment]


if _ROOT:
    if sys.platform == "win32":
        _patch_platformdirs()
    _refuse_network()
