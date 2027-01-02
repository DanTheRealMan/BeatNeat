"""The verified copies of the library database that BeatNeat keeps beside it (0.9.13).

One is made before an update changes the database, before a restore replaces it, before it is made
smaller and before a moved music folder is taken over. They are named ``inventory-before-…``. No
rule clears them: they stay until the person moves them to the Recycle Bin (Settings > Backups and
recovery > Database size). That is a choice for each copy, and only an unchanged file goes.
"""

from __future__ import annotations

import re
import stat
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, Literal

from sqlalchemy import text

from beatneat.db.engine import SessionFactory
from beatneat.db.moved_folders import find_move

type CopyPurpose = Literal["upgrade", "restore", "compaction", "move"]

_NAME: Final = re.compile(
    r"inventory-before-(upgrade|restore|compaction|move)-([0-9A-Za-z_.+-]+)\.sqlite3"
)
_MOVE: Final = "inventory-before-move-{}.sqlite3"
_UNFINISHED: Final = re.compile(r"\.[0-9a-f]{32}\.tmp")
_TAKING_OVER: Final = text(
    "SELECT EXISTS(SELECT 1 FROM operation_runs WHERE status='running' "
    "AND operation LIKE 'library.moved_folder.%.execute')"
)


@dataclass(frozen=True, slots=True)
class DatabaseCopy:
    """One copy, with what tells that the file is still the one that was shown."""

    path: Path
    purpose: CopyPurpose
    made_at: datetime
    size_bytes: int
    mtime_ns: int
    device: int
    inode: int


@dataclass(frozen=True, slots=True)
class CopyUse:
    """What a copy is for now. ``needed``: something works with it at this moment.
    ``undo_folder``: the music folder whose takeover can still be undone. Without the copy the
    Undo makes another one first."""

    needed: bool = False
    undo_folder: str | None = None


def before_move(data_dir: Path, move_id: str) -> Path:
    """Where the copy from before this takeover of a moved music folder is."""

    return data_dir / _MOVE.format(move_id)


def before_move_undo(data_dir: Path, move_id: str) -> Path:
    """Where the copy goes that an Undo makes when the one from before the takeover is gone."""

    return data_dir / _MOVE.format(f"{move_id}-undo")


def clear_unfinished_copy(place: Path) -> None:
    """Remove what a try left at this place that ended before anything was changed."""

    if not _NAME.fullmatch(place.name):
        raise ValueError("This is not a copy of the library database.")
    for found in place.parent.glob(f".{place.name}.*.tmp"):
        if _UNFINISHED.fullmatch(found.name.removeprefix(f".{place.name}")) and _plain(found):
            found.unlink(missing_ok=True)
    if _plain(place):
        place.unlink(missing_ok=True)


def database_copies(data_dir: Path) -> tuple[DatabaseCopy, ...]:
    """The copies beside the library database, newest first."""

    found = [
        copy
        for path in data_dir.glob("inventory-before-*.sqlite3")
        if (copy := _as_it_is(path)) is not None
    ]
    return tuple(sorted(found, key=lambda copy: copy.mtime_ns, reverse=True))


def copy_uses(sessions: SessionFactory, copies: Sequence[DatabaseCopy]) -> dict[Path, CopyUse]:
    """What these copies are for now."""

    from beatneat.application.moved_folder_takeover import undo_is_open

    uses = {copy.path: CopyUse() for copy in copies}
    moved = {
        path: name for path in uses if (name := _NAME.fullmatch(path.name)) and name[1] == "move"
    }
    if moved:
        with sessions() as session:
            busy = bool(session.scalar(_TAKING_OVER))
            for path, name in moved.items():
                move = None if name is None else find_move(session, name[2])
                still = move is not None and undo_is_open(session, move)
                uses[path] = CopyUse(busy, move.new_root if move is not None and still else None)
    return uses


def recycle_copies(
    sessions: SessionFactory, chosen: Sequence[DatabaseCopy], recycle: Callable[[Path], None]
) -> int:
    """Move the chosen copies to the Recycle Bin: only files that are as they were shown, and none
    that something works with now."""

    recycled = 0
    uses = copy_uses(sessions, chosen)
    for copy in chosen:
        if not uses[copy.path].needed and _as_it_is(copy.path) == copy:
            with suppress(FileNotFoundError):
                recycle(copy.path)
                recycled += 1
    return recycled


def _as_it_is(path: Path) -> DatabaseCopy | None:
    name = _NAME.fullmatch(path.name)
    if name is None or not _plain(path):
        return None
    with suppress(FileNotFoundError):
        facts = path.lstat()
        purpose: CopyPurpose = name[1]  # type: ignore[assignment]
        return DatabaseCopy(
            path,
            purpose,
            datetime.fromtimestamp(facts.st_mtime, UTC),
            facts.st_size,
            facts.st_mtime_ns,
            facts.st_dev,
            facts.st_ino,
        )
    return None


def _plain(path: Path) -> bool:
    """A file of its own: no link, and no second name of another file."""

    try:
        facts = path.lstat()
    except OSError:
        return False
    return (
        stat.S_ISREG(facts.st_mode)
        and not getattr(facts, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        and facts.st_nlink == 1
    )


__all__ = [
    "CopyPurpose",
    "CopyUse",
    "DatabaseCopy",
    "before_move",
    "before_move_undo",
    "clear_unfinished_copy",
    "copy_uses",
    "database_copies",
    "recycle_copies",
]
