"""Append-only journal of Plex artist-item repairs (0.7.62).

One operation per repaired item: ``STARTED`` is written before any Plex request and carries what
an Undo or a manual repair needs (the item's rating key, title, sort title, guid and field locks,
its exact track rating keys, the class, the planned steps and the settings); one ``STEP`` per Plex
change (``unmatch``, ``retitle``, ``refile``) with what Plex showed before and after; then
``VERIFIED`` or ``UNVERIFIED``, or ``FAILED``. An Undo appends ``UNDO_STARTED`` and ``UNDONE`` or
``UNDO_FAILED``. The legal transitions are enforced here and by the
``plex_artist_repair_events_insert_guard`` trigger of migration
``0065_plex_artist_repair_events``, which must agree with :data:`TRANSITIONS`.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final, Literal, cast

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session, sessionmaker

type PlexArtistRepairEventType = Literal[
    "STARTED",
    "STEP",
    "VERIFIED",
    "UNVERIFIED",
    "FAILED",
    "UNDO_STARTED",
    "UNDONE",
    "UNDO_FAILED",
]

EVENT_TYPES: Final[frozenset[str]] = frozenset(
    {"STARTED", "STEP", "VERIFIED", "UNVERIFIED", "FAILED", "UNDO_STARTED", "UNDONE", "UNDO_FAILED"}
)
FIRST_EVENTS: Final[frozenset[str]] = frozenset({"STARTED"})
TRANSITIONS: Final[frozenset[tuple[str, str]]] = frozenset(
    {
        ("STARTED", "STEP"),
        ("STARTED", "FAILED"),
        ("STEP", "STEP"),
        ("STEP", "VERIFIED"),
        ("STEP", "UNVERIFIED"),
        ("STEP", "FAILED"),
        ("VERIFIED", "UNDO_STARTED"),
        ("UNVERIFIED", "UNDO_STARTED"),
        ("FAILED", "UNDO_STARTED"),
        ("UNDO_STARTED", "UNDONE"),
        ("UNDO_STARTED", "UNDO_FAILED"),
        ("UNDO_FAILED", "UNDO_STARTED"),
    }
)
TERMINAL_EVENTS: Final[frozenset[str]] = frozenset({"UNDONE"})
# The repair outcomes an Undo starts from.
UNDOABLE_HEADS: Final[frozenset[str]] = frozenset(
    {"VERIFIED", "UNVERIFIED", "FAILED", "UNDO_FAILED"}
)
# Heads a stopped process can leave: Plex's state is unknown until the item is audited.
INTERRUPTED_HEADS: Final[frozenset[str]] = frozenset({"STARTED", "STEP", "UNDO_STARTED"})
_MAXIMUM_MESSAGE_CHARS: Final = 4096
_MAXIMUM_PAYLOAD_BYTES: Final = 1_048_576


@dataclass(frozen=True, slots=True)
class PlexArtistRepairEvent:
    sequence: int
    operation_id: str
    event_index: int
    event_type: PlexArtistRepairEventType
    artist_rating_key: str
    message: str
    details: dict[str, Any]
    occurred_at: datetime


@dataclass(frozen=True, slots=True)
class PlexArtistRepairOperation:
    """The current state of one item's repair, folded from its events."""

    operation_id: str
    artist_rating_key: str
    state: PlexArtistRepairEventType
    message: str
    started_at: datetime
    updated_at: datetime
    batch_id: str | None
    item_class: str | None
    before: dict[str, Any]
    planned_steps: tuple[dict[str, Any], ...]
    steps_done: tuple[dict[str, Any], ...]
    interrupted: bool
    event_count: int
    undo_available: bool
    # 0.7.63: "repair" (plex.artists.repair) or "merge" (plex.artists.merge: never undone here).
    kind: str = "repair"

    def document(self) -> dict[str, Any]:
        return {
            "operation_id": self.operation_id,
            "kind": self.kind,
            "artist_rating_key": self.artist_rating_key,
            "state": self.state,
            "message": self.message,
            "started_at": self.started_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "batch_id": self.batch_id,
            "class": self.item_class,
            "before": self.before,
            "planned_steps": list(self.planned_steps),
            "steps_done": list(self.steps_done),
            "interrupted": self.interrupted,
            "event_count": self.event_count,
            "undo_available": self.undo_available,
        }


