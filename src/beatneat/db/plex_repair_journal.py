"""Append-only journals of two Plex repairs (0.7.89, migration ``0074_plex_repair_journals``).

* :data:`VA_SPLIT_SPEC` (``plex_various_artists_split_events``): one repair per track of a Various
  Artists album Plex filed under another artist. ``STARTED`` (before the track's Plex sync, with
  what Plex showed) -> ``REPAIRED`` (the check afterwards finds it under Various Artists),
  ``UNVERIFIED`` or ``FAILED``.
* :data:`PLAYLIST_REPAIR_SPEC` (``plex_playlist_repair_events``): one edit per playlist entry that
  pointed to a removed duplicate copy. ``STARTED`` (before the playlist changes, with the entry as
  it was and the retained copy it goes to) -> ``EDITED`` (read back) or ``FAILED``; ``EDITED`` ->
  ``UNDONE`` or ``UNDO_FAILED`` (which may be retried).

Each event carries its run (32 hex) and a scope that never changes within an entry (the track's
path, the playlist's rating key). The legal transitions are enforced here and by the
``<table>_insert_guard`` triggers of the migration, which must agree with each spec.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Collection, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import batched
from typing import Any, Final, cast

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from beatneat.db.rehearsal import active_rehearsal
from beatneat.db.write_lock_wait import WriteLockWait

_MAXIMUM_MESSAGE_CHARS: Final = 4096
_MAXIMUM_PAYLOAD_BYTES: Final = 65_536


@dataclass(frozen=True, slots=True)
class JournalSpec:
    """One journal's table, columns and state machine."""

    table: str
    entry_column: str
    scope_column: str
    scope_chars: int
    event_types: frozenset[str]
    transitions: frozenset[tuple[str, str]]
    terminal: frozenset[str]
    label: str


VA_SPLIT_SPEC: Final = JournalSpec(
    table="plex_various_artists_split_events",
    entry_column="repair_id",
    scope_column="path",
    scope_chars=4096,
    event_types=frozenset({"STARTED", "REPAIRED", "UNVERIFIED", "FAILED"}),
    transitions=frozenset(
        {("STARTED", "REPAIRED"), ("STARTED", "UNVERIFIED"), ("STARTED", "FAILED")}
    ),
    terminal=frozenset({"REPAIRED", "UNVERIFIED", "FAILED"}),
    label="Plex Various Artists split repair",
)
PLAYLIST_REPAIR_SPEC: Final = JournalSpec(
    table="plex_playlist_repair_events",
    entry_column="edit_id",
    scope_column="playlist_key",
    scope_chars=128,
    event_types=frozenset({"STARTED", "EDITED", "FAILED", "UNDONE", "UNDO_FAILED"}),
    transitions=frozenset(
        {
            ("STARTED", "EDITED"),
            ("STARTED", "FAILED"),
            ("EDITED", "UNDONE"),
            ("EDITED", "UNDO_FAILED"),
            ("UNDO_FAILED", "UNDONE"),
            ("UNDO_FAILED", "UNDO_FAILED"),
        }
    ),
    terminal=frozenset({"FAILED", "UNDONE"}),
    label="Plex playlist repair",
)


PLAYLIST_RECIPE_SPEC: Final = JournalSpec(
    table="plex_playlist_recipe_events",
    entry_column="edit_id",
    scope_column="server_scope",
    scope_chars=64,
    event_types=frozenset(
        {
            "STARTED",
            "CREATED",
            "EDIT_STEP",
            "EDITED",
            "ABANDONED",
            "UNDO_STARTED",
            "UNDO_STEP",
            "UNDONE",
        }
    ),
    transitions=frozenset(
        {
            ("STARTED", "CREATED"),
            ("STARTED", "EDIT_STEP"),
            ("STARTED", "EDITED"),
            ("STARTED", "ABANDONED"),
            ("CREATED", "EDIT_STEP"),
            ("CREATED", "EDITED"),
            ("CREATED", "UNDO_STARTED"),
            ("EDIT_STEP", "EDIT_STEP"),
            ("EDIT_STEP", "EDITED"),
            ("EDIT_STEP", "UNDO_STARTED"),
            ("EDITED", "UNDO_STARTED"),
            ("UNDO_STARTED", "UNDO_STARTED"),
            ("UNDO_STARTED", "UNDO_STEP"),
            ("UNDO_STARTED", "UNDONE"),
            ("UNDO_STEP", "UNDO_STARTED"),
            ("UNDO_STEP", "UNDO_STEP"),
            ("UNDO_STEP", "UNDONE"),
        }
    ),
    terminal=frozenset({"ABANDONED", "UNDONE"}),
    label="Plex playlist change",
)


