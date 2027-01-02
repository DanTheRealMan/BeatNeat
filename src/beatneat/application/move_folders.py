"""Make the folders that a moved file needs (0.9.13).

Only below the library or Inbox folder that the file goes to, one level at a time. That folder
itself is never made. When it is missing, or a drive is no longer mounted on it, a folder made in
its place would take the song, and the drive would hide it as soon as it is back.
"""

from __future__ import annotations

import errno
import os
import stat
from collections.abc import Iterable
from pathlib import Path
from typing import Final

from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session

from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_scope import MISSING_FROM_SCAN_REASON, SavedFolder
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import RootRepository
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.filesystem.path_identity import path_key

AWAY: Final = "The folder is not reachable."


class FolderAwayError(OSError):
    """A library or Inbox folder is missing, or no longer the one of the start. Counts as a drive
    that does not answer, so a change that began waits for it."""

    def __init__(self, folder: Path) -> None:
        super().__init__(errno.ENODEV, AWAY, str(folder))

    def __str__(self) -> str:
        return AWAY


class MoveFolders:
    """The folders that a move may make others in, as they were when it began."""

    def __init__(self, folders: Iterable[Path]) -> None:
        self._devices = {folder: _device(folder) for folder in dict.fromkeys(folders)}

    @classmethod
    def now(
        cls, factory: SessionFactory, places: Iterable[Path], *, known: Iterable[Path] = ()
    ) -> MoveFolders:
        """The nearest library or Inbox folder above each folder in ``places``. Refuses when one
        is away.

        ``known``: folders that the plan names, in case one is not a saved one any more. A place
        that is in none of them gets the deepest folder above it that is there now."""

        with factory() as session:
            tops, library = _tops(session, places, known)
            folders = cls(tops.values())
            for top, device in folders._devices.items():
                if device is None or (top in library and emptied(session, top)):
                    raise FolderAwayError(top)
        return folders

    def away(self, path: Path | None = None) -> bool:
        """Whether the folder that holds ``path``, or any of them, is not the one of the start."""

        tops = self._devices if path is None else [self._top(path)]
        return any(
            (device := _device(top)) is None or device != self._devices.get(top, device)
            for top in tops
        )

    def make(self, folder: Path) -> list[Path]:
        """Make ``folder``. Returns what was made, the innermost first."""

        top = self._top(folder)
        if self.away(top):
            raise FolderAwayError(top)
        missing = []
        for place in (folder, *folder.parents)[: _depth(folder) - _depth(top)]:
            if os.path.lexists(place):
                break
            missing.append(place)
        for place in reversed(missing):
            try:
                os.mkdir(place)
            except FileExistsError:
                if not place.is_dir():
                    raise
            except FileNotFoundError as error:
                raise FolderAwayError(top) from error
        return missing

    def _top(self, folder: Path) -> Path:
        return _nearest(folder, self._devices) or _there(folder)


def out_of_reach(factory: SessionFactory, places: Iterable[Path]) -> set[Path]:
    """Those of ``places`` whose library or Inbox folder is away now."""

    with factory() as session:
        tops, library = _tops(session, places)
        away = {
            top
            for top in set(tops.values())
            if _device(top) is None or (top in library and emptied(session, top))
        }
    return {place for place, top in tops.items() if top in away}


def emptied(session: Session, folder: Path) -> bool:
    """Whether a library folder holds nothing although the library has songs in it. The folder a
    drive is mounted on stays, and is empty while the drive is away. A new, empty library folder
    has no songs yet."""

    try:
        with os.scandir(folder) as entries:
            if next(iter(entries), None) is not None:
                return False
    except OSError:
        return False
    song = InventoryRecordModel
    there = or_(
        song.status != "unavailable",
        func.coalesce(song.error_message, "") != MISSING_FROM_SCAN_REASON,
    )
    return bool(session.scalar(select(exists().where(SavedFolder.of(folder).rows(song), there))))


def is_away(error: BaseException | None) -> bool:
    """Whether a folder that is away is behind an error. The writers pack it into their own."""

    while error is not None and not isinstance(error, FolderAwayError):
        error = error.__cause__ or error.__context__
    return error is not None


def _tops(
    session: Session, places: Iterable[Path], known: Iterable[Path] = ()
) -> tuple[dict[Path, Path], set[Path]]:
    """The folder that holds each of ``places``, and which folders are the library's."""

    library = [root.path.absolute() for root in RootRepository(session).list_roots()]
    settings = UserSettingsRepository(session).load()
    saved = [*library, *(Path(folder).absolute() for folder in settings.intake_folders), *known]
    return {place: _nearest(place, saved) or _there(place) for place in dict.fromkeys(places)}, set(
        library
    )


def _nearest(folder: Path, tops: Iterable[Path]) -> Path | None:
    key = Path(path_key(folder))
    around = [top for top in tops if key.is_relative_to(path_key(top))]
    return max(around, key=lambda top: len(top.parts), default=None)


def _depth(folder: Path) -> int:
    return len(Path(path_key(folder)).parts)


def _there(folder: Path) -> Path:
    while _device(folder) is None and folder != folder.parent:
        folder = folder.parent
    return folder


def _device(folder: Path) -> int | None:
    """The number of the drive a folder is on. None: no such folder is there."""

    try:
        # With the separator at the end Linux mounts a drive that is mounted when it is needed.
        # Without it, the number would be the one of the waiting mount point.
        info = os.stat(os.path.join(folder, ""))
    except OSError:
        return None
    return info.st_dev if stat.S_ISDIR(info.st_mode) else None


__all__ = ["AWAY", "FolderAwayError", "MoveFolders", "emptied", "is_away", "out_of_reach"]
