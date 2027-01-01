"""Read Navidrome's last proof and the independent positions of the file journals.

The terminal events here are candidates for receipt verification. A position is
neither proof that a scan ran nor authority to change a file.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from itertools import batched
from typing import TYPE_CHECKING, Final

from sqlalchemy import Connection, column, func, literal, select, table, text
from sqlalchemy.orm import Session

from beatneat.db.engine import SessionFactory
from beatneat.db.media_server_follow_up import server_scope
from beatneat.db.writer_lease import started_lease

if TYPE_CHECKING:
    from beatneat.db.media_server_receipts import ScanReceipt

type Positions = tuple[tuple[str, int], ...]
_TRIMS: Final = "audio_repair_receipts"
_READ_BATCH: Final = 128


class InvalidScanState(ValueError):
    """An earlier connection's saved interval cannot be trusted."""


@dataclass(frozen=True, slots=True)
class _Journal:
    name: str
    events: tuple[str, ...]
    identity: str = "operation_id"
    phase: str = "event_type"
    has_kind: bool = False


# A Bulk Apply's individual file transactions carry its changes even if the
# batch itself never finished. Counting the wrapper too would duplicate them.
# A new journal needs a migration of both position documents in every saved
# row, including disabled servers. Never silently assume a missing position.
_FILE_ENDS: Final = ("COMMITTED", "RECOVERED_COMMITTED", "ROLLED_BACK", "RECOVERED_NOT_PROMOTED")
_JOURNALS: Final = (
    _Journal("file_transaction_events", _FILE_ENDS, has_kind=True),
    _Journal("filename_rename_events", ("COMMITTED",), has_kind=True),
    _Journal("album_move_events", ("COMMITTED",), phase="phase"),
    _Journal("artwork_transaction_events", _FILE_ENDS, has_kind=True),
    _Journal("artist_image_events", ("COMMITTED", "UNDONE"), phase="phase"),
    _Journal("playlist_file_events", ("COMMITTED", "UNDONE"), phase="phase"),
    _Journal("album_cover_file_events", ("COMMITTED", "UNDONE"), phase="phase"),
    _Journal("reviewed_sidecar_settlement_events", ("SETTLED", "UNDONE"), phase="phase"),
    _Journal("lossless_conversion_events", ("COMPLETED", "UNDONE")),
    _Journal("duplicate_recovery_events", ("COMPLETED",), has_kind=True),
    _Journal("format_conversion_events", ("COMMITTED", "UNDONE"), "conversion_id"),
    _Journal("audio_repair_events", ("REPAIRED", "UNDONE"), "repair_id"),
    _Journal("riff_mp3_repair_events", ("REPAIRED", "UNDONE"), "repair_id"),
    _Journal("mp2_container_events", ("CONVERTED", "RENAMED", "UNDONE"), "conversion_id"),
)


@dataclass(frozen=True, slots=True)
class ScanEvent:
    journal: str
    sequence: int
    operation_id: str
    event_type: str
    transaction_kind: str | None = None


@dataclass(frozen=True, slots=True)
class ScanSnapshot:
    scope: str
    revision: int | None
    starting: Positions | None
    positions: Positions
    covered: Positions | None
    proven_at: int | None
    proof_kind: str | None
    problem: str | None
    next_attempt_at: int | None
    events: tuple[ScanEvent, ...]
    reread_started_at: int | None


@dataclass(frozen=True, slots=True)
class VerifiedScan:
    snapshot: ScanSnapshot
    receipts: tuple[ScanReceipt, ...]


def _covered(document: str, positions: Positions) -> Positions:
    # Reject duplicate keys rather than letting the last one silently win.
    error = "The saved Navidrome scan positions do not match the file journals."
    try:
        pairs = json.loads(document, object_pairs_hook=tuple)
    except (ValueError, RecursionError):
        raise InvalidScanState(error) from None
    if not isinstance(pairs, tuple) or len(pairs) != len(positions):
        raise InvalidScanState(error)
    values = dict(pairs)
    for name, maximum in positions:
        value = values.get(name)
        if type(value) is not int or not 0 <= value <= maximum:
            raise InvalidScanState(error)
    return tuple((name, values[name]) for name, _ in positions)


