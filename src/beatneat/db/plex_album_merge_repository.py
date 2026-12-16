"""Append-only journal of Plex duplicate-album merges (0.7.44).

One operation per consolidated group: ``STARTED`` is written before the Plex merge request and
carries everything a later split or a manual repair needs (the primary, every duplicate container
with its title, year, guid, added date, album-level play count and rating, its folders and its
exact track rating keys); ``MERGED`` follows Plex's acceptance; ``VERIFIED`` or ``UNVERIFIED``
records the verification; ``FAILED`` a refused request. The legal transitions are enforced here
and by the ``plex_album_merge_events_insert_guard`` trigger of migration
``0061_plex_album_merge_events``, which must agree with :data:`TRANSITIONS`.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final, Literal, cast

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session, sessionmaker

type PlexAlbumMergeEventType = Literal["STARTED", "MERGED", "VERIFIED", "UNVERIFIED", "FAILED"]

EVENT_TYPES: Final[frozenset[str]] = frozenset(
    {"STARTED", "MERGED", "VERIFIED", "UNVERIFIED", "FAILED"}
)
FIRST_EVENTS: Final[frozenset[str]] = frozenset({"STARTED"})
TRANSITIONS: Final[frozenset[tuple[str, str]]] = frozenset(
    {
        ("STARTED", "MERGED"),
        ("STARTED", "FAILED"),
        ("MERGED", "VERIFIED"),
        ("MERGED", "UNVERIFIED"),
    }
)
TERMINAL_EVENTS: Final[frozenset[str]] = frozenset({"VERIFIED", "UNVERIFIED", "FAILED"})
# Heads a stopped process can leave: the outcome in Plex is unknown until the group is audited.
INTERRUPTED_HEADS: Final[frozenset[str]] = frozenset({"STARTED", "MERGED"})
_MAXIMUM_MESSAGE_CHARS: Final = 4096
_MAXIMUM_PAYLOAD_BYTES: Final = 262_144


@dataclass(frozen=True, slots=True)
class PlexAlbumMergeEvent:
    sequence: int
    operation_id: str
    event_index: int
    event_type: PlexAlbumMergeEventType
    group_id: str
    message: str
    details: dict[str, Any]
    occurred_at: datetime


@dataclass(frozen=True, slots=True)
class PlexAlbumMergeOperation:
    """The current state of one group's merge, folded from its events."""

    operation_id: str
    group_id: str
    state: PlexAlbumMergeEventType
    message: str
    started_at: datetime
    updated_at: datetime
    batch_id: str | None
    artist: str | None
    title: str | None
    primary_rating_key: str | None
    duplicate_rating_keys: tuple[str, ...]
    containers: tuple[dict[str, Any], ...]
    expected_track_count: int | None
    interrupted: bool
    event_count: int
    # 0.7.49: who merged (``plex.album_duplicates.consolidate`` when absent, ``plex.sync`` or
    # ``library.artist_names.unify`` for a split repaired right after a sync) and, for a
    # same-folder split, its folder.
    origin: str | None = None
    folder: str | None = None

    def document(self) -> dict[str, Any]:
        return {
            "operation_id": self.operation_id,
            "group_id": self.group_id,
            "state": self.state,
            "message": self.message,
            "started_at": self.started_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "batch_id": self.batch_id,
            "artist": self.artist,
            "title": self.title,
            "primary_rating_key": self.primary_rating_key,
            "duplicate_rating_keys": list(self.duplicate_rating_keys),
            "containers": list(self.containers),
            "expected_track_count": self.expected_track_count,
            "interrupted": self.interrupted,
            "event_count": self.event_count,
            "origin": self.origin or "plex.album_duplicates.consolidate",
            "folder": self.folder,
            "undo_available": False,
        }


