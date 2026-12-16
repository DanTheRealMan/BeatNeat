"""Read the artwork journal's marked covers: representative or under the preferred size (0.7.86).

An artwork transaction that embedded a representative cover, or a reviewed cover under the
preferred minimum size, carries ``cover_marker`` in every event's payload
(``ArtworkMutationExecutor.apply``). :func:`marked_cover_commits` lists the newest committed,
not undone such write of each file whose newest committed cover write it is (a later write of
another cover supersedes it). Read-only: the queries select ``json_extract`` of the payloads of
the terminal events only.

0.8.13 (part X): a file is the inventory record that held the journal's path when the write
committed, followed to where that record is now (``db.inventory_path_history``). The journal
names a file by its path at write time, and later writes rename and move files (standardized
names, album folders): of 1,009 stand-in paths in a production journal only 191 still named a
current inventory path. Now a marked cover counts at the file's current path
(``MarkedCoverCommit.source_path``; ``journal_path`` keeps the path the journal recorded), a
later cover write of the same file at any of its paths supersedes it, and a path another file
took later never passes the earlier file's marker on. Every read is batched: one query for the
marked writes, one for the later cover writes, chunked lookups (500 paths each) of the holders of
the paths the marked files held, and of the undos.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from beatneat.db.inventory_path_history import inventory_path_history
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import ArtworkTransactionEventModel, InventoryRecordModel

_COMMITTED = ("COMMITTED", "RECOVERED_COMMITTED")
_FAILED_UNDO = frozenset({"ABORTED", "ROLLED_BACK", "RECOVERED_NOT_PROMOTED"})
MAX_MARKED_COVERS = 2_000
# Bound parameters per IN list (well under SQLite's variable limit).
_CHUNK: Final = 500


@dataclass(frozen=True, slots=True)
class MarkedCoverCommit:
    """One file's newest committed cover write that carries a cover marker.

    ``source_path`` is where the file is now (0.8.13, part X); ``journal_path`` is the path the
    journal recorded at write time (the same unless the file moved since: ``followed``).
    ``inventory_record_id`` is the file's inventory record, None when no record ever held the
    path.
    """

    operation_id: str
    source_path: str
    committed_at: datetime
    marker: dict[str, Any]
    provider_key: str | None
    expected_url: str | None
    payload_sha256: str | None
    journal_path: str = ""
    inventory_record_id: int | None = None
    followed: bool = False


@dataclass(frozen=True, slots=True)
class PathHolder:
    """The inventory record that held a journal path when a write committed (0.8.13)."""

    inventory_record_id: int
    path: str
    status: str


@dataclass(frozen=True, slots=True)
class _CoverWrite:
    sequence: int
    occurred_at: datetime
    journal_path: str


def marked_cover_commits(
    session: Session, *, paths: Sequence[str] | None = None, limit: int = 500
) -> tuple[MarkedCoverCommit, ...]:
    """The files whose newest committed, not undone cover write is marked, newest first.

    ``paths`` narrows the list to these files: a current path, or a path a file left since
    (0.8.13: before, only the exact source paths the journal recorded matched).
    """

    if isinstance(limit, bool) or not 1 <= limit <= MAX_MARKED_COVERS:
        raise ValueError(f"The marked-cover list takes 1-{MAX_MARKED_COVERS} entries.")
    wanted_records: set[int] = set()
    wanted_keys: set[str] = set()
    if paths is not None:
        wanted = list(dict.fromkeys(str(path) for path in paths))
        if not wanted:
            return ()
        wanted_keys = {_key(path) for path in wanted}
        wanted_records = _records_for_current_or_former(session, wanted_keys)
    model = ArtworkTransactionEventModel
    marked = session.execute(
        select(model.sequence, model.operation_id, model.occurred_at, model.payload_document)
        .where(
            model.transaction_kind == "artwork_apply",
            model.event_type.in_(_COMMITTED),
            func.json_extract(model.payload_document, "$.cover_marker").is_not(None),
        )
        .order_by(model.sequence.desc())
    ).all()
    if not marked:
        return ()
    events: list[tuple[int, str, datetime, dict[str, Any]]] = []
    for sequence, operation_id, occurred_at, document in marked:
        payload = _payload(document)
        if isinstance(payload.get("source_path"), str) and payload["source_path"]:
            events.append((int(sequence), str(operation_id), _utc(occurred_at), payload))
    if not events:
        return ()
    # Every committed cover write since the oldest marked one, marked or not: the newest of a
    # file decides whether its marked write still stands.
    oldest = min(sequence for sequence, _operation, _at, _payload_doc in events)
    path_value = func.json_extract(model.payload_document, "$.source_path")
    writes = [
        _CoverWrite(int(sequence), _utc(occurred_at), str(source))
        for sequence, occurred_at, source in session.execute(
            select(model.sequence, model.occurred_at, path_value).where(
                model.transaction_kind == "artwork_apply",
                model.event_type.in_(_COMMITTED),
                model.sequence >= oldest,
            )
        )
        if isinstance(source, str) and source
    ]
    # Only the writes at a path one of the marked files held can supersede a marked write: the
    # marked writes' paths and every path their files held since (current and former).
    holders = holders_at_write_time(
        session, [(str(payload["source_path"]), at) for _seq, _op, at, payload in events]
    )
    interest = {_key(str(payload["source_path"])) for _seq, _op, _at, payload in events}
    interest.update(_key(holder.path) for holder in holders.values())
    interest.update(
        _paths_held(session, {holder.inventory_record_id for holder in holders.values()})
    )
    writes = [write for write in writes if _key(write.journal_path) in interest]
    holders.update(
        holders_at_write_time(
            session,
            [
                (write.journal_path, write.occurred_at)
                for write in writes
                if _slot(write) not in holders
            ],
        )
    )
    newest_by_file: dict[tuple[str, object], int] = {}
    for write in writes:
        file_identity = _file_identity(write.journal_path, holders.get(_slot(write)))
        if write.sequence > newest_by_file.get(file_identity, -1):
            newest_by_file[file_identity] = write.sequence
    undone = _undone_operations(session, [operation for _seq, operation, _at, _doc in events])
    result: list[MarkedCoverCommit] = []
    seen: set[tuple[str, object]] = set()
    for sequence, operation_id, occurred_at, payload in events:
        journal_path = str(payload["source_path"])
        holder = holders.get((_key(journal_path), occurred_at))
        file_identity = _file_identity(journal_path, holder)
        if file_identity in seen:
            continue
        seen.add(file_identity)
        if operation_id in undone or newest_by_file.get(file_identity, sequence) > sequence:
            continue
        if paths is not None and not (
            (holder is not None and holder.inventory_record_id in wanted_records)
            or (holder is None and _key(journal_path) in wanted_keys)
        ):
            continue
        marker = payload.get("cover_marker")
        provenance = payload.get("artwork_provenance")
        provenance = provenance if isinstance(provenance, dict) else {}
        if not isinstance(marker, dict):
            continue
        current = journal_path if holder is None else holder.path
        result.append(
            MarkedCoverCommit(
                operation_id=operation_id,
                source_path=current,
                committed_at=occurred_at,
                marker=marker,
                provider_key=_text(provenance.get("provider_key")),
                expected_url=_text(provenance.get("expected_url")),
                payload_sha256=_text(provenance.get("payload_sha256")),
                journal_path=journal_path,
                inventory_record_id=None if holder is None else holder.inventory_record_id,
                followed=_key(current) != _key(journal_path),
            )
        )
        if len(result) >= limit:
            break
    return tuple(result)


def holders_at_write_time(
    session: Session, items: Iterable[tuple[str, datetime]]
) -> dict[tuple[str, datetime], PathHolder]:
    """The record that held each (path, time) when a write at that time committed (0.8.13).

    That is the record whose first departure from the path came after the write
    (``inventory_path_history``), else the record at the path now. Keyed by
    (normalized path, the given time); a path no record ever held is absent. Batched: two
    chunked reads of the paths and one of the holders' current rows.
    """

    wanted = {(_key(path), _utc(at)) for path, at in items}
    keys = sorted({key for key, _at in wanted})
    if not keys:
        return {}
    current: dict[str, int] = {}
    departures: dict[str, list[tuple[int, datetime, int]]] = {}
    records: dict[int, PathHolder] = {}
    history = inventory_path_history.c
    for chunk in _chunks(keys):
        for record_id, normalized, path, status in session.execute(
            select(
                InventoryRecordModel.id,
                InventoryRecordModel.normalized_path,
                InventoryRecordModel.path,
                InventoryRecordModel.status,
            ).where(InventoryRecordModel.normalized_path.in_(chunk))
        ):
            current[str(normalized)] = int(record_id)
            records[int(record_id)] = PathHolder(int(record_id), str(path), str(status))
        for sequence, record_id, normalized, recorded_at in session.execute(
            select(
                history.sequence,
                history.inventory_record_id,
                history.normalized_path,
                history.recorded_at,
            ).where(history.normalized_path.in_(chunk))
        ):
            departures.setdefault(str(normalized), []).append(
                (int(sequence), _utc(recorded_at), int(record_id))
            )
    for rows in departures.values():
        rows.sort()
    missing = sorted(
        {record_id for rows in departures.values() for _s, _at, record_id in rows} - set(records)
    )
    for id_chunk in _chunks(missing):
        for record_id, path, status in session.execute(
            select(
                InventoryRecordModel.id, InventoryRecordModel.path, InventoryRecordModel.status
            ).where(InventoryRecordModel.id.in_(id_chunk))
        ):
            records[int(record_id)] = PathHolder(int(record_id), str(path), str(status))
    resolved: dict[tuple[str, datetime], PathHolder] = {}
    for key, at in wanted:
        holder_id = next(
            (record_id for _s, left_at, record_id in departures.get(key, ()) if left_at > at),
            current.get(key),
        )
        holder = None if holder_id is None else records.get(holder_id)
        if holder is not None:
            resolved[(key, at)] = holder
    return resolved


def _records_for_current_or_former(session: Session, keys: set[str]) -> set[int]:
    """The file each path names now (``inventory_path_history.resolve_inventory_path``'s rule).

    The available record at the path wins; otherwise the newest record that left the path and is
    available now (wherever it is); otherwise the unavailable record at the path.
    """

    current: dict[str, tuple[int, str]] = {}
    left: dict[str, list[tuple[int, int]]] = {}
    history = inventory_path_history.c
    for chunk in _chunks(sorted(keys)):
        for record_id, normalized, status in session.execute(
            select(
                InventoryRecordModel.id,
                InventoryRecordModel.normalized_path,
                InventoryRecordModel.status,
            ).where(InventoryRecordModel.normalized_path.in_(chunk))
        ):
            current[str(normalized)] = (int(record_id), str(status))
        for sequence, record_id, normalized in session.execute(
            select(history.sequence, history.inventory_record_id, history.normalized_path).where(
                history.normalized_path.in_(chunk)
            )
        ):
            left.setdefault(str(normalized), []).append((int(sequence), int(record_id)))
    candidates = sorted({record_id for rows in left.values() for _s, record_id in rows})
    available: set[int] = set()
    for id_chunk in _chunks(candidates):
        available.update(
            int(value)
            for value in session.scalars(
                select(InventoryRecordModel.id).where(
                    InventoryRecordModel.id.in_(id_chunk),
                    InventoryRecordModel.status != "unavailable",
                )
            )
        )
    found: set[int] = set()
    for key in keys:
        held = current.get(key)
        if held is not None and held[1] != "unavailable":
            found.add(held[0])
            continue
        followed = next(
            (
                record_id
                for _s, record_id in sorted(left.get(key, ()), reverse=True)
                if record_id in available
            ),
            None,
        )
        if followed is not None:
            found.add(followed)
        elif held is not None:
            found.add(held[0])
    return found


def _paths_held(session: Session, record_ids: set[int]) -> set[str]:
    """Every normalized path these records left (``inventory_path_history``)."""

    history = inventory_path_history.c
    found: set[str] = set()
    for id_chunk in _chunks(sorted(record_ids)):
        found.update(
            str(value)
            for value in session.scalars(
                select(history.normalized_path).where(history.inventory_record_id.in_(id_chunk))
            )
        )
    return found


def _undone_operations(session: Session, operation_ids: Sequence[str]) -> set[str]:
    """The Applies among ``operation_ids`` that a durable Undo completed."""

    model = ArtworkTransactionEventModel
    undone: set[str] = set()
    for chunk in _chunks(list(dict.fromkeys(operation_ids))):
        latest = (
            select(func.max(model.sequence))
            .where(
                model.transaction_kind == "artwork_undo",
                model.parent_operation_id.in_(chunk),
            )
            .group_by(model.operation_id)
        )
        rows = session.execute(
            select(model.parent_operation_id, model.event_type).where(model.sequence.in_(latest))
        ).all()
        undone.update(
            str(parent)
            for parent, event_type in rows
            if parent is not None and event_type not in _FAILED_UNDO
        )
    return undone


def _file_identity(journal_path: str, holder: PathHolder | None) -> tuple[str, object]:
    """A file: its inventory record, or the journal's path when no record ever held it."""

    if holder is None:
        return ("path", _key(journal_path))
    return ("record", holder.inventory_record_id)


def _slot(write: _CoverWrite) -> tuple[str, datetime]:
    return (_key(write.journal_path), write.occurred_at)


def _key(path: str) -> str:
    return normalize_path(Path(path))


def _chunks[T](values: Sequence[T]) -> Iterable[list[T]]:
    for start in range(0, len(values), _CHUNK):
        yield list(values[start : start + _CHUNK])


def _payload(document: str) -> dict[str, Any]:
    try:
        value = json.loads(document)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


__all__ = [
    "MAX_MARKED_COVERS",
    "MarkedCoverCommit",
    "PathHolder",
    "holders_at_write_time",
    "marked_cover_commits",
]