def _last_sequence(connection: Connection, journal: _Journal) -> int:
    source = table(journal.name, column("sequence"))
    return int(connection.scalar(select(func.max(source.c.sequence))) or 0)


def _changes(
    connection: Connection, journal: _Journal, after: int, through: int
) -> tuple[ScanEvent, ...]:
    if through == after:
        return ()
    source = table(
        journal.name,
        column("sequence"),
        column(journal.identity),
        column(journal.phase),
        column("transaction_kind"),
    )
    sequence = source.c.sequence
    phase = source.c[journal.phase]
    rows = connection.execute(
        select(
            sequence,
            source.c[journal.identity],
            phase,
            source.c.transaction_kind if journal.has_kind else literal(None),
        )
        .where(sequence > after, sequence <= through, phase.in_(journal.events))
        .order_by(sequence)
    )
    return tuple(ScanEvent(journal.name, row[0], row[1], row[2], row[3]) for row in rows)


def _trim_changes(connection: Connection, after: int, through: int) -> tuple[ScanEvent, ...]:
    if through == after:
        return ()
    rows = connection.execute(
        text(
            "SELECT scan_generation, operation_id, undone_at FROM audio_repair_receipts "
            "WHERE scan_generation > :after AND scan_generation <= :through "
            "ORDER BY scan_generation"
        ),
        {"after": after, "through": through},
    )
    return tuple(
        ScanEvent(_TRIMS, generation, op, "UNDONE" if undone is not None else "REPAIRED")
        for generation, op, undone in rows
    )


def _positions(connection: Connection) -> Positions:
    trim = int(
        connection.scalar(text("SELECT MAX(scan_generation) FROM audio_repair_receipts")) or 0
    )
    journals = tuple((j.name, _last_sequence(connection, j)) for j in _JOURNALS)
    return (*journals, (_TRIMS, trim))


def media_positions(session: Session) -> Positions:
    """The same journal boundaries for other readers of committed media receipts."""
    return _positions(_begin_read(session))


def song_events(session: Session, after: Positions, through: Positions) -> tuple[ScanEvent, ...]:
    """Only committed song operations. No sidecars, rollbacks or whole-batch wrappers."""
    previous = dict(_covered(json.dumps(dict(after)), through))
    connection = session.connection()
    return tuple(
        event
        for journal, (name, last) in zip(_JOURNALS, through[:-1], strict=True)
        if name
        not in {
            "artist_image_events",
            "playlist_file_events",
            "album_cover_file_events",
            "reviewed_sidecar_settlement_events",
        }
        for event in _changes(connection, journal, previous[name], last)
        if event.event_type not in {"ROLLED_BACK", "RECOVERED_NOT_PROMOTED"}
    ) + _trim_changes(connection, previous[_TRIMS], through[-1][1])


def invalidate_scan_attempt(session: Session, address: str) -> None:
    """A stopped or replaced connection cannot accept an in-flight reply."""
    session.execute(
        text("UPDATE navidrome_scan_state SET revision = revision + 1 WHERE server_scope = :scope"),
        {"scope": server_scope("navidrome", address)},
    )


def start_scan_tracking(session: Session, address: str, *, edited: bool = False) -> None:
    """Bind first connection to this write transaction. Never reset an old gap."""
    scope = server_scope("navidrome", address)
    # Get the write lock first, even for a connection upgraded from an older
    # version. A disabled connection retains its row for the next sign-in.
    session.execute(
        text(
            "UPDATE navidrome_scan_state SET revision = revision + :edit "
            "WHERE server_scope = :scope"
        ),
        {"scope": scope, "edit": int(edited)},
    )
    if session.scalar(
        text("SELECT 1 FROM navidrome_scan_state WHERE server_scope = :scope"), {"scope": scope}
    ):
        return
    positions = _positions(session.connection())
    session.execute(
        text(
            "INSERT INTO navidrome_scan_state (server_scope, starting_positions) "
            "VALUES (:scope, :start)"
        ),
        {"scope": scope, "start": json.dumps(dict(positions))},
    )


