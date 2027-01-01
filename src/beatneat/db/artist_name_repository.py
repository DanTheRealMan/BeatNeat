"""Artist-name authority, its journal and the authority of one unification write (0.7.46).

``artist_name_authority`` (migration ``0063_artist_name_authority``) maps an artist identity (its
``artist_spelling_key``) to one canonical exact spelling: a user override, or the spelling a
confirmed unification wrote. Normal metadata writes read it (:meth:`canonical_for_key`).

``artist_name_events`` is the append-only journal; the legal transitions are enforced here and by
the ``artist_name_events_insert_guard`` trigger, which must agree with :data:`TRANSITIONS`.

A unification writes through the unchanged metadata transaction services, whose authority is an
approved Review decision bound to an immutable execution snapshot. :func:`record_unify_decision`
records that decision for one file: provider ``artist-names``, a candidate id of its own (no
research candidate is selected, rejected or consumed, and the file's Review state is not touched),
and exactly the values the manifest writes.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Literal, cast

from sqlalchemy import bindparam, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from beatneat.db.models import InventoryRecordModel, ReviewDecisionModel
from beatneat.db.repositories import normalize_path
from beatneat.domain.identification import ARTIST_NAMES_PROVIDER
from beatneat.domain.not_in_library import not_in_library

type AuthoritySource = Literal["user_override", "plex", "musicbrainz", "majority"]
type ArtistNameOperationKind = Literal["unify", "unify_undo", "plex_artist_merge", "override"]
type ArtistNameEventType = Literal[
    "STARTED",
    "WRITTEN",
    "COMPLETED",
    "FAILED",
    "MERGED",
    "VERIFIED",
    "UNVERIFIED",
    "SET",
    "REMOVED",
]

AUTHORITY_SOURCES: Final[frozenset[str]] = frozenset(
    {"user_override", "plex", "musicbrainz", "majority"}
)
OPERATION_KINDS: Final[frozenset[str]] = frozenset(
    {"unify", "unify_undo", "plex_artist_merge", "override"}
)
EVENT_TYPES: Final[frozenset[str]] = frozenset(
    {
        "STARTED",
        "WRITTEN",
        "COMPLETED",
        "FAILED",
        "MERGED",
        "VERIFIED",
        "UNVERIFIED",
        "SET",
        "REMOVED",
    }
)
FIRST_EVENTS: Final[dict[str, frozenset[str]]] = {
    "unify": frozenset({"STARTED"}),
    "unify_undo": frozenset({"STARTED"}),
    "plex_artist_merge": frozenset({"STARTED"}),
    "override": frozenset({"SET", "REMOVED"}),
}
TRANSITIONS: Final[dict[str, frozenset[tuple[str, str]]]] = {
    "unify": frozenset({("STARTED", "WRITTEN"), ("STARTED", "FAILED"), ("WRITTEN", "COMPLETED")}),
    "unify_undo": frozenset({("STARTED", "COMPLETED"), ("STARTED", "FAILED")}),
    "plex_artist_merge": frozenset(
        {
            ("STARTED", "MERGED"),
            ("STARTED", "FAILED"),
            ("MERGED", "VERIFIED"),
            ("MERGED", "UNVERIFIED"),
        }
    ),
    "override": frozenset(),
}
# Heads a stopped process can leave: what happened is unknown until it is audited again.
INTERRUPTED_HEADS: Final[dict[str, frozenset[str]]] = {
    "unify": frozenset({"STARTED", "WRITTEN"}),
    "unify_undo": frozenset({"STARTED"}),
    "plex_artist_merge": frozenset({"STARTED", "MERGED"}),
    "override": frozenset(),
}
MAX_NAME_LENGTH: Final = 500
_MAXIMUM_MESSAGE_CHARS: Final = 4096
_MAXIMUM_PAYLOAD_BYTES: Final = 262_144
UNIFY_CANDIDATE_PREFIX: Final = "artist-names:"


@dataclass(frozen=True, slots=True)
class AuthorityEntry:
    """One identity's canonical spelling and why it is canonical."""

    spelling_key: str
    canonical_name: str
    source: AuthoritySource
    musicbrainz_artist_id: str | None
    plex_guid: str | None
    note: str | None
    operation_id: str | None
    updated_at: datetime

    @property
    def is_override(self) -> bool:
        return self.source == "user_override"

    @property
    def own_pick(self) -> str | None:
        """0.9.10: the spelling you picked for this identity, or None."""

        return self.canonical_name if self.is_override else None

    def document(self) -> dict[str, Any]:
        return {
            "spelling_key": self.spelling_key,
            "identity_id": f"k:{self.spelling_key}",
            "canonical": self.canonical_name,
            "source": self.source,
            "override": self.is_override,
            "musicbrainz_artist_id": self.musicbrainz_artist_id,
            "plex_guid": self.plex_guid,
            "note": self.note,
            "operation_id": self.operation_id,
            "updated_at": self.updated_at.isoformat(),
        }


