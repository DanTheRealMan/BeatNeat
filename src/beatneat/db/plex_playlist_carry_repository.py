"""Append-only journal of Plex playlist entries carried to a moved file's successor (0.7.45).

One carry per captured playlist entry: ``CAPTURED`` is written before the file is renamed,
replaced or removed and holds the entry's playlist, position, entry id, item and neighbours;
``RETARGETED`` names (or changes) the successor file; ``CARRIED`` records how the successor's Plex
item took the entry's place; ``FAILED`` a retryable failure; ``ABANDONED`` a file that did not
move or a carry a reviewer dismissed. The legal transitions are enforced here and by the
``plex_playlist_carry_events_insert_guard`` trigger of migration
``0062_plex_playlist_carry_events``, which must agree with :data:`TRANSITIONS`.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final, Literal, cast

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from beatneat.domain.plex_playlist_carry import PlaylistMembership

type PlexPlaylistCarryEventType = Literal[
    "CAPTURED", "RETARGETED", "CARRIED", "FAILED", "ABANDONED"
]

EVENT_TYPES: Final[frozenset[str]] = frozenset(
    {"CAPTURED", "RETARGETED", "CARRIED", "FAILED", "ABANDONED"}
)
TRANSITIONS: Final[frozenset[tuple[str, str]]] = frozenset(
    {
        ("CAPTURED", "RETARGETED"),
        ("CAPTURED", "CARRIED"),
        ("CAPTURED", "FAILED"),
        ("CAPTURED", "ABANDONED"),
        ("RETARGETED", "RETARGETED"),
        ("RETARGETED", "CARRIED"),
        ("RETARGETED", "FAILED"),
        ("RETARGETED", "ABANDONED"),
        ("FAILED", "FAILED"),
        ("FAILED", "RETARGETED"),
        ("FAILED", "CARRIED"),
        ("FAILED", "ABANDONED"),
    }
)
TERMINAL_EVENTS: Final[frozenset[str]] = frozenset({"CARRIED", "ABANDONED"})
OPEN_EVENTS: Final[frozenset[str]] = EVENT_TYPES - TERMINAL_EVENTS
_MAXIMUM_MESSAGE_CHARS: Final = 4096
_MAXIMUM_PAYLOAD_BYTES: Final = 65_536
_MAXIMUM_PATH_CHARS: Final = 4096


@dataclass(frozen=True, slots=True)
class PlexPlaylistCarryEvent:
    sequence: int
    carry_id: str
    event_index: int
    event_type: PlexPlaylistCarryEventType
    source_path: str
    successor_path: str | None
    playlist_key: str
    message: str
    details: dict[str, Any]
    occurred_at: datetime


@dataclass(frozen=True, slots=True)
class NewPlexPlaylistCarryEvent:
    """One event to append; ``successor_path`` ``None`` keeps the carry's current successor."""

    carry_id: str
    event_type: PlexPlaylistCarryEventType
    message: str
    source_path: str | None = None
    playlist_key: str | None = None
    successor_path: str | None = None
    details: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class PlexPlaylistCarry:
    """The current state of one carried entry, folded from its events."""

    carry_id: str
    state: PlexPlaylistCarryEventType
    source_path: str
    successor_path: str | None
    playlist_key: str
    membership: PlaylistMembership
    operation_kind: str | None
    message: str
    captured_at: datetime
    updated_at: datetime
    attempts: int
    outcome: dict[str, Any]
    event_count: int
    # 0.9.10: the run it belongs to; whether a restored song takes its own place again, and whether
    # its kept copy stands there until then.
    batch_id: str | None = None
    restored: bool = False
    replaces: bool = False
    restored_file: dict[str, Any] | None = None

    @property
    def open(self) -> bool:
        return self.state in OPEN_EVENTS

    def document(self) -> dict[str, Any]:
        return {
            "carry_id": self.carry_id,
            "state": self.state,
            "source_path": self.source_path,
            "successor_path": self.successor_path,
            "operation_kind": self.operation_kind,
            "message": self.message,
            "captured_at": self.captured_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "attempts": self.attempts,
            "outcome": self.outcome,
            "event_count": self.event_count,
            **self.membership.document(),
        }