def read_scan_snapshot(
    factory: SessionFactory, scope: str, *, include_events: bool = True
) -> ScanSnapshot:
    """Read one connection and only the intervals beyond its proven positions."""
    with factory() as session:
        return _snapshot(session, scope, include_events=include_events)


def waiting_changes(factory: SessionFactory, scope: str) -> tuple[int, ScanSnapshot]:
    """How many committed changes lie beyond the proven positions, counted by index."""

    with factory() as session:
        state = _snapshot(session, scope, include_events=False)
        if state.starting is None:
            return 0, state
        after = dict(state.covered or state.starting)
        connection = session.connection()
        count = sum(
            _count(connection, journal, after[name], through)
            for journal, (name, through) in zip(_JOURNALS, state.positions[:-1], strict=True)
            if through > after[name]
        )
        trims = connection.scalar(
            text(
                "SELECT count(*) FROM audio_repair_receipts "
                "WHERE scan_generation > :after AND scan_generation <= :through"
            ),
            {"after": after[_TRIMS], "through": state.positions[-1][1]},
        )
        return count + int(trims or 0), state


def _count(connection: Connection, journal: _Journal, after: int, through: int) -> int:
    source = table(journal.name, column("sequence"), column(journal.phase))
    return int(
        connection.scalar(
            select(func.count()).where(
                source.c.sequence > after,
                source.c.sequence <= through,
                source.c[journal.phase].in_(journal.events),
            )
        )
        or 0
    )


def read_verified_scan(
    factory: SessionFactory,
    scope: str,
    *,
    previous: VerifiedScan | None = None,
    check: Callable[[], None] | None = None,
) -> VerifiedScan:
    """Pin the interval and mutable trims, then read immutable events in short batches."""
    from beatneat.db.media_server_receipts import verify_scan_receipts

    receipts: list[ScanReceipt] = []
    with factory() as session:
        snapshot = _snapshot(session, scope, include_events=True)
        after: dict[str, int] = {}
        if previous is not None:
            prior = previous.snapshot
            # A failed request can change the revision without changing the
            # interval. The trim generation changes on every mutable transition.
            if (
                prior.scope == scope
                and prior.starting == snapshot.starting
                and prior.covered == snapshot.covered
                and prior.positions[-1] == snapshot.positions[-1]
                and all(
                    old <= new
                    for (_, old), (_, new) in zip(prior.positions, snapshot.positions, strict=True)
                )
            ):
                receipts.extend(previous.receipts)
                after = dict(prior.positions)
        if not after:
            trims = tuple(event for event in snapshot.events if event.journal == _TRIMS)
            if trims:
                receipts.extend(verify_scan_receipts(session, trims))
    pending = (
        event
        for event in snapshot.events
        if event.journal != _TRIMS and event.sequence > after.get(event.journal, 0)
    )
    for group in batched(pending, _READ_BATCH):
        if check:
            check()
        with factory() as session:
            _begin_read(session)
            receipts.extend(verify_scan_receipts(session, group))
    return VerifiedScan(snapshot, tuple(receipts))


def _begin_read(session: Session) -> Connection:
    connection = session.connection()
    # SQLite legacy mode does not start a physical snapshot on SELECT.
    driver = connection.connection.driver_connection
    if driver is None:
        raise RuntimeError("Could not read the Navidrome scan state.")
    if not driver.in_transaction:
        connection.exec_driver_sql("BEGIN")
    return connection