def _validated_name(value: str) -> str:
    clean = " ".join(str(value).split())
    if not clean or len(clean) > MAX_NAME_LENGTH or "\x00" in clean:
        raise ValueError(f"An artist spelling holds 1-{MAX_NAME_LENGTH} characters.")
    return clean


def _validated_key(value: str) -> str:
    clean = str(value).strip()
    if not clean or len(clean) > MAX_NAME_LENGTH or any(ch.isspace() for ch in clean):
        raise ValueError("An artist identity key holds 1-500 characters and no spaces.")
    return clean


class RecordedArtistSpellings:
    """The confirmed spellings for one Review read: each identity is looked up once, when asked
    for (0.8.65). A page, a queue range in a worker process and a single row all ask for a few
    identities, so none of them loads the whole table."""

    def __init__(self, session: Session) -> None:
        self._session = session
        self._entries: dict[str, AuthorityEntry | None] = {}

    def prepare(self, spelling_keys: Iterable[str]) -> None:
        """Look these identities up at once."""
        keys = {key for key in spelling_keys if 1 <= len(key) <= MAX_NAME_LENGTH}
        keys -= self._entries.keys()
        if not keys:
            return
        self._entries.update(dict.fromkeys(keys))
        for row in (
            self._session.connection()
            .exec_driver_sql(
                "SELECT authority.* FROM json_each(?) AS asked "
                "CROSS JOIN artist_name_authority AS authority "
                "ON authority.spelling_key = asked.value",
                (json.dumps(sorted(keys)),),
            )
            .mappings()
        ):
            entry = _entry(row)
            self._entries[entry.spelling_key] = entry

    def plex_keys(self) -> frozenset[str]:
        """0.9.8: the identities whose recorded spelling is Plex's (read when asked: the "Plex
        first" order of artist names in your alphabet)."""

        return self._keys("plex")

    def override_keys(self) -> frozenset[str]:
        """0.9.8: the identities whose spelling you chose (read when asked: a name in your
        alphabet never replaces your choice)."""

        return self._keys("user_override")

    def _keys(self, source: str) -> frozenset[str]:
        return frozenset(
            str(key)
            for (key,) in self._session.connection().exec_driver_sql(
                "SELECT spelling_key FROM artist_name_authority WHERE source = ?", (source,)
            )
        )

    def entry(self, spelling_key: str) -> AuthorityEntry | None:
        if not 1 <= len(spelling_key) <= MAX_NAME_LENGTH:
            return None
        if spelling_key not in self._entries:
            # The connection, not the session: a lookup never flushes what the session holds.
            row = (
                self._session.connection()
                .exec_driver_sql(
                    "SELECT * FROM artist_name_authority WHERE spelling_key = ?", (spelling_key,)
                )
                .mappings()
                .first()
            )
            self._entries[spelling_key] = None if row is None else _entry(row)
        return self._entries[spelling_key]


def recorded_artist_names(
    session: Session, artist_id: str, canonical_key: str, credit_key: str
) -> tuple[AuthorityEntry, ...]:
    """Read all spellings of an ID, plus explicit overrides without an ID for either name."""
    rows = session.execute(
        text(
            "SELECT * FROM artist_name_authority WHERE musicbrainz_artist_id = :artist "
            "OR (musicbrainz_artist_id IS NULL AND source = 'user_override' "
            "AND spelling_key IN (:canonical, :credit))"
        ),
        {"artist": artist_id, "canonical": canonical_key, "credit": credit_key},
    )
    return tuple(_entry(row) for row in rows.mappings())


