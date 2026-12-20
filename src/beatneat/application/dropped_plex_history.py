"""Plex history a stopped write dropped although its file did move (0.8.65).

Before a write renames a file, its Plex rating, plays and playlist places are recorded, so
they can follow the file to its new Plex item. When the write's batch stopped, every record of
the batch was closed as "the file did not move", including those of files that had moved.
Example (production, 2026-12-06): a Bulk Apply of 48 files stopped at its 37th. Five renamed
songs lost their Plex plays and one lost its place in a playlist; the recorded values were
kept, but nothing ever looked at them again, because a closed record is final.

This module finds such records and records them again, open, so the carry that already exists
(``automation/rename_user_data``, ``automation/plex_playlist_operations``) gives the history to
the new Plex item, journaled and with its Undo. It reads journals and files and appends
journal events; it never contacts Plex and never writes a media file.

A dropped record is recorded again only when all of this holds:

* it was closed as "the file did not move" by its own batch, directly after it was recorded,
  within the last 30 days (``HORIZON``); or it is a playlist-place record of the last 30 days
  that is still open with no new path named (a stopped batch closes a playlist record only
  while the old name still answers, which a change of capitals does on Windows; after a real
  rename the record is left open, waiting for a path nobody names); such an open record waits
  until the batch of the write that moved its file has ended (its journal says so), because a
  running batch names its moved files' new paths only after its last file;
* inside the batch's time window a file Apply of exactly that path is committed, it gave the
  file another path (a change of capitals counts: Plex tells the two spellings apart), and no
  Undo of it has finished or is unfinished;
* the new file is there under exactly its new spelling and holds exactly the bytes that Apply
  wrote (size and SHA-256), and the old name is gone.

A file whose write still needs recovery is left for a later start: once its own record is
settled it qualifies. Each dropped record is recorded again at most once: the new record's
identity is derived from the old one's.

Cost: the records closed as "did not move" in the last 30 days, and for each batch among them
the file writes inside its time window. Nothing grows with the library.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final

from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    _same_content,
    capture_source_identity,
    receipt_from_event,
)
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.engine import SessionFactory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.plex_playlist_carry_repository import (
    NewPlexPlaylistCarryEvent,
    PlexPlaylistCarry,
    PlexPlaylistCarryStore,
)
from beatneat.db.plex_repair_journal import (
    RENAME_USER_DATA_SPEC,
    JournalEntry,
    NewJournalEvent,
    RepairJournal,
)

# How far back a dropped record is still looked at.
HORIZON: Final = timedelta(days=30)
# An open playlist record younger than this may belong to a write that is still running
# (its batch names the new paths when it ends), so it is left alone.
MIN_OPEN_AGE = timedelta(minutes=15)
# The words a batch closes a record with when its file did not move. The carries write them
# and this module recognises them, so a record a person dismissed is never recorded again.
USER_DATA_NOT_MOVED_MESSAGE: Final = (
    "The file did not move; its Plex item keeps its rating and plays."
)
PLAYLIST_NOT_MOVED_MESSAGE: Final = "The file did not move; its playlist entries still hold it."
# The field of a record that was recorded again: the dropped record it stands for.
REPAIR_OF_KEY: Final = "repair_of"
REPAIRED_OPERATION_KEY: Final = "repaired_file_operation_id"
RECORDED_AGAIN_MESSAGE: Final = (
    "Recorded again at start-up: the file did move, but its batch stopped before that was "
    "written down."
)
# A record is written just before its batch's first file and closed just after its last.
_BEFORE_WINDOW: Final = timedelta(seconds=120)
_AFTER_WINDOW: Final = timedelta(seconds=5)
# How long after it was recorded an open playlist record's batch may have written its file.
_OPEN_WINDOW: Final = timedelta(hours=2)
_COMMITTED: Final = frozenset({"COMMITTED", "RECOVERED_COMMITTED"})
_NOT_DONE: Final = frozenset({"ABORTED", "ROLLED_BACK", "RECOVERED_NOT_PROMOTED"})


@dataclass(frozen=True, slots=True)
class VerifiedMove:
    """A committed rename the file as it is now proves: its old path as journaled, where the
    file is now, and the file Apply that moved it."""

    source_path: str
    target: Path
    operation_id: str


@dataclass(frozen=True, slots=True)
class DroppedUserData:
    """A dropped rating-and-plays record whose file did move, and its new record's id."""

    entry: JournalEntry
    move: VerifiedMove
    repair_id: str