class PlexPlaylistCarryStore:
    """Persist and read the carry journal; every transition is validated before insert."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def append_many(
        self, events: Sequence[NewPlexPlaylistCarryEvent], *, occurred_at: datetime | None = None
    ) -> tuple[PlexPlaylistCarryEvent, ...]:
        """Append several events in one transaction; all are written or none."""

        timestamp = (occurred_at or datetime.now(UTC)).astimezone(UTC)
        written: list[PlexPlaylistCarryEvent] = []
        with self._session_factory.begin() as session:
            for event in events:
                written.append(self._append(session, event, timestamp))
        return tuple(written)

    def append(
        self, event: NewPlexPlaylistCarryEvent, *, occurred_at: datetime | None = None
    ) -> PlexPlaylistCarryEvent:
        (written,) = self.append_many((event,), occurred_at=occurred_at)
        return written

    def _append(
        self, session: Session, event: NewPlexPlaylistCarryEvent, timestamp: datetime
    ) -> PlexPlaylistCarryEvent:
        _validate_carry_id(event.carry_id)
        if event.event_type not in EVENT_TYPES:
            raise ValueError(f"Unknown Plex playlist carry event: {event.event_type!r}.")
        bounded = " ".join(event.message.split())[:_MAXIMUM_MESSAGE_CHARS] or event.event_type
        payload: dict[str, Any] = {"message": bounded}
        if event.details:
            payload["details"] = event.details
        document = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        if len(document.encode("utf-8")) > _MAXIMUM_PAYLOAD_BYTES:
            raise ValueError("A Plex playlist carry event exceeds 64 KB.")
        previous = (
            session.execute(
                text(
                    "SELECT event_index, event_type, source_path, successor_path, playlist_key "
                    "FROM plex_playlist_carry_events WHERE carry_id = :carry_id "
                    "ORDER BY event_index DESC LIMIT 1"
                ),
                {"carry_id": event.carry_id},
            )
            .mappings()
            .first()
        )
        if previous is None:
            if event.event_type != "CAPTURED":
                raise ValueError("A Plex playlist carry must begin with CAPTURED.")
            if not event.source_path or not event.playlist_key:
                raise ValueError("A captured Plex playlist entry needs its source and playlist.")
            source_path, playlist_key = event.source_path, event.playlist_key
            successor_path = event.successor_path
            event_index = 1
        else:
            if (str(previous["event_type"]), event.event_type) not in TRANSITIONS:
                raise ValueError(
                    "Illegal Plex playlist carry transition: "
                    f"{previous['event_type']!r} -> {event.event_type!r}."
                )
            source_path = str(previous["source_path"])
            playlist_key = str(previous["playlist_key"])
            if (event.source_path not in (None, source_path)) or (
                event.playlist_key not in (None, playlist_key)
            ):
                raise ValueError("A Plex playlist carry's source and playlist cannot change.")
            successor_path = event.successor_path or cast(str | None, previous["successor_path"])
            event_index = int(previous["event_index"]) + 1
        if event.event_type == "RETARGETED" and not event.successor_path:
            raise ValueError("A retargeted Plex playlist carry needs its successor path.")
        if event.event_type == "CARRIED" and not successor_path:
            raise ValueError("A carried Plex playlist entry needs its successor path.")
        for path in (source_path, successor_path):
            if path is not None and not 1 <= len(path) <= _MAXIMUM_PATH_CHARS:
                raise ValueError("A Plex playlist carry path is empty or too long.")
        result = session.execute(
            text(
                "INSERT INTO plex_playlist_carry_events (carry_id, event_index, event_type, "
                "source_path, successor_path, playlist_key, payload_document, occurred_at) "
                "VALUES (:carry_id, :event_index, :event_type, :source_path, :successor_path, "
                ":playlist_key, :payload, :occurred_at) RETURNING sequence"
            ),
            {
                "carry_id": event.carry_id,
                "event_index": event_index,
                "event_type": event.event_type,
                "source_path": source_path,
                "successor_path": successor_path,
                "playlist_key": playlist_key,
                "payload": document,
                "occurred_at": timestamp,
            },
        )
        sequence = int(result.scalar_one())
        if event.details and {"place", "page", "pages"} & event.details.keys():
            # Verify every part before committing the batch and releasing the Plex request.
            saved = session.scalar(
                text(
                    "SELECT payload_document FROM plex_playlist_carry_events "
                    "WHERE sequence=:sequence AND carry_id=:carry AND playlist_key=:playlist"
                ),
                {"sequence": sequence, "carry": event.carry_id, "playlist": playlist_key},
            )
            if saved != document:
                raise ValueError("The saved playlist is incomplete.")
        return PlexPlaylistCarryEvent(
            sequence=sequence,
            carry_id=event.carry_id,
            event_index=event_index,
            event_type=event.event_type,
            source_path=source_path,
            successor_path=successor_path,
            playlist_key=playlist_key,
            message=cast(str, payload["message"]),
            details=cast(dict[str, Any], payload.get("details") or {}),
            occurred_at=timestamp,
        )

    def events(self, carry_id: str) -> tuple[PlexPlaylistCarryEvent, ...]:
        _validate_carry_id(carry_id)
        with self._session_factory() as session:
            rows = (
                session.execute(
                    text(
                        "SELECT * FROM plex_playlist_carry_events WHERE carry_id = :carry_id "
                        "ORDER BY event_index"
                    ),
                    {"carry_id": carry_id},
                )
                .mappings()
                .all()
            )
        return tuple(_event(row) for row in rows)

    def carry(self, carry_id: str) -> PlexPlaylistCarry | None:
        events = self.events(carry_id)
        return fold_carry(events) if events else None

    def open_carries(self, playlist_key: str | None = None) -> tuple[PlexPlaylistCarry, ...]:
        """Every carry whose latest event is CAPTURED, RETARGETED or FAILED, oldest first.
        ``playlist_key``: only those of one playlist."""

        return self._carries_with_heads(OPEN_EVENTS, limit=None, playlist_key=playlist_key)

    def captured(
        self, *, sources: Iterable[str] = (), batch_id: str | None = None
    ) -> tuple[PlexPlaylistCarry, ...]:
        """0.9.10: every carry recorded for one of these files, or in this run, oldest first."""

        where, parameters = (
            (
                "lower(source_path) IN (SELECT lower(value) FROM json_each(:value))",
                {"value": json.dumps(list(sources))},
            )
            if batch_id is None
            else (
                "json_extract(payload_document, '$.details.batch_id') = :value",
                {"value": batch_id},
            )
        )
        with self._session_factory() as session:
            identifiers = [
                str(row[0])
                for row in session.execute(
                    text(
                        "SELECT carry_id FROM plex_playlist_carry_events "
                        f"WHERE event_type = 'CAPTURED' AND {where} "  # nosec B608
                        "ORDER BY sequence"
                    ),
                    parameters,
                )
            ]
        return self.carries(identifiers)

    def replacements(self, playlist_key: str) -> tuple[PlexPlaylistCarry, ...]:
        """All completed steps in one playlist, in the order they took effect."""

        with self._session_factory() as session:
            ids = session.scalars(
                text(
                    "SELECT carry_id FROM plex_playlist_carry_events "
                    "WHERE playlist_key = :key AND event_type = 'CARRIED' ORDER BY sequence"
                ),
                {"key": playlist_key},
            ).all()
        return self.carries(ids)

    def list_recent(
        self, *, limit: int = 200, states: Iterable[str] | None = None
    ) -> tuple[PlexPlaylistCarry, ...]:
        """The most recently changed carries (in ``states`` when given), newest first."""

        if not 1 <= limit <= 5000:
            raise ValueError("Plex playlist carry history limit must be between 1 and 5000.")
        wanted = frozenset(states) if states is not None else EVENT_TYPES
        if not wanted or not wanted <= EVENT_TYPES:
            raise ValueError("Unknown Plex playlist carry state.")
        carries = self._carries_with_heads(wanted, limit=limit, newest_first=True)
        return carries

    def _carries_with_heads(
        self,
        heads: Iterable[str],
        *,
        limit: int | None,
        newest_first: bool = False,
        playlist_key: str | None = None,
    ) -> tuple[PlexPlaylistCarry, ...]:
        placeholders = ",".join(f"'{head}'" for head in sorted(heads) if head in EVENT_TYPES)
        order = "DESC" if newest_first else "ASC"
        bound = "LIMIT :limit" if limit is not None else ""
        only = "head.playlist_key = :playlist_key AND " if playlist_key is not None else ""
        with self._session_factory() as session:
            identifiers = [
                str(row[0])
                for row in session.execute(
                    text(
                        "SELECT head.carry_id FROM plex_playlist_carry_events head "
                        f"WHERE {only}head.event_index = (SELECT MAX(event_index) FROM "
                        "plex_playlist_carry_events other WHERE other.carry_id = head.carry_id) "
                        f"AND head.event_type IN ({placeholders}) "  # nosec B608
                        f"ORDER BY head.sequence {order} {bound}"
                    ),
                    {
                        **({} if limit is None else {"limit": limit}),
                        **({} if playlist_key is None else {"playlist_key": playlist_key}),
                    },
                ).all()
            ]
        return self.carries(identifiers)

    def carries(self, identifiers: Sequence[str]) -> tuple[PlexPlaylistCarry, ...]:
        """These carries, in this order; one that is not in the journal is left out."""

        if not identifiers:
            return ()
        with self._session_factory() as session:
            rows = (
                session.execute(
                    text(
                        "SELECT * FROM plex_playlist_carry_events WHERE carry_id IN "
                        "(SELECT value FROM json_each(:ids)) ORDER BY carry_id, event_index"
                    ),
                    {"ids": json.dumps(identifiers)},
                )
                .mappings()
                .all()
            )
        grouped: dict[str, list[PlexPlaylistCarryEvent]] = {}
        for row in rows:
            event = _event(row)
            grouped.setdefault(event.carry_id, []).append(event)
        return tuple(
            fold_carry(tuple(grouped[identifier]))
            for identifier in identifiers
            if identifier in grouped
        )


def checkpoint(
    carry_id: str, message: str, place: dict[str, Any]
) -> list[NewPlexPlaylistCarryEvent]:
    """One atomic append, including for playlists larger than an event's 64 KiB limit."""

    def part(details: dict[str, Any]) -> NewPlexPlaylistCarryEvent:
        return NewPlexPlaylistCarryEvent(carry_id, "FAILED", message, details=details)

    data = json.dumps(place, separators=(",", ":"))
    if len(data) < 55_000:
        return [part({"place": dict(place)})]
    pages = [part({"page": data[i : i + 28_000]}) for i in range(0, len(data), 28_000)]
    return [
        *pages,
        part({"pages": len(pages), "digest": hashlib.sha256(data.encode()).hexdigest()}),
    ]