class ArtistNameAuthorityStore:
    """Read and change the canonical spellings; overrides always win over recorded ones."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def entries(self, *, overrides_only: bool = False) -> tuple[AuthorityEntry, ...]:
        where = "WHERE source = 'user_override' " if overrides_only else ""
        with self._session_factory() as session:
            rows = (
                session.execute(
                    text(
                        "SELECT * FROM artist_name_authority "  # nosec B608
                        f"{where}ORDER BY spelling_key"
                    )
                )
                .mappings()
                .all()
            )
        return tuple(_entry(row) for row in rows)

    def entry(self, spelling_key: str) -> AuthorityEntry | None:
        with self._session_factory() as session:
            row = (
                session.execute(
                    text("SELECT * FROM artist_name_authority WHERE spelling_key = :key"),
                    {"key": spelling_key},
                )
                .mappings()
                .first()
            )
        return None if row is None else _entry(row)

    def canonical_for_key(self, spelling_key: str) -> AuthorityEntry | None:
        """The canonical spelling of one identity, or ``None`` (cheap; one indexed read)."""

        if not spelling_key or len(spelling_key) > MAX_NAME_LENGTH:
            return None
        return self.entry(spelling_key)

    def own_pick(self, spelling_key: str) -> str | None:
        """0.9.10: the spelling you picked for one identity; None when you picked none or the
        authority can't be read."""

        try:
            entry = self.canonical_for_key(spelling_key)
        except (SQLAlchemyError, OSError, ValueError):
            return None
        return None if entry is None else entry.own_pick

    def set_override(
        self, spelling_key: str, canonical_name: str, *, note: str | None = None
    ) -> tuple[AuthorityEntry | None, AuthorityEntry]:
        """Make ``canonical_name`` the identity's spelling; returns (previous, current)."""

        key = _validated_key(spelling_key)
        name = _validated_name(canonical_name)
        clean_note = " ".join((note or "").split())[:1000] or None
        previous = self.entry(key)
        now = datetime.now(UTC)
        with self._session_factory.begin() as session:
            session.execute(
                text(
                    "INSERT INTO artist_name_authority (spelling_key, canonical_name, source, "
                    "musicbrainz_artist_id, plex_guid, note, operation_id, updated_at) VALUES "
                    "(:key, :name, 'user_override', :mbid, :guid, :note, NULL, :at) "
                    "ON CONFLICT(spelling_key) DO UPDATE SET canonical_name = excluded."
                    "canonical_name, source = 'user_override', note = excluded.note, "
                    "operation_id = NULL, updated_at = excluded.updated_at"
                ),
                {
                    "key": key,
                    "name": name,
                    "mbid": None if previous is None else previous.musicbrainz_artist_id,
                    "guid": None if previous is None else previous.plex_guid,
                    "note": clean_note,
                    "at": _stored(now),
                },
            )
        current = self.entry(key)
        if current is None:
            raise AssertionError("the authority entry was just written")
        return previous, current

    def remove_override(self, spelling_key: str) -> AuthorityEntry | None:
        """Remove an override (the next unification records the computed spelling)."""

        key = _validated_key(spelling_key)
        previous = self.entry(key)
        if previous is None or not previous.is_override:
            return None
        with self._session_factory.begin() as session:
            session.execute(
                text(
                    "DELETE FROM artist_name_authority WHERE spelling_key = :key "
                    "AND source = 'user_override'"
                ),
                {"key": key},
            )
        return previous

    def record(
        self,
        decisions: Iterable[tuple[str, str, AuthoritySource, str | None, str | None]],
        *,
        operation_id: str,
    ) -> int:
        """Record unified canonical spellings (key, name, source, mbid, guid); overrides stay."""

        now = datetime.now(UTC)
        recorded = 0
        with self._session_factory.begin() as session:
            for key, name, source, mbid, guid in decisions:
                if source == "user_override" or source not in AUTHORITY_SOURCES:
                    continue
                result = session.execute(
                    text(
                        "INSERT INTO artist_name_authority (spelling_key, canonical_name, source, "
                        "musicbrainz_artist_id, plex_guid, note, operation_id, updated_at) "
                        "VALUES (:key, :name, :source, :mbid, :guid, NULL, :operation, :at) "
                        "ON CONFLICT(spelling_key) DO UPDATE SET canonical_name = "
                        "excluded.canonical_name, source = excluded.source, "
                        "musicbrainz_artist_id = excluded.musicbrainz_artist_id, plex_guid = "
                        "excluded.plex_guid, operation_id = excluded.operation_id, updated_at = "
                        "excluded.updated_at WHERE artist_name_authority.source != 'user_override'"
                    ),
                    {
                        "key": _validated_key(key),
                        "name": _validated_name(name),
                        "source": source,
                        "mbid": mbid,
                        "guid": guid,
                        "operation": operation_id,
                        "at": _stored(now),
                    },
                )
                recorded += int(getattr(result, "rowcount", 0) or 0)
        return recorded

    def forget(self, operation_id: str) -> int:
        """Remove the spellings one unification recorded (its Undo); overrides stay."""

        _validate_operation_id(operation_id)
        with self._session_factory.begin() as session:
            result = session.execute(
                text(
                    "DELETE FROM artist_name_authority WHERE operation_id = :operation "
                    "AND source != 'user_override'"
                ),
                {"operation": operation_id},
            )
        return int(getattr(result, "rowcount", 0) or 0)