class PlexArtistRepairEventStore:
    """Persist and read the repair journal; every transition is validated before insert."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def append(
        self,
        *,
        operation_id: str,
        event_type: PlexArtistRepairEventType,
        artist_rating_key: str,
        message: str,
        details: dict[str, Any] | None = None,
        occurred_at: datetime | None = None,
    ) -> PlexArtistRepairEvent:
        _validate_operation_id(operation_id)
        if event_type not in EVENT_TYPES:
            raise ValueError(f"Unknown Plex artist repair event: {event_type!r}.")
        _validate_rating_key(artist_rating_key)
        bounded = " ".join(message.split())[:_MAXIMUM_MESSAGE_CHARS] or event_type.title()
        payload: dict[str, Any] = {"message": bounded}
        if details:
            payload["details"] = details
        document = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        if len(document.encode("utf-8")) > _MAXIMUM_PAYLOAD_BYTES:
            raise ValueError(
                "A Plex artist repair journal event exceeds 1 MB; the repair was not started."
            )
        timestamp = (occurred_at or datetime.now(UTC)).astimezone(UTC)
        with self._session_factory.begin() as session:
            previous = (
                session.execute(
                    text(
                        "SELECT event_index, event_type, artist_rating_key FROM "
                        "plex_artist_repair_events WHERE operation_id = :operation_id "
                        "ORDER BY event_index DESC LIMIT 1"
                    ),
                    {"operation_id": operation_id},
                )
                .mappings()
                .first()
            )
            if previous is None:
                if event_type not in FIRST_EVENTS:
                    raise ValueError("A Plex artist repair must begin with STARTED.")
                event_index = 1
            else:
                if (str(previous["event_type"]), event_type) not in TRANSITIONS:
                    raise ValueError(
                        "Illegal Plex artist repair transition: "
                        f"{previous['event_type']!r} -> {event_type!r}."
                    )
                if str(previous["artist_rating_key"]) != artist_rating_key:
                    raise ValueError("A Plex artist repair's item cannot change.")
                event_index = int(previous["event_index"]) + 1
            result = session.execute(
                text(
                    "INSERT INTO plex_artist_repair_events (operation_id, event_index, "
                    "event_type, artist_rating_key, payload_document, occurred_at) VALUES "
                    "(:operation_id, :event_index, :event_type, :artist_rating_key, :payload, "
                    ":occurred_at) RETURNING sequence"
                ),
                {
                    "operation_id": operation_id,
                    "event_index": event_index,
                    "event_type": event_type,
                    "artist_rating_key": artist_rating_key,
                    "payload": document,
                    "occurred_at": timestamp,
                },
            )
            sequence = int(result.scalar_one())
        return PlexArtistRepairEvent(
            sequence=sequence,
            operation_id=operation_id,
            event_index=event_index,
            event_type=event_type,
            artist_rating_key=artist_rating_key,
            message=cast(str, payload["message"]),
            details=cast(dict[str, Any], payload.get("details") or {}),
            occurred_at=timestamp,
        )

    def events(self, operation_id: str) -> tuple[PlexArtistRepairEvent, ...]:
        _validate_operation_id(operation_id)
        with self._session_factory() as session:
            rows = (
                session.execute(
                    text(
                        "SELECT * FROM plex_artist_repair_events "
                        "WHERE operation_id = :operation_id ORDER BY event_index"
                    ),
                    {"operation_id": operation_id},
                )
                .mappings()
                .all()
            )
        return tuple(_event(row) for row in rows)

    def events_of(
        self, operation_ids: Sequence[str]
    ) -> dict[str, tuple[PlexArtistRepairEvent, ...]]:
        """Each of these operations' events, oldest first, in one session."""

        grouped: dict[str, list[PlexArtistRepairEvent]] = {}
        statement = text(
            "SELECT * FROM plex_artist_repair_events WHERE operation_id IN :operations "
            "ORDER BY operation_id, event_index"
        ).bindparams(bindparam("operations", expanding=True))
        unique = list(dict.fromkeys(operation_ids))
        with self._session_factory() as session:
            for start in range(0, len(unique), 400):
                chunk = unique[start : start + 400]
                for row in session.execute(statement, {"operations": chunk}).mappings():
                    event = _event(row)
                    grouped.setdefault(event.operation_id, []).append(event)
        return {operation: tuple(events) for operation, events in grouped.items()}

    def operation(self, operation_id: str) -> PlexArtistRepairOperation | None:
        events = self.events(operation_id)
        return fold_operation(events) if events else None

    def list_recent(
        self,
        *,
        limit: int = 100,
        artist_rating_key: str | None = None,
        batch_id: str | None = None,
    ) -> tuple[PlexArtistRepairOperation, ...]:
        """The most recently changed operations (of one item or batch), newest first."""

        if not 1 <= limit <= 1000:
            raise ValueError("Plex artist repair history limit must be between 1 and 1000.")
        if artist_rating_key is not None:
            _validate_rating_key(artist_rating_key)
        clauses: list[str] = []
        if artist_rating_key is not None:
            clauses.append("artist_rating_key = :artist")
        if batch_id is not None:
            _validate_operation_id(batch_id)
            clauses.append(
                "operation_id IN (SELECT operation_id FROM plex_artist_repair_events WHERE "
                "event_index = 1 AND json_extract(payload_document, '$.details.batch_id') = "
                ":batch)"
            )
        where = f"WHERE {' AND '.join(clauses)} " if clauses else ""
        with self._session_factory() as session:
            identifiers = [
                str(row[0])
                for row in session.execute(
                    text(
                        "SELECT operation_id FROM plex_artist_repair_events "  # nosec B608
                        f"{where}GROUP BY operation_id ORDER BY MAX(sequence) DESC LIMIT :limit"
                    ),
                    {"limit": limit, "artist": artist_rating_key, "batch": batch_id},
                ).all()
            ]
        # 0.8.9: every operation's events in one read, not one read per operation (Activity
        # lists the newest 200 of several journals; one query each took seconds).
        events = self.events_of(identifiers)
        return tuple(
            fold_operation(events[identifier]) for identifier in identifiers if identifier in events
        )

    def of_batches(self, batch_ids: Iterable[str]) -> tuple[PlexArtistRepairOperation, ...]:
        """The operations of these runs, the last one started first (0.9.9)."""

        with self._session_factory() as session:
            identifiers = [
                str(row[0])
                for row in session.execute(
                    text(
                        "SELECT operation_id FROM plex_artist_repair_events WHERE event_index = 1 "
                        "AND json_extract(payload_document, '$.details.batch_id') IN "
                        "(SELECT value FROM json_each(:batches)) ORDER BY sequence DESC"
                    ),
                    {"batches": json.dumps(list(batch_ids))},
                )
            ]
        events = self.events_of(identifiers)
        return tuple(fold_operation(events[identifier]) for identifier in identifiers)

    def interrupted_operation_ids(self) -> tuple[str, ...]:
        """Operations whose latest event is STARTED, STEP or UNDO_STARTED (a stopped process)."""

        placeholders = ",".join(f"'{event_type}'" for event_type in sorted(INTERRUPTED_HEADS))
        with self._session_factory() as session:
            rows = session.execute(
                text(
                    "SELECT head.operation_id FROM plex_artist_repair_events head "
                    "WHERE head.event_index = (SELECT MAX(event_index) FROM "
                    "plex_artist_repair_events other WHERE other.operation_id = "
                    f"head.operation_id) AND head.event_type IN ({placeholders}) "  # nosec B608
                    "ORDER BY head.sequence"
                )
            ).all()
        return tuple(str(row[0]) for row in rows)