def fold_carry(events: tuple[PlexPlaylistCarryEvent, ...]) -> PlexPlaylistCarry:
    """Summarize a carry's events (oldest first) into its current state."""

    first = events[0]
    head = events[-1]
    details = first.details
    membership = details.get("membership")
    if not isinstance(membership, dict):
        raise ValueError("A captured Plex playlist carry lacks its membership.")
    outcome = head.details if head.event_type in {"CARRIED", "FAILED"} else {}
    if head.details.get("undo_order"):
        outcome = head.details
    if head.event_type in OPEN_EVENTS or outcome.get("undo_order"):
        for index in range(len(events) - 1, -1, -1):
            event = events[index]
            if "pages" in event.details:
                count = event.details["pages"]
                data = "".join(e.details["page"] for e in events[index - count : index])
                if hashlib.sha256(data.encode()).hexdigest() != event.details["digest"]:
                    raise ValueError("The saved playlist is incomplete.")
                outcome = {**outcome, "place": json.loads(data)}
                break
            if "place" in event.details:
                outcome = {**outcome, "place": event.details["place"]}
                break
    return PlexPlaylistCarry(
        carry_id=first.carry_id,
        state=head.event_type,
        source_path=first.source_path,
        successor_path=head.successor_path,
        playlist_key=first.playlist_key,
        membership=membership_from_document(membership),
        operation_kind=_optional_text(details.get("operation_kind")),
        message=head.message,
        captured_at=first.occurred_at,
        updated_at=head.occurred_at,
        attempts=sum(event.event_type == "FAILED" for event in events),
        outcome=outcome,
        event_count=len(events),
        batch_id=_optional_text(details.get("batch_id")),
        restored=details.get("restored") is True,
        replaces=details.get("replaces") is True,
        restored_file=details.get("restored_file"),
    )


