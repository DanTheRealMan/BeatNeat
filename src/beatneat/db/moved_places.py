"""Where something is now that BeatNeat recorded before its music folder moved.

Journals, receipts and decisions keep the place they were written for. After a takeover
(``application/moved_folder_takeover``) their readers ask here for the place of today. A place
that was recorded after the takeover means what it says.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import UTC, datetime
from itertools import batched
from pathlib import Path
from typing import Final, NamedTuple

from sqlalchemy import text
from sqlalchemy.orm import Session

from beatneat.db.inventory_scope import normalize_path
from beatneat.db.moved_folders import FolderMove, moves, under
from beatneat.db.repositories import RETIRED_PATH_KEY_MARKER

_TAKEN: Final = text(
    "SELECT new_path FROM music_folder_move_songs WHERE taken=1 AND move=:move "
    "AND (old_key=:key OR (old_key>=:retired AND old_key<:end)) ORDER BY old_key LIMIT 1"
)
_STAYED: Final = text(
    "SELECT 1 FROM inventory_records WHERE normalized_path=:key "
    "OR (normalized_path>=:retired AND normalized_path<:end) LIMIT 1"
)
_ANY_TAKEN: Final = text("SELECT 1 FROM music_folder_moves WHERE state='taken' LIMIT 1")
_BEFORE: Final = text(
    "SELECT s.inventory_record_id,s.new_key,s.old_path,s.old_key FROM music_folder_move_songs s "
    "JOIN music_folder_moves m ON m.id=s.move WHERE m.state='taken' AND s.taken=1 "
    "AND s.inventory_record_id IN (SELECT value FROM json_each(:records)) ORDER BY s.move DESC"
)


class MovedPlaces:
    """The takeovers that stand, as they were when this was made."""

    def __init__(self, session: Session) -> None:
        self._session = session
        self._moves = list(reversed(moves(session, "taken")))

    def __bool__(self) -> bool:
        return bool(self._moves)

    def now(self, path: Path | str, recorded_at: datetime) -> Path:
        """The place of today for a song, a file beside it or a folder."""

        place = Path(path)
        for move in self._after(recorded_at):
            place = self._followed(move, place)
        return place

    def _after(self, recorded_at: datetime) -> list[FolderMove]:
        when = recorded_at if recorded_at.tzinfo else recorded_at.replace(tzinfo=UTC)
        return [
            move
            for move in self._moves
            if move.taken_at is not None and datetime.fromisoformat(move.taken_at) > when
        ]

    def _followed(self, move: FolderMove, place: Path) -> Path:
        if normalize_path(place) == move.old_key:
            return Path(move.new_root)
        if not _below(place, move):
            return place
        key = normalize_path(place)
        retired = key + RETIRED_PATH_KEY_MARKER
        names = {"key": key, "retired": retired, "end": f"{retired}:"}
        new = self._session.scalar(_TAKEN, {"move": move.id, **names})
        if new is not None:
            return Path(str(new))
        # A song that was left out is still at its old place. Anything else went with the folder.
        stayed = self._session.scalar(_STAYED, names) is not None
        return place if stayed else _same_below(move, place)


def earlier_places(session: Session, songs: Mapping[int, str]) -> dict[int, frozenset[str]]:
    """The present place of each song, and the ones it had before its folder moved. A decision
    for one of them is a decision for the song where it is. ``songs``: record and present path."""

    places = {record: {path} for record, path in songs.items()}
    if session.scalar(_ANY_TAKEN) is None:
        return {record: frozenset(found) for record, found in places.items()}
    keys = {record: normalize_path(path) for record, path in songs.items()}
    for some in batched(sorted(songs), 500):
        rows = session.execute(_BEFORE, {"records": json.dumps(some)})
        for record, new_key, old_path, old_key in rows:
            # Renamed at the new place: what was said about the old name is no longer true.
            if keys[record] == new_key:
                places[record].add(old_path)
                keys[record] = old_key
    return {record: frozenset(found) for record, found in places.items()}


class EarlierFile(NamedTuple):
    record: int
    current_key: str
    current_time: int
    key: str
    path: str
    size: int
    modified: int
    digest: str


def earlier_files(session: Session, keys: list[str]) -> list[EarlierFile]:
    """Earlier identities of these current files, nearest first. A path alone, a record
    without a file or matching sound without matching bytes cannot carry a saved answer."""

    if not keys or session.scalar(_ANY_TAKEN) is None:
        return []
    rows = session.execute(
        text("""
            WITH RECURSIVE files(
                record,current_key,current_mtime,key,path,size,modified,digest,step
            ) AS (
                SELECT id,normalized_path,modified_time_ns,normalized_path,path,size_bytes,
                       modified_time_ns,NULL,NULL
                FROM inventory_records WHERE normalized_path IN (SELECT value FROM json_each(:keys))
                UNION ALL
                SELECT f.record,f.current_key,f.current_mtime,s.old_key,s.old_path,s.old_size,
                       s.old_time,s.sha256,s.move
                FROM files f JOIN music_folder_move_songs s ON s.new_key=f.key
                JOIN music_folder_moves m ON m.id=s.move
                WHERE s.taken=1 AND m.state='taken' AND s.outcome='same' AND s.proof='bytes'
                    AND s.inventory_record_id=f.record AND s.new_path=f.path
                    AND s.new_size=f.size AND s.old_size=f.size AND s.new_time=f.modified
                    AND s.sha256 IS NOT NULL AND (f.step IS NULL OR
                        (s.move<f.step AND s.sha256=f.digest))
            )
            SELECT record,current_key,current_mtime,key,path,size,modified,digest
            FROM files WHERE step IS NOT NULL ORDER BY step DESC
        """),
        {"keys": json.dumps(keys)},
    )
    return [EarlierFile(*row) for row in rows]


def _below(place: Path, move: FolderMove) -> bool:
    return Path(normalize_path(place)).is_relative_to(move.old_key) and (
        normalize_path(place) != move.old_key
    )


def _same_below(move: FolderMove, place: Path) -> Path:
    """The same name below the new folder, in the spelling that was recorded."""

    if normalize_path(place) == move.old_key:
        return Path(move.new_root)
    below = under(normalize_path(place), move.old_key, move.new_key)[len(move.new_key) :]
    return Path(move.new_root) / str(place)[-len(below.lstrip("\\/")) :]


__all__ = ["EarlierFile", "MovedPlaces", "earlier_files", "earlier_places"]