def fold_operation(events: tuple[PlexArtistRepairEvent, ...]) -> PlexArtistRepairOperation:
    """Summarize an operation's events (oldest first) into its current state."""

    first = events[0]
    head = events[-1]
    details = first.details
    before = details.get("before")
    planned = details.get("steps")
    done: list[dict[str, Any]] = []
    for event in events:
        if event.event_type == "STEP" and isinstance(event.details.get("step"), dict):
            done.append(cast(dict[str, Any], event.details["step"]))
        if event.event_type == "UNDONE":
            done = []
    kind = "merge" if details.get("kind") == "merge" else "repair"
    # 0.7.63: a merge is never undone by the tool (Plex restores no merged item).
    undoable = (
        kind == "repair"
        and head.event_type in UNDOABLE_HEADS
        and any(step.get("kind") in {"unmatch", "retitle"} for step in done)
    )
    return PlexArtistRepairOperation(
        operation_id=first.operation_id,
        artist_rating_key=first.artist_rating_key,
        state=head.event_type,
        message=head.message,
        started_at=first.occurred_at,
        updated_at=head.occurred_at,
        batch_id=_optional_text(details.get("batch_id")),
        item_class=_optional_text(details.get("class")),
        before=cast(dict[str, Any], before) if isinstance(before, dict) else {},
        planned_steps=tuple(step for step in planned if isinstance(step, dict))
        if isinstance(planned, list)
        else (),
        steps_done=tuple(done),
        interrupted=head.event_type in INTERRUPTED_HEADS,
        event_count=len(events),
        undo_available=undoable,
        kind=kind,
    )


def _event(row: Any) -> PlexArtistRepairEvent:
    payload = json.loads(str(row["payload_document"]))
    occurred = row["occurred_at"]
    if isinstance(occurred, str):
        occurred = datetime.fromisoformat(occurred)
    if isinstance(occurred, datetime) and occurred.tzinfo is None:
        occurred = occurred.replace(tzinfo=UTC)
    return PlexArtistRepairEvent(
        sequence=int(row["sequence"]),
        operation_id=str(row["operation_id"]),
        event_index=int(row["event_index"]),
        event_type=cast(PlexArtistRepairEventType, str(row["event_type"])),
        artist_rating_key=str(row["artist_rating_key"]),
        message=str(payload.get("message", "")),
        details=cast(dict[str, Any], payload.get("details") or {}),
        occurred_at=cast(datetime, occurred),
    )


def _optional_text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _validate_operation_id(operation_id: str) -> None:
    if len(operation_id) != 32 or any(
        character not in "0123456789abcdef" for character in operation_id
    ):
        raise ValueError("Plex artist repair operation IDs are 32 lowercase hex characters.")


def _validate_rating_key(value: str) -> None:
    if not 1 <= len(value) <= 128 or not all(
        character.isascii() and (character.isalnum() or character in "-_") for character in value
    ):
        raise ValueError("A Plex artist repair event needs the item's rating key.")


__all__ = [
    "EVENT_TYPES",
    "FIRST_EVENTS",
    "INTERRUPTED_HEADS",
    "TERMINAL_EVENTS",
    "TRANSITIONS",
    "UNDOABLE_HEADS",
    "PlexArtistRepairEvent",
    "PlexArtistRepairEventStore",
    "PlexArtistRepairOperation",
    "fold_operation",
]
