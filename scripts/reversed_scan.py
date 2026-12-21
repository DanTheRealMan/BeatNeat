"""Opt-in pytest probe for tests that depend on filesystem enumeration order.

Run with -p scripts.reversed_scan. Buffer each directory in descending filename order
while keeping the original DirEntry objects, including their file metadata.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from typing import Any, Self

import pytest


class _Entries(Iterator[os.DirEntry[Any]]):
    def __init__(self, entries: Iterator[os.DirEntry[Any]]) -> None:
        self._items = iter(sorted(entries, key=lambda entry: entry.name, reverse=True))

    def __next__(self) -> os.DirEntry[Any]:
        return next(self._items)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self._items = iter(())


def pytest_configure(config: pytest.Config) -> None:
    original = os.scandir
    original_listdir = os.listdir

    def listdir(path: str | bytes | os.PathLike[Any] | int | None = None) -> list[Any]:
        return sorted(original_listdir(path), reverse=True)

    def scandir(path: str | bytes | os.PathLike[Any] | int | None = ".") -> _Entries:
        with original(path) as entries:
            return _Entries(entries)

    patch = pytest.MonkeyPatch()
    patch.setattr(os, "listdir", listdir)
    patch.setattr(os, "scandir", scandir)
    config.add_cleanup(patch.undo)