# 0.7.96 part B (migration ``0077_cleared_fields_regroup``): one regroup per album the
# tags name whose tracks Plex kept in other containers. ``STARTED`` (before the merge, with every
# container's rating key, title, artist, year, guid and tracks) -> ``MERGED`` (the check finds the
# tracks in the album), ``UNVERIFIED`` or ``FAILED``; ``MERGED``/``UNVERIFIED`` -> ``UNDONE`` or
# ``UNDO_FAILED`` (which may be retried).
REGROUP_SPEC: Final = JournalSpec(
    table="plex_regroup_events",
    entry_column="regroup_id",
    scope_column="album_key",
    scope_chars=4096,
    event_types=frozenset({"STARTED", "MERGED", "UNVERIFIED", "FAILED", "UNDONE", "UNDO_FAILED"}),
    transitions=frozenset(
        {
            ("STARTED", "MERGED"),
            ("STARTED", "UNVERIFIED"),
            ("STARTED", "FAILED"),
            ("MERGED", "UNDONE"),
            ("MERGED", "UNDO_FAILED"),
            ("UNVERIFIED", "UNDONE"),
            ("UNVERIFIED", "UNDO_FAILED"),
            ("UNDO_FAILED", "UNDONE"),
            ("UNDO_FAILED", "UNDO_FAILED"),
        }
    ),
    terminal=frozenset({"FAILED", "UNDONE"}),
    label="Plex regroup",
)


# 0.7.97 part B (migration ``0078_mp2_conversions_agent_matches``): one fix per Plex
# artist whose agent match named another act of the same name ("The Other Ones"). ``STARTED``
# (with the guid, title and MusicBrainz id the artist had) -> ``FIXED`` (unmatched, or matched to
# the agent entry of the files' MusicBrainz artist, read back), ``UNVERIFIED`` or ``FAILED``;
# ``FIXED``/``UNVERIFIED`` -> ``UNDONE`` or ``UNDO_FAILED`` (which may be retried).
PLEX_AGENT_MATCH_SPEC: Final = JournalSpec(
    table="plex_agent_match_events",
    entry_column="fix_id",
    scope_column="artist_rating_key",
    scope_chars=64,
    event_types=frozenset({"STARTED", "FIXED", "UNVERIFIED", "FAILED", "UNDONE", "UNDO_FAILED"}),
    transitions=frozenset(
        {
            ("STARTED", "FIXED"),
            ("STARTED", "UNVERIFIED"),
            ("STARTED", "FAILED"),
            ("FIXED", "UNDONE"),
            ("FIXED", "UNDO_FAILED"),
            ("UNVERIFIED", "UNDONE"),
            ("UNVERIFIED", "UNDO_FAILED"),
            ("UNDO_FAILED", "UNDONE"),
            ("UNDO_FAILED", "UNDO_FAILED"),
        }
    ),
    terminal=frozenset({"FAILED", "UNDONE"}),
    label="Plex agent match",
)


# 0.8.1 (migration ``0081_poster_riff_repairs``): one repair per Plex album
# whose poster could not be fetched (HTTP 404) or was absent while its files embed a cover.
# ``STARTED`` (with the poster reference, the poster Plex had selected and the cover chosen) ->
# ``REPAIRED`` (the new poster read back and equal to the cover), ``UNVERIFIED`` or ``FAILED``;
# ``REPAIRED``/``UNVERIFIED`` -> ``UNDONE`` or ``UNDO_FAILED`` (which may be retried).
PLEX_POSTER_REPAIR_SPEC: Final = JournalSpec(
    table="plex_poster_repair_events",
    entry_column="repair_id",
    scope_column="album_rating_key",
    scope_chars=64,
    event_types=frozenset({"STARTED", "REPAIRED", "UNVERIFIED", "FAILED", "UNDONE", "UNDO_FAILED"}),
    transitions=frozenset(
        {
            ("STARTED", "REPAIRED"),
            ("STARTED", "UNVERIFIED"),
            ("STARTED", "FAILED"),
            ("REPAIRED", "UNDONE"),
            ("REPAIRED", "UNDO_FAILED"),
            ("UNVERIFIED", "UNDONE"),
            ("UNVERIFIED", "UNDO_FAILED"),
            ("UNDO_FAILED", "UNDONE"),
            ("UNDO_FAILED", "UNDO_FAILED"),
        }
    ),
    terminal=frozenset({"FAILED", "UNDONE"}),
    label="Plex poster repair",
)


