"""A drive that behaves as a WSL drive did on 2026-12-19, for a file that Linux replaces.

* The number of an open file follows its name. Once anybody looks at the name, ``fstat`` reports
  the number of the file that is there by then. The open file still reads the old bytes.
* Deleting or renaming "by handle" hits the file that is at the name by then.
* Nobody is asked: no open file keeps its name.
* A new file can have the same size and times. This drive shows no creation or change time.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from beatneat.application import exact_files, filesystem_safety


def _key(path: Any) -> str:
    return os.path.normcase(os.path.abspath(os.fsdecode(path)))


class WslDrive:
    def __init__(self, patch: pytest.MonkeyPatch) -> None:
        self.files: dict[int, tuple[str, int]] = {}  # descriptor: its name and its real number
        self.looks: dict[str, int] = {}
        self.fstat, self.lstat, self.real_open = os.fstat, os.lstat, os.open
        for name in ("stat", "lstat"):
            patch.setattr(os, name, self._look(getattr(os, name)))
        patch.setattr(os, "fstat", self._of_open_file)
        patch.setattr(os, "open", self._open)
        if os.name != "nt":
            return
        held = filesystem_safety.open_for_change

        def asks_nobody(path: Path, **options: Any) -> int:
            return self._track(path, held(path, **{**options, "share_delete": True}))

        patch.setattr(filesystem_safety, "open_for_change", asks_nobody)
        mark, rename = filesystem_safety._mark_descriptor_for_deletion, exact_files._rename_handle
        patch.setattr(
            filesystem_safety,
            "_mark_descriptor_for_deletion",
            lambda fd: self._at_the_name(fd, mark, os.unlink),
        )
        patch.setattr(
            exact_files,
            "_rename_handle",
            lambda fd, target: self._at_the_name(
                fd, lambda own: rename(own, target), lambda name: os.rename(name, target)
            ),
        )

    def _report(self, info: os.stat_result, number: int) -> os.stat_result:
        fields, more = info.__reduce__()[1]
        more = dict(more)
        for field in more:
            if field.startswith(("st_birthtime", "st_ctime")):
                more[field] = 0
        return os.stat_result((*fields[:1], number, *fields[2:9], 0), more)

    def _look(self, original: Callable[..., os.stat_result]) -> Callable[..., os.stat_result]:
        def look(path: Any, *args: Any, **options: Any) -> os.stat_result:
            info = original(path, *args, **options)
            if isinstance(path, int) or not stat.S_ISREG(info.st_mode):
                return info
            if options.get("dir_fd") is None:
                self.looks[_key(path)] = info.st_ino
            return self._report(info, info.st_ino)

        return look

    def _track(self, path: Any, fd: int) -> int:
        self.files[fd] = _key(path), self.fstat(fd).st_ino
        self.looks.pop(_key(path), None)  # only a look after the open counts
        return fd

    def _open(self, path: Any, flags: int, *args: Any, **options: Any) -> int:
        changing = flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT)
        if changing or options.get("dir_fd") is not None or not os.path.isfile(path):
            return self.real_open(path, flags, *args, **options)
        if os.name != "nt":
            return self._track(path, self.real_open(path, flags, *args, **options))
        import _winapi
        import msvcrt

        handle = _winapi.CreateFile(os.fspath(path), _winapi.GENERIC_READ, 7, 0, 3, 0, 0)
        return self._track(path, msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY))

    def _own(self, fd: int) -> tuple[str, int] | None:
        """Descriptors are used again. Only the file that was opened here counts."""
        found = self.files.get(fd)
        return found if found is not None and found[1] == self.fstat(fd).st_ino else None

    def _of_open_file(self, fd: int) -> os.stat_result:
        info = self.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return info
        own = self._own(fd)
        return self._report(info, info.st_ino if own is None else self.looks.get(own[0], own[1]))

    def _at_the_name(
        self, fd: int, own: Callable[[int], None], other: Callable[[str], None]
    ) -> None:
        found = self._own(fd)
        if found is None or self.lstat(found[0]).st_ino == found[1]:
            own(fd)
        else:
            other(found[0])


def save_over(path: Path, data: bytes) -> Path:
    """Linux saves ``data`` at this name, with the time of the old file. Returns the old file."""
    times, old = path.stat(), path.with_name(f"{path.name}.replaced")
    new = path.with_name(f"{path.name}.saving")
    new.write_bytes(data)
    os.utime(new, ns=(times.st_atime_ns, times.st_mtime_ns))
    path.rename(old)
    new.rename(path)
    return old
