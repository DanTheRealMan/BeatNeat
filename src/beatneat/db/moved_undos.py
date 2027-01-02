"""Earlier changes that lose their Undo when their music folder moves (0.9.13).

An Undo belongs to the place where the change was made: the receipt, the saved copy and the guards
of the journal name it (``application/moved_restores``). Only a removed song comes back at the new
place. So the changes are counted before a folder is taken over, and Activity asks here which of
the ones it shows can't be undone any more.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator, Mapping, Sequence
from itertools import batched
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session

from beatneat.db.inventory_scope import normalize_path
from beatneat.db.moved_folders import FolderMove, inside

_DONE: Final = "('COMMITTED','RECOVERED_COMMITTED')"

# A decision is written once. Its last event is found in the index alone.
_SONG_CHANGES: Final = text(
    "SELECT count(*) FROM music_folder_move_songs AS s "  # nosec B608 - fixed names
    "CROSS JOIN review_decisions AS d ON d.inventory_record_id=s.inventory_record_id "
    "CROSS JOIN file_transaction_events AS f ON f.sequence=(SELECT max(sequence) "
    "FROM file_transaction_events WHERE manifest_decision_id=d.id "
    "AND transaction_kind='file_apply') "
    f"WHERE s.move=:move AND s.outcome='same' AND f.event_type IN {_DONE} "
    "AND NOT EXISTS (SELECT 1 FROM file_transaction_events AS u "
    "WHERE u.parent_operation_id=f.operation_id AND u.transaction_kind='file_undo' "
    f"AND u.event_type IN {_DONE})"
)
_COVERS: Final = (
    "SELECT a.operation_id,coalesce(c.source_path,"  # nosec B608 - fixed names
    "json_extract(mp3_cleaner_document(a.payload_document),'$.source_path')) "
    "FROM artwork_transaction_events AS a "
    "LEFT JOIN artwork_execution_snapshots AS c ON c.decision_id=a.review_decision_id "
    "WHERE a.transaction_kind='artwork_apply' AND a.event_index=1 "
    "AND EXISTS (SELECT 1 FROM artwork_transaction_events AS e WHERE "
    f"e.operation_id=a.operation_id AND e.event_type IN {_DONE}) "
)
_NOT_UNDONE_COVERS: Final = (
    "AND NOT EXISTS (SELECT 1 FROM artwork_transaction_events AS u "  # nosec B608 - fixed names
    "WHERE u.parent_operation_id=a.operation_id AND u.transaction_kind='artwork_undo' "
    f"AND u.event_type IN {_DONE})"
)
# Both places: a song that the Inbox filed came from a folder that may not be part of the music.
_RENAMES: Final = (
    "SELECT r.operation_id,p.value "
    "FROM filename_rename_events AS r JOIN json_each(json_extract("
    "mp3_cleaner_document(r.payload_document),'$.plan_document'),'$.members') AS m "
    "JOIN json_each(json_array(json_extract(m.value,'$.source.path'),"
    "json_extract(m.value,'$.target_path'))) AS p "
    "WHERE r.transaction_kind='filename_apply' AND r.event_type='COMMITTED' "
)
_NOT_UNDONE_RENAMES: Final = (
    "AND NOT EXISTS (SELECT 1 FROM filename_rename_events AS u "
    "WHERE u.parent_operation_id=r.operation_id AND u.transaction_kind='filename_undo' "
    "AND u.event_type='COMMITTED')"
)
_ALBUMS: Final = (
    "SELECT p.operation_id,f.value FROM album_move_plans AS p "
    "JOIN json_each(p.plan_document,'$.members') AS m "
    "JOIN json_each(json_array(json_extract(m.value,'$.source'),"
    "json_extract(m.value,'$.target'))) AS f WHERE p.kind='move' AND EXISTS ("
    "SELECT 1 FROM album_move_events AS e WHERE e.operation_id=p.operation_id "
    "AND e.phase='COMMITTED') "
)
_NOT_UNDONE_ALBUMS: Final = (
    "AND NOT EXISTS (SELECT 1 FROM album_move_plans AS u JOIN album_move_events AS e "
    "ON e.operation_id=u.operation_id AND e.phase='COMMITTED' "
    "WHERE u.parent_operation_id=p.operation_id)"
)
# Receipts with one file each: table, operation, state, file, and what says that it was done.
_RECEIPTS: Final = (
    ("lossless_conversion_events", "operation_id", "event_type", "source_path", "'COMPLETED'"),
    ("audio_repair_events", "repair_id", "event_type", "source_path", "'REPAIRED'"),
    ("riff_mp3_repair_events", "repair_id", "event_type", "source_path", "'REPAIRED'"),
    ("mp2_container_events", "conversion_id", "event_type", "source_path", "'CONVERTED','RENAMED'"),
    ("format_conversion_events", "conversion_id", "event_type", "source_path", "'COMMITTED'"),
    ("plex_nfo_events", "operation_id", "phase", "target_key", "'COMMITTED'"),
    ("album_cover_file_events", "operation_id", "phase", "target_key", "'COMMITTED'"),
    ("artist_image_events", "operation_id", "phase", "target_key", "'COMMITTED'"),
)
_FRAMES: Final = (
    "SELECT operation_id,path FROM audio_repair_receipts WHERE undone_at IS NULL "
    "AND state NOT IN ('pending','rolled_back')"
)

# The first takeover after the change says where the song was then.
_WRITES: Final = text(
    "SELECT operation_id,move FROM (SELECT f.operation_id,min(s.move) AS move,s.old_key,"
    "i.normalized_path FROM file_transaction_events AS f "
    "JOIN review_decisions AS d ON d.id=f.manifest_decision_id "
    "JOIN inventory_records AS i ON i.id=d.inventory_record_id "
    "JOIN music_folder_move_songs AS s ON s.inventory_record_id=d.inventory_record_id "
    "AND s.taken=1 AND s.move IN (SELECT value FROM json_each(:moves)) "
    "JOIN music_folder_moves AS m ON m.id=s.move "
    "WHERE f.operation_id IN (SELECT value FROM json_each(:operations)) AND f.event_index=1 "
    "AND f.transaction_kind='file_apply' "
    "AND replace(substr(m.taken_at,1,26),'T',' ')>f.occurred_at "
    "GROUP BY f.operation_id,s.inventory_record_id) WHERE old_key<>normalized_path"
)
_LEFT_OUT: Final = text(
    "SELECT 1 FROM music_folder_move_songs WHERE move=:move AND inventory_record_id="
    "(SELECT id FROM inventory_records WHERE normalized_path=:key) AND outcome<>'same'"
)


def undos_lost_by(session: Session, move: FolderMove) -> int:
    """How many changes in this folder can be undone now, and can't be any more once the folder
    is taken over."""

    first, end = inside(move.old_key)
    count = int(session.scalar(_SONG_CHANGES, {"move": move.id}) or 0)
    for paths in _other_changes(session):
        keys = {normalize_path(path) for path in paths}
        # A song that is left out stays where it is, and so does its Undo.
        if any(
            first <= key < end and session.scalar(_LEFT_OUT, {"move": move.id, "key": key}) is None
            for key in keys
        ):
            count += 1
    return count


def _other_changes(session: Session) -> Iterator[Sequence[str]]:
    """The files of every change besides the tag writes that can be undone now."""

    statements = [
        _COVERS + _NOT_UNDONE_COVERS,
        _RENAMES + _NOT_UNDONE_RENAMES,
        _ALBUMS + _NOT_UNDONE_ALBUMS,
        _FRAMES,
    ]
    statements.extend(
        f"SELECT DISTINCT t.{operation},t.{path} FROM {table} AS t WHERE t.{state} IN ({done}) "  # nosec B608
        f"AND NOT EXISTS (SELECT 1 FROM {table} AS u WHERE u.{operation}=t.{operation} "
        f"AND u.{state}='UNDONE')"
        for table, operation, state, path, done in _RECEIPTS
    )
    for statement in statements:
        yield from _files(session, statement).values()


def _files(
    session: Session, statement: str, values: Mapping[str, Any] | None = None
) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for operation, path in session.execute(text(statement), values or {}):
        if isinstance(path, str) and path:
            found.setdefault(str(operation), []).append(path)
    return found


def moved_writes(
    session: Session, operations: Iterable[str], moves: Sequence[int]
) -> dict[str, int]:
    """The tag writes among these whose song is at another place since a takeover: which one."""

    found: dict[str, int] = {}
    for some in batched(operations, 5_000):
        found.update(
            (str(operation), int(move))
            for operation, move in session.execute(
                _WRITES, {"moves": json.dumps(list(moves)), "operations": json.dumps(some)}
            )
        )
    return found


def files_of(session: Session, journal: str, operations: Sequence[str]) -> dict[str, list[str]]:
    """The files that these cover changes or renames were made to."""

    if journal == "artwork":
        statements: tuple[str, ...] = (_COVERS + "AND a.operation_id",)
    else:
        statements = (_RENAMES + "AND r.operation_id", _ALBUMS + "AND p.operation_id")
    found: dict[str, list[str]] = {}
    for statement in statements:
        found |= _files(
            session,
            statement + " IN (SELECT value FROM json_each(:operations))",  # nosec B608 - fixed
            {"operations": json.dumps(list(operations))},
        )
    return found


__all__ = ["files_of", "moved_writes", "undos_lost_by"]
