"""Move destinations that might not have appeared in a whole-library scan."""

from __future__ import annotations

import json
from collections.abc import Callable, Generator, Iterator, Mapping
from contextlib import closing
from dataclasses import dataclass
from itertools import batched
from pathlib import Path
from typing import Any, Final

from sqlalchemy import column, exists, literal, select, table, text
from sqlalchemy.orm import Session, aliased

from beatneat.db.engine import SessionFactory
from beatneat.db.filename_evidence import unpacked_plan
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import (
    FilenameRenameEventModel,
    FileTransactionEventModel,
    InventoryRecordModel,
)
from beatneat.db.move_journal import in_flight_paths
from beatneat.db.navidrome_scan_state import ScanSnapshot, _begin_read

type _Journal = type[FilenameRenameEventModel] | type[FileTransactionEventModel]


@dataclass(frozen=True, slots=True)
class _Conversion:
    name: str
    key: str
    retire: str
    target: str


# MP2 extension changes already use FilenameRenameEventModel, and Bulk Apply
# records each member in FileTransactionEventModel. Neither wrapper adds a move.
_MOVING: Final[tuple[_Journal | _Conversion, ...]] = (
    FilenameRenameEventModel,
    FileTransactionEventModel,
    _Conversion("lossless_conversion_events", "operation_id", "replace_originals", "target_path"),
    _Conversion("format_conversion_events", "conversion_id", "retire_source", "target"),
)
_CLOSED = (
    "COMMITTED",
    "RECOVERED_COMMITTED",
    "RECOVERED_NOT_PROMOTED",
    "ROLLED_BACK",
    "ABORTED",
    "RECOVERY_REQUIRED",
    "COMPLETED",
    "FAILED",
    "UNDONE",
    "UNDO_FAILED",
)


def _moves(
    session: Session, observed: ScanSnapshot, *, incoming: bool
) -> Iterator[tuple[str, str]]:
    """Actual direction for incoming moves, both endpoints for unread moves."""
    start = dict(observed.starting or ())
    after = start if incoming else dict(observed.covered or start)
    positions = dict(observed.positions)
    # Open albums are checked separately by in_flight_paths. A commit after
    # the snapshot may have closed one before the selective scan takes its guard.
    album = "album_move_events"
    if incoming or after[album] < positions[album]:
        yield from _album_moves(session, positions[album] if incoming else after[album])
    for journal in _MOVING:
        name = journal.name if isinstance(journal, _Conversion) else journal.__tablename__
        if not incoming and after[name] == positions[name]:
            continue
        # A selective scan must also see moves that started after its snapshot.
        through = positions[name] if incoming else None
        if isinstance(journal, _Conversion):
            yield from _conversion_moves(session, journal, after[name], through)
        else:
            yield from _file_moves(session, journal, after[name], through)


def _album_moves(session: Session, after: int) -> Iterator[tuple[str, str]]:
    """Undo has its own plan in the actual direction. Read each committed plan once."""
    from beatneat.application.move_without_copy import document_digest

    # Use the sequence (rowid) range, not every COMMITTED row in the phase index.
    rows = session.execute(
        text("""
            SELECT p.plan_document, p.plan_digest, p.member_count
            FROM album_move_events AS e NOT INDEXED
            JOIN album_move_plans AS p ON p.operation_id=e.operation_id
            WHERE e.sequence > :after AND e.phase='COMMITTED'
        """),
        {"after": after},
    )
    for document, digest, count in rows:
        plan = json.loads(document)["plan"]
        members = plan["members"]
        if (
            document_digest(plan) != digest
            or not isinstance(members, list)
            or len(members) != count
        ):
            raise ValueError("Cannot verify the album's move.")
        for member in members:
            source, target = member["source"], member["target"]
            if (
                not isinstance(source, str)
                or not isinstance(target, str)
                or not source
                or not target
            ):
                raise ValueError("Cannot verify the album's paths.")
            yield source, target


def _file_moves(
    session: Session, model: _Journal, after: int, through: int | None
) -> Iterator[tuple[str, str]]:
    later = aliased(model)
    query = select(model.transaction_kind, model.payload_document)
    if through is None:
        # A scan may have seen the intent but missed publication. Read the indexed
        # journal tail and resolve each changed operation to its first event once.
        changed = select(later.operation_id).where(later.sequence > after)
        query = query.where(model.operation_id.in_(changed), model.event_index == 1)
    else:
        closed = exists().where(
            later.operation_id == model.operation_id,
            later.event_index > model.event_index,
            later.sequence <= through,
            later.event_type.in_(_CLOSED),
        )
        query = query.where(model.event_type == "INTENT_RECORDED", model.sequence > after, ~closed)
    for kind, document in session.execute(query):
        payload = json.loads(document)
        if model is FilenameRenameEventModel:
            for member in json.loads(unpacked_plan(payload["plan_document"]))["members"]:
                old, new = member["source"]["path"], member["target_path"]
                yield (new, old) if kind == "filename_undo" else (old, new)
        elif payload["source"] != payload["target"]:
            old, new = payload["source"], payload["target"]
            yield (new, old) if kind == "file_undo" else (old, new)