class PlexAlbumMergeEventStore:
    """Persist and read the merge journal; every transition is validated before insert."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def append(
        self,
        *,
        operation_id: str,
        event_type: PlexAlbumMergeEventType,
        group_id: str,
        message: str,
        details: dict[str, Any] | None = None,
        occurred_at: datetime | None = None,
    ) -> PlexAlbumMergeEvent:
        _validate_operation_id(operation_id)
        if event_type not in EVENT_TYPES:
            raise ValueError(f"Unknown Plex album merge event: {event_type!r}.")
        if not 3 <= len(group_id) <= 1100:
            raise ValueError("A Plex album merge event needs its group id.")
        bounded = " ".join(message.split())[:_MAXIMUM_MESSAGE_CHARS] or event_type.title()
        payload: dict[str, Any] = {"message": bounded}
        if details:
            payload["details"] = details
        document = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        if len(document.encode("utf-8")) > _MAXIMUM_PAYLOAD_BYTES:
            raise ValueError(
                "A Plex album merge journal event exceeds 256 KB; the merge was not started."
            )
        timestamp = (occurred_at or datetime.now(UTC)).astimezone(UTC)
        with self._session_factory.begin() as session:
            previous = (
                session.execute(
                    text(
                        "SELECT event_index, event_type, group_id FROM plex_album_merge_events "
                        "WHERE operation_id = :operation_id ORDER BY event_index DESC LIMIT 1"
                    ),
                    {"operation_id": operation_id},
                )
                .mappings()
                .first()
            )
            if previous is None:
                if event_type not in FIRST_EVENTS:
                    raise ValueError("A Plex album merge must begin with STARTED.")
                event_index = 1
            else:
                if (str(previous["event_type"]), event_type) not in TRANSITIONS:
                    raise ValueError(
                        "Illegal Plex album merge transition: "
                        f"{previous['event_type']!r} -> {event_type!r}."
                    )
                if str(previous["group_id"]) != group_id:
                    raise ValueError("A Plex album merge's group cannot change.")
                event_index = int(previous["event_index"]) + 1
            result = session.execute(
                text(
                    "INSERT INTO plex_album_merge_events (operation_id, event_index, event_type, "
                    "group_id, payload_document, occurred_at) VALUES (:operation_id, "
                    ":event_index, :event_type, :group_id, :payload, :occurred_at) "
                    "RETURNING sequence"
                ),
                {
                    "operation_id": operation_id,
                    "event_index": event_index,
                    "event_type": event_type,
                    "group_id": group_id,
                    "payload": document,
                    "occurred_at": timestamp,
                },
            )
            sequence = int(result.scalar_one())
        return PlexAlbumMergeEvent(
            sequence=sequence,
            operation_id=operation_id,
            event_index=event_index,
            event_type=event_type,
            group_id=group_id,
            message=cast(str, payload["message"]),
            details=cast(dict[str, Any], payload.get("details") or {}),
            occurred_at=timestamp,
        )

    def events(self, operation_id: str) -> tuple[PlexAlbumMergeEvent, ...]:
        _validate_operation_id(operation_id)
        with self._session_factory() as session:
            rows = (
                session.execute(
                    text(
                        "SELECT * FROM plex_album_merge_events "
                        "WHERE operation_id = :operation_id ORDER BY event_index"
                    ),
                    {"operation_id": operation_id},
                )
                .mappings()
                .all()
            )
        return tuple(_event(row) for row in rows)

    def events_of(self, operation_ids: Sequence[str]) -> dict[str, tuple[PlexAlbumMergeEvent, ...]]:
        """Each of these operations' events, oldest first, in one session."""

        grouped: dict[str, list[PlexAlbumMergeEvent]] = {}
        statement = text(
            "SELECT * FROM plex_album_merge_events WHERE operation_id IN :operations "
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

    def operation(self, operation_id: str) -> PlexAlbumMergeOperation | None:
        events = self.events(operation_id)
        return fold_operation(events) if events else None

    def list_recent(
        self, *, limit: int = 100, group_id: str | None = None
    ) -> tuple[PlexAlbumMergeOperation, ...]:
        """The most recently changed operations (of one group, when given), newest first."""

        if not 1 <= limit <= 1000:
            raise ValueError("Plex album merge history limit must be between 1 and 1000.")
        where = "WHERE group_id = :group_id " if group_id is not None else ""
        with self._session_factory() as session:
            identifiers = [
                str(row[0])
                for row in session.execute(
                    text(
                        "SELECT operation_id FROM plex_album_merge_events "  # nosec B608
                        f"{where}GROUP BY operation_id ORDER BY MAX(sequence) DESC LIMIT :limit"
                    ),
                    {"limit": limit, "group_id": group_id},
                ).all()
            ]
        # 0.8.9: every operation's events in one read, not one read per operation (Activity
        # lists the newest 200 of several journals; one query each took seconds).
        events = self.events_of(identifiers)
        return tuple(
            fold_operation(events[identifier]) for identifier in identifiers if identifier in events
        )

    def interrupted_operation_ids(self) -> tuple[str, ...]:
        """Operations whose latest event is STARTED or MERGED (a stopped process)."""

        placeholders = ",".join(f"'{event_type}'" for event_type in sorted(INTERRUPTED_HEADS))
        with self._session_factory() as session:
            rows = session.execute(
                text(
                    "SELECT head.operation_id FROM plex_album_merge_events head "
                    "WHERE head.event_index = (SELECT MAX(event_index) FROM "
                    "plex_album_merge_events other WHERE other.operation_id = "
                    f"head.operation_id) AND head.event_type IN ({placeholders}) "  # nosec B608
                    "ORDER BY head.sequence"
                )
            ).all()
        return tuple(str(row[0]) for row in rows)


def fold_operation(events: tuple[PlexAlbumMergeEvent, ...]) -> PlexAlbumMergeOperation:
    """Summarize an operation's events (oldest first) into its current state."""

    first = events[0]
    head = events[-1]
    details = first.details
    duplicates = details.get("duplicate_rating_keys")
    containers = details.get("containers")
    expected = details.get("expected_track_count")
    return PlexAlbumMergeOperation(
        operation_id=first.operation_id,
        group_id=first.group_id,
        state=head.event_type,
        message=head.message,
        started_at=first.occurred_at,
        updated_at=head.occurred_at,
        batch_id=_optional_text(details.get("batch_id")),
        artist=_optional_text(details.get("artist")),
        title=_optional_text(details.get("title")),
        primary_rating_key=_optional_text(details.get("primary_rating_key")),
        duplicate_rating_keys=tuple(str(value) for value in duplicates)
        if isinstance(duplicates, list)
        else (),
        containers=tuple(item for item in containers if isinstance(item, dict))
        if isinstance(containers, list)
        else (),
        expected_track_count=expected if isinstance(expected, int) else None,
        interrupted=head.event_type in INTERRUPTED_HEADS,
        event_count=len(events),
        origin=_optional_text(details.get("origin")),
        folder=_optional_text(details.get("folder")),
    )


def _event(row: Any) -> PlexAlbumMergeEvent:
    payload = json.loads(str(row["payload_document"]))
    occurred = row["occurred_at"]
    if isinstance(occurred, str):
        occurred = datetime.fromisoformat(occurred)
    if isinstance(occurred, datetime) and occurred.tzinfo is None:
        occurred = occurred.replace(tzinfo=UTC)
    return PlexAlbumMergeEvent(
        sequence=int(row["sequence"]),
        operation_id=str(row["operation_id"]),
        event_index=int(row["event_index"]),
        event_type=cast(PlexAlbumMergeEventType, str(row["event_type"])),
        group_id=str(row["group_id"]),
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
        raise ValueError("Plex album merge operation IDs are 32 lowercase hex characters.")


__all__ = [
    "EVENT_TYPES",
    "FIRST_EVENTS",
    "INTERRUPTED_HEADS",
    "TERMINAL_EVENTS",
    "TRANSITIONS",
    "PlexAlbumMergeEvent",
    "PlexAlbumMergeEventStore",
    "PlexAlbumMergeOperation",
    "fold_operation",
]