def _entry(row: Any) -> AuthorityEntry:
    return AuthorityEntry(
        spelling_key=str(row["spelling_key"]),
        canonical_name=str(row["canonical_name"]),
        source=cast(AuthoritySource, str(row["source"])),
        musicbrainz_artist_id=_optional_text(row["musicbrainz_artist_id"]),
        plex_guid=_optional_text(row["plex_guid"]),
        note=_optional_text(row["note"]),
        operation_id=_optional_text(row["operation_id"]),
        updated_at=_timestamp(row["updated_at"]),
    )


# -- journal --------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ArtistNameEvent:
    sequence: int
    operation_id: str
    event_index: int
    operation_kind: ArtistNameOperationKind
    event_type: ArtistNameEventType
    subject: str
    message: str
    details: dict[str, Any]
    occurred_at: datetime

    def document(self) -> dict[str, Any]:
        return {
            "sequence": self.sequence,
            "operation_id": self.operation_id,
            "event_index": self.event_index,
            "operation_kind": self.operation_kind,
            "event_type": self.event_type,
            "subject": self.subject,
            "message": self.message,
            "details": self.details,
            "occurred_at": self.occurred_at.isoformat(),
        }


@dataclass(frozen=True, slots=True)
class ArtistNameOperation:
    """One operation folded from its events (oldest first)."""

    operation_id: str
    operation_kind: ArtistNameOperationKind
    subject: str
    state: ArtistNameEventType
    message: str
    started_at: datetime
    updated_at: datetime
    details: dict[str, Any]
    events: tuple[ArtistNameEvent, ...]

    @property
    def interrupted(self) -> bool:
        return self.state in INTERRUPTED_HEADS[self.operation_kind]

    def document(self, *, include_events: bool = False) -> dict[str, Any]:
        document: dict[str, Any] = {
            "operation_id": self.operation_id,
            "operation_kind": self.operation_kind,
            "subject": self.subject,
            "state": self.state,
            "message": self.message,
            "started_at": self.started_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "interrupted": self.interrupted,
            "event_count": len(self.events),
            "details": self.details,
        }
        if include_events:
            document["events"] = [event.document() for event in self.events]
        return document