# 0.7.98 part A (migration ``0079_duplicate_user_data_carries``): one carry per
# retained copy (the *target*) that receives the user data of the duplicate copies removed for it:
# their Plex rating, plays and tags and their file rating / play-count frames.
# ``STARTED`` (before anything changes: what each removed copy held and what the target held) ->
# ``CARRIED`` (every planned change done and read back), ``PARTIAL`` (some) or ``FAILED`` (none);
# ``CARRIED``/``PARTIAL`` -> ``UNDONE`` or ``UNDO_FAILED`` (which may be retried). The removal's
# run (``library.duplicates.remove.execute``) or the retro restore's run
# (``library.duplicates.user_data.restore.execute``) is the run id.
USER_DATA_CARRY_SPEC: Final = JournalSpec(
    table="duplicate_user_data_events",
    entry_column="carry_id",
    scope_column="target_path",
    scope_chars=4096,
    event_types=frozenset({"STARTED", "CARRIED", "PARTIAL", "FAILED", "UNDONE", "UNDO_FAILED"}),
    transitions=frozenset(
        {
            ("STARTED", "CARRIED"),
            ("STARTED", "PARTIAL"),
            ("STARTED", "FAILED"),
            ("CARRIED", "UNDONE"),
            ("CARRIED", "UNDO_FAILED"),
            ("PARTIAL", "UNDONE"),
            ("PARTIAL", "UNDO_FAILED"),
            ("UNDO_FAILED", "UNDONE"),
            ("UNDO_FAILED", "UNDO_FAILED"),
        }
    ),
    terminal=frozenset({"FAILED", "UNDONE"}),
    label="duplicate user data carry",
)


# 0.8.x (unreleased; migration ``0088_rename_user_data_carries``): one entry per renamed file
# whose Plex item held user data: ``STARTED`` (before the move, what the old item held) ->
# ``MOVED`` (the successor path) or ``ABANDONED`` (it did not move); ``MOVED`` -> ``CARRIED``,
# ``PARTIAL``, ``FAILED`` (retried by a later Plex sync) or ``NOT_NEEDED``; ``CARRIED`` /
# ``PARTIAL`` -> ``UNDONE`` or ``UNDO_FAILED``. The run is the rename's playlist-carry batch.
RENAME_USER_DATA_SPEC: Final = JournalSpec(
    table="rename_user_data_events",
    entry_column="carry_id",
    scope_column="source_path",
    scope_chars=4096,
    event_types=frozenset(
        {
            "STARTED",
            "MOVED",
            "ABANDONED",
            "CARRIED",
            "PARTIAL",
            "FAILED",
            "NOT_NEEDED",
            "UNDONE",
            "UNDO_FAILED",
        }
    ),
    transitions=frozenset(
        {
            ("STARTED", "MOVED"),
            ("STARTED", "ABANDONED"),
            ("MOVED", "CARRIED"),
            ("MOVED", "PARTIAL"),
            ("MOVED", "FAILED"),
            ("MOVED", "NOT_NEEDED"),
            ("FAILED", "CARRIED"),
            ("FAILED", "PARTIAL"),
            ("FAILED", "FAILED"),
            ("FAILED", "NOT_NEEDED"),
            ("CARRIED", "UNDONE"),
            ("CARRIED", "UNDO_FAILED"),
            ("PARTIAL", "UNDONE"),
            ("PARTIAL", "UNDO_FAILED"),
            ("UNDO_FAILED", "UNDONE"),
            ("UNDO_FAILED", "UNDO_FAILED"),
        }
    ),
    terminal=frozenset({"ABANDONED", "NOT_NEEDED", "UNDONE"}),
    label="rename user data carry",
)


@dataclass(frozen=True, slots=True)
class JournalEvent:
    sequence: int
    entry_id: str
    event_index: int
    event_type: str
    run_id: str
    scope: str
    message: str
    details: dict[str, Any]
    occurred_at: datetime


@dataclass(frozen=True, slots=True)
class NewJournalEvent:
    entry_id: str
    event_type: str
    run_id: str
    scope: str
    message: str
    details: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class JournalEntry:
    """One entry folded from its events: the first event's details and the head's state."""

    entry_id: str
    run_id: str
    scope: str
    state: str
    message: str
    started_at: datetime
    updated_at: datetime
    started: dict[str, Any]
    outcome: dict[str, Any]
    event_count: int
    # 0.9.9: where its first and its newest event stand in the journal. Two entries can begin at the
    # same time (the clock of Windows moves in steps of 16 ms), so an order needs these, not only
    # ``started_at`` and ``updated_at``.
    sequence: int = 0
    last_sequence: int = 0

    def document(self) -> dict[str, Any]:
        return {
            "id": self.entry_id,
            "run_id": self.run_id,
            "scope": self.scope,
            "state": self.state,
            "message": self.message,
            "started_at": self.started_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "started": self.started,
            "outcome": self.outcome,
            "event_count": self.event_count,
        }


def validate_hex_id(value: str, what: str) -> None:
    if len(value) != 32 or any(character not in "0123456789abcdef" for character in value):
        raise ValueError(f"{what} is 32 lowercase hex characters.")