@dataclass(frozen=True, slots=True)
class DroppedPlaylistEntry:
    """A dropped playlist-place record whose file did move, and its new record's id.

    ``still_open``: the record was never closed, only left without its new path; the path is
    named on the record itself (``repair_id`` is then its own id).
    """

    carry: PlexPlaylistCarry
    captured: Mapping[str, Any]
    move: VerifiedMove
    repair_id: str
    still_open: bool = False


def repair_id(kind: str, dropped_id: str) -> str:
    """The identity of the record that stands for a dropped one: always the same for it."""

    return hashlib.sha256(f"dropped-plex-history:{kind}:{dropped_id}".encode()).hexdigest()[:32]


class MoveFinder:
    """Finds and verifies the committed rename of a path inside a batch's time window."""

    def __init__(self, file_store: FileTransactionEventStore) -> None:
        self._store = file_store
        self._windows: dict[tuple[datetime, datetime], dict[str, str]] = {}
        self._verified: dict[str, VerifiedMove | None] = {}

    def find(
        self, source_path: str, started_at: datetime, ended_at: datetime
    ) -> VerifiedMove | None:
        window = (_aware(started_at) - _BEFORE_WINDOW, _aware(ended_at) + _AFTER_WINDOW)
        if window not in self._windows:
            self._windows[window] = self._store.apply_sources_started_between(*window)
        candidates = [
            operation_id
            for operation_id, source in self._windows[window].items()
            if source == source_path
        ]
        if len(candidates) != 1:
            return None  # none, or more than one write of this path: nothing is assumed
        operation_id = candidates[0]
        if operation_id not in self._verified:
            self._verified[operation_id] = self._verify(operation_id, source_path)
        return self._verified[operation_id]

    def _verify(self, operation_id: str, source_path: str) -> VerifiedMove | None:
        events = self._store.load_transaction(operation_id)
        if (
            not events
            or events[-1].transaction_kind != "file_apply"
            or events[-1].event_type not in _COMMITTED
        ):
            return None  # not written, or its write still needs recovery: a later start
        try:
            receipt = receipt_from_event(events[-1], verify_current_files=False)
        except (MetadataMutationError, ValueError):
            return None
        source, target = receipt.source_path, receipt.target_path
        if str(source) != source_path or _same_spelling(source, target):
            return None  # written in place: the file did not move
        if any(head.event_type not in _NOT_DONE for head in self._store.undo_heads(operation_id)):
            return None  # put back since, or an Undo of it is unfinished
        try:
            if target.name not in os.listdir(target.parent):
                return None  # not there under exactly its new spelling
            capitals_only = _fold(source) == _fold(target)
            if not capitals_only and os.path.lexists(source):
                return None  # the old name is still there
            if not _same_content(capture_source_identity(target), receipt.after):
                return None  # not the bytes that write left: changed or replaced since
        except (MetadataMutationError, OSError):
            return None
        return VerifiedMove(source_path=source_path, target=target, operation_id=operation_id)


def find_dropped_user_data(
    session_factory: SessionFactory,
    *,
    now: datetime | None = None,
    finder: MoveFinder | None = None,
) -> tuple[DroppedUserData, ...]:
    """The dropped rating-and-plays records to record again (read-only)."""

    journal = RepairJournal(session_factory, RENAME_USER_DATA_SPEC)
    finder = finder or MoveFinder(FileTransactionEventStore(session_factory))
    cutoff = _now(now) - HORIZON
    found: list[DroppedUserData] = []
    for entry in journal.head_entries(["ABANDONED"]):
        if (
            _aware(entry.updated_at) < cutoff
            or entry.event_count != 2
            or entry.message != USER_DATA_NOT_MOVED_MESSAGE
            or REPAIR_OF_KEY in entry.started
        ):
            continue
        new_id = repair_id("user-data", entry.entry_id)
        if journal.entry(new_id) is not None:
            continue  # recorded again at an earlier start
        move = finder.find(entry.scope, entry.started_at, entry.updated_at)
        if move is not None:
            found.append(DroppedUserData(entry=entry, move=move, repair_id=new_id))
    return tuple(found)


