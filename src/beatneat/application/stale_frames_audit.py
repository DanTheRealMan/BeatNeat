"""Read-only audit of written albums' stale compilation frames (0.7.95, ruling cl).

Files the tool gave an album before 0.7.95 kept the original-date frames, the compilation flag and
the "Various Artists" album-artist sort a compilation rip left (they were preserved byte for byte),
and Plex splits an album when those disagree among its tracks (Santana's Abraxas showing 1990).
This audit lists the written files that still carry such frames, for a follow-up rewrite: the
tool's latest album write of each current file (``release_id_audit``'s write index), the file's
frames read from disk (``audio/album_frames.read_album_frames``) and the stale ones
(``stale_kinds``): an original date whose year is not the album's, a compilation flag that is set,
an album-artist sort naming Various Artists. A Various Artists album keeps them (a Various Artists
original), so it is reported as ``various_artists_album``. Nothing is written.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application import gui_yield
from beatneat.application.release_id_audit import (
    WrittenFile,
    load_write_index,
    written_files,
)
from beatneat.audio.album_frames import frames_status, read_album_frames, stale_kinds
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.album_frames import names_various_artists

StaleFrameStatus = Literal[
    "stale", "aligned", "various_artists_album", "unreadable", "unsupported_format"
]
STALE_FRAME_STATUSES: Final[tuple[StaleFrameStatus, ...]] = (
    "stale",
    "aligned",
    "various_artists_album",
    "unreadable",
    # 0.7.96 part B: a format whose writer keeps no album frames (APEv2, WAV).
    "unsupported_format",
)
STATUS_MESSAGES: Final[dict[str, str]] = {
    "stale": (
        "The file carries an original date, compilation flag or Various Artists "
        "album-artist sort that disagrees with its written album. A rewrite aligns "
        "them when your Album write: original frames setting calls for it."
    ),
    "aligned": "The file's original-date, compilation and album-artist-sort frames agree with its "
    "album (or it has none).",
    "various_artists_album": "A Various Artists album keeps its compilation frames.",
    "unreadable": "The file could not be read.",
    "unsupported_format": "The file's format keeps no album frames BeatNeat writes (APEv2, "
    "WAV, AIFF); nothing to align.",
}
KIND_MESSAGES: Final[dict[str, str]] = {
    "original_date": "An original-date frame (TDOR, TORY, originalyear, ORIGINALDATE) whose year "
    "is not the album's.",
    "compilation": "A compilation flag (TCMP, cpil, COMPILATION) that is set.",
    "album_artist_sort": "An album-artist sort (TSO2, soaa, ALBUMARTISTSORT) naming Various "
    "Artists.",
}
DEFAULT_LIMIT: Final = 200
MAX_LIMIT: Final = 1_000
MAX_READ_WORKERS: Final = 8
_BATCH: Final = 500

FrameReader = Callable[[Path], dict[str, list[str]] | None]


@dataclass(frozen=True, slots=True)
class StaleFrameItem:
    """One written album's file and its stale frames."""

    path: Path
    album: str | None
    album_artist: str | None
    date: str | None
    status: StaleFrameStatus
    stale: dict[str, list[str]] = field(default_factory=dict)
    frames: dict[str, list[str]] | None = None
    operation_id: str | None = None

    def document(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "album": self.album,
            "album_artist": self.album_artist,
            "date": self.date,
            "status": self.status,
            "stale": self.stale,
            "stale_kinds": sorted(self.stale),
            "frames": self.frames,
            "album_write_operation_id": self.operation_id,
        }


def _dates(session_factory: sessionmaker[Session], record_ids: Sequence[int]) -> dict[int, str]:
    table = InventoryRecordModel.__table__
    found: dict[int, str] = {}
    with session_factory() as session:
        for start in range(0, len(record_ids), _BATCH):
            batch = list(record_ids[start : start + _BATCH])
            for row in session.execute(
                select(table.c.id, table.c.date, table.c.year).where(table.c.id.in_(batch))
            ):
                gui_yield.pause_for_gui()
                value = row.date or (None if row.year is None else str(row.year))
                if value:
                    found[int(row.id)] = str(value)
    return found


def album_written_files(
    session_factory: sessionmaker[Session], *, paths: Sequence[Path] | None = None
) -> tuple[list[WrittenFile], int]:
    """The current files whose album the tool wrote, sorted by path, and the writes read."""

    index = load_write_index(session_factory)
    files = [
        item
        for item in written_files(session_factory, index, paths=paths)
        if item.album_write is not None and item.album_write.album
    ]
    return files, index.writes_read


def _read_paused(reader: FrameReader, path: Path) -> dict[str, list[str]] | None:
    """``reader(path)`` after a pause point for a busy GUI thread (``gui_yield``; 0.8.35)."""

    gui_yield.pause_for_gui()
    return reader(path)


def audit_files(
    session_factory: sessionmaker[Session],
    files: Sequence[WrittenFile],
    *,
    reader: FrameReader = read_album_frames,
    workers: int = MAX_READ_WORKERS,
) -> list[StaleFrameItem]:
    """Read each file's frames in bounded parallel lanes and classify them (read-only)."""

    dates = _dates(session_factory, [item.record_id for item in files])
    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(files) or 1))) as pool:
        frames_of = list(pool.map(lambda item: _read_paused(reader, item.path), files))
    items: list[StaleFrameItem] = []
    for written, frames in zip(files, frames_of, strict=True):
        gui_yield.pause_for_gui()
        date = dates.get(written.record_id)
        album_artist = written.album_artist
        status: StaleFrameStatus
        stale: dict[str, list[str]] = {}
        if frames is None:
            status = (
                "unsupported_format"
                if frames_status(written.path) == "unsupported_format"
                else "unreadable"
            )
        elif album_artist and names_various_artists([album_artist]):
            status = "various_artists_album"
        else:
            stale = stale_kinds(frames, date=date, album_artist=album_artist)
            status = "stale" if stale else "aligned"
        items.append(
            StaleFrameItem(
                path=written.path,
                album=written.album,
                album_artist=album_artist,
                date=date,
                status=status,
                stale=stale,
                frames=frames,
                operation_id=(
                    None if written.album_write is None else written.album_write.operation_id
                ),
            )
        )
    return items


def summarize(items: Sequence[StaleFrameItem]) -> dict[str, Any]:
    by_status = {status: 0 for status in STALE_FRAME_STATUSES}
    by_kind = {kind: 0 for kind in KIND_MESSAGES}
    for item in items:
        by_status[item.status] += 1
        for kind in item.stale:
            by_kind[kind] += 1
    return {"files": len(items), "by_status": by_status, "stale_by_kind": by_kind}


__all__ = [
    "KIND_MESSAGES",
    "STALE_FRAME_STATUSES",
    "STATUS_MESSAGES",
    "StaleFrameItem",
    "album_written_files",
    "audit_files",
    "summarize",
]