def membership_from_document(document: dict[str, Any]) -> PlaylistMembership:
    def ids(value: object) -> tuple[int, ...]:
        if not isinstance(value, list):
            return ()
        return tuple(item for item in value if isinstance(item, int) and not isinstance(item, bool))

    entry_id = document.get("playlist_item_id")
    position = document.get("position")
    if not isinstance(entry_id, int) or not isinstance(position, int):
        raise ValueError("A captured Plex playlist membership is incomplete.")
    return PlaylistMembership(
        playlist_key=str(document.get("playlist_key", "")),
        playlist_title=str(document.get("playlist_title", "")),
        playlist_item_id=entry_id,
        position=position,
        rating_key=str(document.get("rating_key", "")),
        guid=_optional_text(document.get("guid")),
        before_item_ids=ids(document.get("before_item_ids")),
        after_item_ids=ids(document.get("after_item_ids")),
    )


def _event(row: Any) -> PlexPlaylistCarryEvent:
    payload = json.loads(str(row["payload_document"]))
    occurred = row["occurred_at"]
    if isinstance(occurred, str):
        occurred = datetime.fromisoformat(occurred)
    if isinstance(occurred, datetime) and occurred.tzinfo is None:
        occurred = occurred.replace(tzinfo=UTC)
    successor = row["successor_path"]
    return PlexPlaylistCarryEvent(
        sequence=int(row["sequence"]),
        carry_id=str(row["carry_id"]),
        event_index=int(row["event_index"]),
        event_type=cast(PlexPlaylistCarryEventType, str(row["event_type"])),
        source_path=str(row["source_path"]),
        successor_path=str(successor) if successor is not None else None,
        playlist_key=str(row["playlist_key"]),
        message=str(payload.get("message", "")),
        details=cast(dict[str, Any], payload.get("details") or {}),
        occurred_at=cast(datetime, occurred),
    )


def _optional_text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _validate_carry_id(carry_id: str) -> None:
    if len(carry_id) != 32 or any(character not in "0123456789abcdef" for character in carry_id):
        raise ValueError("Plex playlist carry IDs are 32 lowercase hex characters.")


__all__ = [
    "EVENT_TYPES",
    "OPEN_EVENTS",
    "TERMINAL_EVENTS",
    "TRANSITIONS",
    "NewPlexPlaylistCarryEvent",
    "PlexPlaylistCarry",
    "PlexPlaylistCarryEvent",
    "PlexPlaylistCarryEventType",
    "PlexPlaylistCarryStore",
    "fold_carry",
    "membership_from_document",
]