class RepairJournal:
    """Persist and read one repair journal; every transition is validated before insert."""

    def __init__(self, session_factory: sessionmaker[Session], spec: JournalSpec) -> None:
        self._session_factory = session_factory
        self.spec = spec

    def append(
        self, event: NewJournalEvent, *, project: Callable[[Session], None] | None = None
    ) -> JournalEvent:
        """Append one validated event, along with its optional inventory projection."""

        timestamp = datetime.now(UTC)
        with self._session_factory.begin() as session:
            written = self._append(session, event, timestamp)
            if project is not None:
                project(session)
        return written

    def append_in_session(self, session: Session, events: Sequence[NewJournalEvent]) -> None:
        """Link the end of an interrupted change and the start of recovery atomically."""
        timestamp = datetime.now(UTC)
        for event in events:
            self._append(session, event, timestamp)

    def append_many(self, events: Sequence[NewJournalEvent]) -> tuple[JournalEvent, ...]:
        """Append several events in one transaction; all are written or none."""

        timestamp = datetime.now(UTC)
        written: list[JournalEvent] = []
        with self._session_factory.begin() as session:
            for event in events:
                written.append(self._append(session, event, timestamp))
        return tuple(written)

    def append_built(
        self,
        build: Callable[[Session], Sequence[NewJournalEvent]],
        *,
        before_commit: Callable[[], None] | None = None,
        wait: WriteLockWait | None = None,
    ) -> tuple[JournalEvent, ...]:
        """0.8.63: change the database and journal the change in one transaction, under SQLite's
        write lock from its start. ``build`` makes the change in the session and returns the
        events that record it; ``before_commit`` is the last check. An error either raises rolls
        back the change and writes no event. ``wait``: the run's one wait for the lock."""

        timestamp = datetime.now(UTC)
        with self._session_factory.begin() as session:
            if active_rehearsal() is None:
                if wait is not None:
                    wait.begin_immediate(session)
                else:
                    session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            events = build(session)
            written = tuple(self._append(session, event, timestamp) for event in events)
            if before_commit is not None:
                before_commit()
            return written

    def _append(
        self, session: Session, event: NewJournalEvent, timestamp: datetime
    ) -> JournalEvent:
        spec = self.spec
        validate_hex_id(event.entry_id, f"A {spec.label} id")
        validate_hex_id(event.run_id, f"A {spec.label} run id")
        if event.event_type not in spec.event_types:
            raise ValueError(f"Unknown {spec.label} event: {event.event_type!r}.")
        if not 1 <= len(event.scope) <= spec.scope_chars:
            raise ValueError(f"A {spec.label} event's {spec.scope_column} is empty or too long.")
        bounded = " ".join(event.message.split())[:_MAXIMUM_MESSAGE_CHARS] or event.event_type
        payload: dict[str, Any] = {"message": bounded}
        if event.details:
            payload["details"] = event.details
        document = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        if len(document.encode("utf-8")) > _MAXIMUM_PAYLOAD_BYTES:
            raise ValueError(f"A {spec.label} event exceeds 64 KB.")
        previous = (
            session.execute(
                text(
                    f"SELECT event_index, event_type, run_id, {spec.scope_column} AS scope "  # nosec B608
                    f"FROM {spec.table} WHERE {spec.entry_column} = :entry "
                    "ORDER BY event_index DESC LIMIT 1"
                ),
                {"entry": event.entry_id},
            )
            .mappings()
            .first()
        )
        if previous is None:
            if event.event_type != "STARTED":
                raise ValueError(f"A {spec.label} must begin with STARTED.")
            event_index = 1
        else:
            if (str(previous["event_type"]), event.event_type) not in spec.transitions:
                raise ValueError(
                    f"Illegal {spec.label} transition: "
                    f"{previous['event_type']!r} -> {event.event_type!r}."
                )
            if str(previous["run_id"]) != event.run_id or str(previous["scope"]) != event.scope:
                raise ValueError(f"A {spec.label}'s run and {spec.scope_column} cannot change.")
            event_index = int(previous["event_index"]) + 1
        result = session.execute(
            text(
                f"INSERT INTO {spec.table} ({spec.entry_column}, event_index, event_type, "  # nosec B608
                f"run_id, {spec.scope_column}, payload_document, occurred_at) VALUES (:entry, "
                ":event_index, :event_type, :run_id, :scope, :payload, :occurred_at) "
                "RETURNING sequence"
            ),
            {
                "entry": event.entry_id,
                "event_index": event_index,
                "event_type": event.event_type,
                "run_id": event.run_id,
                "scope": event.scope,
                "payload": document,
                "occurred_at": timestamp,
            },
        )
        return JournalEvent(
            sequence=int(result.scalar_one()),
            entry_id=event.entry_id,
            event_index=event_index,
            event_type=event.event_type,
            run_id=event.run_id,
            scope=event.scope,
            message=cast("str", payload["message"]),
            details=cast("dict[str, Any]", payload.get("details") or {}),
            occurred_at=timestamp,
        )

    def _rows(self, where: str, parameters: dict[str, Any]) -> list[JournalEvent]:
        spec = self.spec
        with self._session_factory() as session:
            rows = (
                session.execute(
                    text(
                        f"SELECT sequence, {spec.entry_column} AS entry, event_index, "  # nosec B608
                        f"event_type, run_id, {spec.scope_column} AS scope, payload_document, "
                        f"occurred_at FROM {spec.table} WHERE {where} "
                        f"ORDER BY {spec.entry_column}, event_index"
                    ),
                    parameters,
                )
                .mappings()
                .all()
            )
        return [_event(row) for row in rows]

    def entry(self, entry_id: str) -> JournalEntry | None:
        validate_hex_id(entry_id, f"A {self.spec.label} id")
        events = self._rows(f"{self.spec.entry_column} = :entry", {"entry": entry_id})
        return fold_entry(events) if events else None

    def events(self, entry_id: str) -> tuple[JournalEvent, ...]:
        """0.8.63: every event of one entry, in order (a media server follow-up's steps)."""

        validate_hex_id(entry_id, f"A {self.spec.label} id")
        return tuple(self._rows(f"{self.spec.entry_column} = :entry", {"entry": entry_id}))

    def newest_sequences(self, scopes: Sequence[str]) -> dict[str, int]:
        """0.9.1: the number of each scope's newest event; a scope without one is left out. An entry
        that ended ``FAILED`` changed nothing, so it does not count."""

        found: dict[str, int] = {}
        column, table, entry = self.spec.scope_column, self.spec.table, self.spec.entry_column
        with self._session_factory() as session:
            for start in range(0, len(scopes), 500):
                chunk = {f"s{n}": scope for n, scope in enumerate(scopes[start : start + 500])}
                names = ",".join(f":{name}" for name in chunk)
                rows = session.execute(
                    text(
                        f"SELECT {column}, MAX(sequence) FROM {table} event "  # nosec B608
                        f"WHERE {column} IN ({names}) AND NOT EXISTS (SELECT 1 FROM {table} ended "
                        f"WHERE ended.{entry} = event.{entry} AND ended.event_type = 'FAILED') "
                        f"GROUP BY {column}"
                    ),
                    chunk,
                )
                found.update((str(scope), int(sequence)) for scope, sequence in rows)
        return found

    def scope_entries(
        self, scopes: Sequence[str], *, runs: Collection[str] | None = None
    ) -> tuple[JournalEntry, ...]:
        """0.9.10: every entry of these scopes (songs). 0.9.11: ``runs`` asks only for theirs."""

        entries: list[JournalEntry] = []
        only = {} if runs is None else {f"r{n}": run for n, run in enumerate(sorted(runs))}
        where = "" if runs is None else f" AND run_id IN ({','.join(f':{name}' for name in only)})"
        for start in range(0, len(scopes), 500):
            chunk = {f"s{n}": scope for n, scope in enumerate(scopes[start : start + 500])}
            names = ",".join(f":{name}" for name in chunk)
            found = f"{self.spec.scope_column} IN ({names}){where}"
            entries += _folded(self._rows(found, {**chunk, **only}))
        return tuple(entries)

    def failed_after(self, step: str) -> tuple[tuple[JournalEntry, dict[str, Any]], ...]:
        """0.9.1: the entries that ended ``FAILED`` after ``step``, with that step's details."""

        spec = self.spec
        if step not in spec.event_types:
            raise ValueError(f"Unknown {spec.label} event: {step!r}.")
        with self._session_factory() as session:
            identifiers = [
                str(row[0])
                for row in session.execute(
                    text(
                        f"SELECT ended.{spec.entry_column} FROM {spec.table} ended "  # nosec B608
                        f"JOIN {spec.table} made ON made.{spec.entry_column} = "
                        f"ended.{spec.entry_column} AND made.event_type = :step "
                        "WHERE ended.event_type = 'FAILED' ORDER BY ended.sequence"
                    ),
                    {"step": step},
                )
            ]
        found = []
        for identifier in dict.fromkeys(identifiers):
            events = self.events(identifier)
            details = next(event.details for event in events if event.event_type == step)
            found.append((fold_entry(list(events)), details))
        return tuple(found)

    def left_behind(self) -> tuple[dict[str, Any], ...]:
        """0.9.1: the hidden files that finished entries could not remove, as their last event names
        them (``left_behind``)."""

        rows = self._rows(
            "event_type NOT IN ('STARTED', 'STAGED') AND payload_document LIKE :named",
            {"named": '%"left_behind":[%'},
        )
        return tuple(
            dict(item)
            for row in rows
            for item in row.details.get("left_behind") or ()
            if isinstance(item, dict)
        )

    def run_entries(self, run_id: str) -> tuple[JournalEntry, ...]:
        """Every entry of one run, in the order they began."""

        validate_hex_id(run_id, f"A {self.spec.label} run id")
        return _folded(self._rows("run_id = :run_id", {"run_id": run_id}))

    def recent_page(
        self, *, limit: int, run_id: str | None, before: int | None
    ) -> tuple[JournalEntry, ...]:
        """Continue by last event, never surfacing an earlier state as a new entry."""

        if before is None:
            return self.list_recent(limit=limit, run_id=run_id)
        if not 1 <= limit <= 5_000:
            raise ValueError(f"A {self.spec.label} listing returns 1-5,000 entries.")
        if not 1 <= before <= 2**63 - 1:
            raise ValueError("Choose a valid journal position.")
        if run_id is not None:
            validate_hex_id(run_id, f"A {self.spec.label} run id")
        column, table = self.spec.entry_column, self.spec.table
        scope = "AND e.run_id = :run " if run_id is not None else ""
        with self._session_factory() as session:
            rows = session.execute(
                text(
                    f"SELECT e.{column}, e.sequence FROM {table} e "  # nosec B608
                    f"WHERE e.sequence < :before {scope}"
                    f"AND NOT EXISTS (SELECT 1 FROM {table} later "
                    f"WHERE later.{column} = e.{column} AND later.sequence > e.sequence) "
                    "ORDER BY e.sequence DESC LIMIT :limit"
                ),
                {"run": run_id, "before": before, "limit": limit},
            ).all()
        entries = self.entries([str(row[0]) for row in rows])
        if [entry.last_sequence for entry in entries] != [row[1] for row in rows]:
            raise ValueError("The journal changed. Read it again.")
        return entries

    def list_recent(
        self, *, limit: int = 200, run_id: str | None = None, states: Sequence[str] | None = None
    ) -> tuple[JournalEntry, ...]:
        """The most recently changed entries (of one run, in some states), newest first."""

        if not 1 <= limit <= 5_000:
            raise ValueError(f"A {self.spec.label} listing returns 1-5,000 entries.")
        wanted = None if states is None else set(states)
        if wanted is not None and not wanted <= self.spec.event_types:
            raise ValueError(f"states holds values of: {', '.join(sorted(self.spec.event_types))}.")
        spec = self.spec
        where = "WHERE run_id = :run_id " if run_id is not None else ""
        if run_id is not None:
            validate_hex_id(run_id, f"A {spec.label} run id")
        with self._session_factory() as session:
            identifiers = [
                str(row[0])
                for row in session.execute(
                    text(
                        f"SELECT {spec.entry_column} FROM {spec.table} {where}"  # nosec B608
                        f"GROUP BY {spec.entry_column} ORDER BY MAX(sequence) DESC LIMIT :limit"
                    ),
                    {"limit": limit if wanted is None else 5_000, "run_id": run_id},
                ).all()
            ]
        entries = self.entries(identifiers)
        if wanted is not None:
            entries = tuple(entry for entry in entries if entry.state in wanted)
        return entries[:limit]

    def entries(self, identifiers: Sequence[str]) -> tuple[JournalEntry, ...]:
        """These entries, in this order; one that is not in the journal is left out."""

        entries: list[JournalEntry] = []
        for start in range(0, len(identifiers), 500):
            chunk = identifiers[start : start + 500]
            names = ",".join(f":e{index}" for index in range(len(chunk)))
            events = self._rows(
                f"{self.spec.entry_column} IN ({names})",
                {f"e{index}": value for index, value in enumerate(chunk)},
            )
            entries.extend(_folded(events))
        order = {identifier: position for position, identifier in enumerate(identifiers)}
        return tuple(sorted(entries, key=lambda entry: order.get(entry.entry_id, 0)))

    def ended(self, identifiers: Sequence[str]) -> frozenset[str]:
        """0.9.10: those of these entries that are over (``terminal``), without their details."""

        spec = self.spec
        states = ",".join(f"'{state}'" for state in sorted(spec.terminal))
        found: set[str] = set()
        with self._session_factory() as session:
            # Few and large questions: SQLite may look through every ended entry for each.
            for some in batched(identifiers, 5_000):
                chunk = {f"e{n}": value for n, value in enumerate(some)}
                names = ",".join(f":{name}" for name in chunk)
                rows = session.execute(
                    text(
                        f"SELECT {spec.entry_column} FROM {spec.table} "  # nosec B608
                        f"WHERE {spec.entry_column} IN ({names}) AND event_type IN ({states})"
                    ),
                    chunk,
                )
                found.update(str(entry) for (entry,) in rows)
        return frozenset(found)

    def restored_heads(self, states: Sequence[str]) -> Iterator[JournalEntry]:
        """Page through restores only. An unrelated rename must never displace a restore."""

        if self.spec != RENAME_USER_DATA_SPEC or not set(states) <= self.spec.event_types:
            raise ValueError("Expected rename journal states.")
        cursor = 0
        while True:
            with self._session_factory() as session:
                rows = session.execute(
                    text(
                        "SELECT head.sequence, head.carry_id FROM rename_user_data_events first "
                        "JOIN rename_user_data_events head ON head.carry_id = first.carry_id "
                        "WHERE first.event_index = 1 "
                        "AND json_extract(first.payload_document, '$.details.restored') = 1 "
                        "AND head.sequence > :cursor "
                        "AND head.event_type IN (SELECT value FROM json_each(:states)) "
                        "AND NOT EXISTS (SELECT 1 FROM rename_user_data_events later "
                        "WHERE later.carry_id = head.carry_id "
                        "AND later.event_index > head.event_index) "
                        "ORDER BY head.sequence LIMIT 500"
                    ),
                    {"cursor": cursor, "states": json.dumps(states)},
                ).all()
            if not rows:
                return
            cursor = rows[-1][0]
            for entry in self.entries([row[1] for row in rows]):
                if entry.state in states and entry.started.get("restored") is True:
                    yield entry

    def playlist_heads(self, states: Sequence[str]) -> Iterator[JournalEntry]:
        """Find recovery candidates without reading thousands of completed playlist backups."""
        spec = self.spec
        if not states or not set(states) <= spec.event_types:
            raise ValueError("Expected playlist journal states.")
        column = spec.entry_column
        cursor = 0
        while True:
            with self._session_factory() as session:
                rows = session.execute(
                    text(
                        f"SELECT head.sequence, head.{column} FROM {spec.table} first "  # nosec B608
                        f"JOIN {spec.table} head ON head.{column}=first.{column} "
                        "WHERE first.event_index=1 AND head.sequence>:cursor "
                        "AND head.event_type IN (SELECT value FROM json_each(:states)) "
                        # Arrange has its own decisions and Undo, even for an interrupted add.
                        "AND json_extract(first.payload_document,'$.details.source') "
                        "IS NOT 'arrange' "
                        "AND (head.event_type!='EDITED' "
                        "OR json_extract(first.payload_document,'$.details.source')='recovery' "
                        "OR (json_extract(first.payload_document,'$.details.entry_receipts') "
                        "IS NOT 1 AND json_extract(first.payload_document,'$.details.source') "
                        "IS NOT 'repair_backup') OR (json_extract(first.payload_document,"
                        "'$.details.action')='replace' AND json_extract(head.payload_document,"
                        "'$.details.new_playlist_item_id') IS NULL)) "
                        f"AND NOT EXISTS (SELECT 1 FROM {spec.table} later "
                        f"WHERE later.{column}=head.{column} "
                        "AND later.event_index>head.event_index) ORDER BY head.sequence LIMIT 250"
                    ),
                    {"states": json.dumps(states), "cursor": cursor},
                ).all()
            if not rows:
                return
            cursor = rows[-1][0]
            for entry in self.entries([row[1] for row in rows]):
                if entry.state in states:
                    yield entry

    def head_entries(
        self, states: Sequence[str], *, limit: int = 5_000
    ) -> tuple[JournalEntry, ...]:
        """0.8.x (unreleased): the entries whose newest event is one of ``states`` (the open
        rename user-data carries), oldest first."""

        wanted = sorted(set(states))
        if not wanted or not set(wanted) <= self.spec.event_types:
            raise ValueError(f"states holds values of: {', '.join(sorted(self.spec.event_types))}.")
        if not 1 <= limit <= 5_000:
            raise ValueError(f"A {self.spec.label} listing returns 1-5,000 entries.")
        spec = self.spec
        names = ",".join(f":s{index}" for index in range(len(wanted)))
        with self._session_factory() as session:
            identifiers = [
                str(row[0])
                for row in session.execute(
                    text(
                        f"SELECT event.{spec.entry_column} FROM {spec.table} event "  # nosec B608
                        f"JOIN (SELECT {spec.entry_column} AS entry, MAX(event_index) AS head "
                        f"FROM {spec.table} GROUP BY {spec.entry_column}) heads "
                        f"ON heads.entry = event.{spec.entry_column} "
                        "AND heads.head = event.event_index "
                        f"WHERE event.event_type IN ({names}) "
                        "ORDER BY event.sequence LIMIT :limit"
                    ),
                    {"limit": limit, **{f"s{index}": value for index, value in enumerate(wanted)}},
                ).all()
            ]
        entries: list[JournalEntry] = []
        for start in range(0, len(identifiers), 500):
            chunk = identifiers[start : start + 500]
            placeholders = ",".join(f":e{index}" for index in range(len(chunk)))
            entries.extend(
                _folded(
                    self._rows(
                        f"{spec.entry_column} IN ({placeholders})",
                        {f"e{index}": value for index, value in enumerate(chunk)},
                    )
                )
            )
        return tuple(entries)

    def runs(self, *, limit: int = 50) -> list[dict[str, Any]]:
        """The most recent runs: their entries by state and when they began and ended."""

        if not 1 <= limit <= 1_000:
            raise ValueError(f"A {self.spec.label} run listing returns 1-1,000 runs.")
        spec = self.spec
        with self._session_factory() as session:
            runs = [
                (str(row[0]), row[1], row[2])
                for row in session.execute(
                    text(
                        f"SELECT run_id, MIN(occurred_at), MAX(occurred_at) FROM {spec.table} "  # nosec B608
                        "GROUP BY run_id ORDER BY MAX(sequence) DESC LIMIT :limit"
                    ),
                    {"limit": limit},
                ).all()
            ]
        documents: list[dict[str, Any]] = []
        for run_id, first, last in runs:
            counts: dict[str, int] = {}
            for entry in self.run_entries(run_id):
                counts[entry.state] = counts.get(entry.state, 0) + 1
            documents.append(
                {
                    "run_id": run_id,
                    "started_at": _iso(first),
                    "updated_at": _iso(last),
                    "counts": counts,
                    "entry_count": sum(counts.values()),
                }
            )
        return documents