class ArtistNameEventStore:
    """Persist and read the journal; every transition is validated before insert."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def append(
        self,
        *,
        operation_id: str,
        operation_kind: ArtistNameOperationKind,
        event_type: ArtistNameEventType,
        subject: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> ArtistNameEvent:
        _validate_operation_id(operation_id)
        if operation_kind not in OPERATION_KINDS:
            raise ValueError(f"Unknown artist-name operation kind: {operation_kind!r}.")
        if event_type not in EVENT_TYPES:
            raise ValueError(f"Unknown artist-name event: {event_type!r}.")
        if not 1 <= len(subject) <= 1100:
            raise ValueError("An artist-name event needs a subject of 1-1100 characters.")
        bounded = " ".join(message.split())[:_MAXIMUM_MESSAGE_CHARS] or event_type.title()
        payload: dict[str, Any] = {"message": bounded}
        if details:
            payload["details"] = details
        document = json.dumps(
            payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True, default=str
        )
        if len(document.encode("utf-8")) > _MAXIMUM_PAYLOAD_BYTES:
            raise ValueError("An artist-name journal event exceeds 256 KB.")
        timestamp = datetime.now(UTC)
        with self._session_factory.begin() as session:
            previous = (
                session.execute(
                    text(
                        "SELECT event_index, event_type, operation_kind, subject FROM "
                        "artist_name_events WHERE operation_id = :operation_id "
                        "ORDER BY event_index DESC LIMIT 1"
                    ),
                    {"operation_id": operation_id},
                )
                .mappings()
                .first()
            )
            if previous is None:
                if event_type not in FIRST_EVENTS[operation_kind]:
                    raise ValueError(
                        f"An artist-name {operation_kind} operation cannot begin with {event_type}."
                    )
                event_index = 1
            else:
                if str(previous["operation_kind"]) != operation_kind:
                    raise ValueError("An artist-name operation's kind cannot change.")
                if str(previous["subject"]) != subject:
                    raise ValueError("An artist-name operation's subject cannot change.")
                if (str(previous["event_type"]), event_type) not in TRANSITIONS[operation_kind]:
                    raise ValueError(
                        f"Illegal artist-name {operation_kind} transition: "
                        f"{previous['event_type']!r} -> {event_type!r}."
                    )
                event_index = int(previous["event_index"]) + 1
            result = session.execute(
                text(
                    "INSERT INTO artist_name_events (operation_id, event_index, operation_kind, "
                    "event_type, subject, payload_document, occurred_at) VALUES (:operation_id, "
                    ":event_index, :kind, :event_type, :subject, :payload, :occurred_at) "
                    "RETURNING sequence"
                ),
                {
                    "operation_id": operation_id,
                    "event_index": event_index,
                    "kind": operation_kind,
                    "event_type": event_type,
                    "subject": subject,
                    "payload": document,
                    "occurred_at": _stored(timestamp),
                },
            )
            sequence = int(result.scalar_one())
        return ArtistNameEvent(
            sequence=sequence,
            operation_id=operation_id,
            event_index=event_index,
            operation_kind=operation_kind,
            event_type=event_type,
            subject=subject,
            message=cast(str, payload["message"]),
            details=cast(dict[str, Any], payload.get("details") or {}),
            occurred_at=timestamp,
        )

    def events(self, operation_id: str) -> tuple[ArtistNameEvent, ...]:
        _validate_operation_id(operation_id)
        with self._session_factory() as session:
            rows = (
                session.execute(
                    text(
                        "SELECT * FROM artist_name_events WHERE operation_id = :operation_id "
                        "ORDER BY event_index"
                    ),
                    {"operation_id": operation_id},
                )
                .mappings()
                .all()
            )
        return tuple(_event(row) for row in rows)

    def events_of(self, operation_ids: Sequence[str]) -> dict[str, tuple[ArtistNameEvent, ...]]:
        """Each of these operations' events, oldest first, in one session."""

        grouped: dict[str, list[ArtistNameEvent]] = {}
        statement = text(
            "SELECT * FROM artist_name_events WHERE operation_id IN :operations "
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

    def operation(self, operation_id: str) -> ArtistNameOperation | None:
        events = self.events(operation_id)
        return fold_operation(events) if events else None

    def list_recent(
        self, *, limit: int = 100, kinds: Sequence[str] | None = None
    ) -> tuple[ArtistNameOperation, ...]:
        """The most recently changed operations (of these kinds), newest first."""

        if not 1 <= limit <= 1000:
            raise ValueError("Artist-name journal limit must be between 1 and 1000.")
        selected = sorted(set(kinds or OPERATION_KINDS))
        if not selected or any(kind not in OPERATION_KINDS for kind in selected):
            raise ValueError("Unknown artist-name operation kind.")
        placeholders = ",".join(f":kind{index}" for index in range(len(selected)))
        parameters: dict[str, Any] = {"limit": limit} | {
            f"kind{index}": kind for index, kind in enumerate(selected)
        }
        with self._session_factory() as session:
            identifiers = [
                str(row[0])
                for row in session.execute(
                    text(
                        "SELECT operation_id FROM artist_name_events "  # nosec B608
                        f"WHERE operation_kind IN ({placeholders}) GROUP BY operation_id "
                        "ORDER BY MAX(sequence) DESC LIMIT :limit"
                    ),
                    parameters,
                ).all()
            ]
        # 0.8.9: every operation's events in one read, not one read per operation (Activity
        # lists the newest 200 of several journals; one query each took seconds).
        events = self.events_of(identifiers)
        return tuple(
            fold_operation(events[identifier]) for identifier in identifiers if identifier in events
        )


def fold_operation(events: tuple[ArtistNameEvent, ...]) -> ArtistNameOperation:
    first, head = events[0], events[-1]
    details: dict[str, Any] = {}
    for event in events:
        details.update(event.details)
    return ArtistNameOperation(
        operation_id=first.operation_id,
        operation_kind=first.operation_kind,
        subject=first.subject,
        state=head.event_type,
        message=head.message,
        started_at=first.occurred_at,
        updated_at=head.occurred_at,
        details=details,
        events=events,
    )


def _event(row: Any) -> ArtistNameEvent:
    payload = json.loads(str(row["payload_document"]))
    return ArtistNameEvent(
        sequence=int(row["sequence"]),
        operation_id=str(row["operation_id"]),
        event_index=int(row["event_index"]),
        operation_kind=cast(ArtistNameOperationKind, str(row["operation_kind"])),
        event_type=cast(ArtistNameEventType, str(row["event_type"])),
        subject=str(row["subject"]),
        message=str(payload.get("message", "")),
        details=cast(dict[str, Any], payload.get("details") or {}),
        occurred_at=_timestamp(row["occurred_at"]),
    )


# -- the authority of one unification write -------------------------------------------------------


@dataclass(frozen=True, slots=True)
class UnifyDecisionValues:
    """Exactly the managed values a unification writes (only the artist fields change)."""

    title: str
    artist: str
    album: str | None
    date: str | None
    genre: str | None
    composer: str | None
    producer: str | None
    publisher: str | None


@dataclass(frozen=True, slots=True)
class UnifyDecision:
    decision_id: str
    candidate_id: str
    inventory_record_id: int


def record_unify_decision(
    session: Session,
    *,
    path: Path,
    values: UnifyDecisionValues,
    batch_id: str,
    decision_id: str | None = None,
    candidate_id: str | None = None,
) -> UnifyDecision:
    """Record the approved ``artist-names`` decision that authorizes one unification write.

    The decision is immutable Review history like any other approval and authorizes exactly one
    file Apply (the ``trg_file_apply_single_live_decision`` guard). It names no research
    candidate: the file's candidates, its Review state and its latest Review decision (which
    ``get_latest_decision`` reads without ``artist-names`` decisions) are unchanged.
    """

    inventory = (
        session.query(InventoryRecordModel)
        .filter(InventoryRecordModel.normalized_path == normalize_path(path))
        .one_or_none()
    )
    if inventory is None:
        raise ValueError(not_in_library(path))
    candidate = candidate_id or f"{UNIFY_CANDIDATE_PREFIX}{uuid.uuid4()}"
    if not candidate.startswith(UNIFY_CANDIDATE_PREFIX) or len(candidate) > 200:
        raise ValueError("A unification decision's candidate id starts with 'artist-names:'.")
    decision = ReviewDecisionModel(
        id=str(uuid.UUID(decision_id)) if decision_id else str(uuid.uuid4()),
        batch_id=str(uuid.UUID(batch_id)),
        inventory_record_id=inventory.id,
        candidate_id=candidate,
        path=inventory.path,
        decision="approved",
        reason=None,
        provider=ARTIST_NAMES_PROVIDER,
        provider_recording_id=None,
        provider_release_id=None,
        proposed_title=values.title,
        proposed_artist=values.artist,
        proposed_album=values.album,
        proposed_date=values.date,
        proposed_genre=values.genre,
        proposed_composer=values.composer,
        proposed_producer=values.producer,
        proposed_publisher=values.publisher,
        keep_current_filename=False,
        confidence_score=1.0,
        decided_at=datetime.now(UTC),
        origin="manual",
    )
    session.add(decision)
    session.flush()
    return UnifyDecision(
        decision_id=decision.id, candidate_id=candidate, inventory_record_id=inventory.id
    )


def is_unify_candidate(candidate_id: str | None) -> bool:
    return bool(candidate_id) and str(candidate_id).startswith(UNIFY_CANDIDATE_PREFIX)


def _stored(value: datetime) -> str:
    """A UTC timestamp as SQLAlchemy's SQLite DateTime stores it (no deprecated adapter)."""

    return value.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S.%f")


def _optional_text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _timestamp(value: object) -> datetime:
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    raise ValueError("Invalid artist-name timestamp.")


def _validate_operation_id(operation_id: str) -> None:
    if len(operation_id) != 32 or any(
        character not in "0123456789abcdef" for character in operation_id
    ):
        raise ValueError("Artist-name operation IDs are 32 lowercase hex characters.")


__all__ = [
    "AUTHORITY_SOURCES",
    "EVENT_TYPES",
    "FIRST_EVENTS",
    "INTERRUPTED_HEADS",
    "OPERATION_KINDS",
    "TRANSITIONS",
    "UNIFY_CANDIDATE_PREFIX",
    "ArtistNameAuthorityStore",
    "ArtistNameEvent",
    "ArtistNameEventStore",
    "ArtistNameOperation",
    "AuthorityEntry",
    "UnifyDecision",
    "UnifyDecisionValues",
    "fold_operation",
    "is_unify_candidate",
    "record_unify_decision",
]
