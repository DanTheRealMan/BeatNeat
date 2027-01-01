"""The media server follow-up journal and the read-only history copy (0.8.63, migration 0150).

A **follow-up** is one batch of changes to a media server's library after verified file
writes (JRiver phase 1: point entries at their new file names, carry ratings and plays, import
folders). Its append-only history (:data:`FOLLOW_UP_SPEC`, ``media_server_follow_up_events``) is
the exact preview, the verified backup and the Undo record; the transitions here must agree with
the migration's insert guard (a test compares them).

The **history copy** keeps each program's ratings and plays for the mapped folders, read daily
(read-only), so a carry still has the history when a program's own entry is already gone.

The **playlist snapshots** (0.8.64, migration 0161) keep a JRiver static playlist's full ordered
key list just before a follow-up changes it, read back before the change is sent, so Undo
rebuilds the playlist exactly; the follow-up's ``ENTRY_BACKUP`` names the snapshot by its id and
digest (the list itself can be far longer than one journal event).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from itertools import batched
from pathlib import Path
from typing import Any, Final
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from beatneat.db.inventory_scope import normalize_path
from beatneat.db.plex_repair_journal import (
    JournalEntry,
    JournalEvent,
    JournalSpec,
    NewJournalEvent,
    RepairJournal,
    validate_hex_id,
)
from beatneat.domain.not_in_library import NO_RECORD

_STEPS = ("ENTRY_BACKUP", "ENTRY_APPLIED", "ENTRY_REFUSED", "ENTRY_FAILED")
_UNDO_STEPS = ("ENTRY_UNDONE", "ENTRY_UNDO_SKIPPED")
TRANSITIONS: Final = frozenset(
    {
        ("STARTED", "PREVIEWED"),
        ("STARTED", "CANCELLED"),
        ("PREVIEWED", "PREVIEWED"),
        ("PREVIEWED", "STOPPED"),
        ("PREVIEWED", "COMPLETED"),
        ("PREVIEWED", "CANCELLED"),
        *(("PREVIEWED", step) for step in _STEPS),
        # A refused session token: the entry is read again and backed up again.
        ("ENTRY_BACKUP", "ENTRY_BACKUP"),
        ("ENTRY_BACKUP", "ENTRY_APPLIED"),
        ("ENTRY_BACKUP", "ENTRY_REFUSED"),
        ("ENTRY_BACKUP", "ENTRY_FAILED"),
        ("ENTRY_BACKUP", "STOPPED"),
        *(
            (done, following)
            for done in ("ENTRY_APPLIED", "ENTRY_REFUSED", "ENTRY_FAILED")
            for following in (*_STEPS, "STOPPED", "COMPLETED")
        ),
        *(("STOPPED", following) for following in (*_STEPS, "STOPPED", "COMPLETED")),
        ("STOPPED", "CANCELLED"),
        ("STOPPED", "UNDO_STARTED"),
        ("COMPLETED", "UNDO_STARTED"),
        ("UNDO_STARTED", "UNDO_STARTED"),
        ("UNDO_STARTED", "UNDONE"),
        *(("UNDO_STARTED", step) for step in _UNDO_STEPS),
        *(
            (done, following)
            for done in _UNDO_STEPS
            for following in (*_UNDO_STEPS, "UNDONE", "UNDO_STARTED")
        ),
    }
)
FOLLOW_UP_SPEC: Final = JournalSpec(
    table="media_server_follow_up_events",
    entry_column="follow_up_id",
    scope_column="server_scope",
    scope_chars=64,
    event_types=frozenset(state for pair in TRANSITIONS for state in pair),
    transitions=TRANSITIONS,
    terminal=frozenset({"CANCELLED", "UNDONE"}),
    label="media server follow-up",
)
# A follow-up still to send: waiting, previewed but not sent, or stopped mid-batch.
OPEN_STATES: Final = ("STARTED", "PREVIEWED", "STOPPED")
STEP_STATES: Final = frozenset(_STEPS)
# A follow-up holds at most 25 changes: at most three lines each (a report, a carry and a
# folder import), so its exact preview stays within one 64 KB journal event.
MAX_CHANGES_PER_FOLLOW_UP: Final = 25
MAX_LINES_PER_FOLLOW_UP: Final = 3 * MAX_CHANGES_PER_FOLLOW_UP
HISTORY_COPIES_KEPT: Final = 2


def server_path_key(path: str) -> str:
    """A program's file name as compared with another (0.8.63, T1002): a Windows path
    (a drive or a UNC share) and an ``smb://`` address in any case, with either slash;
    any other address (``nfs://``, a POSIX path) exactly."""

    text = path.strip()
    lowered = text.casefold()
    if lowered.startswith("smb://"):
        return lowered.rstrip("/")
    if "://" in text:
        return text.rstrip("/")
    if text.startswith(("\\\\", "//")) or (len(text) > 1 and text[1] == ":"):
        return lowered.replace("/", "\\").rstrip("\\")
    return text.rstrip("/")


def server_path_under(path_key: str, root_key: str) -> bool:
    """Whether the keyed file name ``path_key`` is ``root_key`` or below it."""

    if path_key == root_key:
        return True
    separator = "\\" if "\\" in root_key or root_key[1:2] == ":" else "/"
    return path_key.startswith(root_key + separator)


def server_scope(server: str, base_url: str) -> str:
    """One connection's identity in the journal: the program and its normalized address."""

    return hashlib.sha256(f"{server}|{base_url}".encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class PlaylistHead:
    """0.9.12: ``newest``: the newest follow-up for a playlist, with its newest event (``state``)
    and the newest step of its line. ``standing``: the one whose songs the playlist holds as far as
    the journal says (None: none)."""

    playlist_id: int
    newest: str
    state: str
    line: str | None
    standing: str | None


class MediaServerFollowUpJournal:
    """Append and read follow-ups (see the module)."""

    def __init__(self, factory: sessionmaker[Session]) -> None:
        self._factory = factory
        self.journal = RepairJournal(factory, FOLLOW_UP_SPEC)

    def start(
        self,
        scope: str,
        message: str,
        details: Mapping[str, Any],
        *,
        follow_up_id: str | None = None,
    ) -> JournalEvent:
        """``follow_up_id`` (0.9.12): the ID its caller gave out before, so an answer that got
        lost can be looked up."""

        follow_up = uuid4().hex if follow_up_id is None else follow_up_id
        validate_hex_id(follow_up, "A follow-up id")
        return self.journal.append(
            NewJournalEvent(follow_up, "STARTED", follow_up, scope, message, dict(details))
        )

    def append(
        self,
        follow_up_id: str,
        scope: str,
        event_type: str,
        message: str,
        details: Mapping[str, Any] | None = None,
    ) -> JournalEvent:
        """Append one event and read it back from the database (the verified backup)."""

        if (
            event_type == "PREVIEWED"
            and details
            and any(line.get("action") == "playlist" for line in details.get("lines", ()))
        ):
            document = json.dumps(dict(details), separators=(",", ":"))
            if len(document) > 48_000:
                # One transaction, one confirmation. The last event binds every page and
                # carries the searchable confirmation. Escaping can double a page's size.
                pages = [
                    NewJournalEvent(
                        follow_up_id,
                        event_type,
                        follow_up_id,
                        scope,
                        message,
                        {"playlist_page": document[start : start + 24_000]},
                    )
                    for start in range(0, len(document), 24_000)
                ]
                pages.append(
                    NewJournalEvent(
                        follow_up_id,
                        event_type,
                        follow_up_id,
                        scope,
                        message,
                        {
                            "confirmation_id": details["confirmation_id"],
                            "playlist_digest": hashlib.sha256(document.encode("ascii")).hexdigest(),
                        },
                    )
                )
                written_parts = self.journal.append_many(pages)
                checked = self.events(follow_up_id)[-1]
                if checked.sequence != written_parts[-1].sequence or checked.details != json.loads(
                    document
                ):
                    raise RuntimeError("The follow-up journal did not read back what it stored.")
                return checked
        written = self.journal.append(
            NewJournalEvent(
                follow_up_id,
                event_type,
                follow_up_id,
                scope,
                message,
                dict(details or {}),
            )
        )
        stored = self.events(follow_up_id)
        if (
            not stored
            or stored[-1].sequence != written.sequence
            or stored[-1].details != (written.details)
        ):
            raise RuntimeError("The follow-up journal did not read back what it stored.")
        return stored[-1]

    def events(self, follow_up_id: str) -> tuple[JournalEvent, ...]:
        events = self.journal.events(follow_up_id)
        if not any("playlist_digest" in e.details or "playlist_page" in e.details for e in events):
            return events
        result: list[JournalEvent] = []
        pages: list[str] = []
        for event in events:
            if event.event_type == "PREVIEWED" and "playlist_page" in event.details:
                pages.append(event.details["playlist_page"])
                continue
            if pages or "playlist_digest" in event.details:
                document = "".join(pages)
                if (
                    event.event_type != "PREVIEWED"
                    or not pages
                    or hashlib.sha256(document.encode("ascii")).hexdigest()
                    != event.details.get("playlist_digest")
                ):
                    raise ValueError("The playlist snapshot does not match its digest.")
                preview = json.loads(document)
                if preview["confirmation_id"] != event.details["confirmation_id"]:
                    raise ValueError("The playlist snapshot does not match its digest.")
                event = replace(event, details=preview)
                pages.clear()
            result.append(event)
        if pages:
            raise ValueError("The playlist snapshot does not match its digest.")
        return tuple(result)

    def entry(self, follow_up_id: str) -> JournalEntry | None:
        return self.journal.entry(follow_up_id)

    def open_entries(self, scope: str | None = None) -> tuple[JournalEntry, ...]:
        entries = self.journal.head_entries((*OPEN_STATES, *_STEPS))
        return tuple(entry for entry in entries if scope is None or entry.scope == scope)

    def interrupted_entries(self) -> tuple[JournalEntry, ...]:
        """0.9.9: the follow-ups that may have left a change half done: a send that runs, stopped
        or was cancelled, and an Undo that isn't finished. Of every address: a server's address
        changes, and what a change left half done stays so."""

        entries = list(
            self.journal.head_entries(("STOPPED", *_STEPS, "UNDO_STARTED", *_UNDO_STEPS))
        )
        with self._factory() as session:
            cancelled = session.scalars(
                text(
                    "SELECT follow_up_id FROM media_server_follow_up_events "
                    "WHERE event_type = 'COMPLETED' "
                    "AND json_extract(payload_document, '$.details.cancelled') = 1 "
                    "ORDER BY sequence"
                )
            ).all()
        found = (self.entry(identifier) for identifier in cancelled)
        entries += [entry for entry in found if entry is not None and entry.state == "COMPLETED"]
        return tuple(entries)

    def entries_at(self, address: str) -> tuple[JournalEntry, ...]:
        """0.9.9: the follow-ups of another address that went on, or were undone, at this one
        (``address`` in an event's details): BeatNeat proved then that it is the same library."""

        with self._factory() as session:
            found = session.scalars(
                text(
                    "SELECT DISTINCT follow_up_id FROM media_server_follow_up_events "
                    "WHERE event_type IN ('STOPPED', 'UNDO_STARTED') "
                    "AND json_extract(payload_document, '$.details.address') = :address"
                ),
                {"address": address},
            ).all()
        entries = (self.entry(identifier) for identifier in found)
        return tuple(entry for entry in entries if entry is not None)

    def stop_interrupted(self, entry: JournalEntry) -> None:
        """Give a cut-off send the same durable boundary as an explicit pause."""

        if entry.state in STEP_STATES:
            self.append(
                entry.entry_id,
                entry.scope,
                "STOPPED",
                "The send was interrupted.",
                {"reason": "interrupted"},
            )

    def cancel_open(self, entry: JournalEntry) -> None:
        """Discard the pending lines while retaining Undo for any send that began."""

        if entry.state not in (*OPEN_STATES, *_STEPS):
            raise ValueError("That follow-up is no longer waiting.")
        self.stop_interrupted(entry)
        started = any(
            event.event_type in {"ENTRY_BACKUP", "ENTRY_APPLIED"}
            for event in self.events(entry.entry_id)
        )
        if started:
            self.append(
                entry.entry_id,
                entry.scope,
                "COMPLETED",
                "Cancelled the remaining changes. Undo is available for changes already sent.",
                {"cancelled": True},
            )
        else:
            self.append(entry.entry_id, entry.scope, "CANCELLED", "Cancelled.", {})

    def confirmed_entries(self, confirmation_id: str) -> tuple[JournalEntry, ...]:
        """Find a confirmation's batches, including batches already finished."""

        validate_hex_id(confirmation_id, "A confirmation id")
        with self._factory() as session:
            identifiers = (
                session.execute(
                    text(
                        "SELECT DISTINCT follow_up_id FROM media_server_follow_up_events "
                        "WHERE event_type = 'PREVIEWED' "
                        "AND json_extract(payload_document, '$.details.confirmation_id') "
                        "= :confirmation "
                        "ORDER BY follow_up_id"
                    ),
                    {"confirmation": confirmation_id},
                )
                .scalars()
                .all()
            )
        found = []
        for identifier in identifiers:
            entry = self.entry(identifier)
            preview = latest_preview(self.events(identifier))
            if (
                entry is not None
                and preview is not None
                and preview.details.get("confirmation_id") == confirmation_id
            ):
                found.append(entry)
        return tuple(found)

    def recent(self, *, limit: int = 50) -> tuple[JournalEntry, ...]:
        return self.journal.list_recent(limit=limit)

    def entries_of_kind(
        self,
        kind: str,
        *,
        scope: str | None = None,
        limit: int = 200,
    ) -> tuple[JournalEntry, ...]:
        """0.8.64: the follow-ups whose ``STARTED`` names ``kind`` (``playlist_repair``), the
        newest first."""

        with self._factory() as session:
            identifiers = (
                session.execute(
                    text(
                        "SELECT follow_up_id FROM media_server_follow_up_events "
                        "WHERE event_type = 'STARTED' "
                        "AND json_extract(payload_document, '$.details.kind') = :kind "
                        "AND (:scope IS NULL OR server_scope = :scope) "
                        "ORDER BY sequence DESC LIMIT :limit"
                    ),
                    {"kind": kind, "scope": scope, "limit": int(limit)},
                )
                .scalars()
                .all()
            )
        return tuple(
            entry for identifier in identifiers if (entry := self.entry(identifier)) is not None
        )

    def playlist_heads(
        self, kind: str, scope: str, *, passing: Collection[str], playlist_id: int | None = None
    ) -> tuple[PlaylistHead, ...]:
        """0.9.12: the newest follow-up of ``kind`` for each playlist, the last one first, and for
        each the newest whose line isn't one of ``passing`` (nor without a step). Only for a kind
        with one line. The large documents stay unread: a page lists hundreds of playlists after
        hundreds of nights."""

        with self._factory() as session:
            rows = session.execute(
                text(
                    "SELECT follow_up_id, "
                    "json_extract(payload_document, '$.details.playlist_id') AS playlist "
                    "FROM media_server_follow_up_events "
                    "WHERE server_scope = :scope AND event_type = 'STARTED' "
                    "AND json_extract(payload_document, '$.details.kind') = :kind "
                    "ORDER BY sequence DESC"
                ),
                {"kind": kind, "scope": scope},
            ).all()
            waiting: dict[int, list[str]] = {}
            for row in rows:
                if row.playlist is not None and playlist_id in {None, int(row.playlist)}:
                    waiting.setdefault(int(row.playlist), []).append(str(row.follow_up_id))
            newest = {playlist: ids[0] for playlist, ids in waiting.items()}
            steps: dict[str, tuple[str, str | None]] = {}
            standing: dict[int, str] = {}
            while waiting:
                self._read_steps(session, [ids[0] for ids in waiting.values()], steps)
                for playlist, ids in list(waiting.items()):
                    line = steps[ids[0]][1]
                    if line is not None and line not in passing:
                        standing[playlist] = ids[0]
                    if playlist in standing or len(ids) == 1:
                        del waiting[playlist]
                    else:
                        ids.pop(0)
        return tuple(
            PlaylistHead(playlist, first, *steps[first], standing.get(playlist))
            for playlist, first in newest.items()
        )

    @staticmethod
    def _read_steps(
        session: Session, identifiers: Sequence[str], steps: dict[str, tuple[str, str | None]]
    ) -> None:
        """Each follow-up's newest event, and the newest step of its line since its preview."""

        for some in batched(identifiers, 500):
            names = {f"f{number}": identifier for number, identifier in enumerate(some)}
            for row in session.execute(
                text(
                    "SELECT follow_up_id, event_type FROM media_server_follow_up_events "  # nosec B608
                    f"WHERE follow_up_id IN ({','.join(f':{name}' for name in names)}) "
                    "ORDER BY follow_up_id, event_index"
                ),
                names,
            ):
                line = steps.get(str(row.follow_up_id), ("", None))[1]
                kind = str(row.event_type)
                if kind == "PREVIEWED":
                    line = None
                elif kind.startswith("ENTRY_"):
                    line = kind
                steps[str(row.follow_up_id)] = (kind, line)

    def started(self, identifiers: Sequence[str]) -> dict[str, tuple[Mapping[str, Any], datetime]]:
        """0.9.12: how these follow-ups began (the details), and the time of their newest event."""

        found: dict[str, tuple[Mapping[str, Any], datetime]] = {}
        with self._factory() as session:
            for some in batched(identifiers, 500):
                names = {f"f{number}": identifier for number, identifier in enumerate(some)}
                rows = session.execute(
                    text(
                        "SELECT first.follow_up_id AS name, "  # nosec B608
                        "first.payload_document AS document, last.occurred_at AS moment "
                        "FROM media_server_follow_up_events first "
                        "JOIN media_server_follow_up_events last "
                        "ON last.follow_up_id = first.follow_up_id AND last.event_index = "
                        "(SELECT max(event_index) FROM media_server_follow_up_events "
                        "WHERE follow_up_id = first.follow_up_id) "
                        f"WHERE first.follow_up_id IN ({','.join(f':{name}' for name in names)}) "
                        "AND first.event_type = 'STARTED'"
                    ),
                    names,
                )
                for row in rows:
                    moment = row.moment
                    if isinstance(moment, str):
                        moment = datetime.fromisoformat(moment)
                    if moment.tzinfo is None:
                        moment = moment.replace(tzinfo=UTC)
                    found[str(row.name)] = (json.loads(row.document)["details"], moment)
        return found

    def playlist_steps(
        self, scope: str, playlist_id: int, *, after: int
    ) -> tuple[tuple[str, str], ...]:
        """0.9.12: what BeatNeat's other changes made of a playlist since the event ``after``, the
        earliest first: the SHA-256 of its songs before and after each."""

        with self._factory() as session:
            rows = session.execute(
                text(
                    "SELECT follow_up_id, event_type, "
                    "json_extract(payload_document, '$.details') AS details "
                    "FROM media_server_follow_up_events "
                    "WHERE server_scope = :scope AND sequence > :after "
                    "AND event_type IN ('ENTRY_BACKUP', 'ENTRY_APPLIED') "
                    "AND (json_extract(payload_document, '$.details.key') = :playlist "
                    "OR json_type(payload_document, '$.details.playlists') = 'array') "
                    "ORDER BY sequence"
                ),
                {"scope": scope, "after": after, "playlist": playlist_id},
            ).all()
        steps: list[tuple[str, str]] = []
        before: dict[tuple[str, int], str] = {}
        for row in rows:
            details = json.loads(row.details)
            started = row.event_type == "ENTRY_BACKUP"
            whole = details.get("values" if started else "after")
            found = [
                *(details.get("playlists") or ()),
                {**(whole if isinstance(whole, dict) else {}), "playlist_id": details.get("key")},
            ]
            digest = next(
                (
                    str(part["sha256"])
                    for part in found
                    if part.get("playlist_id") == playlist_id and "sha256" in part
                ),
                None,
            )
            line = (str(row.follow_up_id), int(details.get("n", 0)))
            if digest is None:
                continue
            if started:
                before[line] = digest
            elif line in before:
                steps.append((before[line], digest))
        return tuple(steps)

    def with_confirmation(self, confirmation_id: str) -> tuple[JournalEntry, ...]:
        """The open follow-ups whose newest preview carries ``confirmation_id``."""

        found: list[JournalEntry] = []
        for entry in self.open_entries():
            preview = latest_preview(self.events(entry.entry_id))
            if preview is not None and preview.details.get("confirmation_id") == confirmation_id:
                found.append(entry)
        return tuple(found)


def latest_preview(events: Sequence[JournalEvent]) -> JournalEvent | None:
    return next((event for event in reversed(events) if event.event_type == "PREVIEWED"), None)


@dataclass(frozen=True, slots=True)
class PlaylistSnapshot:
    snapshot_id: str
    playlist_id: int
    sha256: str
    count: int


# Migration 0171 allows 200,000 keys per row. Bind each subsequent row to the
# original snapshot ID, full digest and part number, without changing old IDs.
_SNAPSHOT_KEYS: Final = 200_000


def _part_id(snapshot_id: str, digest: str, part: int) -> str:
    if not part:
        return snapshot_id
    return hashlib.sha256(f"{snapshot_id}/{digest}/{part}".encode()).hexdigest()[:32]


def _order_digest(keys: Sequence[int]) -> str:
    return hashlib.sha256(",".join(str(key) for key in keys).encode("ascii")).hexdigest()


class PlaylistSnapshotStore:
    """0.8.64: the journaled orders of JRiver static playlists (see the module)."""

    def __init__(self, factory: sessionmaker[Session]) -> None:
        self._factory = factory

    def save(
        self,
        follow_up_id: str,
        scope: str,
        playlist_id: int,
        name: str,
        keys: Sequence[int],
    ) -> PlaylistSnapshot:
        """Store ``keys`` and read them back: the verified backup of the playlist's order."""

        validate_hex_id(follow_up_id, "A follow-up id")
        ordered = [int(key) for key in keys]
        digest = _order_digest(ordered)
        snapshot_id = uuid4().hex
        with self._factory.begin() as session:
            for part, start in enumerate(range(0, max(len(ordered), 1), _SNAPSHOT_KEYS)):
                page = ordered[start : start + _SNAPSHOT_KEYS]
                session.execute(
                    text(
                        "INSERT INTO media_server_playlist_snapshots (snapshot_id, follow_up_id, "
                        "server_scope, playlist_id, playlist_name, key_count, keys_sha256, "
                        "keys_document, taken_at) VALUES (:id, :follow_up, :scope, :playlist, "
                        ":name, :count, :digest, :keys, :now)"
                    ),
                    {
                        "id": _part_id(snapshot_id, digest, part),
                        "follow_up": follow_up_id,
                        "scope": scope,
                        "playlist": int(playlist_id),
                        "name": name[:1024],
                        "count": len(page),
                        "digest": _order_digest(page),
                        "keys": json.dumps(page, separators=(",", ":")),
                        "now": datetime.now(UTC),
                    },
                )
        if self.load(snapshot_id, digest) != ordered:
            raise RuntimeError("The playlist snapshot did not read back what it stored.")
        return PlaylistSnapshot(snapshot_id, int(playlist_id), digest, len(ordered))

    def load(self, snapshot_id: str, digest: str) -> list[int]:
        """A snapshot's keys in order, checked against their digest."""

        validate_hex_id(snapshot_id, "A playlist snapshot id")
        keys: list[int] = []
        part = 0
        with self._factory() as session:
            while True:
                row = (
                    session.execute(
                        text(
                            "SELECT key_count, keys_sha256, keys_document FROM "
                            "media_server_playlist_snapshots WHERE snapshot_id = :id"
                        ),
                        {"id": _part_id(snapshot_id, digest, part)},
                    )
                    .mappings()
                    .first()
                )
                if row is None:
                    if not part:
                        raise ValueError(NO_RECORD)
                    break
                page = json.loads(str(row["keys_document"]))
                if (
                    not isinstance(page, list)
                    or not all(type(key) is int for key in page)
                    or len(page) != int(row["key_count"])
                    or _order_digest(page) != row["keys_sha256"]
                ):
                    raise ValueError("The playlist snapshot does not match its digest.")
                keys.extend(page)
                if len(page) < _SNAPSHOT_KEYS:
                    break
                part += 1
        if _order_digest(keys) != digest:
            raise ValueError("The playlist snapshot does not match its digest.")
        return keys


@dataclass(frozen=True, slots=True)
class HistoryRow:
    local_path: str
    server_path: str
    entry_key: str
    rating: float | None
    plays: int
    last_played: int | None
    copied_at: datetime | None = None
    # 0.8.64 (T1018): the JRiver library the copy was taken in (None: not recorded).
    library: str | None = None


class HistoryCopyStore:
    """The read-only copies of ratings and plays (see the module)."""

    def __init__(self, factory: sessionmaker[Session]) -> None:
        self._factory = factory

    def begin(self, server: str, scope: str, *, library: str | None = None) -> str:
        """Start a copy. ``library`` (0.8.64, T1018): the JRiver library it is taken in, so a
        lookup made in another library with the same name never uses it."""

        copy_id = uuid4().hex
        with self._factory.begin() as session:
            session.execute(
                text(
                    "INSERT INTO media_server_history_copies "
                    "(copy_id, server, server_scope, status, started_at, entry_count, "
                    "library_identity) "
                    "VALUES (:copy, :server, :scope, 'running', :now, 0, :library)"
                ),
                {
                    "copy": copy_id,
                    "server": server,
                    "scope": scope,
                    "now": datetime.now(UTC),
                    "library": library,
                },
            )
        return copy_id

    def resumable(self, copy_id: str, server: str, scope: str) -> bool:
        validate_hex_id(copy_id, "A history copy id")
        with self._factory() as session:
            return bool(
                session.execute(
                    text(
                        "SELECT 1 FROM media_server_history_copies WHERE copy_id = :copy "
                        "AND server = :server AND server_scope = :scope "
                        "AND status IN ('running', 'stopped')"
                    ),
                    {"copy": copy_id, "server": server, "scope": scope},
                ).scalar()
            )

    def add(self, copy_id: str, rows: Iterable[HistoryRow], *, scope: str | None = None) -> int:
        validate_hex_id(copy_id, "A history copy id")
        values = [
            {
                "copy": copy_id,
                "key": normalize_path(Path(row.local_path)),
                "local": row.local_path,
                "server": row.server_path,
                "entry": row.entry_key[:64],
                "rating": row.rating,
                "plays": row.plays,
                "last": row.last_played,
            }
            for row in rows
        ]
        with self._factory.begin() as session:
            active = session.execute(
                text(
                    "UPDATE media_server_history_copies SET status = 'running', finished_at = NULL "
                    "WHERE copy_id = :copy AND (:scope IS NULL OR server_scope = :scope) "
                    "AND status IN ('running', 'stopped') RETURNING copy_id"
                ),
                {"copy": copy_id, "scope": scope},
            ).scalar()
            if active is None:
                raise ValueError("That history copy is no longer open in this connection.")
            if values:
                session.execute(
                    text(
                        "INSERT OR REPLACE INTO media_server_history_entries "
                        "(copy_id, path_key, local_path, server_path, entry_key, rating, plays, "
                        "last_played) VALUES (:copy, :key, :local, :server, :entry, :rating, "
                        ":plays, :last)"
                    ),
                    values,
                )
        return len(values)

    def finish(self, copy_id: str, status: str, *, scope: str | None = None) -> int:
        validate_hex_id(copy_id, "A history copy id")
        if status not in {"completed", "stopped", "failed"}:
            raise ValueError("A history copy ends completed, stopped or failed.")
        with self._factory.begin() as session:
            count = session.execute(
                text(
                    "UPDATE media_server_history_copies SET status = :status, "
                    "finished_at = :now, entry_count = (SELECT COUNT(*) FROM "
                    "media_server_history_entries WHERE copy_id = :copy) "
                    "WHERE copy_id = :copy AND (:scope IS NULL OR server_scope = :scope) "
                    "AND status IN ('running', 'stopped') RETURNING entry_count"
                ),
                {"status": status, "now": datetime.now(UTC), "copy": copy_id, "scope": scope},
            ).scalar()
            if count is None:
                raise ValueError("That history copy is no longer open in this connection.")
            if status == "completed":
                self._prune(session, copy_id)
        return int(count)

    def _prune(self, session: Session, copy_id: str) -> None:
        scope = session.execute(
            text("SELECT server_scope FROM media_server_history_copies WHERE copy_id = :c"),
            {"c": copy_id},
        ).scalar_one()
        # 0.8.64 (bus 0136): copies with the same start time (begun in a row can read one clock
        # time) go by the order they were begun, so the two begun last stay.
        kept = [
            str(row[0])
            for row in session.execute(
                text(
                    "SELECT copy_id FROM media_server_history_copies WHERE server_scope = :s "
                    "AND status = 'completed' ORDER BY started_at DESC, rowid DESC LIMIT :keep"
                ),
                {"s": scope, "keep": HISTORY_COPIES_KEPT},
            ).all()
        ]
        stale = [
            str(row[0])
            for row in session.execute(
                text(
                    "SELECT copy_id FROM media_server_history_copies WHERE server_scope = :s "
                    "AND status IN ('completed', 'failed')"
                ),
                {"s": scope},
            ).all()
            if str(row[0]) not in kept
        ]
        for old in stale:
            session.execute(
                text("DELETE FROM media_server_history_entries WHERE copy_id = :c"), {"c": old}
            )
            session.execute(
                text("DELETE FROM media_server_history_copies WHERE copy_id = :c"), {"c": old}
            )

    def latest(self, scope: str) -> dict[str, Any] | None:
        """The newest completed copy: the latest start, and of copies with the same start the
        one begun last (0.8.64, bus 0136)."""

        with self._factory() as session:
            row = (
                session.execute(
                    text(
                        "SELECT copy_id, status, started_at, finished_at, entry_count, "
                        "library_identity FROM media_server_history_copies "
                        "WHERE server_scope = :s AND status = 'completed' "
                        "ORDER BY started_at DESC, rowid DESC LIMIT 1"
                    ),
                    {"s": scope},
                )
                .mappings()
                .first()
            )
        if row is None:
            return None
        return {
            "copy_id": str(row["copy_id"]),
            "status": str(row["status"]),
            "started_at": _aware(row["started_at"]),
            "finished_at": _aware(row["finished_at"]),
            "entry_count": int(row["entry_count"]),
            "library": None if row["library_identity"] is None else str(row["library_identity"]),
        }

    def lookup(
        self, scope: str, local_path: str, server_path: str | None = None
    ) -> HistoryRow | None:
        """The newest completed copy's row for one local file. With ``server_path`` (the
        file's name in the program through the current mapping), only a row copied under
        that same name answers: after a mapping is pointed at another server folder, the
        old folder's history is no match (0.8.63, T1002)."""

        latest = self.latest(scope)
        if latest is None:
            return None
        with self._factory() as session:
            row = (
                session.execute(
                    text(
                        "SELECT local_path, server_path, entry_key, rating, plays, last_played "
                        "FROM media_server_history_entries WHERE copy_id = :c AND path_key = :k"
                    ),
                    {"c": latest["copy_id"], "k": normalize_path(Path(local_path))},
                )
                .mappings()
                .first()
            )
        if row is None:
            return None
        if server_path is not None and server_path_key(str(row["server_path"])) != (
            server_path_key(server_path)
        ):
            return None
        return HistoryRow(
            local_path=str(row["local_path"]),
            server_path=str(row["server_path"]),
            entry_key=str(row["entry_key"]),
            rating=None if row["rating"] is None else float(row["rating"]),
            plays=int(row["plays"]),
            last_played=None if row["last_played"] is None else int(row["last_played"]),
            copied_at=latest["finished_at"],
            library=latest["library"],
        )


def _aware(value: object) -> datetime | None:
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    return None
