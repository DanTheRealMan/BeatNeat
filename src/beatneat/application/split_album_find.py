"""Albums in one file that the Library has, with their cue sheets (0.9.13).

Only long FLAC and WAV files are looked at, and only their headers, tags and sheets are read. So a
whole Library takes as long as its folders with such files take to open.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Final

from sqlalchemy import or_, select
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from beatneat.application.companion_files import CompanionFileError, folder_paths, path_present
from beatneat.application.failure_detail import without_codes
from beatneat.application.split_album import files_named_in, read_album, sheets_for
from beatneat.audio.album_split import SPLIT_SUFFIXES, read_album_audio
from beatneat.db.inventory_scope import library_files, normalize_path
from beatneat.db.left_out_files import LeftOutFiles, left_out_files
from beatneat.db.models import InventoryRecordModel

# Shorter files are single songs. The person can still choose one of them by hand.
LONG_SECONDS: Final = 600
# A long file whose length nobody measured yet: ten minutes of a CD need more than this.
_LONG_BYTES: Final = 30_000_000
_SHEETS_KEPT: Final = 4_096


@dataclass(frozen=True, slots=True)
class LongFile:
    path: Path
    artist: str | None
    album: str | None
    seconds: float | None
    size_bytes: int


def _long() -> tuple[ColumnElement[bool], ...]:
    record = InventoryRecordModel
    return (
        or_(*(record.filename.ilike(f"%{suffix}") for suffix in sorted(SPLIT_SUFFIXES))),
        or_(
            record.duration_seconds >= LONG_SECONDS,
            record.duration_seconds.is_(None) & (record.size_bytes >= _LONG_BYTES),
        ),
    )


def long_files_left_out(session: Session, folder: Path | None) -> LeftOutFiles:
    """The long files that the last scan could not reach or did not find any more."""

    return left_out_files(session, folder=folder, where=_long())


def long_files(session: Session, folder: Path | None) -> list[LongFile]:
    """The Library's files that are long enough for an album, folder by folder."""

    record = InventoryRecordModel
    rows = session.execute(
        select(
            record.path,
            record.album_artist,
            record.artist,
            record.album,
            record.duration_seconds,
            record.size_bytes,
        ).where(*library_files(session), *_long())
    ).all()
    found = [
        LongFile(Path(path), album_artist or artist, album, seconds, size)
        for path, album_artist, artist, album, seconds, size in rows
    ]
    return sorted(
        (it for it in found if folder is None or it.path.is_relative_to(folder)),
        key=lambda it: str(it.path).casefold(),
    )


def find_albums(
    files: list[LongFile],
    *,
    left_out: LeftOutFiles,
    is_split: Mapping[str, str],
    is_cancelled: Callable[[], bool],
    progress: Callable[[int, int, str], None],
) -> dict[str, Any]:
    """The files that have a cue sheet: ready to be split, or why the sheet doesn't fit. A file
    that is not there now counts as out of reach, like those of the last scan: nobody knows
    whether it has a sheet."""

    listed = lru_cache(maxsize=4)(folder_paths)
    # Each sheet of a folder with hundreds of albums is read once, not once for each album.
    named_in = lru_cache(maxsize=_SHEETS_KEPT)(files_named_in)
    items: list[dict[str, Any]] = []
    checked = away = 0
    for found in files:
        if is_cancelled():
            break
        if not _is_there(found.path):
            away += 1
        elif (item := _album(found, listed, named_in)) is not None:
            items.append({**item, "split_run_id": is_split.get(normalize_path(found.path))})
        checked += 1
        progress(checked, len(files), str(found.path))
    ready = sum(1 for item in items if item["reason"] is None)
    return {
        "items": items,
        "ready_count": ready,
        "refused_count": len(items) - ready,
        "without_sheet_count": checked - away - len(items),
        "out_of_reach_count": left_out.unreachable + away,
        "gone_count": left_out.gone,
        "completed_count": checked,
        "total": len(files),
        "stopped": checked < len(files),
    }


def _is_there(path: Path) -> bool:
    try:
        return path_present(path)
    except OSError:
        return False


def _album(
    found: LongFile,
    listed: Callable[[Path], tuple[Path, ...]],
    named_in: Callable[[Path], list[str]],
) -> dict[str, Any] | None:
    path = found.path
    item: dict[str, Any] = {
        "path": str(path),
        "artist": found.artist,
        "album": found.album,
        "seconds": found.seconds,
        "size_bytes": found.size_bytes,
        "sheet": None,
        "song_count": None,
        "reason": None,
    }
    try:
        sheets = sheets_for(path, listed(path.parent), named_in=named_in)
        if not sheets:
            return None
        item["sheet"] = sheets[0].name
        audio = read_album_audio(path)
        item["seconds"] = audio.seconds
        read = read_album(sheets[0], path, audio)
    except (CompanionFileError, OSError, ValueError) as error:
        return {**item, "reason": without_codes(error)}
    return {
        **item,
        "artist": found.artist or read.album.performer,
        "album": found.album or read.album.title,
        "song_count": len(read.album.songs),
    }


__all__ = ["LONG_SECONDS", "LongFile", "find_albums", "long_files", "long_files_left_out"]
