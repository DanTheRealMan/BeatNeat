"""Activity's rows whose Undo went when their music folder moved (0.9.13).

The row says it itself, not only the answer to a click. A row of several changes keeps the Undo of
those that are still where they were.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Final

from sqlalchemy.orm import Session, sessionmaker

from beatneat.db.activity_repository import ActivityRepository
from beatneat.db.inbox_repository import InboxRepository, step_operations
from beatneat.db.moved_folders import FolderMove, moves
from beatneat.db.moved_places import MovedPlaces
from beatneat.db.moved_undos import files_of, moved_writes

if TYPE_CHECKING:
    from beatneat.application.activity_feed import ActivityDetail, ActivityEntry

LOST: Final = 'This can\'t be undone any more: the music folder moved to "{folder}" afterwards.'
PARTLY_LOST: Final = (
    'Some of these files can\'t be undone any more: their music folder moved to "{folder}" '
    "afterwards."
)
_BULK_UNDO: Final = "review.bulk_undo"
# Their one file is known from the row itself.
_ONE_FILE: Final = frozenset(
    {
        "album_cover_file",
        "artist_image",
        "audio_repair",
        "format_conversion",
        "lossless_audio_repair",
        "lossless_conversion",
        "plex_nfo",
    }
)


class _Lost:
    """Which changes were made at a place where the songs aren't any more."""

    def __init__(self, session: Session) -> None:
        self._session = session
        self._places = MovedPlaces(session)
        self._moves = {move.id: move for move in moves(session, "taken") if move.taken_at}

    def before(self) -> datetime | None:
        """Changes from after this moment are not affected."""

        taken = [datetime.fromisoformat(str(move.taken_at)) for move in self._moves.values()]
        return max(taken, default=None)

    def folder(self, move: FolderMove) -> str:
        """Where the music folder of this takeover is today."""

        before = datetime.fromisoformat(str(move.taken_at)) - timedelta(microseconds=1)
        return str(self._places.now(move.old_root, before))

    def writes(self, operations: Iterable[str]) -> dict[str, str]:
        found = moved_writes(self._session, operations, tuple(self._moves))
        return {operation: self.folder(self._moves[move]) for operation, move in found.items()}

    def batches(self, operations: Iterable[str]) -> dict[str, str]:
        """A batch goes back as a whole, so one song is enough."""

        members = ActivityRepository(self._session).bulk_members(operations)
        moved = self.writes({member for batch in members.values() for member in batch})
        return {
            batch: next(moved[member] for member in songs if member in moved)
            for batch, songs in members.items()
            if any(member in moved for member in songs)
        }

    def files(self, paths: Iterable[str], at: datetime) -> str | None:
        for path in paths:
            if self._places.now(path, at) != Path(path):
                return next(
                    (
                        self.folder(move)
                        for move in self._moves.values()
                        if Path(path).is_relative_to(move.old_root)
                    ),
                    str(self._places.now(path, at).parent),
                )
        return None

    def inbox(self, run_id: str, at: datetime) -> dict[str, str]:
        """An Inbox run: each song knows where its steps were made, and Undo asks the same."""

        repository = InboxRepository(self._session)
        songs = [song for song in repository.of_run(run_id) if song.state != "undone"]
        saved = repository.receipts(songs)
        lost: dict[str, str] = {}
        stays: set[str] = set()
        for song in songs:
            data = saved.get(song.id, {})
            steps = step_operations(data)
            if made := data.get("made_at"):
                folder = self.files(made.values(), at) or str(Path(data["current"]).parent)
                lost.update(dict.fromkeys(steps, folder))
            else:
                stays.update(steps)
        return {operation: lost[operation] for operation in lost.keys() - stays}

    def of(self, row: ActivityEntry) -> dict[str, str]:
        """The operations of this row that can't go back, each with the folder of today. An empty
        name stands for the whole row."""

        if row.journal == "file":
            return self.writes(row.operation_ids)
        if row.journal == "bulk":
            return self.batches(row.operation_ids)
        if row.undo_operation == _BULK_UNDO and row.undo_operation_id:
            moved = self.batches([row.undo_operation_id])
            return dict.fromkeys(("",), moved[row.undo_operation_id]) if moved else {}
        if row.journal == "inbox" and row.undo_operation_id:
            return self.inbox(row.undo_operation_id, row.at)
        if row.journal in ("artwork", "filename"):
            found = files_of(self._session, row.journal, row.operation_ids)
            return {
                operation: folder
                for operation, paths in found.items()
                if (folder := self.files(paths, row.at)) is not None
            }
        paths = [path for _kept, path in row.image_restores]
        if row.journal in _ONE_FILE:
            paths += [track.path for track in row.tracks if track.path]
        folder = self.files(paths, row.at)
        return {} if folder is None else {"": folder}


def _undoable(row: ActivityEntry) -> bool:
    return row.undo_applies and not (row.change is not None and row.change.is_undo)


def without_moved_undos(
    session_factory: sessionmaker[Session], rows: tuple[ActivityEntry, ...]
) -> tuple[ActivityEntry, ...]:
    """The rows as they are now. Reads only for rows from before a takeover that stands."""

    if not rows:
        return rows
    with session_factory() as session:
        lost = _Lost(session)
        taken = lost.before()
        if taken is None:
            return rows
        return tuple(
            _told(row, lost.of(row)) if row.first_at < taken and _undoable(row) else row
            for row in rows
        )


def _told(row: ActivityEntry, lost: Mapping[str, str]) -> ActivityEntry:
    if not lost:
        return row
    folder = next(iter(lost.values()))
    chunks = tuple(chunk for chunk in row.chunks if chunk.operation_id not in lost)
    parts = tuple(part for part in row.undo_parts if part.operation_id not in lost)
    left = "" not in lost and any(operation not in lost for operation in row.operation_ids)
    if left and (parts or not row.undo_parts):
        return replace(
            row, undo_parts=parts, chunks=chunks, undo_moved_to=folder, undo_moved_in_part=True
        )
    return replace(
        row,
        undo_operation=None,
        undo_operation_id=None,
        undo_parts=(),
        image_restores=(),
        chunks=(),
        batch_undo_blocked=LOST.format(folder=folder)
        if row.batch_undo_operation_id
        else row.batch_undo_blocked,
        undo_moved_to=folder,
    )


def detail_without_moved_undos(
    session_factory: sessionmaker[Session], row: ActivityEntry, detail: ActivityDetail
) -> ActivityDetail:
    """The parts of such a row that can still go back on their own."""

    if row.undo_moved_to is None:
        return detail
    if not row.undo_moved_in_part:
        return replace(detail, undo_items=(), undo_albums=())
    with session_factory() as session:
        lost = _Lost(session).of(row)
    return replace(
        detail,
        undo_items=tuple(item for item in detail.undo_items if item.operation_id not in lost),
        undo_albums=(),  # their songs are listed on their own
        undo_unavailable=(
            *detail.undo_unavailable,
            *(item.title for item in detail.undo_items if item.operation_id in lost),
        ),
    )


def reason(row: ActivityEntry) -> str | None:
    """Why this row can't be undone, or not all of it."""

    if row.undo_moved_to is None:
        return None
    return (PARTLY_LOST if row.undo_moved_in_part else LOST).format(folder=row.undo_moved_to)


__all__ = ["LOST", "detail_without_moved_undos", "reason", "without_moved_undos"]