def restore_receipts(
    factory: sessionmaker[Session], paths: Sequence[str]
) -> dict[str, dict[str, Any]]:
    """The last completed restore and the removal that supplied its verified bytes."""
    if not paths:
        return {}
    with factory() as session:
        rows = session.execute(
            text(
                "WITH latest AS (SELECT MAX(sequence) AS seq FROM duplicate_recovery_events "
                "WHERE transaction_kind = 'duplicate_restore' AND event_type = 'COMPLETED' "
                "AND json_extract(payload_document,'$.source_path') IN "
                "(SELECT value FROM json_each(:paths)) "
                "GROUP BY json_extract(payload_document,'$.source_path')) "
                "SELECT json_extract(r.payload_document,'$.source_path') AS path, "
                "r.operation_id AS restore_operation_id, m.operation_id AS removal_operation_id, "
                "json_extract(m.payload_document,'$.details.size_bytes') AS size_bytes, "
                "json_extract(m.payload_document,'$.details.recovery_sha256') AS sha256 "
                "FROM latest JOIN duplicate_recovery_events r ON r.sequence = latest.seq "
                "JOIN duplicate_recovery_events m ON m.operation_id = "
                "json_extract(r.payload_document,'$.details.parent_operation_id') "
                "WHERE m.event_type = 'COMPLETED' AND m.transaction_kind IN "
                "('duplicate_remove','library_delete') "
                "AND json_extract(m.payload_document,'$.details.path') = "
                "json_extract(r.payload_document,'$.source_path')"
            ),
            {"paths": json.dumps(paths)},
        ).mappings()
        return {row["path"]: dict(row) for row in rows}