def _conversion_moves(
    session: Session, journal: _Conversion, after: int, through: int | None
) -> Iterator[tuple[str, str]]:
    # Undo appends to the same operation. Only the first event names both files.
    key = journal.key
    source = table(
        journal.name,
        column(key),
        column("event_index"),
        column("event_type"),
        column("sequence"),
        column("source_path"),
        column("payload_document"),
    )
    intent, later = source.alias(), source.alias()
    if through is None:
        changed = select(intent.c[key]).where(intent.c.sequence > after)
        failed = exists().where(
            later.c[key] == source.c[key],
            later.c.event_index > source.c.event_index,
            later.c.event_type == "FAILED",
        )
        query = select(source.c.event_type).where(
            source.c[key].in_(changed), source.c.event_type != "BLOCKED", ~failed
        )
    else:
        finished = exists().where(
            later.c[key] == intent.c[key],
            later.c.event_index > intent.c.event_index,
            later.c.sequence <= through,
            later.c.event_type.in_(_CLOSED),
        )
        query = (
            select(intent.c.event_type)
            .join_from(intent, source, intent.c[key] == source.c[key])
            .where(
                intent.c.event_type.in_(("STARTED", "UNDO_STARTED")),
                intent.c.sequence > after,
                ~finished,
            )
        )
    # The FLAC preset can keep the original if its recovery copy did not succeed.
    # Prefer that recorded outcome to the planned choice once it is available.
    completed = source.alias()
    result = (
        select(completed.c.payload_document)
        .where(
            completed.c[key] == source.c[key],
            completed.c.event_index > source.c.event_index,
            completed.c.event_type == "COMPLETED",
        )
        .scalar_subquery()
        if journal.name == "lossless_conversion_events"
        else literal(None)
    )
    rows = session.execute(
        query.add_columns(source.c.source_path, source.c.payload_document, result).where(
            source.c.event_index == 1
        )
    )
    for phase, path, document, outcome in rows:
        details = json.loads(document)["details"]
        retire = (
            json.loads(outcome)["details"]["original_replaced"]
            if outcome is not None
            else details[journal.retire]
        )
        target = details[journal.target]
        if type(retire) is not bool or not isinstance(target, str) or not target:
            raise ValueError("Cannot verify the conversion's move.")
        if retire and target != path:
            yield (target, path) if phase == "UNDO_STARTED" else (path, target)


def _written_since(session: Session, model: _Journal, after: int) -> Iterator[dict[str, Any]]:
    for document in session.scalars(
        select(model.payload_document).where(
            model.event_type == "INTENT_RECORDED", model.sequence > after
        )
    ):
        yield json.loads(document)


def moved_paths_since(factory: SessionFactory, observed: ScanSnapshot) -> Generator[str]:
    """Read the indexed journal tails once, independent of selection size."""
    with factory() as session:
        for paths in _moves(session, observed, incoming=False):
            yield from paths


def moved_since(
    factory: SessionFactory, observed: ScanSnapshot, same: Callable[[str], bool]
) -> bool:
    """Whether one of these files moved after the positions Navidrome last read."""
    with closing(moved_paths_since(factory, observed)) as paths:
        return any(same(path) for path in paths)


def tagged_since(
    factory: SessionFactory, observed: ScanSnapshot, same: Callable[[str], bool]
) -> bool:
    """Whether new tags went into one of these files after the positions Navidrome last read."""
    after = dict(observed.covered or observed.starting or ())
    with factory() as session:
        return any(
            same(payload["source"]) or same(payload["target"])
            for payload in _written_since(
                session, FileTransactionEventModel, after["file_transaction_events"]
            )
        )


type SongKey = tuple[object, ...]


def song_key(
    album_artist: str | None,
    artist: str | None,
    album: str | None,
    disc: int | None,
    track: int | None,
    title: str | None,
) -> SongKey:
    """What Navidrome knows a song by when its file turns up in another place."""

    return (
        (album_artist or artist or "").casefold(),
        (album or "").casefold(),
        disc or 0,
        track or 0,
        (title or "").casefold(),
    )


def removed_copies(
    factory: SessionFactory,
    songs: Mapping[Path, SongKey | None],
    known: Callable[[Path], bool],
) -> frozenset[Path]:
    """The songs that share their tags with a file that is gone. Navidrome keeps a missing file
    with its plays, and can take the moved song for it. ``None``: the song's tags as scanned."""

    record = InventoryRecordModel
    columns = (
        record.path,
        record.album_artist,
        record.artist,
        record.album,
        record.disc_number,
        record.track_number,
        record.title,
    )
    with factory() as session:
        unread = {normalize_path(path): path for path, key in songs.items() if key is None}
        keys = {path: key for path, key in songs.items() if key is not None}
        for part in batched(unread, 500):
            for path, album_artist, artist, album, disc, track, title in session.execute(
                select(*columns).where(record.normalized_path.in_(part))
            ):
                keys[unread[normalize_path(path)]] = song_key(
                    album_artist, artist, album, disc, track, title
                )
        if not keys:
            return frozenset()
        wanted = set(keys.values())
        gone = {
            key
            for path, album_artist, artist, album, disc, track, title in session.execute(
                select(*columns).where(record.status == "unavailable")
            )
            if (key := song_key(album_artist, artist, album, disc, track, title)) in wanted
            and known(Path(path))
        }
    return frozenset(path for path, key in keys.items() if key in gone)


def incoming_move(
    factory: SessionFactory, observed: ScanSnapshot, includes: Callable[[str], bool]
) -> bool:
    """Open at the snapshot or recorded later, even if it has since finished.

    0.9.6: an album moving without a copy counts from its intent until it commits or goes back,
    at both ends: its recovery may finish it or put it back.
    """
    with factory() as session:
        _begin_read(session)
        try:
            return any(
                not isinstance(path, str) or includes(path)
                for _, path in _moves(session, observed, incoming=True)
            ) or any(includes(path) for pair in in_flight_paths(session) for path in pair)
        except (KeyError, ValueError, TypeError, RecursionError):
            # An unreadable open intent cannot rule out an incoming move.
            return True
