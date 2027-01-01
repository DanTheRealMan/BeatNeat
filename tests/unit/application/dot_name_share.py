"""A share that hides names with a leading dot, as Samba does with its standard settings.

Watched on a NAS on 31 December 2026. While a file has such a name, the server reports Hidden for
it, and it stores Hidden with the first date or attribute that is set. It also stores it for a
file that is renamed to such a name. The file keeps the stored bit under every later name.
A new file that only gets its final name stays visible.

Windows remembers what the share said about a file for about ten seconds, even for a program that
opens it anew. So right after a rename or a mark every look can still show what was true before.
"""

from __future__ import annotations

import ctypes
import os
import stat
from collections.abc import Callable
from ctypes import wintypes
from pathlib import Path
from typing import Any

import pytest

from beatneat.application import exact_files
from beatneat.application import filesystem_safety as safety

HIDDEN = stat.FILE_ATTRIBUTE_HIDDEN
SYSTEM = stat.FILE_ATTRIBUTE_SYSTEM
READ_ONLY = stat.FILE_ATTRIBUTE_READONLY


def attributes(path: Path) -> int:
    """What is really stored for the file."""
    found = ctypes.WinDLL("kernel32", use_last_error=True).GetFileAttributesW
    found.restype = wintypes.DWORD
    value = int(found(str(path)))
    if value == 0xFFFFFFFF:
        raise ctypes.WinError(ctypes.get_last_error())
    return value


def shown(path: Path) -> int:
    """The bits that decide whether a person sees the file."""
    return attributes(path) & (HIDDEN | SYSTEM | READ_ONLY)


def mark(path: Path, bits: int) -> None:
    write = ctypes.WinDLL("kernel32", use_last_error=True).SetFileAttributesW
    if not write(str(path), attributes(path) | bits):
        raise ctypes.WinError(ctypes.get_last_error())


def _name(descriptor: int) -> Path:
    import msvcrt

    find = ctypes.WinDLL("kernel32", use_last_error=True).GetFinalPathNameByHandleW
    find.argtypes = (wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD)
    text = ctypes.create_unicode_buffer(32768)
    find(msvcrt.get_osfhandle(descriptor), text, len(text), 0)
    return Path(text.value)


_real_lstat = os.lstat


def _number(name: Path) -> int:
    return _real_lstat(name).st_ino


def _dotted(name: Any) -> bool:
    return isinstance(name, (str, Path)) and Path(name).name.startswith(".")


class Share:
    """``set``: how often a file at a final name got a date or an attribute."""

    def __init__(self) -> None:
        self.set: list[Path] = []
        self._remembered: dict[int, int] = {}

    def _hide(self, name: Path) -> None:
        self._remembered[_number(name)] = attributes(name) & HIDDEN
        mark(name, HIDDEN)

    def play(self, monkeypatch: pytest.MonkeyPatch) -> None:
        for name in ("rename", "replace"):
            monkeypatch.setattr(os, name, self._renaming(getattr(os, name)))
        monkeypatch.setattr(
            exact_files, "_rename_handle", self._renaming(exact_files._rename_handle)
        )
        for name in ("stat", "lstat"):
            monkeypatch.setattr(os, name, self._reporting(getattr(os, name)))
        monkeypatch.setattr(os, "fstat", self._reporting(os.fstat, by_number=True))
        # Up to 0.9.10 the date was copied to the prepared file: (source, stage).
        for name, which in (("copy_creation_time", 1), ("_set_basic_info", 0)):
            if (real := getattr(safety, name, None)) is not None:
                monkeypatch.setattr(safety, name, self._setting(real, which))

    def _renaming(self, real: Callable[..., None]) -> Callable[..., None]:
        def rename(source: Any, target: Any, **options: Any) -> None:
            real(source, target, **options)
            if _dotted(target) and attributes(Path(target)) & stat.FILE_ATTRIBUTE_DIRECTORY == 0:
                self._hide(Path(target))

        return rename

    def _setting(self, real: Callable[..., None], which: int) -> Callable[..., None]:
        def write(*arguments: int) -> None:
            real(*arguments)
            name = _name(arguments[which])
            if _dotted(name):
                self._hide(name)
            else:
                self.set.append(name)
                self._remembered[_number(name)] = HIDDEN  # from the time with the dot

        return write

    def _reporting(
        self, real: Callable[..., os.stat_result], *, by_number: bool = False
    ) -> Callable[..., os.stat_result]:
        def look(name: Any, *arguments: Any, **options: Any) -> os.stat_result:
            info = real(name, *arguments, **options)
            if not stat.S_ISREG(info.st_mode):
                return info
            seen = info.st_file_attributes
            if _dotted(_name(name) if by_number else name):
                seen |= HIDDEN
            elif info.st_ino not in self._remembered:
                return info
            else:
                seen = seen & ~HIDDEN | self._remembered[info.st_ino]
            fields, more = info.__reduce__()[1]
            return os.stat_result(fields, {**more, "st_file_attributes": seen})

        return look


@pytest.fixture
def share(monkeypatch: pytest.MonkeyPatch) -> Share:
    played = Share()
    played.play(monkeypatch)
    return played