def _snapshot(session: Session, scope: str, *, include_events: bool) -> ScanSnapshot:
    if re.fullmatch("[0-9a-f]{64}", scope) is None:
        raise InvalidScanState("Invalid Navidrome server scope.")
    connection = _begin_read(session)
    row = connection.execute(
        text(
            "SELECT covered_positions, proven_at, proof_kind, problem, next_attempt_at, "
            "revision, starting_positions, reread_started_at "
            "FROM navidrome_scan_state WHERE server_scope = :scope"
        ),
        {"scope": scope},
    ).one_or_none()
    positions = _positions(connection)
    covered = None if row is None or row[0] is None else _covered(row[0], positions)
    starting = _covered(row[6], covered or positions) if row else None
    events: tuple[ScanEvent, ...] = ()
    if include_events and starting is not None:
        previous = dict(covered or starting)
        events = tuple(
            event
            for journal, (name, last) in zip(_JOURNALS, positions[:-1], strict=True)
            for event in _changes(connection, journal, previous[name], last)
        ) + _trim_changes(connection, previous[_TRIMS], positions[-1][1])
    return ScanSnapshot(
        scope,
        row[5] if row else None,
        starting,
        positions,
        covered,
        row[1] if row else None,
        row[2] if row else None,
        row[3] if row else None,
        row[4] if row else None,
        events,
        row[7] if row else None,
    )


def mark_reread(factory: SessionFactory, observed: ScanSnapshot, started: int | None) -> bool:
    """Leave a restart hint before contacting the server. Never store a folder list."""
    lease = started_lease(factory.kw["bind"])
    with factory.begin() as session:
        return (
            session.scalar(
                text(
                    "UPDATE navidrome_scan_state SET reread_started_at = :started "
                    "WHERE server_scope = :scope AND revision = :revision "
                    "AND (:holder IS NULL OR EXISTS (SELECT 1 FROM writer_leases "
                    "WHERE id = 1 AND holder = :holder)) RETURNING revision"
                ),
                {
                    "started": started,
                    "scope": observed.scope,
                    "revision": observed.revision,
                    "holder": lease.holder if lease is not None else None,
                },
            )
            is not None
        )


def save_scan_result(
    factory: SessionFactory,
    observed: ScanSnapshot,
    *,
    proven_at: int | None = None,
    proof_kind: str | None = None,
    problem: str | None = None,
    next_attempt_at: int | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> bool:
    """Save only the observed interval. A stale answer must not clear a newer problem."""
    if observed.revision is None:
        raise ValueError("Connect Navidrome before recording a scan.")
    if problem is None:
        if proof_kind not in {"quick", "full"} or proven_at is None or next_attempt_at is not None:
            raise ValueError("Only a confirmed whole scan can cover changes.")
    elif proven_at is not None or proof_kind is not None or next_attempt_at is None:
        raise ValueError("A scan problem needs a retry time, without a new proof.")
    lease = started_lease(factory.kw["bind"])
    with factory.begin() as session:
        changed = session.execute(
            text(
                "UPDATE navidrome_scan_state SET revision = revision + 1, "
                "covered_positions = coalesce(:positions, covered_positions), "
                "proven_at = coalesce(:at, proven_at), proof_kind = coalesce(:kind, proof_kind), "
                "problem = :problem, next_attempt_at = :retry "
                "WHERE server_scope = :scope AND revision = :revision "
                "AND (:holder IS NULL OR EXISTS (SELECT 1 FROM writer_leases "
                "WHERE id = 1 AND holder = :holder)) RETURNING revision"
            ),
            {
                "scope": observed.scope,
                "revision": observed.revision,
                "holder": lease.holder if lease is not None else None,
                "positions": json.dumps(dict(observed.positions)) if problem is None else None,
                "at": proven_at,
                "kind": proof_kind,
                "problem": problem,
                "retry": next_attempt_at,
            },
        ).scalar_one_or_none()
        if cancelled is not None and cancelled():
            session.rollback()
            return False
        return changed is not None