def reopen_user_data(
    session_factory: SessionFactory, dropped: tuple[DroppedUserData, ...]
) -> tuple[str, ...]:
    """Record each dropped rating-and-plays record again, open, with its recorded values and
    the file's new path; returns the new records' ids. The existing carry does the rest."""

    journal = RepairJournal(session_factory, RENAME_USER_DATA_SPEC)
    reopened: list[str] = []
    for item in dropped:
        if journal.entry(item.repair_id) is not None:
            continue
        run_id = repair_id("user-data-run", item.entry.run_id)
        journal.append_many(
            [
                NewJournalEvent(
                    entry_id=item.repair_id,
                    event_type="STARTED",
                    run_id=run_id,
                    scope=item.entry.scope,
                    message=RECORDED_AGAIN_MESSAGE,
                    details={
                        **item.entry.started,
                        REPAIR_OF_KEY: item.entry.entry_id,
                        REPAIRED_OPERATION_KEY: item.move.operation_id,
                    },
                ),
                NewJournalEvent(
                    entry_id=item.repair_id,
                    event_type="MOVED",
                    run_id=run_id,
                    scope=item.entry.scope,
                    message=(
                        f"Moved to {item.move.target.name}; its Plex rating and plays follow "
                        "once Plex indexes it."
                    ),
                    details={"successor_path": str(item.move.target)},
                ),
            ]
        )
        reopened.append(item.repair_id)
    return tuple(reopened)


def find_dropped_playlist_entries(
    session_factory: SessionFactory,
    *,
    now: datetime | None = None,
    finder: MoveFinder | None = None,
) -> tuple[DroppedPlaylistEntry, ...]:
    """The dropped playlist-place records to record again (read-only)."""

    store = PlexPlaylistCarryStore(session_factory)
    finder = finder or MoveFinder(FileTransactionEventStore(session_factory))
    cutoff = _now(now) - HORIZON
    found: list[DroppedPlaylistEntry] = []
    for carry in store.list_recent(limit=5000, states=["ABANDONED"]):
        if _aware(carry.updated_at) < cutoff:
            break  # newest first: everything after this is older still
        if (
            carry.event_count != 2
            or carry.successor_path is not None
            or carry.message != PLAYLIST_NOT_MOVED_MESSAGE
        ):
            continue
        captured = store.events(carry.carry_id)[0].details
        if REPAIR_OF_KEY in captured:
            continue
        new_id = repair_id("playlist", carry.carry_id)
        if store.carry(new_id) is not None:
            continue  # recorded again at an earlier start
        move = finder.find(carry.source_path, carry.captured_at, carry.updated_at)
        if move is not None:
            found.append(
                DroppedPlaylistEntry(carry=carry, captured=captured, move=move, repair_id=new_id)
            )
    now_utc = _now(now)
    running: frozenset[str] | None = None
    for carry in store.open_carries():
        if (
            carry.state != "CAPTURED"
            or carry.successor_path is not None
            or carry.event_count != 1
            or not cutoff <= _aware(carry.captured_at) <= now_utc - MIN_OPEN_AGE
        ):
            continue
        # Left open by a batch that stopped: the batch's own end was never recorded, so its
        # window is bounded (no batch of files runs longer) and never reaches past this look.
        window_end = min(now_utc, _aware(carry.captured_at) + _OPEN_WINDOW)
        move = finder.find(carry.source_path, carry.captured_at, window_end)
        if move is None:
            continue
        if running is None:
            running = writes_of_running_batches(session_factory)
        if move.operation_id in running:
            continue  # its batch still runs and names the new path itself when it ends
        found.append(
            DroppedPlaylistEntry(
                carry=carry,
                captured=store.events(carry.carry_id)[0].details,
                move=move,
                repair_id=carry.carry_id,
                still_open=True,
            )
        )
    return tuple(found)


def writes_of_running_batches(session_factory: SessionFactory) -> frozenset[str]:
    """The file writes of the Bulk Applies whose journal has not reached an end: running, or
    stopped and not yet recovered. A journal that needs recovery counts as ended."""

    writes: set[str] = set()
    for head in BulkFileTransactionEventStore(session_factory).list_incomplete(limit=1000):
        if head.transaction_kind != "bulk_file_apply":
            continue
        members = head.payload.get("member_operation_ids")
        if isinstance(members, list):
            writes.update(str(member) for member in members)
    return frozenset(writes)


