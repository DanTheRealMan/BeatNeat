"""Append-only journal of lossless WAV/SHN to FLAC conversions (0.7.42).

Each conversion is one operation: a durable intent (``STARTED``) is written before any file is
created, every filesystem checkpoint follows as its own event, and the operation ends in
``COMPLETED`` (Undo available), ``FAILED`` or ``BLOCKED``. Undo appends to the same operation
(``UNDO_STARTED`` ... ``UNDONE``). The legal transitions below are enforced twice: here, and by
the ``lossless_conversion_events_insert_guard`` trigger of migration
``0058_lossless_conversion_events``, which must agree with :data:`TRANSITIONS`.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal, cast

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.playlists_left import (
    PLAYLISTS_LEFT,
    PlaylistLeft,
    playlists_left_from,
)
from beatneat.db.repositories import InventoryRepository

if TYPE_CHECKING:
    from beatneat.application.playlist_file_transactions import PlaylistSwaps, WithJournal
    from beatneat.application.playlist_file_updates import PlaylistEdit

type LosslessConversionEventType = Literal[
    "STARTED",
    "BLOCKED",
    "VERIFIED",
    "PROMOTED",
    "ORIGINAL_RECOVERY_INTENT",
    "ORIGINAL_RECOVERED",
    "COMPLETED",
    "FAILED",
    "UNDO_STARTED",
    "ORIGINAL_RESTORED",
    "FLAC_RECOVERED",
    "UNDONE",
    "UNDO_FAILED",
]

EVENT_TYPES: Final[frozenset[str]] = frozenset(
    {
        "STARTED",
        "BLOCKED",
        "VERIFIED",
        "PROMOTED",
        "ORIGINAL_RECOVERY_INTENT",
        "ORIGINAL_RECOVERED",
        "COMPLETED",
        "FAILED",
        "UNDO_STARTED",
        "ORIGINAL_RESTORED",
        "FLAC_RECOVERED",
        "UNDONE",
        "UNDO_FAILED",
    }
)
FIRST_EVENTS: Final[frozenset[str]] = frozenset({"STARTED", "BLOCKED"})
TRANSITIONS: Final[frozenset[tuple[str, str]]] = frozenset(
    {
        ("STARTED", "VERIFIED"),
        ("STARTED", "FAILED"),
        ("VERIFIED", "PROMOTED"),
        ("VERIFIED", "FAILED"),
        ("PROMOTED", "ORIGINAL_RECOVERY_INTENT"),
        ("PROMOTED", "COMPLETED"),
        ("ORIGINAL_RECOVERY_INTENT", "ORIGINAL_RECOVERED"),
        ("ORIGINAL_RECOVERY_INTENT", "COMPLETED"),
        ("ORIGINAL_RECOVERED", "COMPLETED"),
        ("COMPLETED", "UNDO_STARTED"),
        ("UNDO_STARTED", "ORIGINAL_RESTORED"),
        ("UNDO_STARTED", "FLAC_RECOVERED"),
        ("UNDO_STARTED", "UNDO_FAILED"),
        ("ORIGINAL_RESTORED", "FLAC_RECOVERED"),
        ("ORIGINAL_RESTORED", "UNDO_FAILED"),
        ("FLAC_RECOVERED", "UNDONE"),
        ("UNDO_FAILED", "UNDO_STARTED"),
    }
)
# Heads that need startup recovery: the process stopped between two checkpoints.
INTERRUPTED_HEADS: Final[frozenset[str]] = frozenset(
    {
        "STARTED",
        "VERIFIED",
        "PROMOTED",
        "ORIGINAL_RECOVERY_INTENT",
        "ORIGINAL_RECOVERED",
        "UNDO_STARTED",
        "ORIGINAL_RESTORED",
        "FLAC_RECOVERED",
    }
)
# 0.9.10: each conversion and each Undo that began has one end. With hundreds of thousands of them,
# this count says at once that none is open.
_OPEN_CONVERSIONS: Final = text(
    "SELECT sum(CASE WHEN event_type IN ('STARTED', 'UNDO_STARTED') THEN 1 ELSE -1 END) "
    "FROM lossless_conversion_events WHERE event_type IN "
    "('STARTED', 'COMPLETED', 'FAILED', 'UNDO_STARTED', 'UNDONE', 'UNDO_FAILED')"
)
_MAXIMUM_MESSAGE_CHARS = 4096
_MAXIMUM_PAYLOAD_BYTES = 65_536


@dataclass(frozen=True, slots=True)
class LosslessConversionEvent:
    sequence: int
    operation_id: str
    event_index: int
    event_type: LosslessConversionEventType
    source_path: str
    message: str
    details: dict[str, Any]
    occurred_at: datetime


@dataclass(frozen=True, slots=True)
class LosslessConversionOperation:
    """The current state of one conversion, folded from its events."""

    operation_id: str
    source_path: str
    state: LosslessConversionEventType
    message: str
    started_at: datetime
    updated_at: datetime
    target_path: str | None
    outcome: str | None
    original_replaced: bool
    original_recovery_path: str | None
    flac_recovery_path: str | None
    undo_available: bool
    event_count: int
    # 0.9.10: the playlists that its Undo left as they are.
    playlists_left: tuple[PlaylistLeft, ...] = ()


class LosslessConversionEventStore:
    """Persist and read the conversion journal; every transition is validated before insert."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    @property
    def session_factory(self) -> sessionmaker[Session]:
        return self._session_factory

    def append(
        self,
        *,
        operation_id: str,
        event_type: LosslessConversionEventType,
        source_path: Path | str,
        message: str,
        details: dict[str, Any] | None = None,
        occurred_at: datetime | None = None,
        verified_file: tuple[Path, int, int] | None = None,
        evidence: object = None,
        playlist_checkpoint: PlaylistSwaps | None = None,
    ) -> LosslessConversionEvent:
        """``verified_file``: a file that the step put at its place, with its size and time.
        ``evidence`` (0.9.10): it is the exact original, and this is what the Library knew of it."""

        _validate_operation_id(operation_id)
        if event_type not in EVENT_TYPES:
            raise ValueError(f"Unknown lossless conversion event: {event_type!r}.")
        source = str(source_path)
        if not 1 <= len(source) <= 32767:
            raise ValueError("A lossless conversion event needs its source path.")
        bounded = " ".join(message.split())[:_MAXIMUM_MESSAGE_CHARS] or event_type.title()
        payload: dict[str, Any] = {"message": bounded}
        if details:
            payload["details"] = details
        document = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        if len(document.encode("utf-8")) > _MAXIMUM_PAYLOAD_BYTES:
            if playlist_checkpoint is not None or (details and "playlist_source_sha256" in details):
                raise ValueError("Lossless conversion playlist evidence exceeds its review limit.")
            payload["details"] = {"truncated": True}
            document = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        timestamp = (occurred_at or datetime.now(UTC)).astimezone(UTC)
        with self._session_factory.begin() as session:
            previous = (
                session.execute(
                    text(
                        "SELECT event_index, event_type, source_path "
                        "FROM lossless_conversion_events WHERE operation_id = :operation_id "
                        "ORDER BY event_index DESC LIMIT 1"
                    ),
                    {"operation_id": operation_id},
                )
                .mappings()
                .first()
            )
            if previous is None:
                if event_type not in FIRST_EVENTS:
                    raise ValueError("A lossless conversion must begin with STARTED or BLOCKED.")
                event_index = 1
            else:
                if (str(previous["event_type"]), event_type) not in TRANSITIONS:
                    raise ValueError(
                        "Illegal lossless conversion transition: "
                        f"{previous['event_type']!r} -> {event_type!r}."
                    )
                if str(previous["source_path"]) != source:
                    raise ValueError("A lossless conversion's source path cannot change.")
                event_index = int(previous["event_index"]) + 1
            result = session.execute(
                text(
                    "INSERT INTO lossless_conversion_events (operation_id, event_index, "
                    "event_type, source_path, payload_document, occurred_at) VALUES "
                    "(:operation_id, :event_index, :event_type, :source_path, :payload, "
                    ":occurred_at) RETURNING sequence"
                ),
                {
                    "operation_id": operation_id,
                    "event_index": event_index,
                    "event_type": event_type,
                    "source_path": source,
                    "payload": document,
                    "occurred_at": timestamp,
                },
            )
            sequence = int(result.scalar_one())
            if verified_file is not None:
                path, size, modified = verified_file
                inventory = InventoryRepository(session)
                if evidence is None:
                    inventory.project_verified_scan_identity(
                        path=path, size_bytes=size, modified_time_ns=modified
                    )
                else:
                    inventory.project_restored_file(
                        path=path, size_bytes=size, modified_time_ns=modified, evidence=evidence
                    )
            if playlist_checkpoint is not None:
                from beatneat.db.format_conversion_repository import (
                    conversion_playlist_document,
                    forget_undo_copies,
                    validate_conversion_playlist_evidence,
                )

                initial = session.execute(
                    text(
                        "SELECT json_extract(payload_document, '$.details') "
                        "FROM lossless_conversion_events "
                        "WHERE operation_id = :id AND event_index = 1"
                    ),
                    {"id": operation_id},
                ).scalar_one()
                started = json.loads(initial)
                evidence = conversion_playlist_document(playlist_checkpoint, operation_id)
                validate_conversion_playlist_evidence(
                    operation_id,
                    event_type,
                    source,
                    started["target_path"],
                    started["recovery_directory"],
                    evidence,
                )
                session.execute(
                    text(
                        "INSERT INTO lossless_conversion_playlist_checkpoints "
                        "(lossless_event_sequence, operation_id, phase, evidence_document) "
                        "VALUES (:sequence, :id, :phase, :evidence)"
                    ),
                    {
                        "sequence": sequence,
                        "id": operation_id,
                        "phase": event_type,
                        "evidence": evidence,
                    },
                )
                if event_type == "UNDO_STARTED":
                    forget_undo_copies(session, operation_id)

        return LosslessConversionEvent(
            sequence=sequence,
            operation_id=operation_id,
            event_index=event_index,
            event_type=event_type,
            source_path=source,
            message=cast(str, payload["message"]),
            details=cast(dict[str, Any], payload.get("details") or {}),
            occurred_at=timestamp,
        )

    def require_newest(
        self,
        operation_id: str,
        edit: PlaylistEdit,
        *,
        newest: bool = True,
        copy: Path | None = None,
        keep: WithJournal | None = None,
    ) -> tuple[()]:
        """0.9.10: for an Undo that finds a playlist changed: refuse while a newer change of
        BeatNeat stands in it, or in this ``copy`` of it. No other conversion shares its lines."""

        from beatneat.db.newer_playlist_changes import require_newest_playlist_change

        started = next(
            event
            for event in self.events(operation_id)
            if event.event_type == "ORIGINAL_RECOVERY_INTENT"
        )
        if keep is not None:
            keep(self._session_factory, started.occurred_at)
            return ()
        require_newest_playlist_change(self._session_factory, edit, started.occurred_at, copy=copy)
        return ()

    def playlist_swaps(
        self,
        operation_id: str,
        *,
        started: dict[str, Any],
        source: Path,
        undo: bool = False,
    ) -> PlaylistSwaps:
        from beatneat.application.playlist_file_transactions import PlaylistSwaps

        if "playlist_source_sha256" not in started:
            return PlaylistSwaps()
        from beatneat.db.format_conversion_repository import (
            validate_conversion_playlist_evidence,
        )

        phase = "UNDO_STARTED" if undo else "ORIGINAL_RECOVERY_INTENT"
        with self._session_factory() as session:
            value = session.execute(
                text(
                    "SELECT evidence_document FROM lossless_conversion_playlist_checkpoints "
                    "WHERE operation_id = :id AND phase = :phase "
                    "ORDER BY lossless_event_sequence DESC LIMIT 1"
                ),
                {"id": operation_id, "phase": phase},
            ).scalar_one_or_none()
        if value is None:
            return PlaylistSwaps()
        return validate_conversion_playlist_evidence(
            operation_id,
            phase,
            str(source),
            started["target_path"],
            started["recovery_directory"],
            value,
        )

    def events(self, operation_id: str) -> tuple[LosslessConversionEvent, ...]:
        _validate_operation_id(operation_id)
        with self._session_factory() as session:
            rows = (
                session.execute(
                    text(
                        "SELECT * FROM lossless_conversion_events "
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
    ) -> dict[str, tuple[LosslessConversionEvent, ...]]:
        """Each of these operations' events, oldest first, in one session."""

        grouped: dict[str, list[LosslessConversionEvent]] = {}
        statement = text(
            "SELECT * FROM lossless_conversion_events WHERE operation_id IN :operations "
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

    def operation(self, operation_id: str) -> LosslessConversionOperation | None:
        events = self.events(operation_id)
        return fold_operation(events) if events else None

    def list_recent(self, *, limit: int = 100) -> tuple[LosslessConversionOperation, ...]:
        """The most recently changed operations, newest first."""

        if not 1 <= limit <= 1000:
            raise ValueError("Lossless conversion history limit must be between 1 and 1000.")
        with self._session_factory() as session:
            identifiers = [
                str(row[0])
                for row in session.execute(
                    text(
                        "SELECT operation_id FROM lossless_conversion_events "
                        "GROUP BY operation_id ORDER BY MAX(sequence) DESC LIMIT :limit"
                    ),
                    {"limit": limit},
                ).all()
            ]
        # 0.8.9: every operation's events in one read, not one read per operation (Activity
        # lists the newest 200 of several journals; one query each took seconds).
        events = self.events_of(identifiers)
        return tuple(
            fold_operation(events[identifier]) for identifier in identifiers if identifier in events
        )

    def interrupted_operation_ids(self) -> tuple[str, ...]:
        """Operations whose latest event is a checkpoint a crash can leave behind."""

        placeholders = ",".join(f"'{event_type}'" for event_type in sorted(INTERRUPTED_HEADS))
        with self._session_factory() as session:
            if not session.scalar(_OPEN_CONVERSIONS):
                return ()
            rows = session.execute(
                text(
                    "SELECT head.operation_id FROM (SELECT operation_id, MAX(event_index) AS last "
                    "FROM lossless_conversion_events GROUP BY operation_id) newest "
                    "CROSS JOIN lossless_conversion_events head "
                    "ON head.operation_id = newest.operation_id "
                    "AND head.event_index = newest.last "
                    f"WHERE +head.event_type IN ({placeholders}) "  # nosec B608
                    "ORDER BY head.sequence"
                )
            ).all()
        return tuple(str(row[0]) for row in rows)


def fold_operation(events: tuple[LosslessConversionEvent, ...]) -> LosslessConversionOperation:
    """Summarize an operation's events (oldest first) into its current state."""

    first = events[0]
    head = events[-1]
    target: str | None = None
    outcome: str | None = None
    original_replaced = False
    original_recovery: str | None = None
    flac_recovery: str | None = None
    for event in events:
        details = event.details
        if event.event_type in {"STARTED", "BLOCKED"} and isinstance(
            details.get("target_path"), str
        ):
            target = cast(str, details["target_path"])
        if event.event_type == "ORIGINAL_RECOVERED":
            original_replaced = True
            original_recovery = _optional_text(details.get("recovery_path"))
        if event.event_type == "ORIGINAL_RESTORED":
            original_replaced = False
        if event.event_type == "FLAC_RECOVERED":
            flac_recovery = _optional_text(details.get("recovery_path"))
        if event.event_type in {"COMPLETED", "FAILED", "BLOCKED"}:
            outcome = _optional_text(details.get("outcome")) or outcome
        if event.event_type == "UNDONE":
            outcome = "undone"
    return LosslessConversionOperation(
        operation_id=first.operation_id,
        source_path=first.source_path,
        state=head.event_type,
        message=head.message,
        started_at=first.occurred_at,
        updated_at=head.occurred_at,
        target_path=target,
        outcome=outcome,
        original_replaced=original_replaced,
        original_recovery_path=original_recovery,
        flac_recovery_path=flac_recovery,
        undo_available=head.event_type in {"COMPLETED", "UNDO_FAILED"},
        event_count=len(events),
        playlists_left=playlists_left_from(head.details.get(PLAYLISTS_LEFT)),
    )


def _event(row: Any) -> LosslessConversionEvent:
    payload = json.loads(str(row["payload_document"]))
    occurred = row["occurred_at"]
    if isinstance(occurred, str):
        occurred = datetime.fromisoformat(occurred)
    if isinstance(occurred, datetime) and occurred.tzinfo is None:
        occurred = occurred.replace(tzinfo=UTC)
    return LosslessConversionEvent(
        sequence=int(row["sequence"]),
        operation_id=str(row["operation_id"]),
        event_index=int(row["event_index"]),
        event_type=cast(LosslessConversionEventType, str(row["event_type"])),
        source_path=str(row["source_path"]),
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
        raise ValueError("Lossless conversion operation IDs are 32 lowercase hex characters.")
