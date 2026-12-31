"""Which cue and checksum files beside a song name it (0.9.10).

A conversion that replaces a song leaves them as they are, so they go on naming the old file. The
preview says which ones, before the person confirms it. Nothing here is written.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from pathlib import Path, PureWindowsPath
from typing import Final

_LISTS: Final = frozenset({".cue", ".ffp", ".md5", ".sfv", ".st5"})
_MAXIMUM_FILES: Final = 64
_MAXIMUM_BYTES: Final = 1024 * 1024
_QUOTED: Final = re.compile(r'"([^"]+)"')


def lists_beside(folder: Path) -> dict[str, frozenset[str]]:
    """The cue and checksum files of a folder by name, each with the file names in it, in lower
    case. One that can't be read is left out."""

    try:
        with os.scandir(folder) as entries:
            found = sorted(
                entry.name
                for entry in entries
                if os.path.splitext(entry.name)[1].casefold() in _LISTS
                and not entry.name.startswith(".")
                and entry.is_file(follow_symlinks=False)
            )
    except OSError:
        return {}
    lists: dict[str, frozenset[str]] = {}
    for name in found[:_MAXIMUM_FILES]:
        try:
            with (folder / name).open("rb") as stream:
                content = stream.read(_MAXIMUM_BYTES)
        except OSError:
            continue
        lists[name] = frozenset(_names(_text(content)))
    return lists


def _text(content: bytes) -> str:
    if content.startswith((b"\xff\xfe", b"\xfe\xff")):
        return content.decode("utf-16", "replace")
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return content.decode("cp1252", "replace")


def _names(content: str) -> Iterator[str]:
    """What can be a file name in each line: ``FILE "name" WAVE`` of a cue sheet, and ``sum *name``,
    ``name sum`` or ``name:sum`` of a checksum list."""

    for line in content.splitlines():
        line = line.strip()
        after, before = line.partition(" ")[2], line.rpartition(" ")[0]
        cue = before.partition(" ")[2]
        for found in (*_QUOTED.findall(line), after, before, cue, line.rpartition(":")[0]):
            if name := PureWindowsPath(found.strip(' *"')).name:
                yield name.casefold()


__all__ = ["lists_beside"]