def reopen_playlist_entries(
    session_factory: SessionFactory, dropped: tuple[DroppedPlaylistEntry, ...]
) -> tuple[str, ...]:
    """Record each dropped playlist-place record again, open, with its recorded place and the
    file's new path; returns the new records' ids. The existing carry does the rest."""

    store = PlexPlaylistCarryStore(session_factory)
    reopened: list[str] = []
    for item in dropped:
        if item.still_open:
            current = store.carry(item.repair_id)
            if current is None or current.state != "CAPTURED" or current.successor_path:
                continue  # carried, closed or given a path since it was found
            store.append(
                NewPlexPlaylistCarryEvent(
                    carry_id=item.repair_id,
                    event_type="RETARGETED",
                    successor_path=str(item.move.target),
                    message=(
                        f"The file moved; its successor is {item.move.target.name} "
                        "(named at start-up: its batch stopped before it was written down)."
                    ),
                    details={
                        REPAIR_OF_KEY: item.carry.carry_id,
                        REPAIRED_OPERATION_KEY: item.move.operation_id,
                    },
                )
            )
            reopened.append(item.repair_id)
            continue
        if store.carry(item.repair_id) is not None:
            continue
        store.append_many(
            [
                NewPlexPlaylistCarryEvent(
                    carry_id=item.repair_id,
                    event_type="CAPTURED",
                    source_path=item.carry.source_path,
                    playlist_key=item.carry.playlist_key,
                    message=RECORDED_AGAIN_MESSAGE,
                    details={
                        **item.captured,
                        REPAIR_OF_KEY: item.carry.carry_id,
                        REPAIRED_OPERATION_KEY: item.move.operation_id,
                    },
                ),
                NewPlexPlaylistCarryEvent(
                    carry_id=item.repair_id,
                    event_type="RETARGETED",
                    successor_path=str(item.move.target),
                    message=f"The file moved; its successor is {item.move.target.name}.",
                    details={REPAIR_OF_KEY: item.carry.carry_id},
                ),
            ]
        )
        reopened.append(item.repair_id)
    return tuple(reopened)


def open_user_data_repairs(session_factory: SessionFactory) -> tuple[JournalEntry, ...]:
    """The rating-and-plays records recorded again that are still waiting to be carried."""

    journal = RepairJournal(session_factory, RENAME_USER_DATA_SPEC)
    return tuple(
        entry
        for entry in journal.head_entries(["MOVED", "FAILED"])
        if REPAIR_OF_KEY in entry.started
    )


def open_playlist_repairs(session_factory: SessionFactory) -> tuple[str, ...]:
    """The ids of the playlist-place records recorded again that are still waiting."""

    store = PlexPlaylistCarryStore(session_factory)
    return tuple(
        carry.carry_id
        for carry in store.open_carries()
        if carry.successor_path is not None
        and any(REPAIR_OF_KEY in event.details for event in store.events(carry.carry_id))
    )


def _now(now: datetime | None) -> datetime:
    return _aware(now or datetime.now(UTC))


def _aware(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _same_spelling(left: Path, right: Path) -> bool:
    return os.path.abspath(os.fspath(left)) == os.path.abspath(os.fspath(right))


def _fold(path: Path) -> str:
    return os.path.normcase(os.path.abspath(os.fspath(path)))


__all__ = [
    "HORIZON",
    "MIN_OPEN_AGE",
    "PLAYLIST_NOT_MOVED_MESSAGE",
    "RECORDED_AGAIN_MESSAGE",
    "REPAIRED_OPERATION_KEY",
    "REPAIR_OF_KEY",
    "USER_DATA_NOT_MOVED_MESSAGE",
    "DroppedPlaylistEntry",
    "DroppedUserData",
    "MoveFinder",
    "VerifiedMove",
    "find_dropped_playlist_entries",
    "find_dropped_user_data",
    "open_playlist_repairs",
    "open_user_data_repairs",
    "reopen_playlist_entries",
    "reopen_user_data",
    "repair_id",
    "writes_of_running_batches",
]
