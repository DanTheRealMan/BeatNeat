"""Find an external program (ffmpeg, ffprobe, fpcalc) and start the real file, not a link (0.8.5).

Windows keeps a little kernel memory (NTFS pool tag ``NtFC``) every time a program is started,
or a DLL loaded, through a symbolic link or a junction, and never gives it back until the PC
restarts. Winget puts ffmpeg, ffprobe and fpcalc on ``PATH`` as symbolic links in
``%LOCALAPPDATA%\\Microsoft\\WinGet\\Links``, and BeatNeat starts them once or more per
track, so a pass over a large library left gigabytes behind (measured: about 7 allocations of
about 490 bytes per start through the link, none through the target). :func:`find_executable`
looks the program up as before (``shutil.which``) and, on Windows, returns the file the link
points to.

The target replaces the found path only when it is an existing file and the lookup did not cross
from a drive letter into a network share: a mapped drive is never turned into its share path
(0.7.98). Any failure keeps the found path, so a program that ran before still runs.
"""

from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Callable
from threading import Lock
from typing import Final

_UNC_PREFIXES: Final = ("\\\\", "//")

_cache_lock = Lock()
_resolved: dict[str, str] = {}


def real_executable(
    path: str,
    *,
    platform: str = sys.platform,
    realpath: Callable[[str], str] = os.path.realpath,
    is_file: Callable[[str], bool] = os.path.isfile,
) -> str:
    """The file ``path`` names once symbolic links and junctions are followed (Windows only).

    Off Windows, or when the target is missing, is a share reached from a drive letter, or
    cannot be resolved, ``path`` itself is returned."""

    if platform != "win32":
        return path
    with _cache_lock:
        cached = _resolved.get(path)
    if cached is not None and is_file(cached):
        return cached
    try:
        target = realpath(path)
    except (OSError, ValueError):
        return path
    if target.startswith("\\\\?\\") and not target.startswith("\\\\?\\UNC\\"):
        target = target[4:]
    if os.path.normcase(target) == os.path.normcase(path):
        return path
    if target.startswith(_UNC_PREFIXES) and not path.startswith(_UNC_PREFIXES):
        return path
    if not is_file(target):
        return path
    with _cache_lock:
        _resolved[path] = target
    return target


def find_executable(name: str) -> str | None:
    """``shutil.which(name)``, then the real file behind a link on Windows; None when absent."""

    found = shutil.which(name)
    if found is None:
        return None
    return real_executable(found)


def clear_cache() -> None:
    """Forget resolved links (tests; a reinstalled program is checked again on its next start)."""

    with _cache_lock:
        _resolved.clear()


__all__ = ["clear_cache", "find_executable", "real_executable"]
