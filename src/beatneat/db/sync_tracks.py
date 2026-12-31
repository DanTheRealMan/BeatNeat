"""The songs of a scope, by name: what Sync to Plex lists before it compares anything (0.9.10).

A page has to show at once what was chosen, also when that is a library of 300,000 songs. So this
reads only what a list shows (the file, title, artist and album), in one query that SQLite sorts:
by artist, then album. The songs of an album stand side by side whatever their folders, and a
comparison in parts can end a part where an album ends (:func:`in_parts`).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, NamedTuple

from sqlalchemy import Select, collate, column, func, select
from sqlalchemy.orm import Session

from beatneat.application.gui_yield import pause_for_gui
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository, RootRepository
from beatneat.domain.library import InventoryFilter
from beatneat.domain.scope import ScanRoot
from beatneat.filesystem.path_identity import library_key

# So many songs a comparison reads at a time. One answer of the service holds every compared song
# in full, and its confirmation is a digest of them all, so a part stays small; and it is above
# the size from which the service reads Plex's whole list once instead of asking song by song.
PART: Final = 5_000
_READ: Final = 1_000


class ListedTrack(NamedTuple):
    """One song of the scope, in words."""

    path: str
    title: str
    artist: str
    album: str
    # The artist whose album it is: with the album, what keeps songs in one part.
    album_artist: str


@dataclass(slots=True)
class ListedTracks:
    """The songs, a list for each column: 300,000 rows of their own would make Python look after
    each of them again and again."""

    path: list[str] = field(default_factory=list)
    title: list[str] = field(default_factory=list)
    artist: list[str] = field(default_factory=list)
    album: list[str] = field(default_factory=list)
    album_artist: list[str] = field(default_factory=list)

    @classmethod
    def of(cls, rows: Iterable[Sequence[str | None]]) -> ListedTracks:
        found = cls()
        found.extend(rows)
        return found

    def extend(self, rows: Iterable[Sequence[str | None]]) -> None:
        for path, title, artist, album, owner in rows:
            self.path.append(path or "")
            self.title.append(title or "")
            self.artist.append(artist or "")
            self.album.append(album or "")
            self.album_artist.append(owner or artist or "")

    def __len__(self) -> int:
        return len(self.path)

    def __getitem__(self, at: int) -> ListedTrack:
        return ListedTrack(
            self.path[at], self.title[at], self.artist[at], self.album[at], self.album_artist[at]
        )


def folder_tracks(
    session: Session, folders: Sequence[Path], *, progress: Callable[[int], object] | None = None
) -> ListedTracks:
    """The songs that the last scans found in these saved folders."""

    wanted = {library_key(folder) for folder in folders}
    roots = tuple(
        ScanRoot(root.path, recursive=root.recursive)
        for root in RootRepository(session).list_roots()
        if library_key(root.path.absolute()) in wanted
    )
    if not roots:
        return ListedTracks()
    inside = InventoryRepository(session).filter_expression(
        InventoryFilter(scope_roots=roots, scope_required=True, include_unavailable=False)
    )
    query = _songs()
    return _read(session, query if inside is None else query.where(inside), progress)


def named_tracks(
    session: Session, paths: Sequence[Path], *, progress: Callable[[int], object] | None = None
) -> ListedTracks:
    """These songs of the library, however many: SQLite takes them as one list. A file that the
    library does not know comes last, by its name."""

    wanted = {normalize_path(path): path for path in paths}
    keys = json.dumps(list(wanted), ensure_ascii=False)
    chosen: Select[Any] = select(column("value")).select_from(func.json_each(keys))
    found = _read(
        session, _songs().where(InventoryRecordModel.normalized_path.in_(chosen)), progress
    )
    if len(found) < len(wanted):
        for path in found.path:
            wanted.pop(normalize_path(Path(path)), None)
        found.extend((str(path), None, None, None, None) for path in wanted.values())
    return found


def _songs() -> Select[Any]:
    row = InventoryRecordModel
    owner = func.coalesce(func.nullif(row.album_artist, ""), row.artist, "")
    columns: tuple[Any, ...] = (row.path, row.title, row.artist, row.album, row.album_artist)
    return select(*columns).order_by(
        owner == "",  # songs without an artist last
        collate(owner, "NOCASE"),
        collate(func.coalesce(row.album, ""), "NOCASE"),
        row.normalized_path,
    )


def _read(
    session: Session, query: Select[Any], progress: Callable[[int], object] | None
) -> ListedTracks:
    found = ListedTracks()
    for rows in session.execute(query.execution_options(yield_per=_READ)).partitions():
        found.extend(rows)
        pause_for_gui()
        if progress is not None:
            progress(len(found))
    return found


def in_parts(tracks: ListedTracks, *, start: int = 0, size: int = PART) -> Iterator[range]:
    """The places of ``tracks`` from ``start`` on, in parts of about ``size``: a part ends where an
    artist ends, or an album of an artist with many songs. Songs that no tag keeps apart are cut
    at four times that size."""

    while start < len(tracks):
        end = min(start + size, len(tracks))
        if end < len(tracks):
            end = _end(tracks, start, end, size)
        yield range(start, end)
        start = end


def _end(tracks: ListedTracks, start: int, wanted: int, size: int) -> int:
    def same_artist(at: int) -> bool:
        owners = tracks.album_artist
        return owners[at - 1].casefold() == owners[at].casefold()

    def same_album(at: int) -> bool:
        return same_artist(at) and tracks.album[at - 1].casefold() == tracks.album[at].casefold()

    least = start + max(1, size // 2)
    for same in (same_artist, same_album):
        # Back to the artist's or the album's first song, unless that leaves less than half.
        end = next((at for at in range(wanted, least - 1, -1) if not same(at)), 0)
        if end:
            return end
    last = min(start + 4 * size, len(tracks))
    return next((at for at in range(wanted + 1, last) if not same_album(at)), last)


__all__ = ["PART", "ListedTrack", "ListedTracks", "folder_tracks", "in_parts", "named_tracks"]
