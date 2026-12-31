"""The end of a path, for rows that would otherwise all show the same start (0.9.10).

Two songs differ in their file name and its folder; the music folder is the same in every row.
A row shows ``path_end`` and gives the whole path on hover.
"""

from __future__ import annotations

from pathlib import PurePath


def path_end(path: str | PurePath) -> str:
    """The file (or folder) with the folder it is in: "Paper Lanterns\\01 Lantern Song.mp3"."""

    return _end(str(path), 2)


def path_ends(first: str, second: str) -> tuple[str, str]:
    """The ends of two paths, long enough to tell them apart ("" stays "")."""

    for parts in range(2, max(len(first), len(second), 3)):
        ends = _end(first, parts), _end(second, parts)
        if ends[0] != ends[1]:
            return ends
    return path_end(first), path_end(second)  # one and the same place


def _end(path: str, parts: int) -> str:
    # A server writes "/" (also in ``smb://``), Windows "\"; a file system never knows better.
    path = path.rstrip("/\\") or path
    at = len(path)
    for _ in range(parts):
        at = max(path.rfind("/", 0, at), path.rfind("\\", 0, at))
        if at < 0:
            return path
    return path[at + 1 :]


__all__ = ["path_end", "path_ends"]
