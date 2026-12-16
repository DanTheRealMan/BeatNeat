"""Whether this process may use paths longer than Windows' ``MAX_PATH`` (0.7.60).

A Windows program can open paths longer than 259 characters only when the system policy
(``LongPathsEnabled``) allows it and the program declares itself long-path aware;
``RtlAreLongPathsEnabled`` (ntdll, Windows 10 1607 and later) answers both for the running
process. Elsewhere a path is bounded by ``PATH_MAX`` (4,096 bytes), which no library path
reaches, so there is no limit to check. The setting ``path_length_limit`` overrides the
detection: ``windows_max_path`` always checks 259 characters (for a library that Windows
programs without long-path support also use), ``long_paths`` never does.
"""

from __future__ import annotations

import sys
from functools import lru_cache
from typing import Final, Literal

from beatneat.domain.path_limits import WINDOWS_MAX_PATH

type PathLengthPolicy = Literal["auto", "windows_max_path", "long_paths"]

PATH_LENGTH_POLICIES: Final[tuple[str, ...]] = ("auto", "windows_max_path", "long_paths")


@lru_cache(maxsize=1)
def process_long_paths_enabled() -> bool:
    """Whether this process may use long paths (always ``True`` off Windows)."""

    if sys.platform != "win32":
        return True
    try:
        import ctypes

        function = ctypes.WinDLL("ntdll").RtlAreLongPathsEnabled
        function.restype = ctypes.c_ubyte
        function.argtypes = []
        return bool(function())
    except (AttributeError, OSError):  # an older Windows: no long paths
        return False


def effective_max_path(policy: str = "auto") -> int | None:
    """The full-path limit a planned write is checked against, or ``None`` for none."""

    if policy == "windows_max_path":
        return WINDOWS_MAX_PATH
    if policy == "long_paths":
        return None
    return None if process_long_paths_enabled() else WINDOWS_MAX_PATH


__all__ = [
    "PATH_LENGTH_POLICIES",
    "PathLengthPolicy",
    "effective_max_path",
    "process_long_paths_enabled",
]