def fold_entry(events: Sequence[JournalEvent]) -> JournalEntry:
    first = events[0]
    head = events[-1]
    return JournalEntry(
        entry_id=first.entry_id,
        run_id=first.run_id,
        scope=first.scope,
        state=head.event_type,
        message=head.message,
        started_at=first.occurred_at,
        updated_at=head.occurred_at,
        started=first.details,
        outcome=head.details if len(events) > 1 else {},
        event_count=len(events),
        sequence=first.sequence,
        last_sequence=head.sequence,
    )


def _folded(events: Sequence[JournalEvent]) -> tuple[JournalEntry, ...]:
    by_entry: dict[str, list[JournalEvent]] = {}
    for event in events:
        by_entry.setdefault(event.entry_id, []).append(event)
    entries = [
        fold_entry(sorted(items, key=lambda item: item.event_index)) for items in by_entry.values()
    ]
    entries.sort(key=lambda entry: entry.sequence)
    return tuple(entries)


def _iso(value: object) -> str | None:
    if isinstance(value, str):
        return value
    if isinstance(value, datetime):
        return value.isoformat()
    return None


def _event(row: Any) -> JournalEvent:
    payload = json.loads(str(row["payload_document"]))
    occurred = row["occurred_at"]
    if isinstance(occurred, str):
        occurred = datetime.fromisoformat(occurred)
    if isinstance(occurred, datetime) and occurred.tzinfo is None:
        occurred = occurred.replace(tzinfo=UTC)
    return JournalEvent(
        sequence=int(row["sequence"]),
        entry_id=str(row["entry"]),
        event_index=int(row["event_index"]),
        event_type=str(row["event_type"]),
        run_id=str(row["run_id"]),
        scope=str(row["scope"]),
        message=str(payload.get("message", "")),
        details=cast("dict[str, Any]", payload.get("details") or {}),
        occurred_at=cast("datetime", occurred),
    )


__all__ = [
    "PLAYLIST_REPAIR_SPEC",
    "PLEX_AGENT_MATCH_SPEC",
    "PLEX_POSTER_REPAIR_SPEC",
    "REGROUP_SPEC",
    "RENAME_USER_DATA_SPEC",
    "USER_DATA_CARRY_SPEC",
    "VA_SPLIT_SPEC",
    "JournalEntry",
    "JournalEvent",
    "JournalSpec",
    "NewJournalEvent",
    "RepairJournal",
    "fold_entry",
    "validate_hex_id",
]
