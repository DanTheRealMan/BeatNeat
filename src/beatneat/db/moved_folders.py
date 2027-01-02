"""Moves of a whole music folder: what was compared, song by song, and what was taken over.

``music_folder_moves`` has one row for each comparison of an old and a new place, and
``music_folder_move_songs`` one for every song that BeatNeat knows at the old place. A comparison
can be made again and continued. Once it is taken over it is history (migration 0209 guards that).
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any, Final, Literal, NamedTuple
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.orm import Session

from beatneat.db.engine import SessionFactory
from beatneat.db.repositories import RETIRED_PATH_KEY_MARKER
from beatneat.db.settings_repository import UserSettingsRepository

type MoveState = Literal["comparing", "compared", "taken", "undone"]
type Outcome = Literal["waiting", "same", "unproven", "changed", "missing", "claimed", "record"]

OUTCOMES: Final = ("waiting", "same", "unproven", "changed", "missing", "claimed", "record")
_MOVE: Final = (
    "SELECT id,move_id,old_root,new_root,old_key,new_key,state,created_at,compared_at,taken_at,"
    "undone_at,document FROM music_folder_moves "
)
_SONG: Final = (
    "inventory_record_id",
    "old_path",
    "old_key",
    "old_size",
    "old_time",
    "new_path",
    "new_key",
    "new_size",
    "new_time",
    "sha256",
    "outcome",
    "proof",
    "reason",
)


class FolderMove(NamedTuple):
    """One comparison or takeover."""

    id: int
    move_id: str
    old_root: str
    new_root: str
    old_key: str
    new_key: str
    state: MoveState
    created_at: str
    compared_at: str | None
    taken_at: str | None
    undone_at: str | None
    document: dict[str, Any]


class MoveSong(NamedTuple):
    """One song of the old place and what was found for it at the new one."""

    record_id: int
    old_path: str
    old_key: str
    old_size: int
    old_time: int
    new_path: str | None = None
    new_key: str | None = None
    new_size: int | None = None
    new_time: int | None = None
    sha256: str | None = None
    outcome: Outcome = "waiting"
    proof: Literal["bytes", "sound"] | None = None
    reason: str | None = None


class NotTheWriter(ValueError):
    """Another BeatNeat program writes to this library now."""


@contextmanager
def writing(
    sessions: SessionFactory,
    may_write: Callable[[Session], bool],
    before: Callable[[Session], None] = lambda _session: None,
) -> Iterator[Session]:
    """One transaction, refused when this program may not write any more."""

    with sessions.begin() as session:
        before(session)
        # What is read below stays true until the commit: SQLite's write lock is taken first.
        UserSettingsRepository(session).lock_for_update()
        if not may_write(session):
            raise NotTheWriter(
                "Another BeatNeat program has write access. Close it there and continue."
            )
        yield session


def now_text() -> str:
    return datetime.now(UTC).isoformat()


def inside(key: str) -> tuple[str, str]:
    """The keys of everything below a folder: from the first, up to but without the second."""

    start = key.rstrip(os.sep) + os.sep
    return start, start[:-1] + chr(ord(os.sep) + 1)


def under(key: str, old_key: str, new_key: str) -> str:
    """The same place below the new folder. A retired key keeps its ending."""

    return new_key.rstrip(os.sep) + os.sep + key[len(old_key.rstrip(os.sep)) + 1 :]


def choices_of(song: str) -> str:
    """SQL: whether a person decided on this record of ``inventory_records``, or BeatNeat gave
    it another place. What an undone takeover noted about its places is neither."""

    return (
        f"(EXISTS(SELECT 1 FROM review_decisions WHERE inventory_record_id={song}.id) "  # nosec B608
        f"OR EXISTS(SELECT 1 FROM reviewer_decisions WHERE inventory_record_id={song}.id) "
        f"OR {song}.normalized_path IN (SELECT first_key FROM duplicate_exclusions "
        "UNION SELECT second_key FROM duplicate_exclusions) "
        "OR EXISTS(SELECT 1 FROM inventory_path_history AS was "
        f"WHERE was.inventory_record_id={song}.id AND NOT EXISTS("
        "SELECT 1 FROM music_folder_moves AS undone "
        "WHERE undone.move_id=was.operation_id AND undone.state='undone')))"
    )


def is_retired(key: str) -> bool:
    return RETIRED_PATH_KEY_MARKER in key


def _move(row: Any) -> FolderMove:
    return FolderMove._make((*row[:-1], json.loads(row[-1])))


def find_move(session: Session, move_id: str) -> FolderMove | None:
    row = session.execute(text(_MOVE + "WHERE move_id=:id"), {"id": move_id}).first()
    return None if row is None else _move(row)


def moves(session: Session, *states: MoveState, limit: int = 100) -> list[FolderMove]:
    """The newest first; of every state when none is named."""

    chosen = states or ("comparing", "compared", "taken", "undone")
    return [
        _move(row)
        for row in session.execute(
            text(
                _MOVE + "WHERE state IN (SELECT value FROM json_each(:states)) "  # nosec B608
                "ORDER BY id DESC LIMIT :limit"
            ),
            {"states": json.dumps(chosen), "limit": limit},
        )
    ]


def open_comparison(
    session: Session, *, old_root: str, new_root: str, old_key: str, new_key: str
) -> FolderMove:
    """The unfinished comparison of these two places, or a new one."""

    row = session.execute(
        text(
            _MOVE + "WHERE state IN ('comparing','compared') AND old_key=:old AND new_key=:new "
            "ORDER BY id DESC LIMIT 1"
        ),
        {"old": old_key, "new": new_key},
    ).first()
    if row is not None:
        return _move(row)
    move_id = uuid4().hex
    session.execute(
        text(
            "INSERT INTO music_folder_moves "
            "(move_id,old_root,new_root,old_key,new_key,state,created_at,document) "
            "VALUES (:id,:old_root,:new_root,:old,:new,'comparing',:now,'{}')"
        ),
        {
            "id": move_id,
            "old_root": old_root,
            "new_root": new_root,
            "old": old_key,
            "new": new_key,
            "now": now_text(),
        },
    )
    found = find_move(session, move_id)
    if found is None:
        raise RuntimeError("The comparison could not be saved.")
    return found


def save_state(
    session: Session, move: int, state: MoveState, document: Mapping[str, Any], **times: str
) -> None:
    """The state and what a page shows of it. ``times``: ``compared_at``, ``taken_at``, …"""

    columns = "".join(f",{name}=:{name}" for name in times)
    session.execute(
        text(
            f"UPDATE music_folder_moves SET state=:state,document=:document{columns} WHERE id=:id"  # nosec B608 - fixed names
        ),
        {"id": move, "state": state, "document": _json(document), **times},
    )


def forget_comparison(session: Session, move_id: str) -> bool:
    """Drop a comparison that nothing was taken over from."""

    return (
        session.execute(
            text(
                "DELETE FROM music_folder_moves WHERE move_id=:id "
                "AND state IN ('comparing','compared') RETURNING id"
            ),
            {"id": move_id},
        ).first()
        is not None
    )


def songs_of(session: Session, move: int) -> list[MoveSong]:
    return [
        MoveSong(*row)
        for row in session.execute(
            text(
                f"SELECT {','.join(_SONG)} FROM music_folder_move_songs "  # nosec B608 - fixed names
                "WHERE move=:move ORDER BY inventory_record_id"
            ),
            {"move": move},
        )
    ]


def old_keys(session: Session, move: int) -> frozenset[str]:
    """The old places of the songs that had a file at the last scan."""

    return frozenset(
        session.scalars(
            text(
                "SELECT old_key FROM music_folder_move_songs WHERE move=:move AND outcome<>'record'"
            ),
            {"move": move},
        )
    )


def save_songs(session: Session, move: int, songs: Iterable[MoveSong]) -> None:
    rows = [(move, *song) for song in songs]
    if rows:
        marks = ",".join("?" * (len(_SONG) + 1))
        session.connection().exec_driver_sql(
            f"INSERT OR REPLACE INTO music_folder_move_songs (move,{','.join(_SONG)}) "  # nosec B608 - fixed names
            f"VALUES ({marks})",
            rows,
        )


def drop_songs(session: Session, move: int, record_ids: Sequence[int]) -> None:
    if record_ids:
        session.connection().exec_driver_sql(
            "DELETE FROM music_folder_move_songs WHERE move=? AND inventory_record_id=?",
            [(move, record_id) for record_id in record_ids],
        )


def mark_taken(
    session: Session, move: int, rows: Iterable[tuple[int, int | None, dict[str, Any] | None]]
) -> None:
    """The songs that are taken over: record, the record that was at the new place, and what an
    Undo has to put back. Before the state becomes ``taken``; after that they are history."""

    session.connection().exec_driver_sql(
        "UPDATE music_folder_move_songs SET taken=1,occupant=?,before_document=? "
        "WHERE move=? AND inventory_record_id=?",
        [
            (occupant, None if before is None else _json(before), move, record)
            for record, occupant, before in rows
        ],
    )


def taken_songs(session: Session, move: int) -> list[tuple[MoveSong, int | None, dict[str, Any]]]:
    """The songs that were taken over, with what ``mark_taken`` wrote down."""

    return [
        (MoveSong(*row[:-2]), row[-2], json.loads(row[-1] or "{}"))
        for row in session.execute(
            text(
                f"SELECT {','.join(_SONG)},occupant,before_document "  # nosec B608 - fixed names
                "FROM music_folder_move_songs WHERE move=:move AND taken=1 "
                "ORDER BY inventory_record_id"
            ),
            {"move": move},
        )
    ]


def outcome_counts(session: Session, move: int) -> dict[str, int]:
    found = dict.fromkeys(OUTCOMES, 0)
    found.update(
        (str(outcome), int(count))
        for outcome, count in session.execute(
            text(
                "SELECT outcome,count(*) FROM music_folder_move_songs WHERE move=:move "
                "GROUP BY outcome"
            ),
            {"move": move},
        )
    )
    return found


def song_page(
    session: Session, move: int, *, outcomes: Sequence[str], after: int, limit: int
) -> list[dict[str, Any]]:
    """The songs with one of these outcomes in the order of their records, after one of them."""

    return [
        dict(row)
        for row in session.execute(
            text(
                "SELECT inventory_record_id AS record_id,old_path,new_path,outcome,proof,reason,"
                "taken FROM music_folder_move_songs WHERE move=:move "
                "AND outcome IN (SELECT value FROM json_each(:outcomes)) "
                "AND inventory_record_id>:after ORDER BY inventory_record_id LIMIT :limit"
            ),
            {"move": move, "outcomes": json.dumps(list(outcomes)), "after": after, "limit": limit},
        ).mappings()
    ]


def _json(document: Mapping[str, Any]) -> str:
    return json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


__all__ = [
    "OUTCOMES",
    "FolderMove",
    "MoveSong",
    "MoveState",
    "NotTheWriter",
    "Outcome",
    "drop_songs",
    "find_move",
    "forget_comparison",
    "inside",
    "is_retired",
    "mark_taken",
    "moves",
    "now_text",
    "old_keys",
    "open_comparison",
    "outcome_counts",
    "save_songs",
    "save_state",
    "song_page",
    "songs_of",
    "taken_songs",
    "under",
    "writing",
]
