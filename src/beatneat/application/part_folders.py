"""0.9.10: a folder as the earlier parts of the same Apply leave it.

A Review Apply of many songs is planned part by part before the first part is written
(``automation/review_runs``). The songs of one folder can be in several parts, and the last one
takes the pictures and the other files of the folder along. So the plan of a part has to see each
folder without the files that the parts before it take away, and with those that they bring.

Only the preview of such an Apply sets this. A write always reads the folders as they are."""

from __future__ import annotations

import os
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from beatneat.audio.id3_writer import ManagedID3Values


def _key(path: Path) -> str:
    return os.path.normcase(os.path.abspath(path))


def _name(path: Path) -> str:
    return os.path.normcase(path.name)


class PlannedFolders:
    """Where the parts planned so far take their songs and the files beside them."""

    def __init__(self) -> None:
        self._left: dict[str, set[str]] = {}
        self._came: dict[str, dict[str, Path]] = {}
        self._place: dict[str, Path] = {}
        self._tags: dict[str, ManagedID3Values] = {}
        self._songs: dict[str, list[tuple[Path, Path]]] = {}

    def move(
        self,
        source: Path,
        target: Path,
        *,
        copy: bool = False,
        tags: ManagedID3Values | None = None,
    ) -> None:
        """``tags``: of a song, the ones its part writes."""

        place = self._place.get(_key(source), source)
        if not copy:
            self._place.pop(_key(source), None)
            self._came.get(_key(source.parent), {}).pop(_name(source), None)
            self._left.setdefault(_key(source.parent), set()).add(_name(source))
        self._place[_key(target)] = place
        self._came.setdefault(_key(target.parent), {})[_name(target)] = target
        if tags is not None:
            self._tags[_key(target)] = tags
            for folder in (source.parent, source.parent.parent):
                self._songs.setdefault(_key(folder), []).append((source, target))

    def listing(self, folder: Path, paths: Sequence[Path]) -> tuple[Path, ...]:
        key = _key(folder)
        left, came = self._left.get(key, ()), self._came.get(key, {})
        if not left and not came:
            return tuple(paths)
        stay = (path for path in paths if _name(path) not in left and _name(path) not in came)
        return tuple(sorted((*stay, *came.values()), key=str))

    def place(self, path: Path) -> Path:
        return self._place.get(_key(path), path)

    def tags(self, path: Path) -> ManagedID3Values | None:
        return self._tags.get(_key(path))

    def songs_that_left(self, folder: Path) -> list[tuple[Path, Path]]:
        return list(self._songs.get(_key(folder), ()))


_planned: ContextVar[PlannedFolders | None] = ContextVar("planned_folders", default=None)


@contextmanager
def seeing(folders: PlannedFolders) -> Iterator[None]:
    token = _planned.set(folders)
    try:
        yield
    finally:
        _planned.reset(token)


def as_planned(folder: Path, paths: Sequence[Path]) -> tuple[Path, ...]:
    """The entries of ``folder``, ``paths`` now, when the parts before this one are written."""

    folders = _planned.get()
    return tuple(paths) if folders is None else folders.listing(folder, paths)


def place_now(path: Path) -> Path:
    """Where the file is now that an earlier part brings to ``path``. Otherwise ``path``."""

    folders = _planned.get()
    return path if folders is None else folders.place(path)


def planned_tags(path: Path) -> ManagedID3Values | None:
    """The tags that an earlier part writes to the song it brings to ``path``."""

    folders = _planned.get()
    return None if folders is None else folders.tags(path)


def planned_departures(folder: Path) -> list[tuple[Path, Path]]:
    """The songs that earlier parts take from ``folder`` or a folder in it, and where to."""

    folders = _planned.get()
    return [] if folders is None else folders.songs_that_left(folder)


__all__ = [
    "PlannedFolders",
    "as_planned",
    "place_now",
    "planned_departures",
    "planned_tags",
    "seeing",
]
